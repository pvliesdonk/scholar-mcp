"""Filtered search along ``paper.search.filtered`` (#953).

``search_papers_bulk`` asks S2's bulk search first and, while S2 is
throttled, OpenAlex's ``search.title_and_abstract``, when the route holds
it; ``source`` names which answered.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs
from mcp.types import TextContent

from scholar_mcp._paper_providers import (
    QUERY,
    QUERY_S2_ONLY,
    default_paper_routes,
    filtered_kind,
)
from scholar_mcp._rate_limiter import RateLimitedError
from scholar_mcp._tools_search import register_search_tools, search_papers_bulk
from scholar_mcp.domain import Service
from tests.conftest import tasks_server
from tests.fixtures.openalex_works import NATURE_DOI, OA_BASE, nature_work
from tests.fixtures.routes import route

WORKS = f"{OA_BASE}/works"
BOTH = "paper.search.filtered=s2,openalex"
S2_BULK: dict[str, Any] = {
    "total": 3,
    "data": [{"paperId": f"p{n}"} for n in range(3)],
    "token": "NEXT",
}


def _works(*works: dict[str, Any], count: int | None = None) -> httpx.Response:
    total = len(works) if count is None else count
    return httpx.Response(200, json={"meta": {"count": total}, "results": list(works)})


def _numbered(n: int) -> dict[str, Any]:
    return {**nature_work(), "id": f"https://openalex.org/W{n}", "title": f"W{n}"}


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


async def test_a_throttled_s2_is_skipped_for_openalex(service: Service) -> None:
    """The Done when: no S2 request, OpenAlex answers, ``source`` says so."""
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    service.s2.search_papers_bulk = AsyncMock()  # type: ignore[method-assign]
    with respx.mock() as router:
        works = router.get(WORKS).mock(return_value=_works(nature_work(), count=9))
        result = await search_papers_bulk(
            '"deep learning"',
            sort="newest",
            year_start=2015,
            year_end=2015,
            min_citations=10,
            service=service,
        )
    service.s2.search_papers_bulk.assert_not_called()
    assert result["source"] == "openalex"
    assert result["total"] == 9
    [paper] = result["data"]
    assert paper["paperId"] is None
    assert paper["externalIds"]["DOI"] == NATURE_DOI
    assert "token" not in result
    sent = works.calls.last.request.url.params
    assert sent["search.title_and_abstract"] == '"deep learning"'
    assert sent["sort"] == "publication_date:desc"
    assert sent["per_page"] == "20"
    assert sent["filter"] == (
        f"publication_year:2015-2015,cited_by_count:>9,to_publication_date:{_today()}"
    )


@pytest.mark.parametrize(
    ("sort", "expected"),
    [("citations", "cited_by_count:desc"), ("none", None)],
)
async def test_openalex_sorts_as_asked(
    service: Service, sort: str, expected: str | None
) -> None:
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        works = router.get(WORKS).mock(return_value=_works())
        await search_papers_bulk("sbom", sort=sort, service=service)  # type: ignore[arg-type]
    sent = works.calls.last.request.url.params
    assert sent.get("sort") == expected
    assert sent["filter"] == f"to_publication_date:{_today()}"


async def test_openalex_pages_within_its_window(service: Service) -> None:
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        works = router.get(WORKS).mock(
            return_value=_works(*(_numbered(n) for n in range(6)), count=500)
        )
        first = await search_papers_bulk("q", limit=3, offset=3, service=service)
        last = await search_papers_bulk("q", limit=50, offset=50, service=service)
    assert [p["title"] for p in first["data"]] == ["W3", "W4", "W5"]
    assert first["next_offset"] == 6
    assert works.calls[0].request.url.params["per_page"] == "6"
    assert "next_offset" not in last


async def test_openalex_reports_no_next_offset_past_its_count(
    service: Service,
) -> None:
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        router.get(WORKS).mock(return_value=_works(_numbered(0), _numbered(1)))
        result = await search_papers_bulk("q", limit=5, service=service)
    assert result["total"] == 2
    assert "next_offset" not in result


async def test_a_healthy_s2_answers_with_its_token(service: Service) -> None:
    route(service, BOTH)
    service.s2.search_papers_bulk = AsyncMock(  # type: ignore[method-assign]
        return_value=S2_BULK
    )
    result = await search_papers_bulk("q", limit=2, service=service)
    assert result == {
        "data": [{"paperId": "p0"}, {"paperId": "p1"}],
        "total": 3,
        "next_offset": 2,
        "source": "s2",
    }
    kwargs = service.s2.search_papers_bulk.call_args.kwargs
    assert kwargs["retry"] is False
    assert kwargs["sort"] == "citationCount:desc"


async def test_the_phrase_hint_comes_with_either_source(service: Service) -> None:
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        router.get(WORKS).mock(return_value=_works())
        result = await search_papers_bulk("software bill of materials", service=service)
    assert result["source"] == "openalex"
    assert "hint" in result


@pytest.mark.parametrize(
    ("query", "arguments"),
    [
        ("q", {"token": "T"}),
        ("q", {"limit": 50, "offset": 51}),
        ("sbom | spdx", {}),
        ("sbom -spdx", {}),
        ("sbo*", {}),
        ("sbom NOT spdx", {}),
    ],
    ids=["token", "past-the-window", "or", "exclude", "prefix", "openalex-op"],
)
async def test_a_search_openalex_cannot_run_waits_for_s2(
    service: Service, query: str, arguments: dict[str, Any]
) -> None:
    route(service, BOTH)
    service.s2.search_papers_bulk = AsyncMock(  # type: ignore[method-assign]
        return_value=S2_BULK
    )
    with respx.mock(assert_all_called=False) as router:
        works = router.get(WORKS)
        result = await search_papers_bulk(query, service=service, **arguments)
    assert not works.called
    assert result["source"] == "s2"
    assert service.s2.search_papers_bulk.call_args.kwargs["retry"] is True


async def test_s2_waits_while_openalex_searches_are_held(service: Service) -> None:
    route(service, BOTH)
    service.openalex.budget.refused("search", "semantic_search", 30.0)
    service.s2.search_papers_bulk = AsyncMock(  # type: ignore[method-assign]
        return_value=S2_BULK
    )
    result = await search_papers_bulk("q", service=service)
    assert result["source"] == "s2"
    assert service.s2.search_papers_bulk.call_args.kwargs["retry"] is True


async def test_an_s2_failure_moves_on_to_openalex(service: Service) -> None:
    route(service, BOTH)
    service.s2.search_papers_bulk = AsyncMock(  # type: ignore[method-assign]
        side_effect=RateLimitedError()
    )
    with respx.mock() as router:
        router.get(WORKS).mock(return_value=_works(nature_work()))
        result = await search_papers_bulk("q", service=service)
    assert result["source"] == "openalex"


async def test_an_s2_error_alone_on_the_route_is_reported(service: Service) -> None:
    route(service, "paper.search.filtered=s2")
    service.s2.search_papers_bulk = AsyncMock(  # type: ignore[method-assign]
        side_effect=httpx.HTTPStatusError(
            "bad",
            request=httpx.Request("GET", "https://s2"),
            response=httpx.Response(400),
        )
    )
    result = await search_papers_bulk("q", service=service)
    assert result["error"] == "upstream_error"
    assert result["source"] == "s2"
    assert result["identifier"] == "q"


def test_the_filtered_route_holds_openalex_only_with_a_key() -> None:
    keyless = default_paper_routes(s2_keyed=True, openalex_keyed=False)
    keyed = default_paper_routes(s2_keyed=False, openalex_keyed=True)
    assert keyless["paper.search.filtered"] == ("s2",)
    assert keyed["paper.search.filtered"] == ("s2", "openalex")


@pytest.mark.parametrize(
    ("query", "kind"),
    [
        ('"software bill of materials" (sbom)', QUERY),
        ("pre-trained models", QUERY),
        ("android OR ios", QUERY_S2_ONLY),
        ("a+b", QUERY_S2_ONLY),
        ("fuzzy~2", QUERY_S2_ONLY),
        ('(-"excluded phrase")', QUERY_S2_ONLY),
    ],
)
def test_filtered_kind_reads_the_query(query: str, kind: str) -> None:
    assert filtered_kind(query, {"limit": 20, "offset": 0}) == kind


@pytest.fixture
def mcp(service: Service, slow_jobs: Jobs) -> FastMCP:
    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_search_tools(app, slow_jobs)
    return app


@pytest.mark.parametrize(
    ("tool", "capability"),
    [("search_papers", "topical"), ("search_papers_bulk", "filtered")],
)
async def test_a_client_gets_openalex_inline_while_s2_cools(
    mcp: FastMCP, service: Service, tool: str, capability: str
) -> None:
    """As a client sees it: a result, not a job handle, marked ``openalex``."""
    route(service, f"paper.search.{capability}=s2,openalex")
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        router.get(WORKS).mock(return_value=_works(nature_work()))
        async with Client(mcp) as client:
            result = await client.call_tool(tool, {"query": "deep learning"})
    first = result.content[0]
    assert isinstance(first, TextContent)
    data = json.loads(first.text)
    assert data["source"] == "openalex"
    assert data["data"][0]["externalIds"]["DOI"] == NATURE_DOI
