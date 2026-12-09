"""Open Library API client for book metadata.

Which statuses Open Library answers for a missing record, and what it
documents about rate limits, is recorded in
``docs/design/reference/openlibrary-error-statuses.md``.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

import httpx

from ._rate_limiter import RateLimiter
from ._record_types import BookRecord

logger = logging.getLogger(__name__)

_COVER_BASE = "https://covers.openlibrary.org/b/isbn"

# Patterns for extracting OL identifiers from API keys.
_OL_WORK_RE = re.compile(r"OL\d+W")
_OL_EDITION_RE = re.compile(r"OL\d+M")


def _filter_by_author(docs: list[dict[str, Any]], author: str) -> list[dict[str, Any]]:
    """Filter and rank docs by author name match quality.

    OL's author search matches tokens independently, so "Frank Duffy"
    returns books by anyone named Frank *or* Duffy.  This post-filter
    scores each doc by how many query tokens appear in the best-matching
    author name, drops docs with zero matches, and sorts best-first.
    """
    tokens = [t.lower() for t in author.split()]
    if not tokens:
        return docs

    scored: list[tuple[int, dict[str, Any]]] = []
    for doc in docs:
        names: list[str] = doc.get("author_name") or []
        best = 0
        for name in names:
            name_lower = name.lower()
            hits = sum(1 for tok in tokens if tok in name_lower)
            best = max(best, hits)
        if best > 0:
            scored.append((best, doc))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [doc for _, doc in scored]


class OpenLibraryUnavailableError(Exception):
    """Open Library gave no answer to a request.

    Either no response came back (the connection failed or timed out, #815),
    or the response was a server error or a rate limit, status 5xx or 429
    (#835). Distinct from an answer that holds nothing (``None`` or ``[]``):
    nobody can say whether the book exists, so a tool must not report it as
    ``not_found`` or cache it as an empty result.
    """


def openlibrary_unavailable_payload(identifier: str) -> dict[str, Any]:
    """Map an unanswered Open Library request to a payload distinct from ``not_found``.

    Args:
        identifier: What the caller asked about: an ISBN, an Open Library ID,
            a subject or a search.

    Returns:
        The caller-facing error mapping, marked ``retryable``.
    """
    return {
        "error": "upstream_error",
        "identifier": identifier,
        "source": "openlibrary",
        "retryable": True,
        "detail": (
            "Open Library did not answer, so whether it holds this is "
            "unknown. The request was fine; retry it later."
        ),
    }


class OpenLibraryClient:
    """Thin async client for the Open Library API.

    Every method raises :class:`OpenLibraryUnavailableError` when Open Library
    sends no response, a server error (5xx) or a rate limit (429). ``None`` or
    ``[]`` means it answered and holds nothing, or answered with another HTTP
    error status, which is logged.

    Args:
        http_client: Pre-configured httpx.AsyncClient pointed at openlibrary.org.
        limiter: Rate limiter spacing the requests (the pace is set in `domain.py`).
    """

    def __init__(self, http_client: httpx.AsyncClient, limiter: RateLimiter) -> None:
        self._client = http_client
        self._limiter = limiter

    async def _get(
        self, path: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        """GET *path* from Open Library once the rate limiter allows it.

        Args:
            path: Path below the client's base URL.
            params: Query parameters.

        Returns:
            The response, with any status below 500 except 429.

        Raises:
            OpenLibraryUnavailableError: When no response came back, or the
                status is 5xx or 429.
        """
        await self._limiter.acquire()
        try:
            r = await self._client.get(path, params=params)
        except httpx.TransportError as exc:
            logger.warning(
                "openlibrary_unreachable path=%s error=%s", path, type(exc).__name__
            )
            raise OpenLibraryUnavailableError(path) from exc
        if r.status_code >= 500 or r.status_code == 429:
            logger.warning(
                "openlibrary_unavailable path=%s status=%d", path, r.status_code
            )
            raise OpenLibraryUnavailableError(path)
        return r

    async def search(
        self,
        query: str | None = None,
        *,
        title: str | None = None,
        author: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search Open Library for books.

        When *title* or *author* are provided they are sent as dedicated
        Open Library search fields which produce much better relevance
        than the free-text ``q`` parameter.

        Args:
            query: Free-text search query (used as ``q``).
            title: Search by title field.
            author: Search by author field.
            limit: Maximum number of results.

        Returns:
            List of raw Open Library search doc dicts.
        """
        params: dict[str, str | int] = {"limit": limit}
        if title:
            params["title"] = title
        if author:
            params["author"] = author
        if query:
            params["q"] = query
        elif not title and not author:
            return []

        try:
            r = await self._get("/search.json", params=params)
            r.raise_for_status()
            docs: list[dict[str, Any]] = r.json().get("docs", [])
        except httpx.HTTPStatusError:
            logger.warning("openlibrary_search_error params=%s", params)
            return []

        # OL matches author tokens independently ("Frank Duffy" matches
        # any book with "Frank" OR "Duffy" in any author).  Post-filter
        # to require at least one token in an author name, ranked by
        # how many tokens matched.
        if author and docs:
            docs = _filter_by_author(docs, author)

        return docs

    async def get_by_isbn(self, isbn: str) -> dict[str, Any] | None:
        """Fetch book edition by ISBN.

        Args:
            isbn: ISBN-10 or ISBN-13 (digits only).

        Returns:
            Open Library edition dict, or None if not found.
        """
        try:
            r = await self._get(f"/isbn/{isbn}.json")
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]
        except httpx.HTTPStatusError:
            logger.warning("openlibrary_isbn_error isbn=%s", isbn)
            return None

    async def get_work(self, work_id: str) -> dict[str, Any] | None:
        """Fetch work-level metadata.

        Args:
            work_id: Open Library work ID (e.g. ``OL1168083W``).

        Returns:
            Open Library work dict, or None if not found.
        """
        try:
            r = await self._get(f"/works/{work_id}.json")
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]
        except httpx.HTTPStatusError:
            logger.warning("openlibrary_work_error work_id=%s", work_id)
            return None

    async def get_author(self, author_id: str) -> dict[str, Any] | None:
        """Fetch author metadata.

        Args:
            author_id: Open Library author ID (e.g. ``OL239963A``).

        Returns:
            Open Library author dict, or None if not found.
        """
        try:
            r = await self._get(f"/authors/{author_id}.json")
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]
        except httpx.HTTPStatusError:
            logger.warning("openlibrary_author_error author_id=%s", author_id)
            return None

    async def get_work_editions(
        self, work_id: str, *, limit: int = 1
    ) -> list[dict[str, Any]]:
        """Fetch editions for a work.

        Args:
            work_id: Open Library work ID (e.g. ``OL1168083W``).
            limit: Maximum editions to return.

        Returns:
            List of edition dicts.
        """
        try:
            r = await self._get(
                f"/works/{work_id}/editions.json", params={"limit": limit}
            )
            r.raise_for_status()
            return r.json().get("entries", [])  # type: ignore[no-any-return]
        except httpx.HTTPStatusError:
            logger.warning("openlibrary_editions_error work_id=%s", work_id)
            return []

    async def get_edition(self, edition_id: str) -> dict[str, Any] | None:
        """Fetch edition-level metadata.

        Args:
            edition_id: Open Library edition ID (e.g. ``OL1429049M``).

        Returns:
            Open Library edition dict, or None if not found.
        """
        try:
            r = await self._get(f"/books/{edition_id}.json")
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]
        except httpx.HTTPStatusError:
            logger.warning("openlibrary_edition_error edition_id=%s", edition_id)
            return None

    async def get_subject(
        self, subject: str, *, limit: int = 10
    ) -> dict[str, Any] | None:
        """Fetch books for a subject.

        Args:
            subject: Subject slug (e.g. ``machine_learning``).
            limit: Maximum number of works to return.

        Returns:
            Subject dict with ``name``, ``work_count``, and ``works`` list,
            or None on HTTP error.
        """
        try:
            r = await self._get(f"/subjects/{subject}.json", params={"limit": limit})
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]
        except httpx.HTTPStatusError:
            logger.warning("openlibrary_subject_error subject=%s", subject)
            return None

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()


