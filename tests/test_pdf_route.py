"""The PDF tools resolve a paper along the ``paper.lookup`` route (#943)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from fastmcp_pvl_core import Jobs

from scholar_mcp import _url_guard
from scholar_mcp._tools_pdf import paper_pdf_stems
from scholar_mcp.domain import Service
from tests.conftest import PlainClient
from tests.fixtures.openalex_works import NATURE_DOI, nature_work, nature_work_url
from tests.fixtures.routes import route
from tests.test_tools_pdf import pdf_app

PDF_URL = "https://example.org/deep-learning.pdf"
PDF_BYTES = b"%PDF-1.7 deep learning"
PAPER_ID = "abc123"
S2_BASE = "https://api.semanticscholar.org/graph/v1"


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        return ["93.184.216.34"]

    monkeypatch.setattr(_url_guard, "_resolve", resolve)


def _open_work() -> dict[str, Any]:
    return {**nature_work(), "best_oa_location": {"pdf_url": PDF_URL}}


async def _fetch(service: Service, jobs: Jobs, identifier: str) -> dict[str, Any]:
    async with PlainClient(pdf_app(service, jobs)) as client:
        result = await client.call_tool("fetch_paper_pdf", {"identifier": identifier})
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


def _store(service: Service, stem: str) -> Path:
    path = service.config.cache_dir / "pdfs" / f"{stem}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PDF_BYTES)
    return path


async def test_a_held_s2_does_not_stop_the_download(
    service: Service, slow_jobs: Jobs
) -> None:
    """The Done when: OpenAlex resolves the DOI, and its OA PDF is fetched."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.route(host="api.semanticscholar.org")
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        router.get(PDF_URL).mock(return_value=httpx.Response(200, content=PDF_BYTES))
        data = await _fetch(service, slow_jobs, f"DOI:{NATURE_DOI}")
    assert not s2.called
    assert "job_id" not in data
    assert data["source"] == "openalex_oa"
    assert Path(data["path"]).name == f"DOI:{NATURE_DOI}".replace("/", "_") + ".pdf"


async def test_a_file_stored_by_paper_id_is_found_from_an_openalex_record(
    service: Service, slow_jobs: Jobs
) -> None:
    """An upload stored under S2's id is found once S2 is held (via the alias)."""
    stored = _store(service, PAPER_ID)
    await service.cache.set_alias(f"DOI:{NATURE_DOI}", PAPER_ID)
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        download = router.get(PDF_URL)
        data = await _fetch(service, slow_jobs, NATURE_DOI)
    assert not download.called, data
    assert data == {"path": str(stored), "source": "cache"}


@pytest.mark.parametrize(
    ("record", "alias", "first"),
    [
        ({"paperId": PAPER_ID}, None, PAPER_ID),
        ({"paperId": None}, PAPER_ID, PAPER_ID),
        ({"paperId": None}, None, f"DOI:{NATURE_DOI}".replace("/", "_")),
    ],
    ids=["s2-served", "openalex-with-alias", "openalex-without"],
)
async def test_each_record_state_names_one_file(
    service: Service, record: dict[str, Any], alias: str | None, first: str
) -> None:
    if alias:
        await service.cache.set_alias(f"DOI:{NATURE_DOI}", alias)
    paper: Any = {**record, "externalIds": {"DOI": NATURE_DOI.upper()}}
    stems = await paper_pdf_stems(service, paper, NATURE_DOI)
    assert stems[0] == first
    # Whatever the state, a file stored by the DOI is still probed.
    assert f"DOI:{NATURE_DOI}".replace("/", "_") in stems


@pytest.mark.parametrize("spelling", [NATURE_DOI.upper(), f"DOI:{NATURE_DOI}"])
async def test_two_spellings_of_one_doi_name_one_file(
    service: Service, spelling: str
) -> None:
    paper: Any = {"paperId": None, "externalIds": {"DOI": NATURE_DOI}}
    stems = await paper_pdf_stems(service, paper, spelling)
    assert stems[0] == f"DOI:{NATURE_DOI}".replace("/", "_")


async def test_an_arxiv_record_is_named_by_its_arxiv_id(service: Service) -> None:
    paper: Any = {"paperId": None, "externalIds": {"ArXiv": "1706.03762"}}
    stems = await paper_pdf_stems(service, paper, "ARXIV:1706.03762")
    assert stems == ["ARXIV:1706.03762"]


_S2_ANSWER = {"paperId": PAPER_ID, "externalIds": {"DOI": NATURE_DOI}}


async def test_s2_names_the_pdf_of_a_record_openalex_served(
    service: Service, slow_jobs: Jobs
) -> None:
    """#977: a copy under S2's id is found when OpenAlex answers the route."""
    route(service, "paper.lookup=openalex,s2")
    stored = _store(service, PAPER_ID)
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        batch = router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[_S2_ANSWER])
        )
        download = router.get(PDF_URL)
        data = await _fetch(service, slow_jobs, NATURE_DOI)
    assert batch.call_count == 1
    assert not download.called, data
    assert data == {"path": str(stored), "source": "cache"}


async def test_a_held_s2_is_not_asked_to_name_the_pdf(
    service: Service, slow_jobs: Jobs
) -> None:
    """#977: while S2 is held, the record keeps the DOI name, at once."""
    route(service, "paper.lookup=openalex,s2")
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        s2 = router.route(host="api.semanticscholar.org")
        router.get(PDF_URL).mock(return_value=httpx.Response(200, content=PDF_BYTES))
        data = await _fetch(service, slow_jobs, NATURE_DOI)
    assert not s2.called
    assert Path(data["path"]).name == f"DOI:{NATURE_DOI}".replace("/", "_") + ".pdf"


async def test_a_pdf_named_while_s2_answered_is_found_while_it_is_held(
    service: Service, slow_jobs: Jobs
) -> None:
    """#977: S2's name for the paper outlives S2's next throttle."""
    route(service, "paper.lookup=openalex,s2")
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[_S2_ANSWER])
        )
        router.get(PDF_URL).mock(return_value=httpx.Response(200, content=PDF_BYTES))
        first = await _fetch(service, slow_jobs, NATURE_DOI)
    assert "path" in first, first
    assert Path(first["path"]).name == f"{PAPER_ID}.pdf"
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        download = router.get(PDF_URL)
        second = await _fetch(service, slow_jobs, NATURE_DOI)
    assert not download.called
    assert second == {"path": first["path"], "source": "cache"}


async def test_a_pdf_fetched_by_s2_id_is_found_by_doi_while_s2_is_held(
    service: Service, slow_jobs: Jobs
) -> None:
    """The case #943 left open: asked by S2's own id, later by DOI."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/{PAPER_ID}").mock(
            return_value=httpx.Response(
                200,
                json={**_S2_ANSWER, "openAccessPdf": {"url": PDF_URL}},
            )
        )
        router.get(url__startswith="https://api.openalex.org/").mock(
            return_value=httpx.Response(404)
        )
        router.get(PDF_URL).mock(return_value=httpx.Response(200, content=PDF_BYTES))
        first = await _fetch(service, slow_jobs, PAPER_ID)
    assert "path" in first, first
    assert Path(first["path"]).name == f"{PAPER_ID}.pdf"
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        s2 = router.route(host="api.semanticscholar.org")
        download = router.get(PDF_URL)
        second = await _fetch(service, slow_jobs, NATURE_DOI)
    assert not s2.called
    assert not download.called
    assert second == {"path": first["path"], "source": "cache"}
