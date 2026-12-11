"""Known-item search along ``paper.search.known_item`` (#951).

The route a patent's NPL title match asks: S2's title match, CrossRef's
``query.bibliographic`` and OpenAlex's ``search.title``, each asked once.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from scholar_mcp._crossref_client import CrossRefClient, crossref_work_to_paper
from scholar_mcp._paper_providers import match_known_item
from scholar_mcp._rate_limiter import RateLimitedError, RateLimiter
from scholar_mcp.domain import Service
from tests.fixtures.openalex_works import OA_BASE, nature_work
from tests.fixtures.routes import route

CROSSREF_WORKS = "https://api.crossref.org/works"
TITLE = "Deep learning with depthwise separable convolutions"
ALL = "paper.search.known_item=s2,crossref,openalex"

_CROSSREF_WORK: dict[str, Any] = {
    "DOI": "10.1109/CVPR.2017.195",
    "title": ["Xception: Deep Learning with Depthwise Separable Convolutions"],
    "issued": {"date-parts": [[2017, 7]]},
    "container-title": ["2017 IEEE Conference on Computer Vision"],
    "is-referenced-by-count": 12000,
    "author": [{"given": "Francois", "family": "Chollet"}, {"name": "A Consortium"}],
}


def _crossref_items(*items: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"message": {"items": list(items)}})


def test_a_crossref_work_maps_onto_the_paper_record() -> None:
    record = crossref_work_to_paper(
        _CROSSREF_WORK, "paperId,title,year,venue,citationCount,authors,externalIds"
    )
    assert record == {
        "paperId": None,
        "title": "Xception: Deep Learning with Depthwise Separable Convolutions",
        "year": 2017,
        "venue": "2017 IEEE Conference on Computer Vision",
        "citationCount": 12000,
        "authors": [
            {"authorId": None, "name": "Francois Chollet"},
            {"authorId": None, "name": "A Consortium"},
        ],
        "externalIds": {"DOI": "10.1109/CVPR.2017.195"},
    }


def test_a_sparse_crossref_work_maps_to_nulls() -> None:
    record = crossref_work_to_paper(
        {"published": {"date-parts": [[2001]]}}, "title,year,venue,externalIds"
    )
    assert record == {"title": None, "year": 2001, "venue": None, "externalIds": {}}


async def test_a_throttled_s2_is_skipped_for_crossref(service: Service) -> None:
    """The Done when: no S2 request, the title matched by CrossRef."""
    route(service, ALL)
    service.s2.limiter.cooldown(60)
    service.s2.match_title = AsyncMock()  # type: ignore[method-assign]
    with respx.mock() as router:
        crossref = router.get(CROSSREF_WORKS).mock(
            return_value=_crossref_items(_CROSSREF_WORK)
        )
        result = await match_known_item(service, TITLE)
    service.s2.match_title.assert_not_called()
    assert result.answered is not None
    assert result.answered.provider == "crossref"
    assert result.answered.record["source"] == "crossref"
    assert result.answered.record["year"] == 2017
    sent = crossref.calls.last.request.url.params
    assert sent["query.bibliographic"] == TITLE
    assert sent["rows"] == "1"


async def test_s2_answers_first_when_it_is_healthy(service: Service) -> None:
    route(service, ALL)
    service.s2.match_title = AsyncMock(  # type: ignore[method-assign]
        return_value={"paperId": "5b6e", "title": "Xception"}
    )
    result = await match_known_item(service, TITLE)
    assert result.answered is not None
    assert result.answered.record == {
        "paperId": "5b6e",
        "title": "Xception",
        "source": "s2",
    }


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RateLimitedError(), "rate_limited"),
        (
            httpx.HTTPStatusError(
                "boom",
                request=httpx.Request("GET", "https://s2"),
                response=httpx.Response(500),
            ),
            "upstream_error",
        ),
        (httpx.ConnectError("down"), "upstream_error"),
    ],
    ids=["throttled", "server-error", "unreachable"],
)
async def test_an_s2_failure_moves_on_to_crossref(
    service: Service, error: Exception, expected: str
) -> None:
    route(service, ALL)
    service.s2.match_title = AsyncMock(side_effect=error)  # type: ignore[method-assign]
    with respx.mock() as router:
        router.get(CROSSREF_WORKS).mock(return_value=_crossref_items(_CROSSREF_WORK))
        result = await match_known_item(service, TITLE)
    assert result.answered is not None
    assert result.answered.provider == "crossref"
    assert result.refusals[0].payload["error"] == expected


async def test_s2_finding_nothing_moves_on_to_crossref(service: Service) -> None:
    """A source without a close title is absent, as in a lookup: ask the next."""
    route(service, ALL)
    service.s2.match_title = AsyncMock(return_value=None)  # type: ignore[method-assign]
    with respx.mock() as router:
        router.get(CROSSREF_WORKS).mock(return_value=_crossref_items(_CROSSREF_WORK))
        result = await match_known_item(service, TITLE)
    assert result.answered is not None
    assert result.answered.provider == "crossref"
    assert result.refusals == ()
    assert result.consulted == ("s2",)


@pytest.mark.respx(assert_all_called=False)
async def test_a_throttled_crossref_cools_and_openalex_answers(
    service: Service, respx_mock: respx.MockRouter
) -> None:
    route(service, "paper.search.known_item=crossref,openalex")
    crossref = respx_mock.get(CROSSREF_WORKS).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "30"})
    )
    openalex = respx_mock.get(f"{OA_BASE}/works").mock(
        return_value=httpx.Response(200, json={"results": [nature_work()]})
    )
    first = await match_known_item(service, TITLE)
    assert first.answered is not None
    assert first.answered.provider == "openalex"
    assert first.answered.record["source"] == "openalex"
    assert first.answered.record["title"] == "Deep learning"
    assert first.refusals[0].payload["error"] == "rate_limited"
    sent = openalex.calls.last.request.url.params
    assert sent["search.title"] == TITLE
    assert sent["per_page"] == "1"

    second = await match_known_item(service, TITLE)
    assert crossref.call_count == 1
    assert second.refusals[0].payload["status"] is None
    assert 29 < (second.refusals[0].retry_after_s or 0) <= 30


@pytest.mark.parametrize(
    ("response", "status", "retryable"),
    [
        (httpx.Response(400), 400, False),
        (httpx.Response(503), 503, True),
        (httpx.Response(200, json={"oops": 1}), None, True),
    ],
    ids=["bad-request", "unavailable", "unreadable"],
)
async def test_a_failed_crossref_query_is_a_refusal(
    service: Service, response: httpx.Response, status: int | None, retryable: bool
) -> None:
    route(service, "paper.search.known_item=crossref")
    with respx.mock() as router:
        router.get(CROSSREF_WORKS).mock(return_value=response)
        result = await match_known_item(service, TITLE)
    assert result.answered is None
    assert result.refusals[0].payload == {
        "error": "upstream_error",
        "source": "crossref",
        "status": status,
        "retryable": retryable,
    }


async def test_crossref_finding_nothing_is_absence(service: Service) -> None:
    route(service, "paper.search.known_item=crossref")
    with respx.mock() as router:
        router.get(CROSSREF_WORKS).mock(return_value=_crossref_items())
        result = await match_known_item(service, TITLE)
    assert result.answered is None
    assert result.refusals == ()


async def test_openalex_finding_nothing_is_absence(service: Service) -> None:
    route(service, "paper.search.known_item=openalex")
    with respx.mock() as router:
        router.get(f"{OA_BASE}/works").mock(
            return_value=httpx.Response(200, json={"results": []})
        )
        result = await match_known_item(service, TITLE)
    assert result.answered is None
    assert result.refusals == ()


@pytest.mark.respx(assert_all_called=False)
async def test_the_search_reserve_holds_openalex_back(
    service: Service, respx_mock: respx.MockRouter
) -> None:
    """#950's reserve: a search under it is refused without a request."""
    route(service, "paper.search.known_item=crossref,openalex")
    service.openalex.budget.observe(
        {
            "X-RateLimit-Limit": "10000",
            "X-RateLimit-Remaining": "500",
            "X-RateLimit-Reset": "3600",
        }
    )
    respx_mock.get(CROSSREF_WORKS).mock(return_value=httpx.Response(503))
    openalex = respx_mock.get(f"{OA_BASE}/works")
    result = await match_known_item(service, TITLE)
    assert not openalex.called
    assert [r.provider for r in result.refusals] == ["crossref", "openalex"]


