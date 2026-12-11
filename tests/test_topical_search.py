"""Topical search along ``paper.search.topical`` (#952).

``search_papers`` asks S2's relevance search first and, while S2 is
throttled, OpenAlex's ``search``, when the route holds it; ``source`` names
which answered.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from scholar_mcp._paper_providers import (
    QUERY,
    QUERY_S2_ONLY,
    default_paper_routes,
    openalex_search_filter,
    s2_year_range,
    topical_kind,
    with_external_ids,
)
from scholar_mcp._rate_limiter import RateLimitedError
from scholar_mcp._tools_search import search_papers
from scholar_mcp.domain import Service
from tests.fixtures.openalex_works import NATURE_DOI, OA_BASE, nature_work
from tests.fixtures.routes import route

WORKS = f"{OA_BASE}/works"
BOTH = "paper.search.topical=s2,openalex"
S2_PAGE: dict[str, Any] = {"total": 1, "data": [{"paperId": "abc", "title": "T"}]}


def _works(*works: dict[str, Any], count: int | None = None) -> httpx.Response:
    total = len(works) if count is None else count
    return httpx.Response(200, json={"meta": {"count": total}, "results": list(works)})


def _numbered(n: int) -> dict[str, Any]:
    return {**nature_work(), "id": f"https://openalex.org/W{n}", "title": f"W{n}"}


def _s2(**kwargs: Any) -> AsyncMock:
    return AsyncMock(**({"return_value": S2_PAGE} | kwargs))


async def test_a_throttled_s2_is_skipped_for_openalex(service: Service) -> None:
    """The Done when: no S2 request, OpenAlex answers, ``source`` says so."""
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    service.s2.search_papers = _s2()  # type: ignore[method-assign]
    with respx.mock() as router:
        works = router.get(WORKS).mock(return_value=_works(nature_work(), count=7))
        result = await search_papers(
            "deep learning",
            year_start=2010,
            year_end=2020,
            min_citations=5,
            service=service,
        )
    service.s2.search_papers.assert_not_called()
    assert result["source"] == "openalex"
    assert result["total"] == 7
    [paper] = result["data"]
    assert paper["paperId"] is None
    assert paper["title"] == "Deep learning"
    assert paper["externalIds"]["DOI"] == NATURE_DOI
    sent = works.calls.last.request.url.params
    assert sent["search"] == "deep learning"
    assert sent["per_page"] == "10"
    assert sent["filter"] == "publication_year:2010-2020,cited_by_count:>4"


async def test_openalex_cuts_the_page_the_caller_asked_for(service: Service) -> None:
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        works = router.get(WORKS).mock(
            return_value=_works(*(_numbered(n) for n in range(4)), count=40)
        )
        result = await search_papers("q", limit=2, offset=2, service=service)
    assert [p["title"] for p in result["data"]] == ["W2", "W3"]
    assert works.calls.last.request.url.params["per_page"] == "4"
    assert "filter" not in works.calls.last.request.url.params


async def test_a_healthy_s2_answers_and_keeps_its_hint(service: Service) -> None:
    route(service, BOTH)
    service.s2.search_papers = _s2(  # type: ignore[method-assign]
        return_value={"total": 0, "data": []}
    )
    query = "one two three four five six seven"
    result = await search_papers(query, service=service)
    assert result["source"] == "s2"
    assert result["data"] == []
    assert "hint" in result
    kwargs = service.s2.search_papers.call_args.kwargs
    assert kwargs["retry"] is False


async def test_openalex_answers_carry_no_s2_hint(service: Service) -> None:
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        router.get(WORKS).mock(return_value=_works(count=0))
        result = await search_papers(
            "one two three four five six seven", service=service
        )
    assert result == {"total": 0, "data": [], "source": "openalex"}


@pytest.mark.parametrize(
    "arguments",
    [
        {"venue": "Nature"},
        {"fields_of_study": ["Computer Science"]},
        {"limit": 10, "offset": 91},
    ],
    ids=["venue", "field-of-study", "past-the-window"],
)
async def test_a_search_openalex_cannot_run_waits_for_s2(
    service: Service, arguments: dict[str, Any]
) -> None:
    route(service, BOTH)
    service.s2.search_papers = _s2()  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as router:
        works = router.get(WORKS)
        result = await search_papers("q", service=service, **arguments)
    assert not works.called
    assert result["source"] == "s2"
    assert service.s2.search_papers.call_args.kwargs["retry"] is True


async def test_s2_alone_on_the_route_waits(service: Service) -> None:
    route(service, "paper.search.topical=s2")
    service.s2.search_papers = _s2()  # type: ignore[method-assign]
    result = await search_papers(
        "q", fields_of_study=["Biology", "Medicine"], service=service
    )
    assert result["source"] == "s2"
    kwargs = service.s2.search_papers.call_args.kwargs
    assert kwargs["retry"] is True
    assert kwargs["fieldsOfStudy"] == "Biology,Medicine"


async def test_s2_waits_while_openalex_searches_are_held(service: Service) -> None:
    """An OpenAlex that cannot answer leaves S2 the last provider (#989)."""
    route(service, BOTH)
    service.openalex.budget.refused("search", "semantic_search", 30.0)
    service.s2.search_papers = _s2()  # type: ignore[method-assign]
    result = await search_papers("q", service=service)
    assert result["source"] == "s2"
    assert service.s2.search_papers.call_args.kwargs["retry"] is True


@pytest.mark.parametrize(
    "error",
    [
        RateLimitedError(),
        httpx.ConnectError("down"),
        httpx.HTTPStatusError(
            "boom",
            request=httpx.Request("GET", "https://s2"),
            response=httpx.Response(500),
        ),
    ],
    ids=["throttled", "unreachable", "server-error"],
)
async def test_an_s2_failure_moves_on_to_openalex(
    service: Service, error: Exception
) -> None:
    route(service, BOTH)
    service.s2.search_papers = _s2(side_effect=error)  # type: ignore[method-assign]
    with respx.mock() as router:
        router.get(WORKS).mock(return_value=_works(nature_work()))
        result = await search_papers("q", service=service)
    assert result["source"] == "openalex"


async def test_an_unreachable_s2_alone_on_the_route_raises(service: Service) -> None:
    route(service, "paper.search.topical=s2")
    service.s2.search_papers = _s2(  # type: ignore[method-assign]
        side_effect=httpx.ConnectError("down")
    )
    with pytest.raises(httpx.ConnectError):
        await search_papers("q", service=service)


async def test_s2_not_found_is_not_found(service: Service) -> None:
    route(service, "paper.search.topical=s2")
    service.s2.search_papers = _s2(  # type: ignore[method-assign]
        side_effect=httpx.HTTPStatusError(
            "missing",
            request=httpx.Request("GET", "https://s2"),
            response=httpx.Response(404),
        )
    )
    result = await search_papers("q", service=service)
    assert result == {"error": "not_found", "identifier": "q"}


async def test_both_throttled_reports_the_wait(service: Service) -> None:
    route(service, BOTH)
    service.s2.limiter.cooldown(60)
    with respx.mock() as router:
        router.get(WORKS).mock(
            return_value=httpx.Response(429, headers={"Retry-After": "5"})
        )
        result = await search_papers("q", service=service)
    assert result["error"] == "rate_limited"
    assert result["identifier"] == "q"
    assert 0 < result["retry_after_s"] <= 60


async def test_an_unreadable_openalex_answer_is_a_refusal(service: Service) -> None:
    route(service, "paper.search.topical=openalex")
    with respx.mock() as router:
        router.get(WORKS).mock(return_value=httpx.Response(200, json={"results": []}))
        result = await search_papers("q", service=service)
    assert result["error"] == "upstream_error"
    assert result["source"] == "openalex"


def test_the_topical_route_holds_openalex_only_with_a_key() -> None:
    keyless = default_paper_routes(s2_keyed=True, openalex_keyed=False)
    keyed = default_paper_routes(s2_keyed=False, openalex_keyed=True)
    assert keyless["paper.search.topical"] == ("s2",)
    assert keyed["paper.search.topical"] == ("s2", "openalex")


@pytest.mark.parametrize(
    ("options", "kind"),
    [
        ({"limit": 10, "offset": 0}, QUERY),
        ({"limit": 50, "offset": 50}, QUERY),
        ({"limit": 50, "offset": 51}, QUERY_S2_ONLY),
        ({"limit": 10, "offset": 0, "venue": "Nature"}, QUERY_S2_ONLY),
        ({"limit": 10, "offset": 0, "fields_of_study": "Biology"}, QUERY_S2_ONLY),
        ({"limit": 10, "offset": 0, "venue": None}, QUERY),
    ],
)
def test_topical_kind(options: dict[str, Any], kind: str) -> None:
    assert topical_kind(options) == kind


def test_openalex_search_filter() -> None:
    assert openalex_search_filter({}) is None
    assert openalex_search_filter({"year_end": 1999}) == "publication_year:<2000"
    assert openalex_search_filter({"year_start": 2020}) == "publication_year:>2019"
    assert openalex_search_filter({"min_citations": 0}) is None
    assert openalex_search_filter({"min_citations": 1}) == "cited_by_count:>0"


def test_s2_year_range() -> None:
    assert s2_year_range(None, None) is None
    assert s2_year_range(2020, None) == "2020-"
    assert s2_year_range(None, 2024) == "-2024"
    assert s2_year_range(2020, 2024) == "2020-2024"


def test_with_external_ids() -> None:
    assert with_external_ids("title,externalIds") == "title,externalIds"
    assert with_external_ids("title") == "title,externalIds"
