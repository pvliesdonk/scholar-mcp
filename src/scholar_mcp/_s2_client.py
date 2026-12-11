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
    FailureHold,
    RateLimitedError,
    RateLimiter,
    with_s2_retry,
    with_s2_try_once,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    # httpx exports the USE_CLIENT_DEFAULT sentinel but not its type, which
    # _time_left returns; typing-only, so no runtime import of a private module.
    from httpx._client import UseClientDefault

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

# A ping S2 did not answer used to cost a whole 7-day cycle, leaving roughly
# eight single-shot attempts inside the 60-day window. An hour is the
# compromise: a transient 429 costs almost nothing, while an outage produces
# 24 log lines a day rather than thousands. Whether a 429 counts as key
# activity is unknown (docs/design/reference/semantic-scholar-api.md), so a
# throttled ping is retried like any other.
KEEPALIVE_RETRY_INTERVAL_SECONDS = 60 * 60


def key_verdict(status_code: int) -> str | None:
    """Say what one S2 response shows about the key the request carried.

    S2 refuses an invalid or expired key with 403 rather than serving it at
    the anonymous rate (maintainer-observed; see
    ``docs/design/reference/semantic-scholar-api.md``), so any other answer
    to the request -- a result, an unknown paper (404) or a bad parameter
    (400) -- shows the key was accepted. A 429 or a 5xx says nothing about
    the key: throttling falls on valid keys alike (#389, #406, #882).

    Args:
        status_code: The HTTP status S2 answered with.

    Returns:
        ``"accepted"``, ``"rejected"``, or None when the response says
        nothing about the key.
    """
    if status_code == 403:
        return "rejected"
    if 200 <= status_code < 300 or status_code in (400, 404):
        return "accepted"
    return None


@dataclass
class S2KeyStatus:
    """What Semantic Scholar's answers show about the configured key.

    Fed by every response to a request that carried the key, the keepalive's
    and the tools' alike, so a tool call S2 answered updates it at once
    rather than at the next ping (#882). Deliberately *reported*, not gated
    on: a dead key degrades the Semantic Scholar tools while OpenAlex,
    Crossref, EPO and the rest keep working, and dropping the server from
    rotation does not revive it -- so this belongs in ``get_server_info``
    rather than in a readiness check that would answer 503 for the whole
    server over one upstream (#229).

    Attributes:
        configured: Whether an API key was supplied at all.
        verdict: ``accepted`` or ``rejected``, from the latest response that
            said something about the key; None before the first.
        last_accepted: ISO-8601 UTC timestamp of the last response that
            showed the key accepted.
        last_rejected: ISO-8601 UTC timestamp of the last 403.
    """

    configured: bool = False
    verdict: str | None = None
    last_accepted: str | None = None
    last_rejected: str | None = None

    def bind(self, *, configured: bool) -> None:
        """Start a fresh record for a newly built client.

        Args:
            configured: Whether the client carries an API key.
        """
        self.configured = configured
        self.verdict = None
        self.last_accepted = None
        self.last_rejected = None

    def observe(self, status_code: int) -> None:
        """Record what one response shows about the key.

        Args:
            status_code: The HTTP status S2 answered with; a 429 or a 5xx
                leaves the record unchanged.
        """
        verdict = key_verdict(status_code)
        if verdict is None:
            return
        self.verdict = verdict
        if verdict == "accepted":
            self.last_accepted = _utc_now()
        else:
            self.last_rejected = _utc_now()

    @property
    def key_status(self) -> str:
        """A one-word statement of what S2 has shown about the key.

        ``not_configured`` (no key, anonymous tier), ``unknown`` (a key is
        set but S2 has not yet answered a request carrying it), ``accepted``
        or ``rejected`` (S2 answered the latest such request with 403).

        Returns:
            One of the four states above.
        """
        if not self.configured:
            return "not_configured"
        return self.verdict or "unknown"

    def as_dict(self) -> dict[str, Any]:
        """Render the status for ``get_server_info``.

        Returns:
            A JSON-safe mapping; both timestamps survive a change of verdict,
            so a reader can see that the key has been rejected before.
        """
        return {
            "key_configured": self.configured,
            "key_status": self.key_status,
            "last_accepted": self.last_accepted,
            "last_rejected": self.last_rejected,
        }


