"""batch_resolve through OpenAlex while S2 is throttled or failing (#942).

Each test is about how the batch route moves on from S2, so the module
pins S2 first, the order before #949.

Every tool-level test calls through :class:`PlainClient`, which does not
negotiate tasks, so a deferral would come back as a job handle the test can
see; under an ordinary client it would be hidden in a native task.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp_pvl_core import Jobs

from scholar_mcp import _rate_limiter
from scholar_mcp._tools_utility import register_utility_tools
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

S2_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"
BOTH = [f"DOI:{NATURE_DOI}", f"DOI:{ATTENTION_DOI}"]


@pytest.fixture
def app(service: Service, slow_jobs: Jobs) -> FastMCP:
    s2_first(service)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    server = tasks_server("test", lifespan=lifespan)
    register_utility_tools(server, slow_jobs)
    return server


def _list_route(router: respx.MockRouter, works: list[dict[str, Any]]) -> respx.Route:
    """Mock OpenAlex's DOI list call, answering with *works*."""
    return router.get(host="api.openalex.org", path="/works").mock(
        return_value=httpx.Response(200, json={"results": works})
    )


async def _batch(app: FastMCP, identifiers: list[str]) -> dict[str, Any]:
    async with PlainClient(app) as client:
        result = await client.call_tool("batch_resolve", {"identifiers": identifiers})
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


async def test_cooling_s2_is_skipped_and_one_list_call_answers(
    app: FastMCP, service: Service
) -> None:
    """The Done when: no S2 request, no job, and one OpenAlex request."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(return_value=httpx.Response(200, json=[]))
        listed = _list_route(router, [attention_work(), nature_work()])
        alone = router.get(url__startswith=f"{OA_BASE}/works/")
        data = await _batch(app, BOTH)
    assert "job_id" not in data
    assert not s2.called
    assert listed.call_count == 1
    assert not alone.called
    titles = [(e["source"], e["paper"]["title"]) for e in data["results"]]
    # Matched by DOI, whatever order OpenAlex answers in.
    assert titles == [
        ("openalex", "Deep learning"),
        ("openalex", "Attention Is All You Need"),
    ]
    sent = listed.calls.last.request.url.params
    assert sent["filter"] == f"doi:{NATURE_DOI}|{ATTENTION_DOI}"
    assert sent["per_page"] == "100"


async def test_a_listed_work_is_cached_for_the_next_call(
    app: FastMCP, service: Service
) -> None:
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        listed = _list_route(router, [nature_work(), attention_work()])
        await _batch(app, BOTH)
        data = await _batch(app, BOTH)
    assert listed.call_count == 1
    assert [e["source"] for e in data["results"]] == ["openalex", "openalex"]


async def test_a_lone_doi_is_looked_up_on_its_own(
    app: FastMCP, service: Service
) -> None:
    """One DOI costs no credit on its own and one in a list call."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        listed = _list_route(router, [])
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        data = await _batch(app, [f"DOI:{NATURE_DOI}"])
    assert not listed.called
    assert data["results"][0]["source"] == "openalex"


async def test_a_work_whose_authors_were_cut_is_looked_up_on_its_own(
    app: FastMCP, service: Service
) -> None:
    """A list call keeps 100 authorships; the singleton keeps them all."""
    service.s2.limiter.cooldown(60)
    cut = {**nature_work(), "is_authors_truncated": True, "authorships": []}
    with respx.mock(assert_all_called=False) as router:
        _list_route(router, [cut, attention_work()])
        alone = router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        data = await _batch(app, BOTH)
    assert alone.call_count == 1
    authors = data["results"][0]["paper"]["authors"]
    assert [a["name"] for a in authors] == [
        "Yann LeCun",
        "Yoshua Bengio",
        "Geoffrey E. Hinton",
    ]


async def test_a_doi_the_list_leaves_out_is_looked_up_on_its_own(
    app: FastMCP, service: Service
) -> None:
    """OpenAlex may hold the work under another DOI, which the list misses."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        _list_route(router, [nature_work()])
        alone = router.get(attention_work_url()).mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        data = await _batch(app, BOTH)
    assert alone.call_count == 1
    assert data["results"][1]["paper"]["title"] == "Attention Is All You Need"


async def test_cooling_s2_and_absent_openalex_is_rate_limited(
    app: FastMCP, service: Service
) -> None:
    """S2 was never asked, so it may hold the paper: retry, do not give up."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(return_value=httpx.Response(404))
        data = await _batch(app, [f"DOI:{NATURE_DOI}"])
    entry = data["results"][0]
    assert entry["identifier"] == f"DOI:{NATURE_DOI}"
    assert entry["error"] == "rate_limited"
    assert entry["retry_after_s"] > 0


