"""register_s2_tool's registration contract."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import FastMCP
from fastmcp.tools import FunctionTool
from fastmcp_pvl_core import (
    JobsConfig,
    ServerConfig,
    build_jobs,
    is_tool_boundary,
    register_job_tools,
)
from fastmcp_pvl_core._tool_boundary import FAULT_MESSAGE

from scholar_mcp._rate_limiter import S2_RETRY_CONTEXT
from scholar_mcp._s2_jobs import S2_BUDGET_PHRASE, register_s2_tool, throttle_reason
from tests.conftest import PlainClient, tasks_server

if TYPE_CHECKING:
    from fastmcp.client import Client
    from fastmcp_pvl_core import Jobs


def test_register_s2_tool_applies_tool_boundary(slow_jobs: Jobs) -> None:
    """The registered function carries pvl-core's boundary marker."""
    mcp = FastMCP("t")

    @register_s2_tool(mcp, slow_jobs)
    async def boom() -> dict[str, Any]:
        """Draws on the shared Semantic Scholar rate budget."""
        raise RuntimeError("secret upstream detail")

    tools = asyncio.run(mcp.local_provider.list_tools())
    (tool,) = [t for t in tools if t.name == "boom"]
    assert isinstance(tool, FunctionTool)
    assert is_tool_boundary(tool.fn)


async def test_promoted_s2_failure_reaches_the_poller_as_a_fault(jobs: Jobs) -> None:
    """A body that fails after promotion never leaks its exception text.

    The boundary on the registered wrapper guards the inline path; once the
    body is promoted it finishes inside pvl-core's job record, and the poller
    must get the same fixed fault message, not the RuntimeError's text.
    """
    app = tasks_server("t")

    @register_s2_tool(app, jobs, jobs_config=JobsConfig(soft_deadline_s=0.05))
    async def slow_boom() -> dict[str, Any]:
        """Draws on the shared Semantic Scholar rate budget."""
        await asyncio.sleep(0.2)
        raise RuntimeError("secret upstream detail")

    register_job_tools(app, jobs)

    async with PlainClient(app) as client:
        started = await client.call_tool("slow_boom", {})
        handle = json.loads(started.content[0].text)
        assert handle["status"] == "working"
        for _ in range(40):
            polled = await client.call_tool(
                "get_job_result", {"job_id": handle["job_id"]}, raise_on_error=False
            )
            text = polled.content[0].text
            if polled.is_error or json.loads(text).get("status") != "working":
                break
            await asyncio.sleep(0.05)

    assert "secret upstream detail" not in text
    assert FAULT_MESSAGE in text


def test_throttle_reason_states_what_the_caller_needs() -> None:
    """The deferral tells the caller to keep polling, for how long, and why (#569)."""
    reason = throttle_reason(JobsConfig(result_ttl_s=3600.0))
    assert "Keep polling get_job_result" in reason
    assert "up to about 50 minutes" in reason
    assert "shares one Semantic Scholar rate budget" in reason
    assert "unknown, not empty" in reason


def test_throttle_reason_follows_the_configured_ttl() -> None:
    """The minutes promised track the retry window, with a floor of one."""
    assert "up to about 10 minutes" in throttle_reason(JobsConfig(result_ttl_s=720.0))
    assert "up to about 1 minute." in throttle_reason(JobsConfig(result_ttl_s=1.0))


