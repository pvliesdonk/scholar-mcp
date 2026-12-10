"""Tests for recommend_papers tool."""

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
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs, JobsConfig, register_job_tools

from scholar_mcp._tools_recommendations import register_recommendation_tools
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server

S2_REC = "https://api.semanticscholar.org/recommendations/v1"


@pytest.fixture
def mcp(service: Service, slow_jobs: Jobs) -> FastMCP:
    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_recommendation_tools(app, slow_jobs)
    return app


async def test_recommend_papers(mcp: FastMCP) -> None:
    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(
            return_value=httpx.Response(
                200,
                json={
                    "recommendedPapers": [
                        {
                            "paperId": "r1",
                            "title": "Recommended 1",
                            "year": 2023,
                            "citationCount": 10,
                        }
                    ]
                },
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "recommend_papers", {"positive_ids": ["p1", "p2"]}
            )
    data = json.loads(result.content[0].text)["recommendations"]
    assert len(data) == 1
    assert data[0]["paperId"] == "r1"


async def test_recommend_papers_with_negatives(mcp: FastMCP) -> None:
    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(
            return_value=httpx.Response(200, json={"recommendedPapers": []})
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "recommend_papers",
                {"positive_ids": ["p1"], "negative_ids": ["n1"], "limit": 5},
            )
    data = json.loads(result.content[0].text)
    assert isinstance(data["recommendations"], list)


async def test_recommend_papers_caps_positive_ids(mcp: FastMCP) -> None:
    """Only first 5 positive IDs are sent (spec: 1-5)."""
    captured_body: dict[str, Any] = {}

    async def capture(request: httpx.Request) -> httpx.Response:
        import json as _json

        captured_body.update(_json.loads(request.content))
        return httpx.Response(200, json={"recommendedPapers": []})

    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(side_effect=capture)
        async with Client(mcp) as client:
            await client.call_tool(
                "recommend_papers",
                {"positive_ids": ["p1", "p2", "p3", "p4", "p5", "p6"]},
            )
    assert len(captured_body.get("positivePaperIds", [])) <= 5


async def test_recommend_papers_upstream_error(mcp: FastMCP) -> None:
    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(
            return_value=httpx.Response(500, text="Internal Server Error")
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "recommend_papers", {"positive_ids": ["p1"]}
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"


async def test_recommend_papers_retries_on_429(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """A rate limit is retried in-client rather than queued."""
    call_count = 0

    def _side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "recommendedPapers": [{"paperId": "r1", "title": "Rec 1", "year": 2024}]
            },
        )

    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(side_effect=_side_effect)

        @asynccontextmanager
        async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
            yield {"service": service}

        app = tasks_server("test", lifespan=lifespan)
        register_recommendation_tools(app, slow_jobs)

        async with Client(app) as client:
            result = await client.call_tool(
                "recommend_papers", {"positive_ids": ["p1"]}
            )
            inner = json.loads(result.content[0].text)
    assert inner["recommendations"][0]["paperId"] == "r1"


async def test_recommend_papers_promotes_when_slow(
    service: Service, jobs: Jobs
) -> None:
    """A slow upstream is promoted and the result arrives by polling."""

    async def slow(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return httpx.Response(200, json={"recommendedPapers": [{"paperId": "r9"}]})

    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(side_effect=slow)

        @asynccontextmanager
        async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
            yield {"service": service}

        app = tasks_server("test", lifespan=lifespan)
        register_recommendation_tools(
            app, jobs, JobsConfig(soft_deadline_s=0.05, result_ttl_s=60.0)
        )
        register_job_tools(app, jobs)

        async with PlainClient(app) as client:
            result = await client.call_tool(
                "recommend_papers", {"positive_ids": ["p1"]}
            )
            handle = json.loads(result.content[0].text)
            assert handle["status"] == "working"
            assert handle["poll_with"] == "get_job_result"

            for _ in range(40):
                polled = await client.call_tool(
                    "get_job_result", {"job_id": handle["job_id"]}
                )
                settled = json.loads(polled.content[0].text)
                if settled["status"] != "working":
                    break
                await asyncio.sleep(0.05)

    assert settled["status"] == "completed"
    assert settled["result"]["recommendations"][0]["paperId"] == "r9"


@pytest.mark.parametrize(("requested", "sent"), [(2000, 500), (0, 1), (25, 25)])
async def test_recommend_papers_clamps_limit_to_s2_maximum(
    mcp: FastMCP, requested: int, sent: int
) -> None:
    """recommend_papers never sends S2 a limit outside 1..500 (#476)."""
    with respx.mock:
        route = respx.post(f"{S2_REC}/papers").mock(
            return_value=httpx.Response(200, json={"recommendedPapers": []})
        )
        async with Client(mcp) as client:
            await client.call_tool(
                "recommend_papers", {"positive_ids": ["p1"], "limit": requested}
            )
    assert route.calls.last.request.url.params["limit"] == str(sent)


async def test_unknown_seed_is_not_found_and_not_retryable(mcp: FastMCP) -> None:
    """#954: S2 answers 404 "Input papers not found" for a seed it lacks.

    Documented in the recommendations swagger (``POST /papers/``, 404),
    read 2026-12-10.
    """
    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(
            return_value=httpx.Response(404, json={"error": "Input papers not found"})
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "recommend_papers", {"positive_ids": ["missing"]}
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert data["retryable"] is False


async def test_server_error_is_retryable(mcp: FastMCP) -> None:
    with respx.mock:
        respx.post(f"{S2_REC}/papers").mock(return_value=httpx.Response(502))
        async with Client(mcp) as client:
            result = await client.call_tool("recommend_papers", {"positive_ids": ["p"]})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["retryable"] is True