async def test_a_refused_list_call_refuses_its_dois(
    app: FastMCP, service: Service
) -> None:
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.openalex.org", path="/works").mock(
            return_value=httpx.Response(429, headers={"Retry-After": "5"})
        )
        alone = router.get(url__startswith=f"{OA_BASE}/works/")
        data = await _batch(app, BOTH)
    assert not alone.called
    assert [e["error"] for e in data["results"]] == ["rate_limited", "rate_limited"]


async def test_s2_server_error_sends_dois_to_openalex(app: FastMCP) -> None:
    """A 5xx from S2 ends no entry OpenAlex can answer."""
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(return_value=httpx.Response(503))
        _list_route(router, [nature_work(), attention_work()])
        data = await _batch(app, [*BOTH, "p1"])
    assert s2.call_count == 1
    results = data["results"]
    assert [e.get("source") for e in results[:2]] == ["openalex", "openalex"]
    assert results[2]["error"] == "upstream_error"


async def _deferred_batch(
    app: FastMCP, service: Service, jobs: Jobs, identifiers: list[str]
) -> list[dict[str, Any]]:
    """Call batch_resolve while S2 cools down; return the job's results."""
    async with PlainClient(app) as client:
        with s2_held(service):
            result = await client.call_tool(
                "batch_resolve", {"identifiers": identifiers}
            )
    handle = json.loads(result.content[0].text)
    assert "job_id" in handle
    while True:
        record = await jobs.poll(handle["job_id"])
        if record["status"] == "completed":
            results: list[dict[str, Any]] = record["result"]["results"]
            return results
        await asyncio.sleep(0.01)


async def test_mixed_batch_waits_on_s2_once_for_every_entry(
    app: FastMCP, service: Service, slow_jobs: Jobs
) -> None:
    """An id only S2 resolves waits on S2; the DOI rides in the same request."""
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(
            return_value=httpx.Response(
                200, json=[{"paperId": "x1", "title": "Later"}, None]
            )
        )
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        results = await _deferred_batch(
            app, service, slow_jobs, ["x1", f"DOI:{NATURE_DOI}"]
        )
    assert (results[0]["source"], results[0]["paper"]["title"]) == ("s2", "Later")
    assert (results[1]["source"], results[1]["paper"]["title"]) == (
        "openalex",
        "Deep learning",
    )
    assert s2.call_count == 1
    sent = json.loads(s2.calls.last.request.content)["ids"]
    assert sent == ["x1", f"DOI:{NATURE_DOI}"]


async def test_a_doi_no_source_holds_beside_an_s2_only_id_is_not_found(
    app: FastMCP, service: Service, slow_jobs: Jobs
) -> None:
    """S2 answered for the DOI after the wait, so its absence is final."""
    with respx.mock(assert_all_called=False) as router:
        router.post(S2_BATCH).mock(
            return_value=httpx.Response(200, json=[None, {"paperId": "x1"}])
        )
        router.get(nature_work_url()).mock(return_value=httpx.Response(404))
        results = await _deferred_batch(
            app, service, slow_jobs, [f"DOI:{NATURE_DOI}", "x1"]
        )
    assert results[0]["error"] == "not_found"
    assert results[1]["source"] == "s2"


async def test_a_list_call_too_long_for_openalex_is_split(
    app: FastMCP, service: Service
) -> None:
    """100 long DOIs exceed OpenAlex's URL limit, so they take two list calls."""
    service.s2.limiter.cooldown(60)
    dois = [
        f"10.1002/(sici)1097-0258(1998)17:{n}<1::aid-sim{n}>3.0.co;2-e"
        for n in range(100)
    ]
    with respx.mock(assert_all_called=False) as router:
        listed = _list_route(router, [])
        router.get(url__startswith=f"{OA_BASE}/works/").mock(
            return_value=httpx.Response(404)
        )
        await _batch(app, [f"DOI:{doi}" for doi in dois])
    assert listed.call_count == 2
    for call in listed.calls:
        assert len(str(call.request.url)) < 8190


async def test_a_list_call_openalex_rejects_falls_back_to_singletons(
    app: FastMCP, service: Service
) -> None:
    """A 400 on the list call says nothing about any one DOI."""
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.openalex.org", path="/works").mock(
            return_value=httpx.Response(400)
        )
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        router.get(attention_work_url()).mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        data = await _batch(app, BOTH)
    assert [e["source"] for e in data["results"]] == ["openalex", "openalex"]


async def test_a_list_call_openalex_fails_on_is_retryable(
    app: FastMCP, service: Service
) -> None:
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.openalex.org", path="/works").mock(
            return_value=httpx.Response(503)
        )
        alone = router.get(url__startswith=f"{OA_BASE}/works/")
        data = await _batch(app, BOTH)
    assert not alone.called
    assert all(e["retryable"] for e in data["results"])


