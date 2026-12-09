"""Book search and lookup MCP tools."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING, Any

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends
from fastmcp_pvl_core import register_long_running_tool, tool_boundary

from ._book_enrichment import (
    cache_book_record,
    enrich_authors_from_work,
    resolve_book_by_isbn,
)
from ._cache import normalize_isbn
from ._library_copies import mark_record
from ._openlibrary_client import (
    OpenLibraryUnavailableError,
    normalize_book,
    normalize_subject,
    normalize_subject_work,
    openlibrary_unavailable_payload,
)
from ._record_types import BookRecord
from ._server_deps import get_service
from .domain import Service

if TYPE_CHECKING:
    from fastmcp_pvl_core import Jobs

logger = logging.getLogger(__name__)

# Patterns for detecting identifier types.
_OL_WORK_RE = re.compile(r"^OL\d+W$")
_OL_EDITION_RE = re.compile(r"^OL\d+M$")


async def search_books(
    query: str | None = None,
    title: str | None = None,
    author: str | None = None,
    limit: int = 10,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Search for books by title, author, or free text.

    Uses Open Library. Prefer ``title`` and ``author`` over ``query``:
    they use dedicated indexes and return far better results.

    Open Library is politeness-rate-limited, so a busy moment may answer
    with a job handle to poll using ``get_job_result`` instead of the
    results themselves.

    Examples:
        search_books(title="Planning Office Space", author="Francis Duffy")
        search_books(title="Design Patterns")
        search_books(author="Knuth")
        search_books(query="machine learning textbook")  # fallback

    Args:
        query: Free-text fallback. Use ``title``/``author`` when known.
        title: Book title or partial title (recommended).
        author: Author name (recommended).
        limit: Maximum results to return (max 50).

    Returns:
        ``{"books": [...]}``: records with title, authors, publisher,
        year, ISBNs, Open Library IDs, cover URL, and subjects; or
        ``{"error": "upstream_error", "retryable": true}`` when Open Library
        did not answer.
    """
    if not query and not title and not author:
        return {"error": "provide at least one of query, title, or author"}

    limit = max(1, min(limit, 50))

    cache_key = f"q={query!r}:t={title!r}:a={author!r}:limit={limit}"
    cached = await service.cache.get_book_search(cache_key)
    if cached is not None:
        logger.debug("book_search_cache_hit key=%s", cache_key[:60])
        return {"books": cached}

    try:
        docs = await _search_docs(service, query, title, author, limit)
    except OpenLibraryUnavailableError:
        # Never cached: the next call asks Open Library again.
        return openlibrary_unavailable_payload(query or title or author or "")
    books = [normalize_book(doc, source="search") for doc in docs]
    await service.cache.set_book_search(cache_key, books)
    return {"books": books}