async def test_a_429_without_retry_after_holds_crossref_a_minute(
    service: Service,
) -> None:
    route(service, "paper.search.known_item=crossref")
    with respx.mock() as router:
        router.get(CROSSREF_WORKS).mock(return_value=httpx.Response(429))
        await match_known_item(service, TITLE)
    assert 59 < service.crossref.list_limiter.cooldown_remaining() <= 60


async def test_a_crossref_alone_reports_its_cooldown_without_a_status(
    service: Service,
) -> None:
    """The keyless default route: a held query was never sent, so no 429."""
    route(service, "paper.search.known_item=crossref")
    with respx.mock() as router:
        crossref = router.get(CROSSREF_WORKS).mock(
            return_value=httpx.Response(429, headers={"Retry-After": "30"})
        )
        first = await match_known_item(service, TITLE)
        second = await match_known_item(service, TITLE)
    assert crossref.call_count == 1
    assert first.refusals[0].payload["status"] == 429
    assert second.refusals[0].payload["status"] is None
    assert 29 < (second.refusals[0].retry_after_s or 0) <= 30


async def test_a_doi_lookup_does_not_wait_out_the_query_spacing() -> None:
    """The one-second query spacing is waited outside the in-flight lock."""
    async with httpx.AsyncClient(base_url="https://api.crossref.org") as http:
        client = CrossRefClient(http, RateLimiter(delay=0.0), RateLimiter(delay=1.0))
        with respx.mock() as router:
            router.get(CROSSREF_WORKS).mock(return_value=_crossref_items())
            router.get(f"{CROSSREF_WORKS}/10.1/a").mock(
                return_value=httpx.Response(200, json={"message": {"DOI": "10.1/a"}})
            )
            await client.match_bibliographic(TITLE)
            loop = asyncio.get_running_loop()
            spaced = asyncio.create_task(client.match_bibliographic(TITLE))
            await asyncio.sleep(0)
            started = loop.time()
            assert await client.get_by_doi("10.1/a") == {"DOI": "10.1/a"}
            waited = loop.time() - started
            await spaced
    assert waited < 0.5


def test_a_crossref_work_without_a_title_list_has_no_title() -> None:
    assert crossref_work_to_paper({"title": "bare"}, "title") == {"title": None}


async def test_a_hit_without_an_s2_id_keeps_its_doi(service: Service) -> None:
    """A CrossRef or OpenAlex candidate stays something get_paper can look up."""
    route(service, "paper.search.known_item=crossref")
    with respx.mock() as router:
        router.get(CROSSREF_WORKS).mock(return_value=_crossref_items(_CROSSREF_WORK))
        result = await match_known_item(service, TITLE)
    assert result.answered is not None
    assert result.answered.record["paperId"] is None
    assert result.answered.record["externalIds"] == {"DOI": "10.1109/CVPR.2017.195"}


async def test_an_unreadable_openalex_answer_is_a_refusal(service: Service) -> None:
    route(service, "paper.search.known_item=openalex")
    with respx.mock() as router:
        router.get(f"{OA_BASE}/works").mock(
            return_value=httpx.Response(200, json={"oops": 1})
        )
        result = await match_known_item(service, TITLE)
    assert result.answered is None
    assert result.refusals[0].payload["error"] == "upstream_error"
    assert result.refusals[0].payload["retryable"] is True