async def test_a_failed_list_call_is_logged_once(
    app: FastMCP, service: Service, caplog: pytest.LogCaptureFixture
) -> None:
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        router.get(host="api.openalex.org", path="/works").mock(
            return_value=httpx.Response(503)
        )
        with caplog.at_level(logging.WARNING, logger="scholar_mcp._paper_providers"):
            await _batch(app, BOTH)
    logged = [r for r in caplog.records if r.msg.startswith("openalex_error ")]
    assert len(logged) == 1


async def test_s2_throttle_on_the_one_try_goes_to_openalex(
    app: FastMCP, service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A cooldown long enough to outlast the call, so the check reads the 429's.
    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 60.0)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(return_value=httpx.Response(429))
        _list_route(router, [nature_work(), attention_work()])
        data = await _batch(app, BOTH)
    assert "job_id" not in data
    assert s2.call_count == 1
    assert [e["source"] for e in data["results"]] == ["openalex", "openalex"]
    assert service.s2.limiter.cooling_down()


async def test_s2_unreachable_refuses_only_the_ids_it_alone_resolves(
    app: FastMCP,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.post(S2_BATCH).mock(side_effect=httpx.ConnectError("down"))
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        data = await _batch(app, [f"DOI:{NATURE_DOI}", "p1"])
    first, second = data["results"]
    assert first["source"] == "openalex"
    assert second["error"] == "upstream_error"
    assert second["retryable"] is True


async def test_ids_only_openalex_takes_are_not_looked_up_in_s2(app: FastMCP) -> None:
    """S2 is asked only to fill the OpenAlex record in (#948), not to find it."""
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(return_value=httpx.Response(200, json=[None]))
        router.get(f"{OA_BASE}/works/W2626778328").mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        data = await _batch(app, ["https://openalex.org/W2626778328"])
    assert s2.call_count == 1
    # The default "standard" field set has no TLDR or fields of study.
    assert s2.calls[0].request.url.params["fields"] == "paperId"
    assert data["results"][0]["paper"]["title"] == "Attention Is All You Need"


async def test_a_pmid_is_looked_up_on_its_own_beside_a_list_call(
    app: FastMCP, service: Service
) -> None:
    service.s2.limiter.cooldown(60)
    with respx.mock(assert_all_called=False) as router:
        listed = _list_route(router, [nature_work(), attention_work()])
        pmid = router.get(f"{OA_BASE}/works/pmid:26017442").mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        data = await _batch(app, [*BOTH, "PMID:26017442"])
    assert listed.call_count == 1
    assert pmid.call_count == 1
    assert [e["source"] for e in data["results"]] == ["openalex"] * 3


async def test_s2_server_error_on_the_one_try_is_the_error_openalex_leaves(
    app: FastMCP,
) -> None:
    """S2 failed and OpenAlex lacks the DOIs: S2's error, not not_found."""
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(return_value=httpx.Response(503))
        _list_route(router, [])
        router.get(url__startswith=f"{OA_BASE}/works/").mock(
            return_value=httpx.Response(404)
        )
        data = await _batch(app, BOTH)
    assert s2.call_count == 1
    for entry in data["results"]:
        assert (entry["error"], entry["status"], entry["retryable"]) == (
            "upstream_error",
            503,
            True,
        )


async def test_held_s2_is_skipped_for_dois_openalex_answers(
    app: FastMCP, service: Service
) -> None:
    service.s2.failure_hold.failed(asyncio.get_running_loop().time())
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(return_value=httpx.Response(200, json=[]))
        _list_route(router, [nature_work(), attention_work()])
        data = await _batch(app, BOTH)
    assert not s2.called
    assert [e["source"] for e in data["results"]] == ["openalex", "openalex"]


async def test_s2_waits_for_dois_while_openalex_s_list_calls_are_held(
    app: FastMCP, service: Service, slow_jobs: Jobs
) -> None:
    """#989: with OpenAlex unable to answer, S2 is the last provider and waits."""
    service.openalex.budget.refused("list", "daily_budget", 600.0)
    with respx.mock(assert_all_called=False) as router:
        s2 = router.post(S2_BATCH).mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"paperId": "n1", "title": "Deep learning"},
                    {"paperId": "a1", "title": "Attention Is All You Need"},
                ],
            )
        )
        listed = _list_route(router, [])
        results = await _deferred_batch(app, service, slow_jobs, BOTH)
    assert [e["source"] for e in results] == ["s2", "s2"]
    assert s2.call_count == 1
    assert not listed.called
