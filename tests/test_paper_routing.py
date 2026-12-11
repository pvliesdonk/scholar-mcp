"""get_paper through the provider registry while S2 is throttled or failing (#940).

Each test is about how a route moves on from S2, so the module pins S2
first, the order before #949; the default order is tested in
``test_openalex_first.py``.

Every tool-level test calls through :class:`PlainClient`, which does not
negotiate tasks, so a deferral would come back as a job handle the test can
see; under an ordinary client it would be hidden in a native task.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp_pvl_core import Jobs

from scholar_mcp import _rate_limiter
from scholar_mcp._providers import (
    Absent,
    Answered,
    Capability,
    Outcome,
    Refused,
    Registry,
    Request,
)
from scholar_mcp._tools_search import register_search_tools
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.openalex_works import (
    ATTENTION_DOI,
    NATURE_DOI,
    OA_BASE,
    attention_work,
    attention_work_url,
    nature_work,
    nature_work_url,
)
from tests.fixtures.routes import s2_first
from tests.fixtures.s2_hold import s2_held

S2_BASE = "https://api.semanticscholar.org/graph/v1"
S2_DOI_URL = f"{S2_BASE}/paper/DOI:{NATURE_DOI}"
IDENTIFIER = f"DOI:{NATURE_DOI}"


@pytest.fixture
def app(service: Service, slow_jobs: Jobs) -> FastMCP:
    s2_first(service)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    server = tasks_server("test", lifespan=lifespan)
    register_search_tools(server, slow_jobs)
    return server


async def _get_paper(app: FastMCP, identifier: str = IDENTIFIER) -> dict[str, Any]:
    async with PlainClient(app) as client:
        result = await client.call_tool("get_paper", {"identifier": identifier})
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


def _mock_enrichment(router: respx.MockRouter) -> None:
    router.get(url__startswith="https://api.crossref.org/").mock(
        return_value=httpx.Response(404)
    )


async def test_cooling_s2_is_skipped_and_openalex_answers(
    app: FastMCP, service: Service
) -> None:
    """The Done when: no S2 request, no wait, and the answer names its source."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(S2_DOI_URL).mock(return_value=httpx.Response(200, json={}))
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        _mock_enrichment(router)
        data = await _get_paper(app)
    assert "job_id" not in data
    assert data["source"] == "openalex"
    assert data["title"] == "Deep learning"
    assert not s2.called


async def test_s2_throttle_on_the_one_try_goes_to_openalex(
    app: FastMCP, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A cooldown long enough to outlast the OpenAlex answer, so the check
    # below reads the 429's cooldown and not a race with conftest's 0.01 s.
    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 60.0)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(S2_DOI_URL).mock(return_value=httpx.Response(429))
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        _mock_enrichment(router)
        data = await _get_paper(app)
    assert "job_id" not in data
    assert data["source"] == "openalex"
    assert s2.call_count == 1
    # The 429 still starts the shared cooldown every S2 caller honours.
    assert service.s2.limiter.cooling_down()


async def test_s2_server_error_goes_to_openalex_without_a_cooldown(
    app: FastMCP, service: Service
) -> None:
    """A 5xx is not a throttle: it must not hold every other S2 tool."""
    with respx.mock(assert_all_called=False) as router:
        router.get(S2_DOI_URL).mock(return_value=httpx.Response(503))
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        _mock_enrichment(router)
        data = await _get_paper(app)
    assert data["source"] == "openalex"
    assert not service.s2.limiter.cooling_down()


async def test_s2_unreachable_goes_to_openalex(app: FastMCP) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(S2_DOI_URL).mock(side_effect=httpx.ConnectError("down"))
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        _mock_enrichment(router)
        data = await _get_paper(app)
    assert data["source"] == "openalex"


async def test_cooling_s2_and_absent_openalex_is_not_not_found(
    app: FastMCP, service: Service
) -> None:
    """S2 was never asked, so it may hold the paper: retry, do not give up."""
    service.s2.limiter.cooldown(30)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(S2_DOI_URL).mock(return_value=httpx.Response(200, json={}))
        router.get(nature_work_url()).mock(return_value=httpx.Response(404))
        data = await _get_paper(app)
    assert not s2.called
    assert data["error"] == "rate_limited"
    assert data["retryable"] is True
    assert data["source"] == "s2"
    assert data["identifier"] == IDENTIFIER
    assert 0 < data["retry_after_s"] <= 30
    # S2 sent nothing, so no status is claimed for it.
    assert data["status"] is None


