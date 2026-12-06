"""Semantic Scholar API client.

External behaviour: ``docs/design/reference/semantic-scholar-api.md``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx

from ._library import arxiv_id_from_doi
from ._rate_limiter import (
    RateLimitedError,
    RateLimiter,
    with_s2_retry,
    with_s2_try_once,
)

if TYPE_CHECKING:
    from ._record_types import PaperRecord

logger = logging.getLogger(__name__)

_S2_BASE = "https://api.semanticscholar.org/graph/v1"

FIELD_SETS: dict[str, str] = {
    "compact": "title,year,venue,citationCount,paperId",
    "standard": "title,year,venue,citationCount,paperId,authors,externalIds,abstract",
    "full": (
        "title,year,venue,citationCount,paperId,authors,externalIds,"
        "abstract,tldr,openAccessPdf,fieldsOfStudy,referenceCount"
    ),
}

#: What :meth:`S2Client.get_paper` fetches by default, and so the record
#: ``get_paper`` and the PDF tools cache: the ``full`` preset plus the journal
#: details an access link's OpenURL carries (ISSN, volume, pages). Kept apart
#: from ``full`` so ``search_papers(fields="full")`` and the batch callers
#: return what they did.
PAPER_RECORD_FIELDS = FIELD_SETS["full"] + ",journal,publicationVenue"

# Documented ``limit`` maxima per endpoint (the Graph and Recommendations
# swagger specs), which reject a larger value as a bad query parameter.
# Tools clamp before sending (#476); the floor of 1 keeps a zero or negative
# limit from reaching S2 at all, since the specs document no lower bound.
SEARCH_LIMIT_MAX = 100  # /paper/search
PAGE_LIMIT_MAX = 1000  # /paper/{id}/citations, /paper/{id}/references
RECOMMEND_LIMIT_MAX = 500  # /recommendations/v1/papers


def clamp_limit(limit: int, maximum: int) -> int:
    """Clamp a caller's ``limit`` into the range S2 accepts.

    Args:
        limit: The limit the caller asked for.
        maximum: The endpoint's documented maximum.

    Returns:
        *limit* bounded to ``1..maximum``.
    """
    return max(1, min(limit, maximum))


def s2_paper_id(identifier: str) -> str:
    """Return *identifier* in the form Semantic Scholar resolves for every paper.

    S2 keeps one DOI per paper, so an arXiv paper's DataCite DOI
    (``10.48550/arXiv.<id>``) finds it only when that is the DOI S2 holds; a
    paper published since carries its publisher's DOI there, and many hold
    none (#816). The DataCite DOI names the arXiv identifier exactly, so it is
    sent as ``ARXIV:<id>``, which S2 resolves for any arXiv paper it has.

    Args:
        identifier: A paper identifier as a caller gave it: a DOI (bare, with
            ``DOI:`` or as a ``doi.org`` URL), an S2 paper ID, ``ARXIV:<id>``
            and so on.

    Returns:
        ``ARXIV:<id>`` for a DataCite arXiv DOI; any other identifier as
        given.
    """
    arxiv_id = arxiv_id_from_doi(identifier)
    return f"ARXIV:{arxiv_id}" if arxiv_id else identifier


KEEPALIVE_PAPER_ID = (
    "ARXIV:1706.03762"  # "Attention Is All You Need" — stable, well-known
)
KEEPALIVE_INTERVAL_SECONDS = (
    7 * 24 * 60 * 60
)  # 7 days; well under S2's 60-day key-inactivity window

# A refused ping used to cost a whole 7-day cycle, leaving roughly eight
# single-shot attempts inside the 60-day window. An hour is the compromise:
# a transient 429 costs almost nothing, while a key that never recovers
# produces 24 log lines a day rather than thousands.
KEEPALIVE_RETRY_INTERVAL_SECONDS = 60 * 60

# Consecutive failed pings before the loop escalates to an operator-visible
# ERROR. At the retry interval above this is roughly a day of refusal --
# far longer than any throttling S2 applies, so it does not fire on noise.
KEEPALIVE_DEGRADED_AFTER_FAILURES = 24


@dataclass
class KeepaliveStatus:
    """What the keepalive loop last observed about the configured S2 key.

    Deliberately *reported*, not gated on. A dead key degrades the Semantic
    Scholar tools while OpenAlex, Crossref, EPO and the rest keep working, and
    dropping the server from rotation does not revive it -- so this belongs in
    ``get_server_info`` rather than in a readiness check that would answer 503
    for the whole server over one upstream (#229).

    Attributes:
        configured: Whether an API key was supplied at all.
        consecutive_failures: Pings refused since the last success.
        last_success: ISO-8601 UTC timestamp of the last answered ping.
        last_failure: ISO-8601 UTC timestamp of the last refused ping.
        last_failure_kind: Which failure it was -- ``rate_limited``,
            ``forbidden``, ``http_error`` or ``network_error``.
    """

    configured: bool = False
    consecutive_failures: int = 0
    last_success: str | None = None
    last_failure: str | None = None
    last_failure_kind: str | None = None

    def mark_configured(self) -> None:
        """Record that a key was supplied, before any ping has run."""
        self.configured = True

    def mark_not_configured(self) -> None:
        """Record that no key was supplied; the anonymous tier still serves."""
        self.configured = False

    def record_success(self) -> None:
        """Record an answered ping, clearing the failure streak."""
        self.consecutive_failures = 0
        self.last_success = _utc_now()

    def record_failure(self, kind: str) -> None:
        """Record a refused ping.

        Args:
            kind: The failure class, as the loop's log event names it.
        """
        self.consecutive_failures += 1
        self.last_failure = _utc_now()
        self.last_failure_kind = kind

    @property
    def key_status(self) -> str:
        """A one-word verdict a reader can act on.

        ``not_configured`` (no key, anonymous tier), ``unknown`` (configured
        but never yet pinged), ``ok``, ``failing`` (refused, but not for long
        enough to mean more than throttling), or ``degraded`` -- the same
        threshold the loop escalates at, so the field and the
        ``s2_keepalive_degraded`` log line never disagree.

        Returns:
            One of the five states above.
        """
        if not self.configured:
            return "not_configured"
        if self.consecutive_failures >= KEEPALIVE_DEGRADED_AFTER_FAILURES:
            return "degraded"
        if self.consecutive_failures:
            return "failing"
        return "ok" if self.last_success else "unknown"

    def as_dict(self) -> dict[str, Any]:
        """Render the status for ``get_server_info``.

        Returns:
            A JSON-safe mapping; the failure history survives a recovery so a
            reader can see that the key has been flapping.
        """
        return {
            "key_configured": self.configured,
            "key_status": self.key_status,
            "consecutive_failures": self.consecutive_failures,
            "last_success": self.last_success,
            "last_failure": self.last_failure,
            "last_failure_kind": self.last_failure_kind,
        }


S2_KEEPALIVE_STATUS = KeepaliveStatus()
"""Process-wide record of the keepalive's verdict.

A module singleton because there is exactly one keepalive per process, and
because ``get_server_info``'s provider is a zero-argument callable registered
in ``make_server`` -- long before the lifespan builds the service, so
there is nothing else for it to read.
"""


def _utc_now() -> str:
    """Return the current UTC time as an ISO-8601 string.

    Returns:
        e.g. ``"2026-09-10T18:52:33+00:00"``.
    """
    return datetime.now(tz=UTC).isoformat(timespec="seconds")


def log_s2_error(exc: httpx.HTTPStatusError) -> None:
    """Log an S2 upstream HTTP error at a level and event name operators can alert on.

    A 403 gets its own event name (``s2_key_forbidden``) distinct from the
    ordinary 429 retry-path logging in ``_rate_limiter.py`` — it is a
    non-retryable failure class, most commonly an S2 API key that has been
    revoked or removed for inactivity.

    Args:
        exc: The HTTP error raised by the S2 client.
    """
    status = exc.response.status_code
    detail = exc.response.text[:200]
    if status == 403:
        logger.warning("s2_key_forbidden status=403 detail=%s", detail)
    else:
        logger.warning("s2_upstream_error status=%s detail=%s", status, detail)


def s2_error_payload(exc: httpx.HTTPStatusError) -> dict[str, Any]:
    """Log an S2 upstream HTTP error and build the caller-facing payload.

    Logs full detail server-side via :func:`log_s2_error`. The returned
    mapping intentionally omits the raw upstream response body — LLM callers
    get a generic, non-leaking message; operators get full detail from the
    log line.

    Args:
        exc: The HTTP error raised by the S2 client.

    Returns:
        ``{"error": "upstream_error", "status": <code>,
        "detail": <generic message>}``.
    """
    log_s2_error(exc)
    return {
        "error": "upstream_error",
        "status": exc.response.status_code,
        "detail": "Semantic Scholar API request failed; see server logs for details",
    }


def format_s2_error(exc: httpx.HTTPStatusError) -> str:
    """Format an S2 upstream HTTP error as a caller-facing JSON string.

    The JSON-string form kept for tools that still return ``str``; tools
    registered through the jobs framework return
    :func:`s2_error_payload`'s mapping directly instead.

    Args:
        exc: The HTTP error raised by the S2 client.

    Returns:
        The JSON encoding of :func:`s2_error_payload`.
    """
    return json.dumps(s2_error_payload(exc))


# The 400 body S2's batch endpoint answers when it knows none of the ids;
# a batch with at least one known id gets a list with nulls instead (#729).
_NO_VALID_IDS = "No valid paper ids given"


class S2Client:
    """Async client for the Semantic Scholar Graph API.

    Args:
        api_key: Optional S2 API key. Enables higher rate limits.
        delay: Inter-request delay in seconds. Defaults to 1.1s with or
            without a key.
    """

    def __init__(self, api_key: str | None, delay: float | None = None) -> None:
        self._api_key = api_key
        if delay is None:
            delay = 1.1
        self._limiter = RateLimiter(delay=delay)
        headers: dict[str, str] = {"User-Agent": "scholar-mcp/0.1"}
        if api_key:
            headers["x-api-key"] = api_key
        self._client = httpx.AsyncClient(
            base_url=_S2_BASE, headers=headers, timeout=30.0
        )

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    @property
    def limiter(self) -> RateLimiter:
        """Expose the rate limiter for external use (e.g. background tasks)."""
        return self._limiter

    async def _get(
        self, path: str, *, retry: bool = True, **params: Any
    ) -> dict[str, Any]:
        async def _call() -> dict[str, Any]:
            r = await self._client.get(
                path, params={k: v for k, v in params.items() if v is not None}
            )
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]

        if retry:
            return await with_s2_retry(_call, self._limiter)  # type: ignore[no-any-return]
        return await with_s2_try_once(_call, self._limiter)  # type: ignore[no-any-return]

    async def get_paper(
        self,
        identifier: str,
        fields: str = PAPER_RECORD_FIELDS,
        *,
        retry: bool = True,
    ) -> PaperRecord:
        """Fetch full metadata for a single paper.

        Args:
            identifier: DOI, S2 paper ID, arXiv ID (prefix ``ARXIV:``), etc.
            fields: Comma-separated S2 field names or a preset from FIELD_SETS.
            retry: If False, raise :class:`RateLimitedError` on 429 instead
                of retrying.

        Returns:
            Paper metadata record.
        """
        return await self._get(  # type: ignore[return-value]
            f"/paper/{s2_paper_id(identifier)}", retry=retry, fields=fields
        )

    async def search_papers(
        self,
        query: str,
        *,
        fields: str,
        limit: int,
        offset: int,
        year: str | None = None,
        fieldsOfStudy: str | None = None,
        venue: str | None = None,
        minCitationCount: int | None = None,
        sort: str | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        """Search the S2 corpus.

        Args:
            query: Search query string.
            fields: Comma-separated field names.
            limit: Max results per page.
            offset: Pagination offset.
            year: Year range string (e.g. ``"2010-2020"``).
            fieldsOfStudy: Comma-separated fields of study filter.
            venue: Venue filter string.
            minCitationCount: Minimum citation count filter.
            sort: Sort order string.
            retry: If False, raise :class:`RateLimitedError` on 429.

        Returns:
            Dict with ``data`` (list of paper dicts) and ``total``.
        """
        return await self._get(
            "/paper/search",
            retry=retry,
            query=query,
            fields=fields,
            limit=limit,
            offset=offset,
            year=year,
            fieldsOfStudy=fieldsOfStudy,
            venue=venue,
            minCitationCount=minCitationCount,
            sort=sort,
        )

    async def match_title(
        self, title: str, *, fields: str, retry: bool = False
    ) -> PaperRecord | None:
        """Return the paper whose title best matches *title*, or None.

        ``/paper/search/match`` always answers with its single closest title
        and 404s only when nothing comes close, so a hit is a candidate, not
        an identification.

        Args:
            title: Title to match.
            fields: Comma-separated field names.
            retry: If False (the default), raise :class:`RateLimitedError`
                on 429 instead of waiting it out.

        Returns:
            The best-matching paper, or ``None`` when S2 finds no match.
        """
        try:
            result = await self._get(
                "/paper/search/match", retry=retry, query=title, fields=fields
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return None
            raise
        data = result.get("data") or []
        return data[0] if data else None

    async def get_citations(
        self,
        paper_id: str,
        *,
        fields: str,
        limit: int,
        offset: int,
        year: str | None = None,
        fieldsOfStudy: str | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        """Fetch papers that cite the given paper.

        Args:
            paper_id: S2 paper ID.
            fields: Comma-separated field names for citing papers.
            limit: Max results.
            offset: Pagination offset.
            year: Year range filter.
            fieldsOfStudy: Fields of study filter.
            retry: If False, raise :class:`RateLimitedError` on 429.

        Returns:
            Dict with ``data`` (list of ``{"citingPaper": {...}}`` dicts).
        """
        return await self._get(
            f"/paper/{s2_paper_id(paper_id)}/citations",
            retry=retry,
            fields=fields,
            limit=limit,
            offset=offset,
            year=year,
            fieldsOfStudy=fieldsOfStudy,
        )

    async def get_references(
        self,
        paper_id: str,
        *,
        fields: str,
        limit: int,
        offset: int,
        retry: bool = True,
    ) -> dict[str, Any]:
        """Fetch papers referenced by the given paper.

        Args:
            paper_id: S2 paper ID.
            fields: Comma-separated field names for cited papers.
            limit: Max results.
            offset: Pagination offset.
            retry: If False, raise :class:`RateLimitedError` on 429.

        Returns:
            Dict with ``data`` (list of ``{"citedPaper": {...}}`` dicts).
        """
        return await self._get(
            f"/paper/{s2_paper_id(paper_id)}/references",
            retry=retry,
            fields=fields,
            limit=limit,
            offset=offset,
        )

    async def search_authors(
        self, name: str, limit: int = 5, *, retry: bool = True
    ) -> list[dict[str, Any]]:
        """Search for authors by name.

        Args:
            name: Author name query.
            limit: Maximum number of candidates to return.
            retry: If False, raise :class:`RateLimitedError` on 429.

        Returns:
            List of author dicts with name, affiliations, hIndex, paperCount.
        """
        result = await self._get(
            "/author/search",
            retry=retry,
            query=name,
            fields="name,affiliations,hIndex,paperCount",
            limit=limit,
        )
        return result.get("data", [])  # type: ignore[no-any-return]

    async def get_author(
        self,
        author_id: str,
        *,
        retry: bool = True,
    ) -> dict[str, Any]:
        """Fetch an author profile with every publication.

        ``/author/{author_id}`` documents no ``limit`` or ``offset``: it
        returns the whole embedded ``papers`` list, up to its 10 MB response
        limit. Callers page that list themselves (#490).

        Args:
            author_id: S2 author ID.
            retry: If False, raise :class:`RateLimitedError` on 429.

        Returns:
            Author dict with the complete ``papers`` list.
        """
        return await self._get(
            f"/author/{author_id}",
            retry=retry,
            fields="name,affiliations,hIndex,paperCount,papers.paperId,papers.title,papers.year,papers.citationCount",
        )

    async def recommend(
        self,
        positive_ids: list[str],
        *,
        negative_ids: list[str] | None = None,
        limit: int = 10,
        fields: str,
        retry: bool = True,
    ) -> list[PaperRecord]:
        """Fetch paper recommendations from S2 recommendations endpoint.

        Args:
            positive_ids: Paper IDs to use as positive examples.
            negative_ids: Optional paper IDs to steer away from.
            limit: Number of recommendations.
            fields: Comma-separated field names.
            retry: If False, raise :class:`RateLimitedError` on 429.

        Returns:
            List of recommended paper records.
        """

        async def _call() -> list[PaperRecord]:
            body: dict[str, Any] = {
                "positivePaperIds": positive_ids,
                "negativePaperIds": negative_ids or [],
            }
            r = await self._client.post(
                "https://api.semanticscholar.org/recommendations/v1/papers",
                json=body,
                params={"fields": fields, "limit": limit},
            )
            r.raise_for_status()
            return r.json().get("recommendedPapers", [])  # type: ignore[no-any-return]

        if retry:
            return await with_s2_retry(_call, self._limiter)  # type: ignore[no-any-return]
        return await with_s2_try_once(_call, self._limiter)  # type: ignore[no-any-return]

    async def batch_resolve(
        self, ids: list[str], *, fields: str, retry: bool = True
    ) -> list[PaperRecord | None]:
        """Resolve a batch of paper IDs using the S2 batch endpoint.

        Args:
            ids: List of S2 paper IDs or DOIs (prefixed with ``DOI:``).
            fields: Comma-separated field names.
            retry: If False, raise :class:`RateLimitedError` on 429.

        Returns:
            List of paper records (None for unresolved items, preserving order).
            A batch none of whose ids S2 knows gives ``None`` for each: S2
            answers it with a 400 rather than a list of nulls (#729).
        """

        async def _call() -> list[PaperRecord | None]:
            r = await self._client.post(
                "/paper/batch",
                json={"ids": [s2_paper_id(i) for i in ids]},
                params={"fields": fields},
            )
            if r.status_code == 400 and _NO_VALID_IDS in r.text:
                return [None] * len(ids)
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]

        if retry:
            return await with_s2_retry(_call, self._limiter)  # type: ignore[no-any-return]
        return await with_s2_try_once(_call, self._limiter)  # type: ignore[no-any-return]


async def _keepalive_ping(client: S2Client, status: KeepaliveStatus) -> bool:
    """Fire one keepalive ping and log whatever came back.

    The ping stays single-shot (``retry=False``): hammering the endpoint the
    key is already being refused by helps nobody, and the caller shortens the
    cycle instead. Only ``asyncio.CancelledError`` escapes.

    Args:
        client: The S2 client to ping.
        status: Updated in place with the outcome, so a reader sees the same
            verdict the log line reports.

    Returns:
        True when S2 answered the ping.
    """
    try:
        await client.get_paper(KEEPALIVE_PAPER_ID, fields="paperId", retry=False)
    except RateLimitedError:
        # get_paper(retry=False) raises this (not HTTPStatusError) on a 429.
        logger.warning("s2_keepalive_rate_limited")
        status.record_failure("rate_limited")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 403:
            logger.error("s2_keepalive_key_forbidden", exc_info=True)
            status.record_failure("forbidden")
        else:
            logger.warning(
                "s2_keepalive_failed status=%s",
                exc.response.status_code,
                exc_info=True,
            )
            status.record_failure("http_error")
    except httpx.HTTPError:
        logger.warning("s2_keepalive_failed status=network_error", exc_info=True)
        status.record_failure("network_error")
    else:
        logger.debug("s2_keepalive_ok")
        status.record_success()
        return True
    return False


async def run_keepalive(client: S2Client, *, status: KeepaliveStatus) -> None:
    """Ping S2 periodically to keep the API key from being removed for inactivity.

    Semantic Scholar may remove API keys that see no traffic for 60 days.
    The loop pings immediately on startup, then sleeps
    :data:`KEEPALIVE_INTERVAL_SECONDS` after a ping S2 answered and only
    :data:`KEEPALIVE_RETRY_INTERVAL_SECONDS` after one it refused, so a
    single refusal no longer costs a whole cycle.

    Sustained refusal is escalated on **persistence, not on status code**.
    A key that has stopped conferring quota was observed to return 429
    indefinitely and never 403, so counting consecutive failures is what
    catches it. At :data:`KEEPALIVE_DEGRADED_AFTER_FAILURES` the loop logs
    ``s2_keepalive_degraded`` at ERROR **once**, not on every retry -- an
    alert that repeats hourly is an alert that gets muted -- and logs
    ``s2_keepalive_recovered`` when a ping finally lands. The per-ping
    warnings continue throughout.

    Each iteration's failure is caught and logged so one bad cycle never
    stops future ones; only ``asyncio.CancelledError`` (server shutdown)
    propagates out.

    Args:
        client: The S2 client to ping.
        status: The shared record this loop keeps current, so
            ``get_server_info`` can report what the log lines say (#229).
    """
    # The loop only starts when a key is configured, so record that here
    # rather than trusting the caller: `not_configured` outranks a failure
    # streak in `key_status`, and a caller who forgot would report "no key"
    # about a key that is actively being refused.
    status.mark_configured()
    while True:
        # Read before the ping: a success resets the count, and the recovery
        # line needs the streak that just ended.
        failures_before = status.consecutive_failures
        if await _keepalive_ping(client, status):
            if failures_before >= KEEPALIVE_DEGRADED_AFTER_FAILURES:
                logger.info("s2_keepalive_recovered after_failures=%d", failures_before)
            await asyncio.sleep(KEEPALIVE_INTERVAL_SECONDS)
            continue
        if status.consecutive_failures == KEEPALIVE_DEGRADED_AFTER_FAILURES:
            logger.error(
                "s2_keepalive_degraded consecutive_failures=%d "
                "detail=key_may_no_longer_confer_quota",
                status.consecutive_failures,
            )
        await asyncio.sleep(KEEPALIVE_RETRY_INTERVAL_SECONDS)
