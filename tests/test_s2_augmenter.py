"""S2 fills in the record another source served (#948)."""

from __future__ import annotations

import asyncio
import time
from typing import Any
from unittest.mock import patch

import httpx
import pytest
import respx

from scholar_mcp import _s2_augmenter
from scholar_mcp._providers import Absent, Answered, Refused, RouteResult
from scholar_mcp._s2_augmenter import augment_from_s2
from scholar_mcp._s2_client import PAPER_RECORD_FIELDS
from scholar_mcp.domain import Service

S2_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"
DOI = "10.1038/nature14539"
S2_RECORD = {
    "paperId": "abc123",
    "tldr": {"model": "tldr@v2.0.0", "text": "Deep learning, reviewed."},
    "fieldsOfStudy": ["Computer Science"],
}


def _openalex_route(
    doi: str | None = DOI, *, consulted: tuple[str, ...] = ()
) -> RouteResult:
    record: dict[str, Any] = {
        "paperId": None,
        "title": "Deep learning",
        "tldr": None,
        "fieldsOfStudy": None,
        "externalIds": {"DOI": doi} if doi else {},
    }
    return RouteResult(Answered("openalex", record), (), consulted)


def _record(route: RouteResult) -> dict[str, Any]:
    assert route.answered is not None
    return route.answered.record


async def test_fills_what_only_s2_has(service: Service) -> None:
    route = _openalex_route()
    with respx.mock() as router:
        batch = router.post(S2_BATCH).mock(
            return_value=httpx.Response(200, json=[S2_RECORD])
        )
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert batch.calls[0].request.url.params["fields"] == "paperId,tldr,fieldsOfStudy"
    assert _record(route)["paperId"] == "abc123"
    assert _record(route)["tldr"]["text"] == "Deep learning, reviewed."
    assert _record(route)["fieldsOfStudy"] == ["Computer Science"]
    # The completed record is not S2's own, so the paper cache does not take it.
    assert await service.cache.get_paper("abc123") is None


async def test_one_request_for_the_whole_call(service: Service) -> None:
    routes = [_openalex_route(DOI), _openalex_route("10.1/b"), _openalex_route(DOI)]
    with respx.mock() as router:
        batch = router.post(S2_BATCH).mock(
            return_value=httpx.Response(200, json=[S2_RECORD, None])
        )
        await augment_from_s2(routes, PAPER_RECORD_FIELDS, service)
    assert batch.call_count == 1
    assert [_record(r)["paperId"] for r in routes] == ["abc123", None, "abc123"]


@pytest.mark.parametrize(
    "consulted",
    [
        RouteResult(Answered("openalex", {}), (Refused("s2", {}),), ("s2",)),
        RouteResult(Answered("openalex", {}), (), ("s2",)),
    ],
    ids=["s2-refused", "s2-absent"],
)
async def test_s2_already_consulted_is_not_asked_again(
    service: Service, consulted: RouteResult
) -> None:
    route = _openalex_route(consulted=consulted.consulted)
    with respx.mock(assert_all_called=False) as router:
        batch = router.post(S2_BATCH)
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert not batch.called
    assert _record(route)["paperId"] is None


@pytest.mark.parametrize("held_by", ["cooldown", "failure_hold"])
async def test_a_held_s2_is_not_asked(service: Service, held_by: str) -> None:
    if held_by == "cooldown":
        service.s2.limiter.cooldown(60)
    else:
        service.s2.failure_hold.failed(asyncio.get_running_loop().time())
    route = _openalex_route()
    with respx.mock(assert_all_called=False) as router:
        batch = router.post(S2_BATCH)
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert not batch.called
    assert _record(route)["tldr"] is None


async def test_a_cached_s2_record_fills_without_a_request(service: Service) -> None:
    await service.cache.set_paper("abc123", {**S2_RECORD, "title": "Deep learning"})  # type: ignore[typeddict-item]
    await service.cache.set_alias(f"DOI:{DOI}", "abc123")
    route = _openalex_route()
    with respx.mock(assert_all_called=False) as router:
        batch = router.post(S2_BATCH)
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert not batch.called
    assert _record(route)["paperId"] == "abc123"


