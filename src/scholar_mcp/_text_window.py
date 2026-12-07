"""Bound large text fields for MCP responses, and find strings in them."""

from __future__ import annotations

import logging
from typing import Any

from fastmcp.exceptions import ToolError

from ._text_find import FindMatch, find_in_text, normalise_needle

DEFAULT_MAX_TEXT_CHARS = 20_000
"""Default and largest bounded page returned from a document tool."""

MAX_FIND_MATCHES = 20
"""Most matches a response lists under ``find_matches``."""

_FIND_CONTEXT_CHARS = 100
"""Characters of original text shown on each side of a match."""

_FIND_LEAD_CHARS = 200
"""Most characters a page shows before the first match."""


def require_find(find: str | None, tool: str) -> None:
    """Refuse a ``find`` that holds nothing to search for.

    Tools call this before fetching or converting anything, so a caller
    error never costs a conversion.

    Args:
        find: The tool's ``find`` argument; ``None`` means no search.
        tool: Name of the calling tool, for the error text.

    Raises:
        ToolError: *find* is empty or holds only whitespace and soft hyphens.
    """
    if find is not None and not normalise_needle(find):
        raise ToolError(
            f"find {find!r} holds no text to search for. Call {tool} again "
            "with find set to a word or phrase from the document, or without "
            "find to read the page unsearched.",
            log_level=logging.INFO,
        )


def _match_payload(text: str, field: str, match: FindMatch) -> dict[str, Any]:
    """Describe one match for a response.

    Args:
        text: The complete text the match is in.
        field: Name of the response field holding that text.
        match: The match.

    Returns:
        ``field``, ``offset``, ``end``, ``exact`` and ``context``: the match
        with up to 100 characters of original text on each side.
    """
    return {
        "field": field,
        "offset": match.offset,
        "end": match.end,
        "exact": match.exact,
        "context": text[
            max(match.offset - _FIND_CONTEXT_CHARS, 0) : match.end + _FIND_CONTEXT_CHARS
        ],
    }


def _page_limit(max_chars: int | None) -> int | None:
    """Return the page size a request gets, or ``None`` for the whole tail.

    Args:
        max_chars: Requested page size, or ``None`` for the complete tail.

    Returns:
        *max_chars* clamped to between 1 and the server's page size.
    """
    if max_chars is None:
        return None
    return max(1, min(max_chars, DEFAULT_MAX_TEXT_CHARS))


def _page_start(offset: int, first_match: int, limit: int | None) -> int:
    """Return where a page starts so it shows the first match.

    The page starts up to 200 characters before the match, never before
    *offset*, and never so far before it that a small page misses it.

    Args:
        offset: The requested page start.
        first_match: Offset of the first match at or after *offset*.
        limit: The page size, or ``None`` for the whole tail.

    Returns:
        The page's starting offset.
    """
    lead = _FIND_LEAD_CHARS if limit is None else min(_FIND_LEAD_CHARS, limit // 2)
    return max(offset, first_match - lead)


def page_text(
    result: dict[str, Any],
    field: str,
    *,
    text_offset: int,
    max_chars: int | None,
    find: str | None = None,
) -> dict[str, Any]:
    """Return one page of a text field plus navigation metadata.

    A ``None`` limit explicitly preserves the complete-response behavior for
    clients that can accept it. Integer limits are clamped to the server's
    safe page size, and negative offsets start at the beginning.

    With *find*, the field is searched from *text_offset* on, and the page
    starts shortly before the first match, if there is one.

    Args:
        result: Tool result that may contain a text field.
        field: Name of the text field to page.
        text_offset: Character offset at which the page starts.
        max_chars: Requested page size, or ``None`` for the complete tail.
        find: String to search the field for, or ``None`` for no search.

    Returns:
        A copy containing the requested text page and pagination metadata,
        plus ``find_total`` and ``find_matches`` when *find* is given, or
        the original mapping when *field* is absent or is not text.
    """
    text = result.get(field)
    if not isinstance(text, str):
        return result

    total = len(text)
    offset = min(max(text_offset, 0), total)
    limit = _page_limit(max_chars)
    matches = [] if find is None else find_in_text(text, find, start=offset)
    if matches:
        offset = _page_start(offset, matches[0].offset, limit)
    end = total if limit is None else min(offset + limit, total)

    paged = {
        **result,
        field: text[offset:end],
        "text_offset": offset,
        "text_returned_chars": end - offset,
        "text_total_chars": total,
        "text_truncated": offset > 0 or end < total,
    }
    if end < total:
        paged["next_offset"] = end
    if find is not None:
        paged["find_total"] = len(matches)
        paged["find_matches"] = [
            _match_payload(text, field, match) for match in matches[:MAX_FIND_MATCHES]
        ]
    return paged


def find_in_whole_field(
    result: dict[str, Any], field: str, find: str | None
) -> dict[str, Any]:
    """Add the matches in a field that is returned whole, not paged.

    Its matches follow any already listed, the list stays capped at 20, and
    ``find_total`` counts both. The whole field is searched on every call,
    whatever the paged field's offset.

    Args:
        result: Tool result, possibly already paged with ``find``.
        field: Name of the unpaged text field to search.
        find: String to search for, or ``None`` for no search.

    Returns:
        A copy with the field's matches added, or *result* itself when
        *find* is ``None`` or the field is absent or is not text.
    """
    text = result.get(field)
    if find is None or not isinstance(text, str):
        return result
    matches = find_in_text(text, find)
    listed = [
        *result.get("find_matches", []),
        *(_match_payload(text, field, match) for match in matches[:MAX_FIND_MATCHES]),
    ]
    return {
        **result,
        "find_total": result.get("find_total", 0) + len(matches),
        "find_matches": listed[:MAX_FIND_MATCHES],
    }