async def test_s2_server_error_and_absent_openalex_reports_s2s_error(
    app: FastMCP,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(S2_DOI_URL).mock(return_value=httpx.Response(502))
        router.get(nature_work_url()).mock(return_value=httpx.Response(404))
        data = await _get_paper(app)
    assert data["error"] == "upstream_error"
    assert data["retryable"] is True


async def test_unreachable_openalex_after_s2_404_is_not_not_found(
    app: FastMCP,
) -> None:
    """OpenAlex unasked is not OpenAlex absent: the DOI may still exist."""
    with respx.mock(assert_all_called=False) as router:
        router.get(S2_DOI_URL).mock(return_value=httpx.Response(404))
        router.get(nature_work_url()).mock(side_effect=httpx.ConnectError("down"))
        data = await _get_paper(app)
    assert data["error"] == "upstream_error"
    assert data["source"] == "openalex"
    assert data["retryable"] is True


async def test_cached_s2_record_answers_while_s2_cools_down(
    app: FastMCP, service: Service
) -> None:
    await service.cache.set_paper("abc", {"paperId": "abc", "title": "Cached"})
    await service.cache.set_alias(IDENTIFIER, "abc")
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        openalex = router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        _mock_enrichment(router)
        data = await _get_paper(app)
    assert data["source"] == "s2"
    assert data["title"] == "Cached"
    assert not openalex.called
    cached = await service.cache.get_paper("abc")
    assert cached is not None
    assert "source" not in cached


async def test_healthy_s2_answers_and_names_itself(app: FastMCP) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(S2_DOI_URL).mock(
            return_value=httpx.Response(200, json={"paperId": "p1", "title": "S2"})
        )
        openalex = router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        _mock_enrichment(router)
        data = await _get_paper(app)
    assert data["source"] == "s2"
    assert data["paperId"] == "p1"
    assert not openalex.called


async def test_identifier_only_s2_resolves_still_waits_and_defers(
    app: FastMCP, service: Service, slow_jobs: Jobs
) -> None:
    """S2 alone is the route's last provider, so it keeps today's deferral."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/x1").mock(
            return_value=httpx.Response(200, json={"paperId": "x1", "title": "Later"})
        )
        async with PlainClient(app) as client:
            with s2_held(service):
                result = await client.call_tool("get_paper", {"identifier": "x1"})
        handle = json.loads(result.content[0].text)
        assert "job_id" in handle
        while True:
            record = await slow_jobs.poll(handle["job_id"])
            if record["status"] == "completed":
                break
            await asyncio.sleep(0.01)
    assert record["result"]["title"] == "Later"
    assert record["result"]["source"] == "s2"


# --- Identifiers besides a DOI (#941) ---


@pytest.mark.parametrize(
    ("identifier", "openalex_url"),
    [
        pytest.param("ARXIV:1706.03762v5", attention_work_url(), id="arxiv"),
        pytest.param("PMID:26017442", f"{OA_BASE}/works/pmid:26017442", id="pmid"),
        pytest.param("PMCID:PMC4123456", f"{OA_BASE}/works/pmcid:4123456", id="pmcid"),
    ],
)
async def test_cooling_s2_is_skipped_for_ids_openalex_also_takes(
    app: FastMCP, service: Service, identifier: str, openalex_url: str
) -> None:
    """An arXiv id rides arXiv's DOI, whose OpenAlex lookup costs no credit."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(url__startswith=S2_BASE).mock(
            return_value=httpx.Response(200, json={})
        )
        router.get(openalex_url).mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        _mock_enrichment(router)
        data = await _get_paper(app, identifier)
    assert "job_id" not in data
    assert data["source"] == "openalex"
    assert not s2.called


async def test_openalex_id_from_a_record_looks_the_work_up_without_s2(
    app: FastMCP,
) -> None:
    """``externalIds.OpenAlex`` round-trips, and S2 is never asked to look it up.

    S2 is asked only to fill the record in (#948), which it cannot here.
    """
    with respx.mock(assert_all_called=False) as router:
        # S2 lacks the paper, so the first answer is OpenAlex's record.
        s2 = router.get(url__startswith=S2_BASE).mock(return_value=httpx.Response(404))
        augment = router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        router.get(attention_work_url()).mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        by_id = router.get(f"{OA_BASE}/works/W2626778328").mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        _mock_enrichment(router)
        first = await _get_paper(app, "ARXIV:1706.03762")
        openalex_id = first["externalIds"]["OpenAlex"]
        s2.reset()
        data = await _get_paper(app, openalex_id)
    assert openalex_id == "W2626778328"
    assert data["source"] == "openalex"
    assert data["title"] == first["title"]
    assert by_id.call_count == 1
    assert not s2.called
    assert augment.call_count == 1
    assert data["paperId"] is None


