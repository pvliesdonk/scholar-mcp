"""The default paper routes put OpenAlex first (#949)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp_pvl_core import Jobs

from scholar_mcp._tools_search import register_search_tools
from scholar_mcp.domain import Service
from tests.conftest import tasks_server
from tests.fixtures.openalex_works import NATURE_DOI, nature_work, nature_work_url
from tests.test_paper_routing import _get_paper
from tests.test_pdf_route import (
    PAPER_ID,
    PDF_BYTES,
    PDF_URL,
    _fetch,
    _open_work,
    _store,
)

if TYPE_CHECKING:
    from scholar_mcp._record_types import PaperRecord

S2_BASE = "https://api.semanticscholar.org/graph/v1"
_S2_FILL = {
    "paperId": PAPER_ID,
    "tldr": {"model": "tldr@v2.0.0", "text": "Deep nets learn features."},
    "fieldsOfStudy": ["Computer Science"],
    "externalIds": {"DOI": NATURE_DOI},
}


@pytest.fixture
def app(service: Service, slow_jobs: Jobs) -> FastMCP:
    """``get_paper`` on *service*, with the default routes left in place."""

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    server = tasks_server("test", lifespan=lifespan)
    register_search_tools(server, slow_jobs)
    return server


async def test_a_pdf_stored_under_paper_id_is_found_by_doi_while_s2_is_healthy(
    service: Service, slow_jobs: Jobs
) -> None:
    """A copy named by S2's id, with no DOI alias, is not downloaded again."""
    stored = _store(service, PAPER_ID)
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=_open_work())
        )
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[{"paperId": PAPER_ID, "externalIds": {"DOI": NATURE_DOI}}],
            )
        )
        router.get(url__startswith=f"{S2_BASE}/paper/").mock(
            return_value=httpx.Response(
                200, json={"paperId": PAPER_ID, "externalIds": {"DOI": NATURE_DOI}}
            )
        )
        download = router.get(PDF_URL).mock(
            return_value=httpx.Response(200, content=PDF_BYTES)
        )
        data = await _fetch(service, slow_jobs, NATURE_DOI)
    assert not download.called
    assert data == {"path": str(stored), "source": "cache"}
    assert Path(data["path"]).exists()


def _mock_enrichment(router: respx.MockRouter) -> None:
    router.get(url__startswith="https://api.crossref.org/").mock(
        return_value=httpx.Response(404)
    )


async def test_openalex_answers_a_doi_and_s2_fills_it_in(app: FastMCP) -> None:
    """The record is OpenAlex's; S2 adds its id, TLDR and fields of study."""
    with respx.mock(assert_all_called=False) as router:
        _mock_enrichment(router)
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        s2_lookup = router.get(url__startswith=f"{S2_BASE}/paper/")
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[_S2_FILL])
        )
        data = await _get_paper(app, f"DOI:{NATURE_DOI}")
    assert not s2_lookup.called
    assert data["source"] == "openalex"
    assert data["paperId"] == PAPER_ID
    assert data["tldr"] == _S2_FILL["tldr"]


async def test_a_cached_s2_record_answers_before_the_route(
    app: FastMCP, service: Service
) -> None:
    """A paper S2 served before is answered from the cache, labelled s2."""
    record = cast(
        "PaperRecord", {**_S2_FILL, "title": "Deep learning", "venue": "Nature"}
    )
    await service.cache.set_paper(PAPER_ID, record)
    await service.cache.set_alias(f"DOI:{NATURE_DOI}", PAPER_ID)
    with respx.mock(assert_all_called=False) as router:
        _mock_enrichment(router)
        openalex = router.get(url__startswith="https://api.openalex.org/")
        s2 = router.route(host="api.semanticscholar.org")
        data = await _get_paper(app, f"DOI:{NATURE_DOI}")
    assert not openalex.called
    assert not s2.called
    assert data["source"] == "s2"
    assert data["tldr"] == _S2_FILL["tldr"]


async def test_a_repeated_lookup_asks_s2_once(app: FastMCP) -> None:
    """#979: the second lookup is filled from S2's cached answer."""
    with respx.mock(assert_all_called=False) as router:
        _mock_enrichment(router)
        openalex = router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        batch = router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[_S2_FILL])
        )
        await _get_paper(app, f"DOI:{NATURE_DOI}")
        data = await _get_paper(app, f"DOI:{NATURE_DOI}")
    assert openalex.call_count == 1
    assert batch.call_count == 1
    assert data["source"] == "openalex"
    assert data["paperId"] == PAPER_ID
    assert data["tldr"] == _S2_FILL["tldr"]
