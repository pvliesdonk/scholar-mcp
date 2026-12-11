"""Resolve a patent's non-patent literature references to papers and books.

``get_patent``'s citations section caches only the raw EPO citations; this
pipeline reruns on every call, so it reflects the current paper and book
indexes. The steps and their reasons are in
``docs/design/patent-npl-resolution.md``.
"""

from __future__ import annotations

import asyncio as _asyncio
import logging
from typing import TYPE_CHECKING, Any

from ._cache import checked_isbn13
from ._chapter_parent import attach_parent_book, parent_book_isbn
from ._chapter_parser import hint_to_dict, parse_chapter_hint
from ._epo_xml import extract_doi
from ._npl_titles import attach_title_candidates, extract_arxiv_id
from ._rate_limiter import RateLimitedError, S2RetryDeadlineExceeded

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from ._providers import Answered, RouteResult
    from ._record_types import BookRecord

    # Looks a book up by ISBN; None when no record is found.
    BookResolver = Callable[[str], Awaitable[BookRecord | None]]
    # Resolves paper identifiers along the batch lookup route.
    PaperLookup = Callable[[list[str]], Awaitable[list[RouteResult]]]
    # Looks a title up along the known-item route.
    TitleMatcher = Callable[[str], Awaitable[RouteResult]]

logger = logging.getLogger(__name__)


def _npl_paper_id(raw: str, doi: str | None) -> str | None:
    """Return the paper identifier an NPL reference names, if any.

    An arXiv identifier wins over an arXiv DataCite DOI (``10.48550/arXiv.…``),
    which S2 resolves less reliably than the arXiv ID itself; any other DOI
    wins over an arXiv identifier (#59).

    Args:
        raw: Raw citation string.
        doi: The DOI extracted from it, or ``None``.

    Returns:
        ``DOI:…`` or ``ARXIV:…``, or ``None``.
    """
    arxiv = extract_arxiv_id(raw, doi)
    if doi and not (arxiv and doi.lower().startswith("10.48550/")):
        return f"DOI:{doi}"
    return f"ARXIV:{arxiv}" if arxiv else None


def _attach_npl_chapter_info(entry: dict[str, Any], raw: str) -> None:
    """Attach ``chapter_info`` to an NPL *entry* when hints are found.

    Parses the raw citation string for chapter-level hints and, if any
    are present, adds a ``chapter_info`` dict with ``citation_source``
    set to ``"parsed"``.

    Args:
        entry: Mutable NPL entry dict to enrich in-place.
        raw: Raw citation string from the patent NPL reference.
    """
    hint = parse_chapter_hint(raw)
    if not hint.has_chapter_info:
        return
    entry["chapter_info"] = hint_to_dict(hint)


async def _resolve_identified(
    npl_refs: Sequence[dict[str, Any]], lookup_papers: PaperLookup, patent_id: str
) -> dict[int, Answered | None]:
    """Resolve the references that name a DOI or arXiv ID, as one batch lookup.

    The identifiers go along the ``paper.lookup.batch`` route, so OpenAlex
    answers what Semantic Scholar cannot answer now, as in ``batch_resolve``
    (#997). A throttle or an exhausted retry deadline propagates, so the tool
    can defer; any other failure is logged and leaves every reference
    unresolved.

    Args:
        npl_refs: The raw NPL references, each with ``raw``.
        lookup_papers: Resolves paper identifiers along the batch lookup
            route, one route result per identifier.
        patent_id: Patent the references are cited by, for the log.

    Returns:
        Reference position to the answer (``None`` where no source had the
        paper), for the references that named an identifier.
    """
    # The DOI is read from the raw text again rather than from the parsed
    # ``doi``: citations cached before #482 stored None for the doi.org and
    # "DOI 10." forms.
    positions: list[int] = []
    ids: list[str] = []
    for i, npl in enumerate(npl_refs):
        paper_id = _npl_paper_id(npl["raw"], extract_doi(npl["raw"]))
        if paper_id:
            positions.append(i)
            ids.append(paper_id)
    if not ids:
        return {}
    try:
        routes = await lookup_papers(ids)
    except (RateLimitedError, S2RetryDeadlineExceeded):
        raise
    except Exception:
        logger.warning("npl_resolution_failed patent=%s", patent_id)
        return dict.fromkeys(positions)
    return {i: route.answered for i, route in zip(positions, routes, strict=True)}


def _npl_entry(raw: str, doi: str | None, answer: Answered | None) -> dict[str, Any]:
    """Build one NPL entry from what the identifier lookup found.

    Args:
        raw: Raw citation string.
        doi: The DOI in it, kept when no paper was found for it.
        answer: The source's answer for the paper, or ``None``.

    Returns:
        ``{"raw", "paper", "source", "confidence": "high"}`` for a resolved
        paper, else ``{"raw", ["doi",] "confidence": None}``, with
        ``chapter_info`` when the text names a chapter.
    """
    entry: dict[str, Any] = {"raw": raw}
    if answer is not None:
        entry["paper"] = answer.record
        entry["source"] = answer.provider
        entry["confidence"] = "high"
    else:
        if doi:
            entry["doi"] = doi
        entry["confidence"] = None
    _attach_npl_chapter_info(entry, raw)
    return entry