@pytest.mark.parametrize("throttle", [True, False], ids=["defer", "promote"])
async def test_job_cap_ends_as_a_retry_later_tool_error(
    throttle: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """At the job cap the caller gets a retry-later ToolError at INFO (#617).

    Both ways into a job are covered: a Semantic Scholar throttle defers the
    body, and the soft deadline promotes it. The body that could not get a
    record is cancelled, not left running without a handle.
    """
    config = JobsConfig(soft_deadline_s=0.05, result_ttl_s=60.0, max_per_subject=1)
    capped = build_jobs(ServerConfig(kv_store_url="memory://"), config)
    app = tasks_server("t")
    cancelled: list[bool] = []

    @register_s2_tool(app, capped, jobs_config=config)
    async def slow() -> dict[str, Any]:
        """Draws on the shared Semantic Scholar rate budget."""
        context = S2_RETRY_CONTEXT.get()
        if throttle and context is not None:
            context.notify(0.5)
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise
        return {"ok": True}

    async with PlainClient(app) as client:
        first = await client.call_tool("slow", {})
        assert json.loads(first.content[0].text)["status"] == "working"
        cancelled.clear()  # the first body is still running in its job
        caplog.clear()
        with caplog.at_level(logging.DEBUG):
            second = await client.call_tool("slow", {}, raise_on_error=False)

    assert second.is_error
    text = second.content[0].text
    assert FAULT_MESSAGE not in text
    assert "slow" in text
    assert "Retry it later" in text
    assert cancelled == [True]
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_register_s2_tool_refuses_a_description_without_the_budget(
    slow_jobs: Jobs,
) -> None:
    """A Semantic Scholar tool that does not name the budget never registers (#823)."""
    mcp = FastMCP("t")

    with pytest.raises(ValueError, match=r"quiet.*shared Semantic Scholar rate budget"):

        @register_s2_tool(mcp, slow_jobs)
        async def quiet() -> dict[str, Any]:
            """Fetch something from Semantic Scholar."""
            return {}


def test_register_s2_tool_ignores_the_budget_named_only_under_a_section(
    slow_jobs: Jobs,
) -> None:
    """The phrase under ``Returns:`` is stripped from the wire, so it does not count."""
    mcp = FastMCP("t")

    with pytest.raises(ValueError, match="hidden"):

        @register_s2_tool(mcp, slow_jobs)
        async def hidden(identifier: str) -> dict[str, Any]:
            """Fetch a paper.

            Args:
                identifier: The paper.

            Returns:
                A record; draws on the shared Semantic Scholar rate budget.
            """
            return {"identifier": identifier}


def test_register_s2_tool_accepts_the_budget_wrapped_or_explicit(
    slow_jobs: Jobs,
) -> None:
    """A phrase wrapped across lines, or an explicit description, counts."""
    mcp = FastMCP("t")

    @register_s2_tool(mcp, slow_jobs)
    async def wrapped() -> dict[str, Any]:
        """Fetch a paper.

        Draws on the shared Semantic
        Scholar rate budget.
        """
        return {}

    @register_s2_tool(
        mcp, slow_jobs, name="explicit", description=f"Draws on the {S2_BUDGET_PHRASE}."
    )
    async def _explicit() -> dict[str, Any]:
        return {}

    names = {t.name for t in asyncio.run(mcp.local_provider.list_tools())}
    assert {"wrapped", "explicit"} <= names


_EVERYTHING_VISIBLE = {
    "SCHOLAR_MCP_READ_ONLY": "false",
    "SCHOLAR_MCP_EPO_CONSUMER_KEY": "k",
    "SCHOLAR_MCP_EPO_CONSUMER_SECRET": "s",
}


@pytest.mark.parametrize("server", [_EVERYTHING_VISIBLE], indirect=True, ids=["all"])
async def test_semantic_scholar_tools_advertise_the_shared_budget(
    client: Client[Any],
) -> None:
    """Each tool that draws on the budget says so where the client reads it (#823).

    The set is every ``register_s2_tool`` registration this server exposes
    (``create_upload_link`` needs an HTTP transport, so the guard alone covers
    it); tools that never reach Semantic Scholar must not claim the budget.
    """
    s2_tools = {
        "search_papers",
        "search_papers_bulk",
        "get_paper",
        "get_author",
        "get_citations",
        "get_references",
        "get_citation_graph",
        "find_bridge_papers",
        "recommend_papers",
        "batch_resolve",
        "enrich_paper",
        "generate_citations",
        "fetch_paper_pdf",
        "fetch_and_convert",
        "get_patent",
    }
    tools = {
        t.name: " ".join((t.description or "").split())
        for t in await client.list_tools()
    }
    assert s2_tools <= tools.keys()
    for name, description in tools.items():
        assert (S2_BUDGET_PHRASE in description) == (name in s2_tools), name
