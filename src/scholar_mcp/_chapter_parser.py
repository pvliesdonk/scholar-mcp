"""Chapter citation string parser.

Extracts chapter-level hints (chapter number, page range, parent book
title, ISBN) from free-form academic citation strings using heuristic
regex patterns.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from ._cache import checked_isbn13

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Compiled regex patterns
# ---------------------------------------------------------------------------

# Chapter number: "Chapter 3", "Ch. 12", "Chap. 5"; German "Kap. 1",
# "Kapitel 1" (case-insensitive)
_RE_CHAPTER = re.compile(
    r"\b(?:chapter|chap\.|ch\.|kapitel|kap\.)\s+(\d+)\b",
    re.IGNORECASE,
)

# Page range: "pp. 45-67", "p. 123", "pages 100-150"; German "S. 1-44",
# "Seite 5", "Seiten 10-12". "S." also follows journal citations; those pages
# are kept exactly as "pp." pages are (#743).
# Dashes: hyphen (-), en-dash (U+2013), em-dash (U+2014)
_DASH = r"[-\u2013\u2014]"
_RE_PAGES = re.compile(
    r"\b(?:pp?\.|pages?|s\.|seiten?)\s+(\d+)(?:\s*" + _DASH + r"\s*(\d+))?",
    re.IGNORECASE,
)

# Proceedings give dates in either order. Require a month and year so
# numbers and ranges within a title do not end it.
_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_DAYS = rf"\d{{1,2}}(?:\s*{_DASH}\s*\d{{1,2}})?"
_DATE = rf"(?:{_DAYS}\s+{_MONTH}\s+|{_MONTH}\s+{_DAYS},\s*)\d{{4}}\b"

# Parent title: stop at publication metadata or chapter/page markers.
_RE_PARENT = re.compile(
    rf"\bIn:\s+(.+?)(?=,\s*(?:\d{{4}}|ISBN\b|vol\.\s*\d+(?=,\s*\d{{4}}\b)|(?P<date>{_DATE}))"
    r"|\.\s+(?:\d+(?:st|nd|rd|th)\s+ed|\d+\.\s*aufl|(?:kap|ch|chap|s|pp?)\.\s+\d)"
    r"|$)",
    re.IGNORECASE,
)

# A venue can precede the date. Only trim city and country (optionally
# a region) after an event name, not arbitrary comma-separated subtitles.
_RE_VENUE = re.compile(
    r"\b(?i:conference|symposium|meeting|workshop|congress)"
    r"(?P<venue>(?:,\s*[A-Z][^\W\d_]*(?:[ -][A-Z][^\W\d_]*){0,3}){2,3})$"
)

# ISBN-13: starts with 97[89], 13 digits, optional hyphens/spaces between groups
_RE_ISBN13 = re.compile(
    r"\b97[89](?:[-\s]?\d){10}\b",
)

# ISBN-10: 10 chars where first 9 are digits and last is digit or X,
# with optional hyphens/spaces between groups.
# The lookahead refuses an ISBN-13's 978/979 start; the lookbehinds refuse a
# start inside a longer digit group, so the tail of an ISBN-13 that failed its
# check ("978-0-...") is not retried as an ISBN-10 (#737).
_RE_ISBN10 = re.compile(
    r"(?<!\d)(?<!\d[-\s])(?!97[89])\d(?:[-\s]?\d){8}[-\s]?[\dXx](?!\d)",
)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _clean_isbn(raw: str) -> str:
    """Strip hyphens and spaces from an ISBN string.

    Args:
        raw: Raw ISBN string possibly containing hyphens or spaces.

    Returns:
        ISBN digits (and optional trailing X) with no separators.
    """
    return re.sub(r"[-\s]", "", raw).upper()


def _first_valid_isbn(citation: str) -> str | None:
    """Return the first ISBN in *citation* whose check digit is valid.

    A digit run of ISBN length is only a candidate: page ranges and URL
    ids have the same shape (#737), so each candidate must pass
    :func:`~scholar_mcp._cache.checked_isbn13`. ISBN-13 candidates are
    preferred over ISBN-10 ones.

    Args:
        citation: Raw citation string.

    Returns:
        The cleaned ISBN (hyphens and spaces removed, in the length the
        text gives it), or ``None`` when no candidate is a valid ISBN.
    """
    for pattern in (_RE_ISBN13, _RE_ISBN10):
        for m in pattern.finditer(citation):
            candidate = _clean_isbn(m.group())
            if checked_isbn13(candidate) is not None:
                return candidate
    return None


@dataclass
class ChapterHint:
    """Structured hints extracted from a chapter citation string.

    All fields default to ``None`` when not found in the citation.

    Attributes:
        chapter_number: Numeric chapter identifier when present.
        page_start: First page of the cited chapter or passage.
        page_end: Last page of the cited chapter or passage, or ``None``
            when only a single page was given.
        parent_title: Title of the containing book extracted from an
            ``In: {title}`` clause.
        isbn: Cleaned ISBN (hyphens/spaces removed) of the containing
            work, or ``None`` when not found.
    """

    chapter_number: int | None = None
    page_start: int | None = None
    page_end: int | None = None
    parent_title: str | None = None
    isbn: str | None = None

    @property
    def has_chapter_info(self) -> bool:
        """Return True if any primary chapter discriminator is present.

        Returns:
            ``True`` when at least one of *chapter_number*, *page_start*,
            or *isbn* is not ``None``; ``False`` otherwise.
        """
        return any(
            v is not None for v in (self.chapter_number, self.page_start, self.isbn)
        )


def parse_chapter_hint(citation: str) -> ChapterHint:
    """Extract chapter-level hints from a free-form citation string.

    Uses heuristic regex patterns to detect chapter numbers, page
    ranges, parent book titles, and ISBNs embedded in academic
    citation text.  Returns a :class:`ChapterHint` with any matched
    fields populated; unmatched fields remain ``None``.

    Args:
        citation: Raw citation string, e.g.
            ``"Goodfellow et al., Deep Learning, Ch. 3, pp. 45-67,
            ISBN 978-0-262-03561-3"``.

    Returns:
        :class:`ChapterHint` populated with any values found.
    """
    hint = ChapterHint()

    # Chapter number
    m = _RE_CHAPTER.search(citation)
    if m:
        hint.chapter_number = int(m.group(1))
        logger.debug("parse_chapter_hint chapter_number=%s", hint.chapter_number)

    # Page range
    m = _RE_PAGES.search(citation)
    if m:
        hint.page_start = int(m.group(1))
        hint.page_end = int(m.group(2)) if m.group(2) else None
        logger.debug(
            "parse_chapter_hint page_start=%s page_end=%s",
            hint.page_start,
            hint.page_end,
        )

    # Parent book title
    m = _RE_PARENT.search(citation)
    if m:
        title = m.group(1).strip()
        if m["date"] and (venue := _RE_VENUE.search(title)):
            title = title[: venue.start("venue")]
        hint.parent_title = title
        logger.debug("parse_chapter_hint parent_title=%s", hint.parent_title)

    # ISBN — prefer ISBN-13 over ISBN-10; a failed check digit is no ISBN
    hint.isbn = _first_valid_isbn(citation)
    if hint.isbn is not None:
        logger.debug(
            "parse_chapter_hint isbn=%s isbn_digits=%d", hint.isbn, len(hint.isbn)
        )

    return hint


def hint_to_dict(hint: ChapterHint) -> dict[str, Any]:
    """Convert a ChapterHint to a chapter_info dict for JSON output.

    Args:
        hint: Parsed chapter hint.

    Returns:
        Dict with populated fields and ``citation_source`` set to ``"parsed"``.
    """
    info: dict[str, Any] = {"citation_source": "parsed"}
    if hint.chapter_number is not None:
        info["chapter_number"] = hint.chapter_number
    if hint.page_start is not None:
        info["page_start"] = hint.page_start
    if hint.page_end is not None:
        info["page_end"] = hint.page_end
    if hint.parent_title is not None:
        info["parent_title"] = hint.parent_title
    if hint.isbn is not None:
        info["isbn"] = hint.isbn
    return info
