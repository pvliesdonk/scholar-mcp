"""Book enrichment and caching helpers for the book tools and paper pipeline."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ._cache import normalize_isbn
from ._openlibrary_client import normalize_book
from ._rate_limiter import RateLimitedError
from ._record_types import BookRecord
from .domain import Service

logger = logging.getLogger(__name__)


async def _resolve_author_keys(author_keys: list[str], service: Service) -> list[str]:
    """Resolve Open Library author keys to author names.

    Args:
        author_keys: List of Open Library author keys (e.g. ``/authors/OL239963A``).
        service: Domain service with openlibrary client.

    Returns:
        List of resolved author name strings.
    """
    # Strip path prefix — get_author expects short IDs like "OL239963A"
    ids = [k.rsplit("/", 1)[-1] for k in author_keys]
    results = await asyncio.gather(
        *(service.openlibrary.get_author(aid) for aid in ids)
    )
    return [a["name"] for a in results if a and a.get("name")]


def _extract_author_keys(work: dict[str, Any]) -> list[str]:
    """Extract author keys from a work record.

    Args:
        work: Open Library work dict.

    Returns:
        List of author key strings.
    """
    keys: list[str] = []
    for entry in work.get("authors") or []:
        if isinstance(entry, dict):
            author = entry.get("author")
            if isinstance(author, dict) and author.get("key"):
                keys.append(author["key"])
    return keys


async def fill_authors_from_cache(book: BookRecord, service: Service) -> None:
    """Fill *book*'s authors from the cached work record, without any network.

    The work record is the richer of the two book rows: ``_resolve_work``
    resolves author names properly, while the edition-based paths start from
    ``normalize_book(..., source="edition")``, which cannot carry names at all
    and leaves ``authors`` empty for enrichment to fill.

    This is the whole fix for ``batch_resolve``, which resolves its ISBNs
    concurrently: enriching there over the network would fan out one work
    fetch per ISBN against a rate-limited API, which is the leading candidate
    for what emptied the authors to begin with (#403).

    Args:
        book: Book record to fill in-place.
        service: Domain service with the cache.
    """
    if book.get("authors"):
        return
    work_id = book.get("openlibrary_work_id")
    if not work_id:
        return
    cached = await service.cache.get_book_by_work(work_id)
    if cached and cached.get("authors"):
        book["authors"] = list(cached["authors"])


async def cache_book_record(
    book: BookRecord, service: Service, *, isbn: str | None = None
) -> None:
    """Cache *book* under its ISBN and work ID, without losing known authors.

    ``set_book_by_work`` is INSERT OR REPLACE, so a resolver whose enrichment
    came back empty used to overwrite a work row whose authors ``_resolve_work``
    had already resolved. The work row is therefore only written when this
    record has authors of its own, or when nothing fresh is cached for that
    work yet (#403), the latter in a single statement so concurrent writes
    cannot interleave (#451). The ISBN row is always written: it is this
    call's own answer.

    ``_resolve_work`` deliberately does not go through here. It is the
    authority on authors, so it writes both rows directly.

    Args:
        book: Record to cache.
        service: Domain service with the cache.
        isbn: ISBN-13 to key the ISBN row on, when the caller has one.
    """
    if isbn:
        await service.cache.set_book_by_isbn(isbn, book)
    work_id = book.get("openlibrary_work_id")
    if not work_id:
        return
    if book.get("authors"):
        await service.cache.set_book_by_work(work_id, book)
        return
    # Written only when no fresh row exists, in one statement, so a concurrent
    # write of the same work with authors cannot be overwritten between a
    # read and a write (#451). A stale row counts as absent, as it does for
    # get_book_by_work: stale is stale, and the record re-fetches once.
    await service.cache.set_book_by_work_if_absent(work_id, book)


async def enrich_authors_from_work(book: BookRecord, service: Service) -> bool:
    """Enrich book in-place with authors from its work record.

    Best-effort: a failed lookup is logged and leaves the authors as they
    were. The return value tells the caller whether the record's authors are
    an answer it may cache, or empty only because Open Library did not
    answer (#838).

    Args:
        book: Book record to enrich in-place.
        service: Domain service with openlibrary client.

    Returns:
        ``False`` when Open Library failed to answer the work or an author
        lookup, ``True`` otherwise.
    """
    if book.get("authors"):
        return True
    work_id = book.get("openlibrary_work_id")
    if not work_id:
        return True
    # The answer is often already cached: a concurrent lookup for the same work
    # may have resolved it, and asking the cache first costs nothing (#403).
    await fill_authors_from_cache(book, service)
    if book.get("authors"):
        return True
    try:
        work = await service.openlibrary.get_work(work_id)
        if work is None:
            return True
        author_keys = _extract_author_keys(work)
        if author_keys:
            names = await _resolve_author_keys(author_keys, service)
            if names:
                book["authors"] = names
    except Exception:
        logger.debug("author_enrichment_failed work_id=%s", work_id, exc_info=True)
        return False
    return True


def _needs_book_enrichment(paper: dict[str, Any]) -> bool:
    """Check whether a paper should be enriched with book metadata.

    Args:
        paper: S2 paper dict.

    Returns:
        True if the paper has an ISBN in externalIds.
    """
    ext = paper.get("externalIds") or {}
    return bool(ext.get("ISBN"))


def _extract_isbn(paper: dict[str, Any]) -> str | None:
    """Extract and normalize ISBN from a paper's externalIds.

    Args:
        paper: S2 paper dict.

    Returns:
        Normalized ISBN-13, or None.
    """
    ext = paper.get("externalIds") or {}
    isbn = ext.get("ISBN")
    if isbn:
        return normalize_isbn(isbn)
    return None


async def _complete_cached_authors(
    book: BookRecord, isbn: str, service: Service
) -> None:
    """Fill a cached ISBN row's missing authors, and re-cache it if they arrive.

    A fan-out lookup caches an ISBN row without authors when no work row was
    cached yet (#403); a single lookup that later hits that row asks the work
    once rather than serve the gap for the row's TTL (#838).

    Args:
        book: The cached record, enriched in place.
        isbn: ISBN-13 the row is keyed on.
        service: Domain service with the cache and Open Library client.
    """
    await enrich_authors_from_work(book, service)
    if book.get("authors"):
        await cache_book_record(book, service, isbn=isbn)


async def resolve_book_by_isbn(
    isbn: str,
    service: Service,
    *,
    fetch_authors: bool = False,
    enrich: bool = False,
) -> BookRecord | None:
    """Look a book up by ISBN: the cache first, then Open Library.

    The one ISBN lookup every caller shares (#706). Callers that fan out over
    many ISBNs at once leave ``fetch_authors`` off: they make one Open Library
    request per ISBN, take authors from the cached work record only (#403),
    and write only the ISBN row, since an edition-derived record would be a
    thin answer for ``get_book(work_id)`` to serve for that row's 30-day TTL.
    A single lookup turns ``fetch_authors`` on to fetch the work's authors and
    cache through :func:`cache_book_record`.

    Args:
        isbn: ISBN-10 or ISBN-13.
        service: Domain service with the cache and Open Library client.
        fetch_authors: Fetch authors from the work record when the cache has
            none, and cache the work row too. When Open Library fails that
            lookup, the record is returned uncached; a cached row without
            authors is completed the same way.
        enrich: Run book enrichment before caching, so the cached record
            carries it (``get_book``).

    Returns:
        The book record, or ``None`` when Open Library has no edition.
    """
    isbn = normalize_isbn(isbn)
    cached = await service.cache.get_book_by_isbn(isbn)
    if cached is not None:
        if fetch_authors and not cached.get("authors"):
            await _complete_cached_authors(cached, isbn, service)
        return cached
    edition = await service.openlibrary.get_by_isbn(isbn)
    if edition is None:
        return None
    book: BookRecord = normalize_book(edition, source="edition")
    authors_answered = True
    if not fetch_authors:
        await fill_authors_from_cache(book, service)
    else:
        authors_answered = await enrich_authors_from_work(book, service)
    if enrich:
        await service.enrichment.enrich([book], service, tags=frozenset({"books"}))
    if not authors_answered:
        # Authors missing only because Open Library did not answer: caching
        # them would serve the gap for the row's TTL (#838).
        return book
    if fetch_authors:
        await cache_book_record(book, service, isbn=isbn)
    else:
        await service.cache.set_book_by_isbn(isbn, book)
    return book


async def _enrich_one(paper: dict[str, Any], service: Service) -> None:
    """Enrich a single paper dict in-place with book metadata.

    Args:
        paper: S2 paper dict (mutated in-place).
        service: Domain service for API/cache access.
    """
    isbn = _extract_isbn(paper)
    if isbn is None:
        return

    try:
        book = await resolve_book_by_isbn(isbn, service, fetch_authors=True)
        if book is not None:
            paper["book_metadata"] = _to_enrichment_dict(book)
    except RateLimitedError:
        raise
    except Exception:
        logger.debug(
            "book_enrich_failed paper=%s isbn=%s",
            paper.get("paperId"),
            isbn,
            exc_info=True,
        )


def _to_enrichment_dict(book: BookRecord) -> dict[str, Any]:
    """Extract the enrichment-relevant subset from a full book record.

    Args:
        book: Normalized book record dict.

    Returns:
        Dict with book metadata fields for paper enrichment.
    """
    return {
        "publisher": book.get("publisher"),
        "edition": book.get("edition"),
        "isbn_13": book.get("isbn_13"),
        "cover_url": book.get("cover_url"),
        "openlibrary_work_id": book.get("openlibrary_work_id"),
        "description": book.get("description"),
        "subjects": book.get("subjects") or [],
        "page_count": book.get("page_count"),
        "authors": book.get("authors") or [],
    }


async def enrich_books(
    papers: list[dict[str, Any]],
    service: Service,
    *,
    concurrency: int = 5,
) -> None:
    """Enrich paper dicts in-place with book metadata from Open Library.

    Only papers with an ISBN in ``externalIds`` are enriched. Failures
    are logged and silently skipped.

    Args:
        papers: List of S2 paper dicts (mutated in-place).
        service: Domain service for API/cache access.
        concurrency: Max parallel Open Library requests.
    """
    candidates = [p for p in papers if _needs_book_enrichment(p)]
    if not candidates:
        return

    sem = asyncio.Semaphore(concurrency)

    async def _bounded(paper: dict[str, Any]) -> None:
        async with sem:
            await _enrich_one(paper, service)

    await asyncio.gather(*(_bounded(p) for p in candidates))