@pytest.mark.parametrize("status", [429, 503])
async def test_an_s2_that_refuses_leaves_the_record_as_it_was(
    service: Service, status: int
) -> None:
    route = _openalex_route()
    with respx.mock() as router:
        router.post(S2_BATCH).mock(return_value=httpx.Response(status))
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert _record(route)["paperId"] is None
    assert _record(route)["title"] == "Deep learning"


async def test_an_s2_that_never_answers_is_held(service: Service) -> None:
    route = _openalex_route()
    with respx.mock() as router:
        batch = router.post(S2_BATCH).mock(side_effect=httpx.ReadTimeout("hung"))
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    # The request carried the bound as its timeout, so a hung S2 ends there.
    assert 0 < batch.calls[0].request.extensions["timeout"]["read"] <= 5
    assert _record(route)["paperId"] is None
    assert service.s2.failure_hold.holding()


async def _queue_behind(service: Service, wait_s: float) -> None:
    """Take the limiter's turn so the next request waits about *wait_s*."""
    await service.s2.limiter.acquire()
    service.s2.limiter.delay = wait_s


@pytest.mark.parametrize(
    ("bound_s", "queue_s"),
    [(1.05, 0.1), (0.05, 10.0)],
    ids=["turn-too-late-to-send", "turn-past-the-bound"],
)
async def test_waiting_for_a_turn_never_holds_s2(
    service: Service, monkeypatch: pytest.MonkeyPatch, bound_s: float, queue_s: float
) -> None:
    monkeypatch.setattr(_s2_augmenter, "_AUGMENT_TIMEOUT_S", bound_s)
    monkeypatch.setattr(_s2_augmenter, "_GRACE_S", 0.05)
    await _queue_behind(service, queue_s)
    route = _openalex_route()
    started = asyncio.get_running_loop().time()
    with respx.mock(assert_all_called=False) as router:
        batch = router.post(S2_BATCH)
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert asyncio.get_running_loop().time() - started < bound_s + 0.5
    assert not batch.called
    assert not service.s2.failure_hold.holding()
    assert _record(route)["paperId"] is None


async def test_keeps_the_chunks_s2_answered(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_s2_augmenter, "_S2_BATCH_MAX", 1)
    routes = [_openalex_route(DOI), _openalex_route("10.1/b")]
    with respx.mock() as router:
        router.post(S2_BATCH).mock(
            side_effect=[httpx.Response(200, json=[S2_RECORD]), httpx.Response(429)]
        )
        await augment_from_s2(routes, PAPER_RECORD_FIELDS, service)
    assert [_record(r)["paperId"] for r in routes] == ["abc123", None]


async def test_fills_only_empty_fields_of_the_field_set(service: Service) -> None:
    route = _openalex_route()
    _record(route)["fieldsOfStudy"] = ["Medicine"]
    with respx.mock() as router:
        batch = router.post(S2_BATCH).mock(
            return_value=httpx.Response(200, json=[S2_RECORD])
        )
        await augment_from_s2([route], "paperId,title,fieldsOfStudy", service)
    assert batch.calls[0].request.url.params["fields"] == "paperId,fieldsOfStudy"
    assert _record(route)["fieldsOfStudy"] == ["Medicine"]
    assert _record(route)["tldr"] is None


@pytest.mark.parametrize(
    "route",
    [
        _openalex_route(None),
        RouteResult(Answered("s2", {"paperId": "x", "externalIds": {"DOI": DOI}}), ()),
        RouteResult(None, (), ("s2", "openalex")),
        RouteResult(None, (Refused("openalex", {}),), ("openalex",)),
    ],
    ids=["no-doi", "s2-served", "not-found", "refused"],
)
async def test_nothing_to_fill_asks_nothing(
    service: Service, route: RouteResult
) -> None:
    with respx.mock(assert_all_called=False) as router:
        batch = router.post(S2_BATCH)
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert not batch.called


def test_absent_is_recorded_as_consulted() -> None:
    from scholar_mcp._paper_providers import _route_result

    result = _route_result(Absent("s2"), Answered("openalex", {}))
    assert result.consulted == ("s2",)