S2_KEY_STATUS = S2KeyStatus()
"""Process-wide record of what S2 has shown about the configured key.

A module singleton because the service builds exactly one S2 client per
process, and because ``get_server_info``'s provider is a zero-argument
callable registered in ``make_server`` -- long before the lifespan builds the
service, so there is nothing else for it to read.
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
    revoked or removed for inactivity. A 404 is S2 lacking a paper, which
    only the caller can act on, so it logs ``s2_not_found`` at INFO.

    Args:
        exc: The HTTP error raised by the S2 client.
    """
    status = exc.response.status_code
    detail = exc.response.text[:200]
    if status == 404:
        logger.info("s2_not_found status=404 detail=%s", detail)
    elif status == 403:
        logger.warning("s2_key_forbidden status=403 detail=%s", detail)
    else:
        logger.warning("s2_upstream_error status=%s detail=%s", status, detail)


# What a caller can do about an S2 HTTP status (#954). Each message says
# whether retrying can help and, where it cannot, what to change instead.
_NOT_HELD_DETAIL = (
    "Semantic Scholar holds no paper under an identifier in this request, so "
    "retrying will not help. Check the identifiers; get_paper resolves a DOI "
    "to Semantic Scholar's paper id."
)
_THROTTLED_DETAIL = "Semantic Scholar is throttling requests; retry this call later."
_SERVER_FAULT_DETAIL = (
    "Semantic Scholar failed to answer; the request was fine, so retry this call later."
)
_ACCESS_REFUSED_DETAIL = (
    "Semantic Scholar refused this server's access, so retrying will not help. "
    "Tell the user; only the operator can fix it."
)
_REJECTED_DETAIL = (
    "Semantic Scholar rejected the request, so retrying it unchanged will not "
    "help. Check the identifiers and parameters."
)


def _s2_outcome(status: int) -> tuple[str, bool, str]:
    """Classify an S2 HTTP status as ``(error, retryable, detail)``."""
    if status == 404:
        return "not_found", False, _NOT_HELD_DETAIL
    if status == 429:
        return "rate_limited", True, _THROTTLED_DETAIL
    if status >= 500:
        return "upstream_error", True, _SERVER_FAULT_DETAIL
    if status in (401, 403):
        return "upstream_error", False, _ACCESS_REFUSED_DETAIL
    return "upstream_error", False, _REJECTED_DETAIL


def s2_status_payload(status: int) -> dict[str, Any]:
    """Build the caller-facing payload for an S2 HTTP status, without logging.

    The provider registry uses it for an S2 it skipped while S2 cooled down
    (a throttle it did not have to ask about), so that answer reads like the
    429 S2 would have sent.

    Args:
        status: The HTTP status S2 answered, or would have.

    Returns:
        The mapping :func:`s2_error_payload` returns for *status*.
    """
    error, retryable, detail = _s2_outcome(status)
    return {
        "error": error,
        "source": "s2",
        "status": status,
        "retryable": retryable,
        "detail": detail,
    }


def s2_error_payload(exc: httpx.HTTPStatusError) -> dict[str, Any]:
    """Log an S2 upstream HTTP error and build the caller-facing payload.

    Logs full detail server-side via :func:`log_s2_error`. The returned
    mapping intentionally omits the raw upstream response body — LLM callers
    get a generic, non-leaking message; operators get full detail from the
    log line.

    The payload says whether retrying later can help and whether S2 lacks
    the paper (#954): a 404 is ``not_found`` and a 429 ``rate_limited``; a
    5xx is a retryable ``upstream_error``, any other status one that
    retrying does not cure.

    Args:
        exc: The HTTP error raised by the S2 client.

    Returns:
        ``{"error": "not_found" | "rate_limited" | "upstream_error",
        "source": "s2", "status": <code>, "retryable": <bool>,
        "detail": <what to do next>}``.
    """
    log_s2_error(exc)
    return s2_status_payload(exc.response.status_code)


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

#: The least time worth sending a request with a deadline: a shorter one
#: would time out on a healthy S2 and start the failure hold for nothing.
_MIN_REQUEST_S = 1.0


def _key_observer(
    status: S2KeyStatus,
) -> Callable[[httpx.Response], Awaitable[None]]:
    """Build the response hook that reports each answer to *status*.

    An httpx response hook, so every request the client sends is seen once,
    whichever method sent it and before any retry logic reads the status.

    Args:
        status: The record to update.

    Returns:
        The hook to register under the client's ``response`` event.
    """

    async def _observe(response: httpx.Response) -> None:
        status.observe(response.status_code)

    return _observe


