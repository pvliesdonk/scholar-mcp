"""Each served skill talks only about tools the deployment exposes (#824).

pvl-core serves a skill only while every tool in its ``metadata.requires-tools``
is exposed. That keeps a skill from describing hidden tools only if every tool
its text names is in that list, which ``test_skill_names_only_its_required_tools``
enforces. The narrow-server test then checks the outcome epic #846 asks for:
a read-only server without EPO credentials serves no skill that names a tool it
hides.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fastmcp import Client
from fastmcp.skills import Skill, SkillsClientExtension

import scholar_mcp

if TYPE_CHECKING:
    from fastmcp import FastMCP

SKILLS_ROOT = Path(scholar_mcp.__file__).parent / "skills"
BUNDLED = sorted(
    p.parent.name
    for p in SKILLS_ROOT.glob("*/SKILL.md")
    if not p.parent.name.startswith(".")
)

_EVERYTHING_VISIBLE = {
    "SCHOLAR_MCP_READ_ONLY": "false",
    "SCHOLAR_MCP_EPO_CONSUMER_KEY": "k",
    "SCHOLAR_MCP_EPO_CONSUMER_SECRET": "s",
}
# Every tool make_server can register; the transfer links need an HTTP
# transport with a public URL, which the in-memory server never has.
_TRANSFER_TOOLS = frozenset({"create_upload_link", "create_download_link"})


def _required_tools(folder: str) -> set[str]:
    """Return the tool names a bundled skill's front matter requires."""
    metadata = Skill.from_directory(SKILLS_ROOT / folder).frontmatter.root.get(
        "metadata"
    )
    required = metadata.get("requires-tools", "") if isinstance(metadata, dict) else ""
    return set(str(required).split())


def _named_tools(folder: str, tools: set[str]) -> set[str]:
    """Return the names in *tools* that a skill's files mention as words."""
    text = "\n".join(
        path.read_text("utf-8")
        for path in (SKILLS_ROOT / folder).rglob("*")
        if path.is_file()
    )
    body = text.split("\n---", 1)[-1] if text.startswith("---") else text
    return {name for name in tools if re.search(rf"\b{re.escape(name)}\b", body)}


async def _tool_names(server: FastMCP) -> set[str]:
    async with Client(server) as client:
        return {tool.name for tool in await client.list_tools()}


@pytest.mark.parametrize("server", [_EVERYTHING_VISIBLE], indirect=True, ids=["all"])
@pytest.mark.parametrize("folder", BUNDLED)
async def test_skill_names_only_its_required_tools(
    server: FastMCP, folder: str
) -> None:
    """A tool a skill mentions is one its ``requires-tools`` gates it on."""
    every_tool = await _tool_names(server) | _TRANSFER_TOOLS
    ungated = sorted(_named_tools(folder, every_tool) - _required_tools(folder))
    assert not ungated, (
        f"skill {folder!r} names {ungated} without requiring them; add them to "
        "metadata.requires-tools or leave them out of the text"
    )


async def test_narrow_server_serves_no_skill_naming_a_hidden_tool(
    server: FastMCP,
) -> None:
    """The default server (read-only, no EPO) serves only skills it can back."""
    exposed = await _tool_names(server)
    assert "fetch_paper_pdf" not in exposed  # read-only hides the write tools
    assert "search_patents" not in exposed  # no EPO credentials
    async with Client(server, extensions=[SkillsClientExtension()]) as client:
        served = {s.frontmatter.name for s in await client.list_skills()}
    registered = {tool.name for tool in await server.local_provider.list_tools()}
    every_tool = registered | _TRANSFER_TOOLS
    for folder in served:
        hidden = sorted(_named_tools(folder, every_tool) - exposed)
        assert not hidden, f"skill {folder!r} is served but names hidden {hidden}"
    expected = {f for f in BUNDLED if _required_tools(f) <= exposed}
    assert served == expected