async def _augment_twice(
    service: Service, answer: list[Any], *, between: float = 0.0
) -> tuple[RouteResult, int]:
    """Augment the same DOI twice, *between* seconds apart; S2's request count."""
    first, second = _openalex_route(), _openalex_route()
    with respx.mock() as router:
        batch = router.post(S2_BATCH).mock(
            return_value=httpx.Response(200, json=answer)
        )
        await augment_from_s2([first], PAPER_RECORD_FIELDS, service)
        if between:
            now = time.time()
            with patch("scholar_mcp._cache.time.time", return_value=now + between):
                await augment_from_s2([second], PAPER_RECORD_FIELDS, service)
        else:
            await augment_from_s2([second], PAPER_RECORD_FIELDS, service)
    return second, batch.call_count


async def test_a_repeated_lookup_is_filled_from_s2s_cached_answer(
    service: Service,
) -> None:
    """#979: S2 is asked once for a DOI, not once per lookup."""
    second, requests = await _augment_twice(service, [S2_RECORD])
    assert requests == 1
    assert _record(second)["paperId"] == "abc123"
    assert _record(second)["tldr"]["text"] == "Deep learning, reviewed."
    assert _record(second)["fieldsOfStudy"] == ["Computer Science"]


async def test_a_doi_s2_lacks_is_not_asked_again_within_a_week(
    service: Service,
) -> None:
    second, requests = await _augment_twice(service, [None], between=6 * 86400)
    assert requests == 1
    assert _record(second)["paperId"] is None


@pytest.mark.parametrize(
    ("answer", "between"),
    [([None], 8 * 86400), ([S2_RECORD], 31 * 86400)],
    ids=["absent-after-a-week", "found-after-a-month"],
)
async def test_s2s_cached_answer_expires(
    service: Service, answer: list[Any], between: float
) -> None:
    _, requests = await _augment_twice(service, answer, between=between)
    assert requests == 2


async def test_an_answer_for_fewer_fields_asks_again(service: Service) -> None:
    await service.cache.set_s2_augments(
        {DOI: {"found": True, "fields": {"paperId": "abc123"}}}
    )
    route = _openalex_route()
    with respx.mock() as router:
        batch = router.post(S2_BATCH).mock(
            return_value=httpx.Response(200, json=[S2_RECORD])
        )
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert batch.call_count == 1
    assert _record(route)["tldr"]["text"] == "Deep learning, reviewed."


async def test_s2s_cached_answer_fills_while_s2_is_held(service: Service) -> None:
    fields = {field: S2_RECORD[field] for field in _s2_augmenter.AUGMENTED_FIELDS}
    await service.cache.set_s2_augments({DOI: {"found": True, "fields": fields}})
    service.s2.limiter.cooldown(60)
    route = _openalex_route()
    with respx.mock(assert_all_called=False) as router:
        batch = router.post(S2_BATCH)
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert not batch.called
    assert _record(route)["paperId"] == "abc123"


async def test_an_s2_that_refuses_leaves_nothing_cached(service: Service) -> None:
    route = _openalex_route()
    with respx.mock() as router:
        router.post(S2_BATCH).mock(return_value=httpx.Response(503))
        await augment_from_s2([route], PAPER_RECORD_FIELDS, service)
    assert await service.cache.get_s2_augment(DOI) is None


async def test_every_doi_s2_answered_in_a_call_is_cached(service: Service) -> None:
    routes = [_openalex_route(DOI), _openalex_route("10.1/b")]
    with respx.mock() as router:
        router.post(S2_BATCH).mock(
            return_value=httpx.Response(200, json=[S2_RECORD, None])
        )
        await augment_from_s2(routes, PAPER_RECORD_FIELDS, service)
    found = await service.cache.get_s2_augment(DOI)
    absent = await service.cache.get_s2_augment("10.1/b")
    assert found is not None
    assert found["found"] is True
    assert found["fields"]["paperId"] == "abc123"
    assert absent == {
        "found": False,
        "fields": {"paperId": None, "tldr": None, "fieldsOfStudy": None},
    }