async def test_unknown_openalex_id_is_not_found_without_s2(app: FastMCP) -> None:
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(url__startswith=S2_BASE).mock(
            return_value=httpx.Response(200, json={})
        )
        router.get(f"{OA_BASE}/works/W1").mock(return_value=httpx.Response(404))
        data = await _get_paper(app, "https://openalex.org/W1")
    assert data["error"] == "not_found"
    assert not s2.called


async def test_openalex_lookup_is_cached_under_its_id(
    app: FastMCP, service: Service
) -> None:
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        lookup = router.get(f"{OA_BASE}/works/pmid:26017442").mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        _mock_enrichment(router)
        first = await _get_paper(app, "PMID:26017442")
        second = await _get_paper(app, "pmid:26017442")
    assert first["title"] == second["title"] == "Deep learning"
    assert lookup.call_count == 1


@pytest.mark.parametrize(
    ("status", "retryable"),
    [pytest.param(503, True, id="5xx"), pytest.param(400, False, id="4xx")],
)
async def test_openalex_error_status_after_s2_404_is_not_not_found(
    app: FastMCP, status: int, retryable: bool
) -> None:
    """OpenAlex failing is not OpenAlex saying it has no such work."""
    with respx.mock(assert_all_called=False) as router:
        router.get(S2_DOI_URL).mock(return_value=httpx.Response(404))
        router.get(nature_work_url()).mock(return_value=httpx.Response(status))
        data = await _get_paper(app)
    assert data["error"] == "upstream_error"
    assert data["source"] == "openalex"
    assert data["status"] == status
    assert data["retryable"] is retryable


# --- The registry on its own, for a record kind that is not a paper ---


class _Fake:
    def __init__(
        self, name: str, outcome: Outcome, *, down: bool = False, waits: bool = True
    ) -> None:
        self.name = name
        self.capabilities: tuple[Capability, ...] = (
            Capability("book", "lookup", frozenset({"isbn"})),
        )
        self._outcome = outcome
        self._down = down
        self.waits = waits
        self.calls: list[bool] = []

    def unavailable(self, capability: Capability) -> Refused | None:  # noqa: ARG002
        return (
            Refused(self.name, {"error": "rate_limited"}, 5.0) if self._down else None
        )

    async def call(
        self,
        capability: Capability,  # noqa: ARG002
        request: Request,  # noqa: ARG002
        *,
        last: bool,
    ) -> Outcome:
        self.calls.append(last)
        return self._outcome


def _request(kind: str = "isbn") -> Request:
    return Request("9780201633610", kind, "title")


async def test_registry_asks_in_order_and_stops_at_the_first_answer() -> None:
    first = _Fake("a", Absent("a"))
    second = _Fake("b", Answered("b", {"title": "T"}))
    third = _Fake("c", Answered("c", {"title": "never"}))
    registry = Registry([first, second, third], {"book.lookup": ("a", "b", "c")})
    result = await registry.ask("book.lookup", _request())
    assert result.answered == Answered("b", {"title": "T"})
    assert first.calls == [False]
    assert second.calls == [False]
    assert third.calls == []


async def test_registry_never_skips_the_last_provider() -> None:
    only = _Fake("a", Answered("a", {"title": "T"}), down=True)
    registry = Registry([only], {"book.lookup": ("a",)})
    result = await registry.ask("book.lookup", _request())
    assert result.answered is not None
    assert only.calls == [True]


async def test_registry_drops_providers_that_do_not_take_the_input_kind() -> None:
    registry = Registry([_Fake("a", Absent("a"))], {"book.lookup": ("a",)})
    assert registry.route("book.lookup", "doi") == []
    assert registry.route("paper.lookup", "isbn") == []
    result = await registry.ask("book.lookup", _request("doi"))
    assert result.error_payload("x") == {"error": "not_found", "identifier": "x"}


async def test_registry_reports_the_first_refusal_and_the_earliest_retry() -> None:
    down = _Fake("a", Absent("a"), down=True)
    refusing = _Fake("b", Refused("b", {"error": "upstream_error"}, 2.0))
    registry = Registry([down, refusing], {"book.lookup": ("a", "b")})
    result = await registry.ask("book.lookup", _request())
    assert down.calls == []
    assert result.error_payload("x") == {
        "identifier": "x",
        "error": "rate_limited",
        "retry_after_s": 2.0,
    }


# --- A failing S2 is skipped where OpenAlex follows (#959) ---


