"""OpenAlex's budget: credits left, the search reserve, per-class cooldowns (#950)."""

from __future__ import annotations

import httpx
import pytest
import respx

from scholar_mcp._openalex_budget import OpenAlexBudget
from scholar_mcp._openalex_client import (
    OpenAlexClient,
    OpenAlexRefusedError,
    openalex_refusal_payload,
)
from scholar_mcp._paper_providers import OpenAlexPaperProvider, openalex_refusal
from scholar_mcp.domain import Service

OA_BASE = "https://api.openalex.org"


class _Clock:
    """A monotonic clock a test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _headers(
    remaining: int, *, prepaid_usd: str = "0", reset_s: int = 3600
) -> dict[str, str]:
    return {
        "X-RateLimit-Limit": "10000",
        "X-RateLimit-Remaining": str(remaining),
        "X-RateLimit-Prepaid-Remaining-Usd": prepaid_usd,
        "X-RateLimit-Reset": str(reset_s),
    }


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def budget(clock: _Clock) -> OpenAlexBudget:
    return OpenAlexBudget(clock)


def test_an_unobserved_budget_holds_nothing_back(budget: OpenAlexBudget) -> None:
    assert budget.credits_left() is None
    assert budget.below_reserve() is False
    for cost in ("free", "list", "search"):
        assert budget.blocked(cost) is None


def test_counts_the_prepaid_balance_as_credits(budget: OpenAlexBudget) -> None:
    budget.observe(_headers(500, prepaid_usd="9.893"))
    assert budget.credits_left() == pytest.approx(500 + 98_930)
    assert budget.blocked("search") is None


def test_a_response_without_counters_leaves_the_budget(budget: OpenAlexBudget) -> None:
    budget.observe(_headers(5000))
    budget.observe({})
    assert budget.credits_left() == 5000


def test_searches_stop_under_the_reserve_until_the_reset(
    budget: OpenAlexBudget, clock: _Clock
) -> None:
    budget.observe(_headers(999, reset_s=600))
    assert budget.below_reserve() is True
    assert budget.blocked("search") == pytest.approx(600)
    assert budget.blocked("list") is None
    assert budget.blocked("free") is None
    clock.now += 601
    assert budget.credits_left() is None
    assert budget.blocked("search") is None


def test_a_search_reason_cools_only_searches(
    budget: OpenAlexBudget, clock: _Clock
) -> None:
    budget.refused("search", "broad_boolean_query", 2.0)
    assert budget.blocked("search") == pytest.approx(2.0)
    assert budget.blocked("list") is None
    assert budget.blocked("free") is None
    clock.now += 2.5
    assert budget.blocked("search") is None


@pytest.mark.parametrize("reason", ["requests_per_second", "first_dollar", None])
def test_a_per_second_refusal_cools_every_class(
    budget: OpenAlexBudget, reason: str | None
) -> None:
    budget.refused("list", reason, 1.0)
    for cost in ("free", "list", "search"):
        assert budget.cooling_down(cost) == pytest.approx(1.0)


def test_a_refused_free_call_cools_every_class(budget: OpenAlexBudget) -> None:
    budget.refused("free", "daily_budget", 7200.0)
    assert budget.cooling_down("free") == pytest.approx(7200.0)
    assert budget.cooling_down("search") == pytest.approx(7200.0)


@pytest.mark.parametrize(
    ("reason", "retry_after"), [("daily_budget", 30.0), (None, 9671.0)]
)
def test_a_spent_budget_cools_list_and_search_until_the_reset(
    budget: OpenAlexBudget, reason: str | None, retry_after: float
) -> None:
    budget.observe(_headers(5000, reset_s=8000))
    budget.refused("list", reason, retry_after)
    assert budget.cooling_down("free") == 0.0
    assert budget.cooling_down("list") == pytest.approx(max(8000.0, retry_after))
    assert budget.cooling_down("search") == pytest.approx(max(8000.0, retry_after))
    assert budget.credits_left() == 0.0


def test_a_refusal_without_retry_after_waits_a_second(
    budget: OpenAlexBudget,
) -> None:
    budget.refused("search", "semantic_search", None)
    assert budget.cooling_down("search") == pytest.approx(1.0)


def _client(budget: OpenAlexBudget) -> OpenAlexClient:
    return OpenAlexClient(httpx.AsyncClient(base_url=OA_BASE), budget)


@pytest.mark.respx(base_url=OA_BASE)
async def test_the_client_records_what_an_answer_says_is_left(
    respx_mock: respx.MockRouter, budget: OpenAlexBudget
) -> None:
    respx_mock.get("/works/W1").mock(
        return_value=httpx.Response(200, json={"id": "W1"}, headers=_headers(4321))
    )
    await _client(budget).get_work("W1")
    assert budget.credits_left() == 4321


@pytest.mark.respx(base_url=OA_BASE)
async def test_the_client_records_a_refusal_by_its_reason(
    respx_mock: respx.MockRouter, budget: OpenAlexBudget
) -> None:
    respx_mock.get("/works").mock(
        return_value=httpx.Response(
            429,
            json={"error": "Rate limit exceeded", "reason": "daily_budget"},
            headers={"Retry-After": "5000"},
        )
    )
    client = _client(budget)
    with pytest.raises(OpenAlexRefusedError) as raised:
        await client.get_works_by_dois(["10.1/a", "10.1/b"])
    assert raised.value.reason == "daily_budget"
    assert raised.value.retry_after_s == 5000.0
    assert raised.value.local is False
    assert budget.cooling_down("list") == pytest.approx(5000.0)
    assert budget.cooling_down("free") == 0.0


@pytest.mark.respx(base_url=OA_BASE, assert_all_called=False)
async def test_the_client_refuses_a_cooling_class_without_a_request(
    respx_mock: respx.MockRouter, budget: OpenAlexBudget
) -> None:
    route = respx_mock.get("/works")
    budget.refused("list", "daily_budget", 60.0)
    client = _client(budget)
    with pytest.raises(OpenAlexRefusedError) as raised:
        await client.get_works_by_dois(["10.1/a", "10.1/b"])
    assert raised.value.local is True
    assert raised.value.retryable is True
    assert raised.value.retry_after_s == pytest.approx(60.0)
    assert not route.called


@pytest.mark.respx(base_url=OA_BASE)
async def test_a_spent_budget_leaves_lookups_working(
    respx_mock: respx.MockRouter, budget: OpenAlexBudget
) -> None:
    respx_mock.get("/works/W1").mock(
        return_value=httpx.Response(200, json={"id": "W1"})
    )
    budget.refused("list", "daily_budget", 60.0)
    assert await _client(budget).get_work("W1") == {"id": "W1"}


async def test_the_lookup_provider_is_skipped_only_while_free_calls_cool(
    service: Service,
) -> None:
    provider = OpenAlexPaperProvider(service)
    lookup = provider.capabilities[0]
    service.openalex.budget.refused("list", "daily_budget", 600.0)
    assert provider.unavailable(lookup) is None
    service.openalex.budget.refused("free", "requests_per_second", 30.0)
    refused = provider.unavailable(lookup)
    assert refused is not None
    assert refused.payload["error"] == "rate_limited"
    assert refused.retry_after_s == pytest.approx(30.0, abs=0.5)


def test_a_refusal_carries_openalex_s_wait() -> None:
    refused = openalex_refusal(
        OpenAlexRefusedError(429, None, retry_after_s=12.0), "10.1/a"
    )
    assert refused.retry_after_s == 12.0


def test_a_refusal_payload_names_the_wait() -> None:
    payload = openalex_refusal_payload(
        OpenAlexRefusedError(429, None, retry_after_s=3.14159, local=True)
    )
    assert payload == {"error": "rate_limited", "retryable": True, "retry_after_s": 3.1}
    assert "retry_after_s" not in openalex_refusal_payload(
        OpenAlexRefusedError(403, None, retry_after_s=3.0)
    )


def test_a_malformed_counter_leaves_the_budget(budget: OpenAlexBudget) -> None:
    budget.observe({"X-RateLimit-Remaining": "lots"})
    assert budget.credits_left() is None
