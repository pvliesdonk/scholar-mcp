"""The ``sources`` block of ``get_server_info``: what this deployment reads in full.

For each kind of source, ``search`` says whether a search tool is exposed and
``full_text`` whether a tool that returns the document's text is. Both are
derived per call from the tools a client can see, not from configuration
flags: the listing pvl-core's ``deployment`` block and the served-skill gate
read, so all three agree on whether a tool is exposed, whether read-only
mode, missing EPO credentials or an operator's ``TOOLS_ALLOW`` /
``TOOLS_DENY`` hid it (#858). A flag names one or two tools while a skill
requires every tool it names, so an operator list that removes only some of
a skill's tools can hide the skill and leave the flag true. Read-only mode
and the hidden tools themselves are reported by ``deployment``, so this
block does not repeat them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp.server.context import reset_transport, set_transport
from fastmcp.server.dependencies import get_context

from ._server_deps import config_for

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from ._library import PersonalLibrary

# Either tool returns a paper's converted text; fetch_paper_pdf only downloads.
_PAPER_FULL_TEXT = frozenset({"fetch_and_convert", "convert_pdf_to_markdown"})


async def _visible_tool_names(mcp: FastMCP) -> frozenset[str]:
    """Names of the tools a client can see, as pvl-core's ``deployment`` lists them.

    Mirrors pvl-core's ``list_visible_tools``, which is not exported: the
    global stdio view without request middleware, so per-subject auth and the
    request-logging middleware play no part.
    """
    token = set_transport("stdio")
    try:
        tools = await mcp.list_tools(run_middleware=False)
    finally:
        reset_transport(token)
    return frozenset(tool.name for tool in tools)


def _running_library() -> PersonalLibrary | None:
    """The running service's personal library, or ``None`` when there is none.

    ``None`` too when the server's lifespan has not run, as in an in-process
    ``call_tool``, where no service exists to hold a library.
    """
    service = get_context().lifespan_context.get("service")
    return None if service is None else service.library


def _library_block(mcp: FastMCP) -> dict[str, Any]:
    """Whether a personal library is configured, and how many entries it holds.

    ``entries`` is ``None`` until something first reads the library; reporting
    never loads it.
    """
    library = _running_library()
    return {
        "configured": config_for(mcp).library_bib is not None,
        "entries": None if library is None else library.loaded_entry_count,
    }


async def sources_block(mcp: FastMCP) -> dict[str, Any]:
    """Report, per kind of source, whether it can be searched and read in full.

    Args:
        mcp: The server ``get_server_info`` is registered on.

    Returns:
        ``papers``, ``patents``, ``standards`` and ``books``, each
        ``{"search": bool, "full_text": bool}``, and ``library``,
        ``{"configured": bool, "entries": int | None}``. Books never have a
        full-text route: ``get_book_excerpt`` returns a publisher's summary.
    """
    visible = await _visible_tool_names(mcp)
    return {
        "papers": {
            "search": "search_papers" in visible,
            "full_text": bool(_PAPER_FULL_TEXT & visible),
        },
        "patents": {
            "search": "search_patents" in visible,
            "full_text": "get_patent" in visible,
        },
        "standards": {
            "search": "search_standards" in visible,
            "full_text": "get_standard" in visible,
        },
        "books": {"search": "search_books" in visible, "full_text": False},
        "library": _library_block(mcp),
    }