@pytest.mark.parametrize(
    "failure",
    [httpx.ReadTimeout("no answer"), httpx.Response(503)],
    ids=["timeout", "5xx"],
)
async def test_failing_s2_is_asked_once_for_a_run_of_lookups(
    app: FastMCP, failure: httpx.ReadTimeout | httpx.Response
) -> None:
    """After S2 fails, the next DOI lookup goes to OpenAlex without asking S2."""
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(url__startswith=f"{S2_BASE}/paper/")
        if isinstance(failure, httpx.Response):
            s2.mock(return_value=failure)
        else:
            s2.mock(side_effect=failure)
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        router.get(attention_work_url()).mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        _mock_enrichment(router)
        first = await _get_paper(app)
        second = await _get_paper(app, f"DOI:{ATTENTION_DOI}")
    assert first["source"] == second["source"] == "openalex"
    assert s2.call_count == 1


async def test_held_s2_and_absent_openalex_say_s2_did_not_answer(
    app: FastMCP, service: Service
) -> None:
    service.s2.failure_hold.failed(asyncio.get_running_loop().time())
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(S2_DOI_URL).mock(return_value=httpx.Response(200, json={}))
        router.get(nature_work_url()).mock(return_value=httpx.Response(404))
        data = await _get_paper(app)
    assert not s2.called
    assert data["error"] == "upstream_error"
    assert data["source"] == "s2"
    assert data["status"] is None
    assert data["retryable"] is True
    assert data["retry_after_s"] > 0


async def test_held_s2_is_still_asked_for_what_only_it_resolves(
    app: FastMCP, service: Service
) -> None:
    """S2 is the last provider for its own ids, and its answer ends the hold."""
    service.s2.failure_hold.failed(asyncio.get_running_loop().time())
    paper_id = "649def34f8be52c8b66281af98ae884c09aef38b"
    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(f"{S2_BASE}/paper/{paper_id}").mock(
            return_value=httpx.Response(200, json={"paperId": paper_id, "title": "T"})
        )
        _mock_enrichment(router)
        data = await _get_paper(app, paper_id)
    assert s2.call_count == 1
    assert data["source"] == "s2"
    assert not service.s2.failure_hold.holding()


async def test_registry_lets_a_waiting_provider_end_a_route_whose_tail_is_held() -> (
    None
):
    """#989: a held provider that never waits does not take the last place."""
    waiting = _Fake("a", Answered("a", {"title": "T"}))
    held = _Fake("b", Answered("b", {"title": "never"}), down=True, waits=False)
    registry = Registry([waiting, held], {"book.lookup": ("a", "b")})
    result = await registry.ask("book.lookup", _request())
    assert waiting.calls == [True]
    assert held.calls == []
    assert result.answered == Answered("a", {"title": "T"})


async def test_registry_asks_a_held_waiting_provider_as_last() -> None:
    down = _Fake("a", Answered("a", {"title": "T"}), down=True)
    held = _Fake("b", Absent("b"), down=True, waits=False)
    registry = Registry([down, held], {"book.lookup": ("a", "b")})
    result = await registry.ask("book.lookup", _request())
    assert down.calls == [True]
    assert held.calls == []
    assert result.answered is not None
    assert result.consulted == ()


async def test_registry_reports_the_skipped_tail_when_the_last_asked_is_absent() -> (
    None
):
    waiting = _Fake("a", Absent("a"))
    held = _Fake("b", Absent("b"), down=True, waits=False)
    registry = Registry([waiting, held], {"book.lookup": ("a", "b")})
    result = await registry.ask("book.lookup", _request())
    assert result.consulted == ("a", "b")
    assert result.error_payload("x") == {
        "identifier": "x",
        "error": "rate_limited",
        "retry_after_s": 5.0,
    }


async def test_registry_asks_the_route_s_end_when_nothing_can_answer_or_wait() -> None:
    first = _Fake("a", Absent("a"), down=True, waits=False)
    second = _Fake("b", Answered("b", {"title": "T"}), down=True, waits=False)
    registry = Registry([first, second], {"book.lookup": ("a", "b")})
    result = await registry.ask("book.lookup", _request())
    assert first.calls == []
    assert second.calls == [True]
    assert result.answered is not None


async def test_registry_skips_a_held_waiting_provider_before_one_that_answers() -> None:
    down = _Fake("a", Answered("a", {"title": "never"}), down=True)
    ready = _Fake("b", Answered("b", {"title": "T"}), waits=False)
    registry = Registry([down, ready], {"book.lookup": ("a", "b")})
    result = await registry.ask("book.lookup", _request())
    assert down.calls == []
    assert ready.calls == [True]
    assert result.consulted == ("a",)
