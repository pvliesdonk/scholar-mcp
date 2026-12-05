"""Gate the Tool Registration Checklist's metadata requirements.

`CLAUDE.md` requires every registered tool to carry a human-readable
`annotations.title` and accurate behavioural hints. The checklist existed
while two thirds of the surface ignored it (#319), because nothing failed
when a tool was added without one -- the same shape as the tool-count drift
in #268, and the same remedy: make the registry the source of truth and
assert against it.

The enumeration deliberately uses the **full** registry rather than the
client-facing listing. `list_tools()` omits whatever the current
configuration hides -- eight tools disappear in read-only mode with no EPO
credentials -- so a tool registered without a title could sit behind a tag
gate and never be seen. `_list_tools()` returns every registered tool
regardless of gating; it is private API, so if a FastMCP upgrade removes it
the fix is to find the new full-registry accessor, never to fall back to the
filtered listing.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.tools import Tool

# The four tools `make_server` hides together when EPO is unconfigured.
_PATENT_TOOLS = frozenset(
    {"search_patents", "get_patent", "get_citing_patents", "fetch_patent_pdf"}
)


# Visibility inputs for the `server` fixture, applied by indirect
# parametrisation.  The fixture builds the server synchronously and points
# `cache_dir` at scratch state itself, so an async test never calls
# `make_server()` inside the running loop (#338).  The autouse `_clean_env`
# fixture already strips every `SCHOLAR_MCP_*` var, so "no EPO" needs no
# explicit unset.
_NO_EPO = {"SCHOLAR_MCP_READ_ONLY": "false"}
_WITH_EPO = _NO_EPO | {
    "SCHOLAR_MCP_EPO_CONSUMER_KEY": "k",
    "SCHOLAR_MCP_EPO_CONSUMER_SECRET": "s",
}


async def _full_registry(server: FastMCP) -> list[Tool]:
    """Return every registered tool on *server*, including those config hides.

    Args:
        server: A server built by the synchronous `server` fixture.

    Returns:
        Every tool in the registry, gated or not.
    """
    return list(await server._list_tools())


@pytest.mark.parametrize("server", [_NO_EPO], indirect=True, ids=["no-epo"])
async def test_the_full_registry_is_larger_than_the_client_listing(
    server: FastMCP, client: Client[Any]
) -> None:
    """The two enumerations differ, so asserting on the wrong one is silent.

    This is the premise the rest of the module rests on: if `_list_tools`
    ever starts returning only what the configuration exposes, the title
    assertion below stops covering hidden tools without failing.
    """
    visible = {t.name for t in await client.list_tools()}
    registered = {t.name for t in await server._list_tools()}
    assert visible < registered, (
        "expected the EPO and write gates to hide part of the registry; "
        "if nothing is hidden this test no longer proves _list_tools is the "
        "unfiltered accessor"
    )
    assert registered - visible >= _PATENT_TOOLS


@pytest.mark.parametrize("server", [_WITH_EPO], indirect=True, ids=["epo"])
async def test_every_registered_tool_has_a_title(server: FastMCP) -> None:
    """Every tool carries a non-empty `annotations.title`.

    Title-aware clients (VS Code honours only `title` and `readOnlyHint`)
    otherwise fall back to the raw machine name.
    """
    untitled = sorted(
        t.name
        for t in await _full_registry(server)
        if not (t.annotations and (t.annotations.title or "").strip())
    )
    assert not untitled, (
        f"tools without annotations.title: {untitled}. Add a human-readable "
        "title to the tool's annotations dict (see the Tool Registration "
        "Checklist in CLAUDE.md)."
    )


@pytest.mark.parametrize("server", [_WITH_EPO], indirect=True, ids=["epo"])
async def test_every_registered_tool_declares_read_only_hint(server: FastMCP) -> None:
    """Every tool states whether it has side effects.

    `read_only_hint` is the other annotation VS Code reads, and an absent hint
    is not the same claim as `False` -- it says nothing at all.  MCP SDK 2
    exposes it under that snake_case name; the camelCase alias still resolves
    but warns, and the wire format is camelCase either way.
    """
    unhinted = sorted(
        t.name
        for t in await _full_registry(server)
        if not t.annotations or t.annotations.read_only_hint is None
    )
    assert not unhinted, f"tools without annotations.read_only_hint: {unhinted}"


@pytest.mark.parametrize("server", [_NO_EPO], indirect=True, ids=["no-epo"])
async def test_patent_tools_hide_together_when_epo_is_unconfigured(
    client: Client[Any],
) -> None:
    """No patent tool is advertised without EPO credentials.

    `fetch_patent_pdf` carried only `tags={"write"}` and so stayed listed
    while its three siblings disappeared, leaving the model a tool that can
    only answer `epo_not_configured` (#316).
    """
    visible = {t.name for t in await client.list_tools()}
    assert not (_PATENT_TOOLS & visible), (
        f"patent tools advertised without EPO credentials: "
        f"{sorted(_PATENT_TOOLS & visible)}"
    )


@pytest.mark.parametrize("server", [_WITH_EPO], indirect=True, ids=["epo"])
async def test_patent_tools_appear_together_when_epo_is_configured(
    client: Client[Any],
) -> None:
    """All four patent tools return once EPO credentials are present.

    The companion to the test above: it proves the gate is what hides them,
    rather than the tools being absent or misnamed.
    """
    visible = {t.name for t in await client.list_tools()}
    assert visible >= _PATENT_TOOLS, (
        f"patent tools missing with EPO configured: {sorted(_PATENT_TOOLS - visible)}"
    )