class S2Client:
    """Async client for the Semantic Scholar Graph API.

    Args:
        api_key: Optional S2 API key. Enables higher rate limits.
        delay: Inter-request delay in seconds. Defaults to 1.1s with or
            without a key.
        key_status: The record to keep current with what each response shows
            about the key. Bound afresh here; a keyless client only marks it
            not configured.
    """

    def __init__(
        self,
        api_key: str | None,
        delay: float | None = None,
        *,
        key_status: S2KeyStatus | None = None,
    ) -> None:
        self._api_key = api_key
        if delay is None:
            delay = 1.1
        self._limiter = RateLimiter(delay=delay)
        self._hold = FailureHold()
        headers: dict[str, str] = {"User-Agent": "scholar-mcp/0.1"}
        if api_key:
            headers["x-api-key"] = api_key
        event_hooks: dict[str, list[Any]] = {}
        if key_status is not None:
            key_status.bind(configured=bool(api_key))
            if api_key:
                event_hooks["response"] = [_key_observer(key_status)]
        self._client = httpx.AsyncClient(
            base_url=_S2_BASE, headers=headers, timeout=30.0, event_hooks=event_hooks
        )

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    @property
    def limiter(self) -> RateLimiter:
        """Expose the rate limiter for external use (e.g. background tasks)."""
        return self._limiter

    @property
    def failure_hold(self) -> FailureHold:
        """Expose how long a caller with another source should skip S2."""
        return self._hold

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
            return await with_s2_retry(_call, self._limiter, hold=self._hold)  # type: ignore[no-any-return]
        return await with_s2_try_once(_call, self._limiter, hold=self._hold)  # type: ignore[no-any-return]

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
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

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
        retry: bool = True,
    ) -> dict[str, Any]:
        """Search the S2 corpus by relevance (``/paper/search``).

        The endpoint ranks by relevance only and takes no ``sort`` (#831).

        Args:
            query: Search query string.
            fields: Comma-separated field names.
            limit: Max results per page.
            offset: Pagination offset.
            year: Year range string (e.g. ``"2010-2020"``).
            fieldsOfStudy: Comma-separated fields of study filter.
            venue: Venue filter string.
            minCitationCount: Minimum citation count filter.
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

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
        )

    async def search_papers_bulk(
        self,
        query: str,
        *,
        fields: str,
        sort: str | None = None,
        token: str | None = None,
        year: str | None = None,
        min_citation_count: int | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        """Match papers by keyword over ``/paper/search/bulk``.

        The endpoint matches stemmed terms in title and abstract, with boolean
        syntax, ranks nothing, and answers with up to 1,000 papers whatever
        ``limit`` asks for; ``token`` continues after them (#831).

        Args:
            query: Bulk query syntax.
            fields: Comma-separated field names; ``tldr`` is rejected.
            sort: ``field:order`` over ``citationCount``, ``publicationDate``
                or ``paperId``; ``None`` for the endpoint's ``paperId`` order.
            token: Continuation token from the previous page.
            year: Year range string (e.g. ``"2010-2020"``).
            min_citation_count: Minimum citation count filter.
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

        Returns:
            Dict with ``data``, an estimated ``total`` and, when more papers
            match, ``token``.
        """
        return await self._get(
            "/paper/search/bulk",
            retry=retry,
            query=query,
            fields=fields,
            sort=sort,
            token=token,
            year=year,
            minCitationCount=min_citation_count,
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
            retry: If False (the default), ask once: raise
                :class:`RateLimitedError` on a 429, or without a request while
                a cooldown holds.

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
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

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
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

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
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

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
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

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
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.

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
            return await with_s2_retry(_call, self._limiter, hold=self._hold)  # type: ignore[no-any-return]
        return await with_s2_try_once(_call, self._limiter, hold=self._hold)  # type: ignore[no-any-return]

    async def batch_resolve(
        self,
        ids: list[str],
        *,
        fields: str,
        retry: bool = True,
        deadline: float | None = None,
    ) -> list[PaperRecord | None]:
        """Resolve a batch of paper IDs using the S2 batch endpoint.

        Args:
            ids: List of S2 paper IDs or DOIs (prefixed with ``DOI:``).
            fields: Comma-separated field names.
            retry: If False, ask once: raise :class:`RateLimitedError` on a
                429, or without a request while a cooldown holds.
            deadline: Event-loop time by which S2 must answer. The request
                times out at it, which counts as S2 not answering; when less
                than a second is left once the request's turn comes, it is
                not sent and :class:`TimeoutError` is raised instead, so time
                spent queueing never counts against S2.

        Returns:
            List of paper records (None for unresolved items, preserving order).
            A batch none of whose ids S2 knows gives ``None`` for each: S2
            answers it with a 400 rather than a list of nulls (#729).

        Raises:
            TimeoutError: When *deadline* left too little time to send.
        """

        async def _call() -> list[PaperRecord | None]:
            r = await self._client.post(
                "/paper/batch",
                json={"ids": [s2_paper_id(i) for i in ids]},
                params={"fields": fields},
                timeout=_time_left(deadline),
            )
            if r.status_code == 400 and _NO_VALID_IDS in r.text:
                return [None] * len(ids)
            r.raise_for_status()
            return r.json()  # type: ignore[no-any-return]

        if retry:
            return await with_s2_retry(_call, self._limiter, hold=self._hold)  # type: ignore[no-any-return]
        return await with_s2_try_once(_call, self._limiter, hold=self._hold)  # type: ignore[no-any-return]


def _time_left(deadline: float | None) -> float | UseClientDefault:
    """Return the request timeout a *deadline* leaves, or the client default.

    Args:
        deadline: Event-loop time by which the answer is needed, or None.

    Returns:
        The seconds left, or the client's own timeout when there is no
        deadline.

    Raises:
        TimeoutError: When less than :data:`_MIN_REQUEST_S` is left: a
            request that short would time out on a healthy S2 and start
            the failure hold for nothing.
    """
    if deadline is None:
        return httpx.USE_CLIENT_DEFAULT
    left = deadline - asyncio.get_running_loop().time()
    if left < _MIN_REQUEST_S:
        raise TimeoutError
    return left


async def _keepalive_ping(client: S2Client) -> bool:
    """Fire one keepalive ping and log whatever came back.

    The ping stays single-shot (``retry=False``): hammering an endpoint that
    is throttling helps nobody, and the caller shortens the cycle instead.
    The client's response hook records what the answer shows about the key.
    Only ``asyncio.CancelledError`` escapes.

    Args:
        client: The S2 client to ping.

    Returns:
        True when S2 answered the ping and accepted the key, so the key had
        its activity.
    """
    try:
        await client.get_paper(KEEPALIVE_PAPER_ID, fields="paperId", retry=False)
    except RateLimitedError:
        # get_paper(retry=False) raises this (not HTTPStatusError) on a 429,
        # or without a request while the shared cooldown holds.
        logger.warning("s2_keepalive_rate_limited")
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 403:
            logger.error("s2_keepalive_key_forbidden", exc_info=True)
        elif key_verdict(code) == "accepted":
            logger.debug("s2_keepalive_ok status=%s", code)
            return True
        else:
            logger.warning("s2_keepalive_failed status=%s", code, exc_info=True)
    except httpx.HTTPError:
        logger.warning("s2_keepalive_failed status=network_error", exc_info=True)
    else:
        logger.debug("s2_keepalive_ok")
        return True
    return False


async def run_keepalive(client: S2Client) -> None:
    """Ping S2 periodically to keep the API key from being removed for inactivity.

    Semantic Scholar may remove API keys that see no traffic for 60 days.
    The loop pings immediately on startup, then sleeps
    :data:`KEEPALIVE_INTERVAL_SECONDS` after a ping S2 answered and only
    :data:`KEEPALIVE_RETRY_INTERVAL_SECONDS` after one it did not, so a
    single throttled ping no longer costs a whole cycle.

    A 403 is logged at ERROR (``s2_keepalive_key_forbidden``) on every ping
    that draws one; a 429 is logged at WARNING and says nothing about the
    key (#882). Each iteration's failure is caught and logged so one bad
    cycle never stops future ones; only ``asyncio.CancelledError`` (server
    shutdown) propagates out.

    Args:
        client: The S2 client to ping; its key status records what each
            answer showed, so ``get_server_info`` reports it (#229).
    """
    while True:
        if await _keepalive_ping(client):
            await asyncio.sleep(KEEPALIVE_INTERVAL_SECONDS)
        else:
            await asyncio.sleep(KEEPALIVE_RETRY_INTERVAL_SECONDS)
