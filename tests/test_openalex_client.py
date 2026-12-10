"""Tests for OpenAlexClient."""

from __future__ import annotations

import httpx
import pytest
import respx

from scholar_mcp._openalex_client import (
    OpenAlexClient,
    OpenAlexRefusedError,
    work_to_paper,
)
from scholar_mcp._s2_client import PAPER_RECORD_FIELDS
from tests.fixtures.openalex_works import attention_work, nature_work

OA_BASE = "https://api.openalex.org"


@pytest.fixture
def client() -> OpenAlexClient:
    return OpenAlexClient(http_client=httpx.AsyncClient(base_url=OA_BASE))


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_by_doi(respx_mock: respx.MockRouter, client: OpenAlexClient) -> None:
    doi = "10.1234/test"
    respx_mock.get(f"/works/https://doi.org/{doi}").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "https://openalex.org/W1",
                "doi": f"https://doi.org/{doi}",
                "authorships": [
                    {
                        "author": {"display_name": "Ada"},
                        "institutions": [{"display_name": "MIT"}],
                    }
                ],
                "grants": [],
                "open_access": {"is_oa": True, "oa_status": "gold"},
                "concepts": [{"display_name": "Machine Learning", "score": 0.9}],
            },
        )
    )
    result = await client.get_by_doi(doi)
    assert result is not None
    assert result["open_access"]["is_oa"] is True


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_by_doi_not_found(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    respx_mock.get("/works/https://doi.org/10.0/missing").mock(
        return_value=httpx.Response(404)
    )
    result = await client.get_by_doi("10.0/missing")
    assert result is None


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_by_doi_403_is_refused_not_absent(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    """A rejected key raises instead of reading as "no such DOI"."""
    respx_mock.get("/works/https://doi.org/10.0/x").mock(
        return_value=httpx.Response(
            403, json={"error": "key_not_activated", "message": "pending"}
        )
    )
    with pytest.raises(OpenAlexRefusedError) as info:
        await client.get_by_doi("10.0/x")
    assert info.value.status == 403
    assert info.value.code == "key_not_activated"
    assert info.value.retryable is False


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_by_doi_429_is_refused_and_retryable(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    respx_mock.get("/works/https://doi.org/10.0/x").mock(
        return_value=httpx.Response(429, text="Rate limit exceeded")
    )
    with pytest.raises(OpenAlexRefusedError) as info:
        await client.get_by_doi("10.0/x")
    assert info.value.status == 429
    assert info.value.code is None
    assert info.value.retryable is True


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_by_doi_500_still_reads_as_none(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    respx_mock.get("/works/https://doi.org/10.0/x").mock(
        return_value=httpx.Response(500)
    )
    assert await client.get_by_doi("10.0/x") is None


# The fields the paper tools read beyond the ``full`` preset (#939).
_PARITY_FIELDS = PAPER_RECORD_FIELDS + ",publicationTypes"


def test_work_to_paper_maps_the_arxiv_id_journal_and_venue() -> None:
    """#939: the fields the PDF tools, access links and citations read."""
    paper = work_to_paper(attention_work(), _PARITY_FIELDS)
    assert paper["externalIds"]["ArXiv"] == "1706.03762"
    assert paper["journal"] == {
        "name": "neural information processing systems",
        "volume": "30",
        "pages": "5998-6008",
    }
    assert paper["publicationVenue"] == {
        "name": "neural information processing systems",
        "type": "conference",
        "issn": "1049-5258",
    }
    assert paper["publicationTypes"] == ["Conference"]


def test_work_to_paper_takes_the_arxiv_id_from_arxivs_doi() -> None:
    """A work without ``ids.arxiv`` still names its arXiv id through the DOI."""
    work = attention_work()
    del work["ids"]["arxiv"]
    paper = work_to_paper(work, "externalIds")
    assert paper["externalIds"]["ArXiv"] == "1706.03762"


def test_work_to_paper_has_no_arxiv_id_for_another_doi() -> None:
    paper = work_to_paper(nature_work(), "externalIds")
    assert "ArXiv" not in paper["externalIds"]


@pytest.mark.parametrize(
    ("work_type", "source_type", "expected"),
    [
        ("article", "journal", ["JournalArticle"]),
        ("review", "journal", ["Review"]),
        # Most proceedings papers are still typed "article" (#939).
        ("article", "conference", ["JournalArticle", "Conference"]),
        ("book-chapter", "book series", ["BookSection"]),
        # No S2 counterpart: the field stays empty rather than guessed.
        ("preprint", "repository", None),
        ("dissertation", None, None),
    ],
)
def test_work_to_paper_publication_types(
    work_type: str, source_type: str | None, expected: list[str] | None
) -> None:
    work = {
        "type": work_type,
        "primary_location": {"source": {"display_name": "V", "type": source_type}},
    }
    assert work_to_paper(work, "publicationTypes")["publicationTypes"] == expected


def test_work_to_paper_journal_takes_a_single_page_and_issn_list() -> None:
    work = {
        "biblio": {"volume": None, "first_page": "e42", "last_page": "e42"},
        "primary_location": {
            "source": {"display_name": "J", "issn_l": None, "issn": ["1111-2222"]}
        },
    }
    paper = work_to_paper(work, "journal,publicationVenue")
    assert paper["journal"] == {"name": "J", "pages": "e42"}
    assert paper["publicationVenue"] == {"name": "J", "issn": "1111-2222"}


def test_work_to_paper_without_a_source_or_biblio_leaves_them_null() -> None:
    work = {"primary_location": None, "biblio": None, "type": None}
    paper = work_to_paper(work, "journal,publicationVenue,publicationTypes")
    assert paper == {
        "journal": None,
        "publicationVenue": None,
        "publicationTypes": None,
    }