def normalize_subject(subject: str) -> str:
    """Normalize a subject string for the Open Library subject API.

    Args:
        subject: Free-text subject (e.g. ``"Machine Learning"``).

    Returns:
        Lowercase slug with spaces replaced by underscores.
    """
    return subject.strip().lower().replace(" ", "_")


def normalize_subject_work(work: dict[str, Any]) -> BookRecord:
    """Convert an Open Library subject API work entry to a BookRecord.

    Args:
        work: Work dict from the ``/subjects/{subject}.json`` response.

    Returns:
        Normalized BookRecord (ISBN and edition fields are None).
    """
    work_key = work.get("key") or ""
    work_match = _OL_WORK_RE.search(work_key)
    cover_id = work.get("cover_id")
    authors = [
        a["name"]
        for a in (work.get("authors") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    return BookRecord(
        title=work.get("title", ""),
        authors=authors,
        publisher=None,
        year=None,
        edition=None,
        isbn_10=None,
        isbn_13=None,
        openlibrary_work_id=work_match.group(0) if work_match else None,
        openlibrary_edition_id=None,
        cover_url=(
            f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg"
            if cover_id
            else None
        ),
        google_books_url=None,
        subjects=[],
        page_count=None,
        description=None,
    )


def _cover_url(isbn_13: str | None, cover_id: object) -> str | None:
    """Return a medium cover image URL, by ISBN-13 when there is one.

    Args:
        isbn_13: The edition's ISBN-13, if known.
        cover_id: Open Library's cover id (``cover_i``), if any.

    Returns:
        The cover URL, or None when neither is known.
    """
    if isbn_13:
        return f"{_COVER_BASE}/{isbn_13}-M.jpg"
    if cover_id:
        return f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg"
    return None


def _first(values: list[Any]) -> Any:
    """Return the first element of *values*, or ``None`` when empty."""
    return values[0] if values else None


def _matched_id(pattern: re.Pattern[str], key: str) -> str | None:
    """Return the Open Library id *pattern* finds in *key*, or ``None``."""
    match = pattern.search(key)
    return match.group(0) if match else None


def _worldcat_url(isbn_13: str | None) -> str | None:
    """Return the WorldCat permalink for an ISBN-13, or ``None``."""
    return f"https://www.worldcat.org/isbn/{isbn_13}" if isbn_13 else None


def _normalize_search_doc(data: dict[str, Any]) -> BookRecord:
    """Normalize an Open Library search document.

    Args:
        data: One ``docs`` entry of a search response.

    Returns:
        Normalized book record dict.
    """
    isbn_list = data.get("isbn") or []
    isbn_13 = next((i for i in isbn_list if len(i) == 13), None)
    isbn_10 = next((i for i in isbn_list if len(i) == 10), None)
    return {
        "title": data.get("title", ""),
        "authors": data.get("author_name") or [],
        "publisher": _first(data.get("publisher") or []),
        "year": data.get("first_publish_year"),
        "edition": None,
        "isbn_10": isbn_10,
        "isbn_13": isbn_13,
        "openlibrary_work_id": _matched_id(_OL_WORK_RE, data.get("key") or ""),
        "openlibrary_edition_id": _first(data.get("edition_key") or []),
        "cover_url": _cover_url(isbn_13, data.get("cover_i")),
        "google_books_url": None,
        "subjects": data.get("subject") or [],
        "page_count": data.get("number_of_pages_median"),
        "description": None,
        "worldcat_url": _worldcat_url(isbn_13),
    }


def _normalize_edition(data: dict[str, Any]) -> BookRecord:
    """Normalize an Open Library edition record.

    Args:
        data: An ``/isbn/`` or ``/books/`` edition response.

    Returns:
        Normalized book record dict; edition records lack author names, so
        ``authors`` is empty for the caller to fill from the work.
    """
    isbn_13 = _first(data.get("isbn_13") or [])
    works = data.get("works") or []
    work_key = works[0]["key"] if works else ""
    year_match = re.search(r"\d{4}", data.get("publish_date") or "")
    return {
        "title": data.get("title", ""),
        "authors": [],
        "publisher": _first(data.get("publishers") or []),
        "year": int(year_match.group(0)) if year_match else None,
        "edition": data.get("edition_name"),
        "isbn_10": _first(data.get("isbn_10") or []),
        "isbn_13": isbn_13,
        "openlibrary_work_id": _matched_id(_OL_WORK_RE, work_key),
        "openlibrary_edition_id": _matched_id(_OL_EDITION_RE, data.get("key") or ""),
        "cover_url": (f"{_COVER_BASE}/{isbn_13}-M.jpg" if isbn_13 else None),
        "google_books_url": None,
        "subjects": data.get("subjects") or [],
        "page_count": data.get("number_of_pages"),
        "description": None,
        "worldcat_url": _worldcat_url(isbn_13),
    }


def normalize_book(
    data: dict[str, Any], *, source: Literal["search", "edition"] = "search"
) -> BookRecord:
    """Normalize an Open Library response to the standard book record shape.

    Args:
        data: Raw Open Library dict (search doc or edition).
        source: One of ``"search"`` or ``"edition"``.

    Returns:
        Normalized book record dict.
    """
    if source == "search":
        return _normalize_search_doc(data)
    return _normalize_edition(data)
