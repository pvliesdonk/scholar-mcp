"""The personal-library search tool (#784).

``search_library`` finds entries of the operator's ``.bib`` file by citekey
or by words from their title, authors and year, and reports each entry's
document as it is on disk at the time of the call. It reads the library and
at most a KiB of each returned document, so it cannot run long and is
registered directly rather than through the jobs layer. The design record is
``docs/design/personal-library.md``.
"""

from __future__ import annotations

import asyncio
import logging
import unicodedata
from typing import TYPE_CHECKING, Any

from fastmcp.dependencies import Depends
from fastmcp.exceptions import ToolError
from fastmcp_pvl_core import tool_boundary

from ._library_copies import document_problem, entry_fields
from ._server_deps import get_service
from .domain import Service

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from ._library import LibraryEntry, LibraryIndex

logger = logging.getLogger(__name__)

_MAX_LIMIT = 50

# What document_problem's answer means for the two flags a result reports.
# An unreachable document counts as absent, as it does at load.
_STATE_BY_PROBLEM: dict[str | None, tuple[bool, bool]] = {
    None: (True, True),
    "not_pdf": (True, False),
    "missing": (False, False),
    "unreadable": (False, False),
}


async def search_library(
    query: str,
    limit: int = 10,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Find documents in this server's personal library by citekey or words.

    Returns each matching entry's bibliographic fields, its ``file_path`` on
    the server, and whether that file exists and is a PDF now. The library
    lists documents the operator obtained by hand, such as bought standards
    and paywalled papers; for a paper with a DOI or arXiv ID,
    fetch_paper_pdf serves the library's copy itself. Entries come in the
    library's own order, at most ``limit`` of them, with ``total`` counting
    every match; ``entries`` is empty when nothing matches. To read an entry
    whose ``is_pdf`` is true, pass its ``file_path`` to
    convert_pdf_to_markdown.

    Args:
        query: A citekey, matched whole in any letter case; otherwise words
            that must all appear in an entry's title, author names or year.
            Letter case and accents do not matter.
        limit: Maximum entries to return, 1 to 50.

    Returns:
        ``{"matched_by", "total", "entries"}``. ``matched_by`` is
        ``citekey`` when the query named an entry's citekey and ``terms``
        otherwise; ``total`` counts every match, ``entries`` holds the first
        ``limit`` in file order and is empty when nothing matches. Each entry
        carries its citekey, entry type, title, authors, year, DOI, arXiv
        identifier, ISBN, number, keywords and URL (empty ones left out),
        plus ``file_path`` (``null`` when the entry names no file),
        ``file_exists`` and ``is_pdf``, both checked when the call is made.

    Raises:
        ToolError: The server has no personal library, ``query`` holds no
            words, or the library's BibTeX file cannot be read.
    """
    library = service.library
    if library is None:
        raise ToolError(
            f"This server has no personal library, so nothing matches {query!r}. "
            "Use search_papers to find the paper instead.",
            log_level=logging.INFO,
        )
    terms = [_fold(term) for term in query.split()]
    if not terms:
        raise ToolError(
            f"query {query!r} holds no words. Call search_library again with a "
            "citekey, or with words from an entry's title, author names or year.",
            log_level=logging.INFO,
        )
    index = await asyncio.to_thread(library.index)
    if index.load_failed:
        # The loader logged why at WARNING when it read the file; nothing in
        # the bibliography is a server fault the operator is paged for.
        raise ToolError(
            "This server's personal library cannot be read right now; the "
            "request was fine. Tell the user the library needs fixing, and use "
            "search_papers meanwhile.",
            log_level=logging.WARNING,
        )
    matched_by, matches = await asyncio.to_thread(_match, index, query, terms)
    shown = matches[: max(1, min(limit, _MAX_LIMIT))]
    logger.debug(
        "library_search matched_by=%s total=%d shown=%d",
        matched_by,
        len(matches),
        len(shown),
    )
    return {
        "matched_by": matched_by,
        "total": len(matches),
        "entries": list(await asyncio.gather(*(_describe(e) for e in shown))),
    }


def _fold(text: str) -> str:
    """Return *text* case-folded and without accents, for matching.

    Args:
        text: A query word or an entry's display text.

    Returns:
        The folded text: ``Müller`` and ``MULLER`` both become ``muller``.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def _match(
    index: LibraryIndex, query: str, terms: list[str]
) -> tuple[str, list[LibraryEntry]]:
    """Return the entries *query* finds: its citekey, else every term match.

    Args:
        index: The library snapshot.
        query: The query as the caller sent it.
        terms: Its words, folded with :func:`_fold`.

    Returns:
        ``("citekey", [entry])`` when *query* is an entry's citekey; otherwise
        ``("terms", matches)``, the entries whose title, authors and year hold
        every term, in file order.
    """
    entry = index.get(query)
    if entry is not None:
        return "citekey", [entry]
    return "terms", [e for e in index if _holds_every(e, terms)]


def _holds_every(entry: LibraryEntry, terms: list[str]) -> bool:
    """Return whether *entry*'s title, authors and year hold every term.

    Args:
        entry: A library entry.
        terms: Folded query words.

    Returns:
        True when each term is a substring of the folded text.
    """
    text = _fold(" ".join([entry.title or "", *entry.authors, entry.year or ""]))
    return all(term in text for term in terms)


async def _describe(entry: LibraryEntry) -> dict[str, Any]:
    """Return one result: the entry's fields and its document as it is now.

    The snapshot's flags record the document as it was when the ``.bib`` was
    read, so the document is checked again; a document added, removed or
    replaced since is reported as it is.

    Args:
        entry: A matched entry.

    Returns:
        The entry's fields, its keywords, ``file_path``, ``file_exists`` and
        ``is_pdf``.
    """
    file_exists = is_pdf = False
    if entry.file_path is not None:
        problem = await asyncio.to_thread(document_problem, entry.file_path)
        file_exists, is_pdf = _STATE_BY_PROBLEM[problem]
    result = entry_fields(entry)
    if entry.keywords:
        result["keywords"] = list(entry.keywords)
    result["file_path"] = str(entry.file_path) if entry.file_path else None
    result["file_exists"] = file_exists
    result["is_pdf"] = is_pdf
    return result


# The reference page this tool is listed on (scripts/gen_reference.py).
_GROUP = "group:personal-library"


def register_library_tools(mcp: FastMCP) -> None:
    """Register the personal-library tool on *mcp*.

    ``search_library`` reads only the library and a KiB of each document it
    returns, so it is registered directly, not through the jobs layer. It
    writes nothing, so read-only mode keeps it.

    Args:
        mcp: FastMCP application instance.
    """
    mcp.tool(
        tags={_GROUP},
        annotations={
            "title": "Search Personal Library",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    )(tool_boundary(search_library))