async def _search_docs(
    service: Service,
    query: str | None,
    title: str | None,
    author: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    """Run the Open Library searches behind ``search_books``.

    Args:
        service: Domain service with the Open Library client.
        query: Free-text query.
        title: Title filter.
        author: Author filter.
        limit: Maximum results.

    Returns:
        The matching Open Library search documents.
    """
    # When only query is given (no explicit title/author), try
    # it as a title search first — OL's title index is far more
    # relevant than the free-text q= parameter.  Fall back to
    # q= if the title search returns nothing.
    effective_title = title
    effective_query = query
    if query and not title and not author:
        effective_title = query
        effective_query = None

    docs = await service.openlibrary.search(
        effective_query,
        title=effective_title,
        author=author,
        limit=limit,
    )

    # When author has multiple tokens (e.g. "Frank Duffy") and
    # results are thin, retry with individual tokens concurrently
    # to catch name variants (Frank→Francis).  The "Duffy" token
    # search finds "Francis Duffy" even when "Frank Duffy" misses.
    author_tokens = author.split() if author else []
    if len(docs) < 3 and len(author_tokens) > 1:
        seen_keys = {d.get("key") for d in docs}
        extras = await asyncio.gather(
            *(
                service.openlibrary.search(
                    effective_query,
                    title=effective_title,
                    author=token,
                    limit=limit,
                )
                for token in author_tokens
            )
        )
        for extra in extras:
            for d in extra:
                key = d.get("key")
                if key not in seen_keys:
                    docs.append(d)
                    seen_keys.add(key)
        docs = docs[:limit]

    if not docs and effective_query != query:
        # Title search returned nothing; fall back to free-text.
        docs = await service.openlibrary.search(query, limit=limit)
    return docs


async def get_book(
    identifier: str,
    download_cover: bool = False,
    cover_size: str = "M",
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Fetch book metadata by ISBN or Open Library ID.

    Open Library is politeness-rate-limited, so a busy moment may answer
    with a job handle to poll using ``get_job_result`` instead of the
    record itself.

    When the server's personal library (documents the operator obtained by
    hand) holds the book, matched by its ISBN, the record also carries
    ``library``: the entry's ``citekey`` plus a ``file_exists`` flag checked
    when the call is made.

    Args:
        identifier: ISBN-10, ISBN-13, Open Library work ID (such as
            ``OL1168083W``), or edition ID (such as ``OL1429049M``).
        download_cover: If True, download and cache the cover image
            locally. Returns ``cover_path`` in the response. In
            read-only mode, returns ``cover_error`` instead.
        cover_size: Cover size variant: ``"S"`` (small), ``"M"``
            (medium), ``"L"`` (large). Defaults to ``"M"``.

    Returns:
        The book record, or ``{"error": "not_found"}`` if not found, or
        ``{"error": "upstream_error", "retryable": true}`` when Open Library
        did not answer. A book
        the personal library holds also carries ``library``, ``{"citekey", "file_exists"}``; any other book has no such key.
    """
    cleaned = identifier.strip()

    async def _execute() -> dict[str, Any]:
        # Detect identifier type
        if _OL_WORK_RE.match(cleaned):
            return await _resolve_work(cleaned, service)
        if _OL_EDITION_RE.match(cleaned):
            return await _resolve_edition(cleaned, service)
        # Assume ISBN
        isbn = normalize_isbn(cleaned)
        return await _resolve_isbn(isbn, service)

    try:
        result = await _execute()
    except OpenLibraryUnavailableError:
        return openlibrary_unavailable_payload(cleaned)

    if download_cover and result.get("cover_url") and result.get("isbn_13"):
        if service.config.read_only:
            result["cover_error"] = "read_only_mode"
        else:
            isbn = result["isbn_13"]
            size = cover_size.upper() if cover_size.upper() in ("S", "M", "L") else "M"
            covers_dir = service.config.cache_dir / "covers"
            covers_dir.mkdir(parents=True, exist_ok=True)
            local_path = covers_dir / f"{isbn}_{size}.jpg"
            if local_path.exists():
                result["cover_path"] = str(local_path)
            else:
                url = f"https://covers.openlibrary.org/b/isbn/{isbn}-{size}.jpg"
                try:
                    async with httpx.AsyncClient(timeout=30.0) as http:
                        resp = await http.get(url)
                        resp.raise_for_status()
                        await asyncio.to_thread(local_path.write_bytes, resp.content)
                        result["cover_path"] = str(local_path)
                except Exception:
                    logger.debug(
                        "cover_download_failed isbn=%s",
                        isbn,
                        exc_info=True,
                    )

    return await mark_record(service.library, result, "book")


def _google_books_error(exc: httpx.HTTPError, isbn: str) -> dict[str, Any]:
    """Map a Google Books failure to a payload distinct from ``not_found``.

    ``not_found`` tells an LLM caller to stop asking about this ISBN. A
    refused request has to say the opposite, so a 429 is reported as
    ``rate_limited`` with ``retryable``, matching the shape ``enrich_paper``
    and the EPO tools already use.

    Args:
        exc: The error raised by the Google Books client.
        isbn: The ISBN that was being looked up.

    Returns:
        The caller-facing error mapping.
    """
    status = (
        exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
    )
    if status == 429:
        return {"error": "rate_limited", "isbn": isbn, "retryable": True}
    return {"error": "upstream_error", "isbn": isbn, "status": status}


async def get_book_excerpt(
    isbn: str,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Get a book excerpt and preview info from Google Books.

    Returns the publisher description, text snippet, and a link to
    the Google Books preview page. Google Books does not expose full
    chapter text through its API; the excerpt is a publisher-provided summary
    and/or search snippet.

    An ``error`` of ``not_found`` means Google Books answered and has no
    such volume: stop asking about that ISBN. A lookup that never got an
    answer says so instead, as ``rate_limited`` (with ``retryable``) or
    ``upstream_error``, and is worth retrying: the book may well exist.

    Args:
        isbn: ISBN-10 or ISBN-13.

    Returns:
        A mapping with excerpt, description, preview availability, and link.

    Example return::

        {"excerpt": "...", "description": "...", "source": "google_books",
         "preview_available": true, "preview_link": "https://..."}
    """
    volume = await service.cache.get_google_books(isbn)
    if volume is None:
        try:
            volume = await service.google_books.search_by_isbn(isbn)
        except httpx.HTTPError as exc:
            return _google_books_error(exc, isbn)
        if volume is None:
            return {"error": "not_found", "isbn": isbn}
        await service.cache.set_google_books(isbn, volume)

    vol_info = volume.get("volumeInfo") or {}
    access_info = volume.get("accessInfo") or {}
    search_info = volume.get("searchInfo") or {}
    viewability = access_info.get("viewability", "NO_PAGES")
    preview_available = viewability in ("PARTIAL", "ALL_PAGES")

    return {
        "excerpt": search_info.get("textSnippet"),
        "description": vol_info.get("description"),
        "source": "google_books",
        "preview_available": preview_available,
        "preview_link": vol_info.get("previewLink"),
    }


async def recommend_books(
    subject: str,
    limit: int = 10,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Recommend books for a subject via Open Library.

    Uses the Open Library subject API to find popular books on a
    topic, sorted by edition count (a proxy for popularity).

    Args:
        subject: Subject or topic, such as ``machine learning``,
            ``algorithms`` or ``computer vision``.
        limit: Maximum results to return (max 50).

    Returns:
        ``{"books": [...]}``, book records sorted by popularity; the list
        is empty when Open Library knows no such subject.
        ``{"error": "upstream_error", "retryable": true}`` when Open Library
        did not answer.
    """
    limit = max(1, min(limit, 50))
    slug = normalize_subject(subject)

    cached = await service.cache.get_book_subject(slug)
    if cached is not None:
        logger.debug("book_subject_cache_hit subject=%s", slug)
        return {"books": cached[:limit]}

    # Fetch a fixed pool of 50 so the popularity sort covers more candidates
    # than the caller's limit, and any future request for this subject is
    # served from cache with just a slice.
    try:
        subject_data = await service.openlibrary.get_subject(slug, limit=50)
    except OpenLibraryUnavailableError:
        return openlibrary_unavailable_payload(subject)
    if subject_data is None:
        return {"books": []}
    works = subject_data.get("works") or []
    works.sort(key=lambda w: w.get("edition_count", 0), reverse=True)
    books = [normalize_subject_work(w) for w in works]
    await service.cache.set_book_subject(slug, books)
    return {"books": books[:limit]}


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:books"


def register_book_tools(mcp: FastMCP, jobs: Jobs) -> None:
    """Register book search and lookup tools on *mcp*.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics. ``search_books`` and ``get_book`` reach
            Open Library, which is politeness-rate-limited, so a busy moment
            can outrun the soft deadline and is then promoted.
    """
    register_long_running_tool(
        mcp,
        jobs,
        tags={_GROUP},
        annotations={
            "title": "Search Books",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(search_books)
    register_long_running_tool(
        mcp,
        jobs,
        tags={_GROUP},
        annotations={
            "title": "Get Book",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(get_book)
    mcp.tool(
        tags={_GROUP},
        annotations={
            "title": "Get Book Excerpt",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(tool_boundary(get_book_excerpt))
    mcp.tool(
        tags={_GROUP},
        annotations={
            "title": "Recommend Books",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(tool_boundary(recommend_books))


async def _resolve_isbn(isbn: str, service: Service) -> dict[str, Any]:
    """Resolve a book by ISBN, checking cache first.

    Args:
        isbn: Normalized ISBN-13 string.
        service: Domain service with cache and openlibrary client.

    Returns:
        The book record, or ``{"error": "not_found"}`` if not found.
    """
    book = await resolve_book_by_isbn(isbn, service, fetch_authors=True, enrich=True)
    if book is None:
        return {"error": "not_found", "identifier": isbn}
    return dict(book)


async def _resolve_work(work_id: str, service: Service) -> dict[str, Any]:
    """Resolve a book by Open Library work ID, checking cache first.

    Fetches the work, resolves author names from author references, and
    pulls year/publisher/ISBN from the first edition.

    Args:
        work_id: Open Library work ID (e.g. ``OL1168083W``).
        service: Domain service with cache and openlibrary client.

    Returns:
        The book record, or ``{"error": "not_found"}`` if not found.
    """
    cached = await service.cache.get_book_by_work(work_id)
    if cached is not None:
        return dict(cached)

    work = await service.openlibrary.get_work(work_id)
    if work is None:
        return {"error": "not_found", "identifier": work_id}

    description = work.get("description")
    if isinstance(description, dict):
        description = description.get("value")

    # Resolve author names concurrently.
    author_refs = work.get("authors") or []
    author_keys: list[str] = []
    for ref in author_refs:
        key = (ref.get("author") or {}).get("key") or ""
        # key looks like "/authors/OL239963A"
        if key:
            author_keys.append(key.rsplit("/", 1)[-1])

    # Resolve authors and fetch first edition concurrently.
    author_names: list[str] = []
    if author_keys:
        author_results, editions = await asyncio.gather(
            asyncio.gather(
                *(service.openlibrary.get_author(aid) for aid in author_keys)
            ),
            service.openlibrary.get_work_editions(work_id, limit=1),
        )
        author_names = [a["name"] for a in author_results if a and a.get("name")]
    else:
        editions = await service.openlibrary.get_work_editions(work_id, limit=1)

    edition: BookRecord = (
        normalize_book(editions[0], source="edition") if editions else {}
    )

    isbn_13 = edition.get("isbn_13")
    isbn_10 = edition.get("isbn_10")
    cover_url = edition.get("cover_url")
    if not cover_url:
        covers = work.get("covers") or []
        if covers:
            cover_url = f"https://covers.openlibrary.org/b/id/{covers[0]}-M.jpg"

    book: BookRecord = {
        "title": work.get("title", ""),
        "authors": author_names,
        "publisher": edition.get("publisher"),
        "year": edition.get("year"),
        "edition": edition.get("edition"),
        "isbn_10": isbn_10,
        "isbn_13": isbn_13,
        "openlibrary_work_id": work_id,
        "openlibrary_edition_id": edition.get("openlibrary_edition_id"),
        "cover_url": cover_url,
        "google_books_url": None,
        "worldcat_url": (
            f"https://www.worldcat.org/isbn/{isbn_13}" if isbn_13 else None
        ),
        "subjects": work.get("subjects") or [],
        "page_count": edition.get("page_count"),
        "description": description if isinstance(description, str) else None,
    }
    await service.enrichment.enrich([book], service, tags=frozenset({"books"}))
    await service.cache.set_book_by_work(work_id, book)
    if isbn_13:
        await service.cache.set_book_by_isbn(isbn_13, book)
    return dict(book)


async def _resolve_edition(edition_id: str, service: Service) -> dict[str, Any]:
    """Resolve a book by Open Library edition ID.

    Args:
        edition_id: Open Library edition ID (e.g. ``OL1429049M``).
        service: Domain service with cache and openlibrary client.

    Returns:
        The book record, or ``{"error": "not_found"}`` if not found.
    """
    edition = await service.openlibrary.get_edition(edition_id)
    if edition is None:
        return {"error": "not_found", "identifier": edition_id}

    book: BookRecord = normalize_book(edition, source="edition")
    authors_answered = await enrich_authors_from_work(book, service)
    await service.enrichment.enrich([book], service, tags=frozenset({"books"}))
    if authors_answered:
        # Not cached when Open Library failed the author lookup (#838).
        await cache_book_record(book, service, isbn=book.get("isbn_13"))
    return dict(book)