async def _lookup_npl_book(
    resolve_book: BookResolver, isbn: str, patent_id: str
) -> BookRecord | None:
    """Resolve one cited book, treating any failure as not found.

    Book resolution is best-effort, like the DOI lookup: a failing Open
    Library leaves the reference with its ISBN rather than failing the call.

    Args:
        resolve_book: ISBN lookup.
        isbn: Validated ISBN-13.
        patent_id: Patent the reference is cited by, for the log.

    Returns:
        The book record, or ``None``.
    """
    try:
        return await resolve_book(isbn)
    except Exception:
        logger.warning(
            "npl_book_resolution_failed patent=%s isbn=%s",
            patent_id,
            isbn,
            exc_info=True,
        )
        return None


async def _attach_npl_books(
    entries: list[dict[str, Any]], resolve_book: BookResolver, patent_id: str
) -> None:
    """Attach the cited book to NPL references that carry a valid ISBN (#70).

    Only references no paper was found for are tried. A found book is added
    as ``book`` with ``confidence: "high"``; otherwise the reference keeps
    its validated ``isbn`` so a caller can look it up elsewhere.

    Args:
        entries: Resolved NPL entries, changed in place.
        resolve_book: ISBN lookup.
        patent_id: Patent the references are cited by, for the log.
    """
    pending: list[tuple[dict[str, Any], str]] = []
    for entry in entries:
        isbn = checked_isbn13((entry.get("chapter_info") or {}).get("isbn") or "")
        if isbn is not None and "paper" not in entry:
            pending.append((entry, isbn))
    books = await _asyncio.gather(
        *(_lookup_npl_book(resolve_book, isbn, patent_id) for _, isbn in pending)
    )
    for (entry, isbn), book in zip(pending, books, strict=True):
        if book is None:
            entry["isbn"] = isbn
        else:
            entry["book"] = book
            entry["confidence"] = "high"


async def _attach_npl_parent_books(
    entries: list[dict[str, Any]], resolve_book: BookResolver
) -> None:
    """Attach the containing volume to resolved papers cited as a part (#64).

    Only references a paper was found for are tried: for the others the
    book found by :func:`_attach_npl_books` already is the containing book,
    at the entry's ``book``, and is not repeated inside ``chapter_info``.

    Args:
        entries: Resolved NPL entries, changed in place.
        resolve_book: ISBN lookup.
    """
    await _asyncio.gather(
        *(
            attach_parent_book(entry["chapter_info"], resolve_book)
            for entry in entries
            if "paper" in entry
            and "chapter_info" in entry
            and not _doi_is_the_books(entry["raw"], entry["chapter_info"])
        )
    )


def _doi_is_the_books(raw: str, chapter_info: dict[str, Any]) -> bool:
    """Say whether the citation's DOI is the book's own, ending in its ISBN.

    A book DOI such as ``10.1201/9781420010749`` resolves to the book
    itself, so its ISBN names no parent. A chapter DOI carries the ISBN with
    a suffix (``10.1007/978-3-540-52155-6_1``), and that ISBN is the parent's.

    Args:
        raw: Raw citation string.
        chapter_info: The reference's parsed ``chapter_info``.

    Returns:
        True when the DOI ends in the ISBN the parent would be looked up by.
    """
    isbn = parent_book_isbn(chapter_info)
    doi = extract_doi(raw)
    return bool(isbn and doi and doi.replace("-", "").endswith(isbn))


async def resolve_npl_refs(
    npl_refs: Sequence[dict[str, Any]],
    *,
    lookup_papers: PaperLookup | None,
    resolve_book: BookResolver | None,
    patent_id: str,
    match_title: TitleMatcher | None = None,
) -> list[dict[str, Any]]:
    """Resolve a patent's NPL references, each on a best-effort basis.

    In order: a DOI or arXiv ID to a paper from the first source on the
    batch lookup route that has it, an ISBN to a
    book (or, for a paper cited as part of a volume, to that volume as
    ``chapter_info.parent_book``), then an unconfirmed title-match candidate
    for what is left, from the first source on the known-item route that
    answers.

    Args:
        npl_refs: The raw NPL references from EPO, each with ``raw``.
        lookup_papers: Resolves paper identifiers along the batch lookup
            route; without it no paper is looked up.
        resolve_book: ISBN lookup; without it no book is looked up.
        patent_id: Patent the references are cited by, for the logs.
        match_title: Looks a title up along the known-item route; without
            it, no title is matched.

    Returns:
        One entry per reference, in order.
    """
    papers: dict[int, Answered | None] = {}
    if lookup_papers is not None and npl_refs:
        papers = await _resolve_identified(npl_refs, lookup_papers, patent_id)
    entries = [
        _npl_entry(
            npl["raw"],
            extract_doi(npl["raw"]) if lookup_papers is not None else None,
            papers.get(i),
        )
        for i, npl in enumerate(npl_refs)
    ]
    if resolve_book is not None:
        await _attach_npl_books(entries, resolve_book, patent_id)
        await _attach_npl_parent_books(entries, resolve_book)
    if match_title is not None:
        await attach_title_candidates(entries, match_title, patent_id)
    return entries
