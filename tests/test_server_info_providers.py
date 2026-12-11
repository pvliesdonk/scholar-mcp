"""get_server_info's ``providers`` block: routes and provider health (#947)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from mcp.types import TextContent

from scholar_mcp._paper_providers import OPENALEX_FIRST
from scholar_mcp._server_info_providers import _s2_hold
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
    }
    assert block["health"] == {
        "s2": {"keyed": False, "cooling_down_s": None, "failing_s": None},
        "openalex": {"keyed": False},
    }


@pytest.mark.parametrize("server", [_ROUTED], indirect=True, ids=["routed"])
async def test_reports_the_configured_routes_and_keys(server: FastMCP) -> None:
    block = _providers((await server.call_tool("get_server_info")).content)
    assert block["routes"]["paper.lookup"] == ["s2"]
    assert block["routes"]["paper.lookup.batch"] == list(OPENALEX_FIRST)
    assert block["health"]["openalex"] == {"keyed": True}


@pytest.mark.parametrize("server", [_ROUTED], indirect=True, ids=["routed"])
async def test_reports_the_running_service(client: Client[Any]) -> None:
    """Through a client, so the lifespan's service and its registry exist."""
    block = _providers((await client.call_tool("get_server_info")).content)
    assert block["routes"]["paper.lookup"] == ["s2"]
    assert block["health"]["s2"]["cooling_down_s"] == 0.0
    assert block["health"]["s2"]["failing_s"] == 0.0


async def test_reports_how_long_s2_is_still_skipped(service: Service) -> None:
    service.s2.limiter.cooldown(30)
    service.s2.failure_hold.failed(0.0)
    hold = _s2_hold(service)
    assert 29 < (hold["cooling_down_s"] or 0) <= 30
    assert (hold["failing_s"] or 0) > 0
