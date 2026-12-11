"""get_server_info's ``providers`` block: routes and provider health (#947)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from mcp.types import TextContent

from scholar_mcp._paper_providers import OPENALEX_FIRST
from scholar_mcp._server_info_providers import _openalex_budget, _s2_hold
from scholar_mcp.domain import Service

# The lookup route it names is S2 alone; the batch route it leaves keeps the
# automatic order. An S2 key would start a keepalive that reaches the network.
_ROUTED = {
    "SCHOLAR_MCP_ROUTES": "paper.lookup=s2",
    "SCHOLAR_MCP_OPENALEX_API_KEY": "test-key",
}


def _providers(content: Any) -> dict[str, Any]:
    first = content[0]
    assert isinstance(first, TextContent)
    block: dict[str, Any] = json.loads(first.text)["providers"]
    return block


async def test_reports_the_automatic_routes_before_the_server_runs(
    server: FastMCP,
) -> None:
    block = _providers((await server.call_tool("get_server_info")).content)
    assert block["routes"] == {
        "paper.lookup": list(OPENALEX_FIRST),
        "paper.lookup.batch": list(OPENALEX_FIRST),
        "paper.search.known_item": ["crossref"],
        "paper.search.topical": ["s2"],
        "paper.search.filtered": ["s2"],
    }
    assert block["health"] == {
        "s2": {"keyed": False, "cooling_down_s": None, "failing_s": None},
        "openalex": {"keyed": False, "credits_left": None, "cooling_down_s": None},
    }


@pytest.mark.parametrize("server", [_ROUTED], indirect=True, ids=["routed"])
async def test_reports_the_configured_routes_and_keys(server: FastMCP) -> None:
    block = _providers((await server.call_tool("get_server_info")).content)
    assert block["routes"]["paper.lookup"] == ["s2"]
    assert block["routes"]["paper.lookup.batch"] == list(OPENALEX_FIRST)
    assert block["health"]["openalex"]["keyed"] is True


@pytest.mark.parametrize("server", [_ROUTED], indirect=True, ids=["routed"])
async def test_reports_the_running_service(client: Client[Any]) -> None:
    """Through a client, so the lifespan's service and its registry exist."""
    block = _providers((await client.call_tool("get_server_info")).content)
    assert block["routes"]["paper.lookup"] == ["s2"]
    assert block["health"]["s2"]["cooling_down_s"] == 0.0
    assert block["health"]["s2"]["failing_s"] == 0.0
    assert block["health"]["openalex"]["credits_left"] is None
    assert block["health"]["openalex"]["cooling_down_s"] == {
        "free": 0.0,
        "list": 0.0,
        "search": 0.0,
    }


async def test_reports_how_long_s2_is_still_skipped(service: Service) -> None:
    service.s2.limiter.cooldown(30)
    service.s2.failure_hold.failed(0.0)
    hold = _s2_hold(service)
    assert 29 < (hold["cooling_down_s"] or 0) <= 30
    assert (hold["failing_s"] or 0) > 0


async def test_reports_openalex_credits_and_holds(service: Service) -> None:
    budget = service.openalex.budget
    budget.observe(
        {
            "X-RateLimit-Remaining": "9000",
            "X-RateLimit-Limit": "10000",
            "X-RateLimit-Prepaid-Remaining-Usd": "1.5",
            "X-RateLimit-Reset": "3600",
        }
    )
    budget.refused("search", "broad_boolean_query", 5.0)
    report = _openalex_budget(service)
    assert report["credits_left"] == 24_000
    holds = report["cooling_down_s"]
    assert holds["free"] == 0.0
    assert holds["list"] == 0.0
    assert 4 < holds["search"] <= 5
