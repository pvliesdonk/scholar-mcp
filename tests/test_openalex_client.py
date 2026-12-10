"""Tests for OpenAlexClient."""

from __future__ import annotations

import httpx
import pytest
import respx

from scholar_mcp._doi_fallback import (
    ARXIV,
    DOI,
    OPENALEX,
    PMCID,
    PMID,
    identifier_kind,
)
from scholar_mcp._openalex_client import (
    OpenAlexClient,
    OpenAlexRefusedError,
    doi_list_chunks,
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


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_work_raises_an_error_status_rather_than_reading_absence(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    respx_mock.get("/works/pmid:1").mock(return_value=httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await client.get_work("pmid:1")


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_work_takes_any_singleton_id(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    respx_mock.get("/works/W2626778328").mock(
        return_value=httpx.Response(200, json=attention_work())
    )
    respx_mock.get("/works/pmcid:1").mock(return_value=httpx.Response(404))
    work = await client.get_work("W2626778328")
    assert work is not None
    assert work["id"] == "https://openalex.org/W2626778328"
    assert await client.get_work("pmcid:1") is None


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_works_by_dois_sends_one_filter_and_returns_the_results(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    route = respx_mock.get("/works").mock(
        return_value=httpx.Response(
            200, json={"meta": {"count": 1}, "results": [nature_work()]}
        )
    )
    works = await client.get_works_by_dois(["10.1038/nature14539", "10.0/gone"])
    assert [w["title"] for w in works] == ["Deep learning"]
    params = route.calls.last.request.url.params
    assert params["filter"] == "doi:10.1038/nature14539|10.0/gone"
    assert params["per_page"] == "100"


def test_doi_list_chunks_holds_at_most_100_dois() -> None:
    dois = [f"10.1/{n}" for n in range(201)]
    assert [len(c) for c in doi_list_chunks(dois)] == [100, 100, 1]
    assert [d for c in doi_list_chunks(dois) for d in c] == dois


def test_doi_list_chunks_keeps_the_encoded_filter_under_openalex_s_limit() -> None:
    """100 SICI DOIs made a 9,249-byte URL, which OpenAlex refused."""
    dois = [
        f"10.1002/(sici)1097-0258(19980430)17:8<{n}::aid-sim777>3.0.co;2-e"
        for n in range(100)
    ]
    chunks = doi_list_chunks(dois)
    assert len(chunks) == 2
    for chunk in chunks:
        url = httpx.URL(
            f"{OA_BASE}/works",
            params={"filter": "doi:" + "|".join(chunk), "per_page": 100},
        )
        assert len(str(url)) < 8190


def test_doi_list_chunks_gives_an_overlong_doi_a_chunk_of_its_own() -> None:
    long = "10.1/" + "x" * 8000
    assert doi_list_chunks(["10.1/a", long, "10.1/b"]) == [
        ["10.1/a"],
        [long],
        ["10.1/b"],
    ]


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_works_by_dois_429_is_refused(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    respx_mock.get("/works").mock(return_value=httpx.Response(429))
    with pytest.raises(OpenAlexRefusedError) as info:
        await client.get_works_by_dois(["10.0/a", "10.0/b"])
    assert info.value.retryable is True


@pytest.mark.respx(base_url=OA_BASE)
async def test_get_works_by_dois_raises_another_error_status(
    respx_mock: respx.MockRouter, client: OpenAlexClient
) -> None:
    respx_mock.get("/works").mock(return_value=httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await client.get_works_by_dois(["10.0/a", "10.0/b"])


@pytest.mark.parametrize(
    ("identifier", "expected"),
    [
        ("DOI:10.1038/NATURE14539", (DOI, "10.1038/nature14539")),
        ("10.48550/arXiv.1706.03762", (DOI, "10.48550/arxiv.1706.03762")),
        ("ARXIV:1706.03762v5", (ARXIV, "1706.03762")),
        ("arXiv:hep-th/9711200", (ARXIV, "hep-th/9711200")),
        ("PMID:33782057", (PMID, "33782057")),
        ("PMCID:PMC8005924", (PMCID, "8005924")),
        ("pmcid:8005924", (PMCID, "8005924")),
        ("W3118615836", (OPENALEX, "W3118615836")),
        ("OpenAlex:w3118615836", (OPENALEX, "W3118615836")),
        ("https://openalex.org/W3118615836", (OPENALEX, "W3118615836")),
        ("CorpusId:215416146", None),
        ("649def34f8be52c8b66281af98ae884c09aef38b", None),
        ("PMID:abc", None),
        ("ARXIV:", None),
    ],
)
def test_identifier_kind(identifier: str, expected: tuple[str, str] | None) -> None:
    assert identifier_kind(identifier) == expected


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
