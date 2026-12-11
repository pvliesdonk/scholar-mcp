"""CrossRef API client for metadata enrichment and citation look-up.

Pacing follows the limits CrossRef's public pool advertises: 5 single-work
requests a second, 1 list request (a query) a second, one at a time; see
``docs/design/reference/crossref-book-chapter-fields.md`` and
``docs/design/reference/crossref-search-and-limits.md``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from ._rate_limiter import RateLimitedError, RateLimiter

logger = logging.getLogger(__name__)

# The public pool's pace for list requests, queries included.
_LIST_DELAY_S = 1.0

# How long a 429 without a usable ``Retry-After`` holds queries back.
_DEFAULT_COOLDOWN_S = 60.0


def _retry_after(response: httpx.Response) -> float:
    """Return the ``Retry-After`` seconds of a 429, or a default minute."""
    try:
        return max(float(response.headers["Retry-After"]), 1.0)
    except (KeyError, ValueError):
        return _DEFAULT_COOLDOWN_S


def _first(value: Any) -> str | None:
    """Return the first string of a CrossRef list field, or None."""
    if isinstance(value, list) and value and isinstance(value[0], str):
        return value[0] or None
    return None


def _issued_year(work: dict[str, Any]) -> int | None:
    """Return the year of ``issued``, else ``published``, or None."""
    for key in ("issued", "published"):
        parts = (work.get(key) or {}).get("date-parts") or [[]]
        year = parts[0][0] if parts and parts[0] else None
        if isinstance(year, int):
            return year
    return None


def _author_name(author: dict[str, Any]) -> str | None:
    """Join a CrossRef author's given and family names, or take ``name``."""
    joined = " ".join(p for p in (author.get("given"), author.get("family")) if p)
    return joined or author.get("name")


def crossref_work_to_paper(work: dict[str, Any], fields: str) -> dict[str, Any]:
    """Map a CrossRef work onto the S2-shaped paper record.

    ``paperId`` is null, as for an OpenAlex record: CrossRef has no S2 id.

    Args:
        work: A CrossRef work (one ``items`` entry or ``message``).
        fields: Comma-separated S2 field names to keep.

    Returns:
        A mapping holding exactly the requested fields.
    """
    doi = work.get("DOI")
    mapped: dict[str, Any] = {
        "paperId": None,
        "title": _first(work.get("title")),
        "year": _issued_year(work),
        "venue": _first(work.get("container-title")),
        "citationCount": work.get("is-referenced-by-count"),
        "authors": [
            {"authorId": None, "name": _author_name(a)}
            for a in work.get("author") or []
        ],
        "externalIds": {"DOI": doi} if doi else {},
    }
    return {name: mapped.get(name) for name in fields.split(",")}


class CrossRefClient:
    """Thin async client for the CrossRef API.

    Requests run one at a time, because the public pool allows a single
    request in flight. Single-work requests are spaced by *limiter*, queries
    by *list_limiter*, whose cooldown a throttled query starts.

    Args:
        http_client: Pre-configured httpx.AsyncClient pointed at CrossRef.
        limiter: Rate limiter spacing single-work request starts.
        list_limiter: Rate limiter spacing queries; one a second when None.
    """

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        limiter: RateLimiter,
        list_limiter: RateLimiter | None = None,
    ) -> None:
        self._client = http_client
        self._limiter = limiter
        self.list_limiter = list_limiter or RateLimiter(delay=_LIST_DELAY_S)
        self._in_flight = asyncio.Lock()

    async def match_bibliographic(self, text: str) -> dict[str, Any] | None:
        """Return the work CrossRef ranks first for a title or citation.

        ``query.bibliographic`` is CrossRef's citation look-up. It always
        ranks its closest work first and may rank a re-deposited copy above
        the original, so the hit is a candidate, not an identification.
        Never waits out a cooldown.

        Args:
            text: A title or a citation string.

        Returns:
            The first work, or None when CrossRef finds none.

        Raises:
            RateLimitedError: CrossRef answered 429, chained from that
                response's error, or a cooldown from an earlier 429 still
                holds, unchained, and no request is sent.
            httpx.HTTPError: CrossRef answered another error status, or could
                not be reached.
        """
        # The query spacing is waited out before taking the in-flight lock,
        # so a DOI lookup queued behind it is not held for the spacing too.
        await self.list_limiter.acquire(fail_on_cooldown=True)
        async with self._in_flight:
            r = await self._client.get(
                "/works", params={"query.bibliographic": text, "rows": 1}
            )
        if r.status_code == 429:
            wait = _retry_after(r)
            self.list_limiter.cooldown(wait)
            logger.warning(
                "crossref_rate_limited operation=match_bibliographic retry_after_s=%s",
                wait,
            )
            refused = httpx.HTTPStatusError(
                "CrossRef answered 429", request=r.request, response=r
            )
            raise RateLimitedError() from refused
        r.raise_for_status()
        items = r.json()["message"]["items"]
        return items[0] if items else None

    async def get_by_doi(self, doi: str) -> dict[str, Any] | None:
        """Fetch CrossRef work metadata by DOI.

        Args:
            doi: DOI string (without ``https://doi.org/`` prefix).

        Returns:
            CrossRef message dict, or None if CrossRef has no such work or
            the request failed.

        Raises:
            RateLimitedError: If CrossRef answered 429, so the caller can tell
                a throttled lookup from a missing record.
        """
        url = f"/works/{doi}"
        try:
            async with self._in_flight:
                await self._limiter.acquire()
                r = await self._client.get(url)
            if r.status_code == 404:
                logger.debug("crossref_not_found doi=%s", doi)
                return None
            if r.status_code == 429:
                logger.warning("crossref_rate_limited doi=%s", doi)
                raise RateLimitedError()
            r.raise_for_status()
            data = r.json()
            return data["message"]  # type: ignore[no-any-return]
        except (httpx.HTTPStatusError, httpx.RequestError, KeyError, ValueError):
            logger.warning("crossref_error doi=%s", doi, exc_info=True)
            return None
