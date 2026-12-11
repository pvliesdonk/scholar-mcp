"""The paper providers behind the registry: Semantic Scholar and OpenAlex.

``paper.lookup`` is routed S2 first, then OpenAlex (#940). While S2 cools
down after a throttle the route skips it without a request, and otherwise
asks it once, without retrying, so a paper OpenAlex holds is answered at once
whatever state S2 is in. That holds for a DOI, an arXiv id, a PMID and a
PMCID (#941). An OpenAlex work id goes to OpenAlex alone. An identifier only
S2 resolves has a route of S2 alone, so it waits on S2 and defers to a job
exactly as before. :func:`lookup_batch` routes each entry of a batch by the
same rule (#942).

Each provider reads its client from the service when called, not when
built, so a test that replaces ``service.s2`` or ``service.openalex``
replaces the provider's client too.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

import httpx

from ._crossref_client import crossref_work_to_paper
from ._doi_fallback import (
    ARXIV,
    DOI,
    OPENALEX,
    PMCID,
    PMID,
    BatchEntry,
    identifier_kind,
    openalex_batch,
    openalex_lookup,
)
from ._openalex_client import (
    OpenAlexRefusedError,
    openalex_refusal_payload,
    work_to_paper,
)
from ._paper_cache import PaperFetcher, resolve_paper
from ._providers import (
    Absent,
    Answered,
    Capability,
    Outcome,
    Provider,
    Refused,
    Registry,
    Request,
    RouteResult,
    check_routes,
    parse_routes,
)
from ._rate_limiter import RateLimitedError
from ._s2_augmenter import augment_from_s2
from ._s2_client import FIELD_SETS, s2_error_payload, s2_status_payload

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ._protocols import CacheProtocol
    from ._record_types import PaperRecord
    from .domain import Service

logger = logging.getLogger(__name__)

PAPER_LOOKUP = "paper.lookup"

#: A batch of lookups, answered by :func:`lookup_batch` with as few requests
#: as each provider allows rather than through :meth:`Registry.ask`.
PAPER_LOOKUP_BATCH = "paper.lookup.batch"

#: Finding the one paper a title or citation names (#951).
PAPER_KNOWN_ITEM = "paper.search.known_item"

#: The operations of the search capabilities, as a :class:`Capability`
#: names them.
KNOWN_ITEM_OP = "search.known_item"
TOPICAL_OP = "search.topical"
FILTERED_OP = "search.filtered"

#: Input kind of a title or citation string.
TITLE = "title"

#: Ranking papers by relevance to free text, as ``search_papers`` does (#952).
PAPER_TOPICAL = "paper.search.topical"

#: Input kind of a search every provider on the topical route can run.
QUERY = "query"

#: Input kind of a search only S2 can run: it filters by venue or field of
#: study, which OpenAlex is not asked to match, or reads past
#: :data:`OPENALEX_SEARCH_WINDOW`.
QUERY_S2_ONLY = "query.s2"

#: Listing papers whose title or abstract holds the query, most cited or
#: newest first, as ``search_papers_bulk`` does (#953).
PAPER_FILTERED = "paper.search.filtered"

#: Each ``search_papers_bulk`` order as S2's bulk search spells it.
S2_BULK_SORTS: dict[str, str | None] = {
    "citations": "citationCount:desc",
    "newest": "publicationDate:desc",
    "none": None,
}

#: Each ``search_papers_bulk`` order as OpenAlex spells it; ``none`` leaves
#: OpenAlex's relevance order.
OPENALEX_SORTS: dict[str, str | None] = {
    "citations": "cited_by_count:desc",
    "newest": "publication_date:desc",
    "none": None,
}

#: How deep into a ranking OpenAlex is asked to read: one request of up to
#: 100 works, OpenAlex's largest documented page, cut to the page the caller
#: asked for.
OPENALEX_SEARCH_WINDOW = 100

#: Input kind of an identifier only S2 resolves (its own id, ``ACM:``,
#: ``CorpusId:`` ...); the kinds OpenAlex also takes come from
#: :func:`~scholar_mcp._doi_fallback.identifier_kind`.
S2_NATIVE = "s2"

#: The automatic order of a paper route: OpenAlex first (#949), because a
#: lookup by identifier costs it nothing, and S2 next for what it lacks.
OPENALEX_FIRST = ("openalex", "s2")

#: The automatic order when S2 is the deployment's only keyed source.
S2_FIRST = ("s2", "openalex")


def default_paper_routes(
    *, s2_keyed: bool, openalex_keyed: bool
) -> dict[str, tuple[str, ...]]:
    """Return each paper capability's automatic route.

    OpenAlex goes first unless S2 has a key and OpenAlex has none: a keyless
    OpenAlex client shares its per-second limit with its IP address, so a
    keyed S2 is the steadier first source there. The order is fixed at
    start; health only skips a provider, it never reorders the route.

    Args:
        s2_keyed: Whether the deployment has a Semantic Scholar key.
        openalex_keyed: Whether the deployment has an OpenAlex key.

    A known-item search asks S2 first only with a key, then CrossRef, which
    spends no credits, then OpenAlex only with a key, because a keyless
    OpenAlex budget holds about a hundred searches a day for every client
    on the address. A topical or filtered search asks S2, then OpenAlex only
    with a key, for the same reason.

    Returns:
        Each paper capability with its order.
    """
    order = S2_FIRST if s2_keyed and not openalex_keyed else OPENALEX_FIRST
    known_item = ("s2",) * s2_keyed + ("crossref",) + ("openalex",) * openalex_keyed
    return {
        PAPER_LOOKUP: order,
        PAPER_LOOKUP_BATCH: order,
        PAPER_KNOWN_ITEM: known_item,
        PAPER_TOPICAL: ("s2",) + ("openalex",) * openalex_keyed,
        PAPER_FILTERED: ("s2",) + ("openalex",) * openalex_keyed,
    }


def _unasked(status_class: int) -> dict[str, Any]:
    """Return S2's payload for *status_class* when S2 sent no status.

    S2 was skipped during a cooldown, or never answered, so ``status`` is
    null rather than a code S2 did not send.

    Args:
        status_class: The status whose meaning applies: 429 for a throttle,
            503 for an S2 that did not answer.

    Returns:
        The payload, with ``status: None``.
    """
    return {**s2_status_payload(status_class), "status": None}


def input_kind(identifier: str) -> str:
    """Return the input kind of a paper identifier.

    Args:
        identifier: What the caller passed.

    Returns:
        The kind :func:`~scholar_mcp._doi_fallback.identifier_kind` names,
        else :data:`S2_NATIVE`.
    """
    parsed = identifier_kind(identifier)
    return parsed[0] if parsed else S2_NATIVE


class S2PaperProvider(Provider):
    """Semantic Scholar, as a provider of paper records.

    Args:
        service: The service whose S2 client and cache it uses.
    """

    name = "s2"
    capabilities: tuple[Capability, ...] = (
        Capability(
            "paper",
            "lookup",
            frozenset({DOI, ARXIV, PMID, PMCID, S2_NATIVE}),
            cost="free",
        ),
        Capability(
            "paper",
            "lookup.batch",
            frozenset({DOI, ARXIV, PMID, PMCID, S2_NATIVE}),
            cost="list",
        ),
        Capability("paper", KNOWN_ITEM_OP, frozenset({TITLE}), cost="list"),
        Capability("paper", TOPICAL_OP, frozenset({QUERY, QUERY_S2_ONLY}), cost="list"),
        Capability(
            "paper", FILTERED_OP, frozenset({QUERY, QUERY_S2_ONLY}), cost="list"
        ),
    )

    #: Asked as the last provider, S2 waits out a throttle and may defer.
    waits = True

    def __init__(self, service: Service) -> None:
        self._service = service

    def unavailable(
        self,
        capability: Capability,  # noqa: ARG002  # one health for every capability
    ) -> Refused | None:
        """Refuse without a request while S2 cools down or recently failed.

        S2 keeps one health for every capability: its shared limiter has one
        cooldown for every request.

        Args:
            capability: The capability asked; S2's health does not depend on it.

        Returns:
            A throttle refusal while the shared cooldown holds, else an
            unanswered-S2 refusal while the failure hold does (#959), each
            with its remaining seconds; or None.
        """
        limiter, hold = self._service.s2.limiter, self._service.s2.failure_hold
        if limiter.cooling_down():
            return Refused(self.name, _unasked(429), limiter.cooldown_remaining())
        if hold.holding():
            return Refused(self.name, _unasked(503), hold.remaining())
        return None

    async def call(
        self,
        capability: Capability,
        request: Request,
        *,
        last: bool,
    ) -> Outcome:
        """Look the paper up in S2, through the paper cache, or match a title.

        Args:
            capability: The capability asked: a lookup, a topical or
                filtered search, or a known-item search, which is asked once
                wherever S2 stands.
            request: What is asked.
            last: Whether S2 ends the route. Only then may a lookup or a
                topical or filtered search retry a throttle and so defer the
                calling tool to a job.

        Returns:
            The outcome of the lookup.
        """
        s2, cache = self._service.s2, self._service.cache
        if capability.operation == KNOWN_ITEM_OP:
            return await self._match_title(request)
        if capability.operation in (TOPICAL_OP, FILTERED_OP):
            return await self._search(capability.operation, request, last=last)
        if last:
            return await self._resolve(cache, s2.get_paper, request.identifier)
        # A try-once never waits out a cooldown, so it never signals the
        # tool's retry context and cannot turn this call into a job.
        try:
            return await self._resolve(
                cache, partial(s2.get_paper, retry=False), request.identifier
            )
        except RateLimitedError as exc:
            # A 429 S2 sent, or a cooldown the limiter refused to wait out.
            payload = s2_status_payload(429) if exc.__cause__ else _unasked(429)
            return Refused(self.name, payload, s2.limiter.cooldown_remaining())
        except httpx.TransportError as exc:
            logger.warning(
                "s2_transport_error operation=paper_lookup identifier=%s detail=%s",
                request.identifier,
                type(exc).__name__,
            )
            return Refused(self.name, _unasked(503))

    async def _search(self, operation: str, request: Request, *, last: bool) -> Outcome:
        """Search S2; wait out a throttle only as the last provider.

        Args:
            operation: ``search.topical`` for the relevance search,
                ``search.filtered`` for the bulk search.
            request: The query, the field set and ``options``. A topical
                search reads ``limit`` and ``offset``, a filtered one
                ``sort`` and ``token``; both read the optional
                ``year_start``, ``year_end`` and ``min_citations``, and a
                topical one ``fields_of_study`` and ``venue``.
            last: Whether S2 ends the route. Only then may it retry a
                throttle and so defer the calling tool to a job.

        Returns:
            S2's answer as sent, with ``source``. An empty page is an
            answer: S2 ran the search and nothing matched.
        """
        s2, options = self._service.s2, request.options
        year = s2_year_range(options.get("year_start"), options.get("year_end"))
        fetch = (
            partial(
                s2.search_papers_bulk,
                sort=S2_BULK_SORTS[options["sort"]],
                token=options.get("token"),
                year=year,
                min_citation_count=options.get("min_citations"),
            )
            if operation == FILTERED_OP
            else partial(
                s2.search_papers,
                limit=options["limit"],
                offset=options["offset"],
                year=year,
                fieldsOfStudy=options.get("fields_of_study"),
                venue=options.get("venue"),
                minCitationCount=options.get("min_citations"),
            )
        )
        try:
            page = await fetch(request.identifier, fields=request.fields, retry=last)
        except RateLimitedError as exc:
            # Only a try-once raises this: the retrying path waits instead.
            payload = s2_status_payload(429) if exc.__cause__ else _unasked(429)
            return Refused(self.name, payload, s2.limiter.cooldown_remaining())
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return Absent(self.name)
            return Refused(self.name, s2_error_payload(exc))
        except httpx.TransportError as exc:
            if last:
                raise
            logger.warning(
                "s2_transport_error operation=%s detail=%s",
                operation,
                type(exc).__name__,
            )
            return Refused(self.name, _unasked(503))
        return Answered(self.name, {**page, "source": self.name})

    async def _match_title(self, request: Request) -> Outcome:
        """Match a title with ``/paper/search/match``, asked once, never waiting.

        Args:
            request: The title, and the field set to shape the hit to.

        Returns:
            S2's closest title, or absence when it found none.
        """
        s2 = self._service.s2
        try:
            paper = await s2.match_title(request.identifier, fields=request.fields)
        except RateLimitedError as exc:
            payload = s2_status_payload(429) if exc.__cause__ else _unasked(429)
            return Refused(self.name, payload, s2.limiter.cooldown_remaining())
        except httpx.HTTPStatusError as exc:
            return Refused(self.name, s2_error_payload(exc))
        except httpx.TransportError as exc:
            logger.warning(
                "s2_transport_error operation=title_match detail=%s",
                type(exc).__name__,
            )
            return Refused(self.name, _unasked(503))
        if paper is None:
            return Absent(self.name)
        return Answered(self.name, {**paper, "source": self.name})

    async def _resolve(
        self, cache: CacheProtocol, fetch: PaperFetcher, identifier: str
    ) -> Outcome:
        """Resolve through the cache; read S2's HTTP errors as outcomes."""
        try:
            paper = await resolve_paper(cache, fetch, identifier)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return Absent(self.name)
            return Refused(self.name, s2_error_payload(exc))
        return Answered(self.name, dict(paper))


def topical_kind(options: Mapping[str, Any]) -> str:
    """Return the input kind of a topical search with these options.

    Args:
        options: The search's options: ``limit`` and ``offset``, and
            optionally ``venue`` and ``fields_of_study``.

    Returns:
        :data:`QUERY_S2_ONLY` for a venue or field-of-study filter, or a page
        past :data:`OPENALEX_SEARCH_WINDOW`; else :data:`QUERY`.
    """
    if options.get("venue") or options.get("fields_of_study"):
        return QUERY_S2_ONLY
    if options["offset"] + options["limit"] > OPENALEX_SEARCH_WINDOW:
        return QUERY_S2_ONLY
    return QUERY


#: Characters of S2's bulk query syntax OpenAlex reads otherwise or not at
#: all: ``|`` for or, ``*`` for a prefix, ``~`` for fuzziness, ``+`` for and.
_S2_BULK_OPERATORS = frozenset("|*~+")

#: Words OpenAlex reads as operators and S2's bulk search as plain words.
_OPENALEX_OPERATOR_WORDS = frozenset({"AND", "OR", "NOT"})


def filtered_kind(query: str, options: Mapping[str, Any]) -> str:
    """Return the input kind of a filtered search for *query* and *options*.

    OpenAlex reads quoted phrases, parentheses and plain words as S2's bulk
    search does, so only those reach it.

    Args:
        query: The bulk query.
        options: The search's options: ``limit`` and ``offset``, and
            optionally ``token``.

    Returns:
        :data:`QUERY_S2_ONLY` for a continuation ``token``, a page past
        :data:`OPENALEX_SEARCH_WINDOW`, or a query using S2's ``|``, ``*``,
        ``~``, ``+`` or ``-`` syntax or OpenAlex's ``AND``, ``OR`` or
        ``NOT``; else :data:`QUERY`.
    """
    words = query.replace("(", " ").replace('"', " ").split()
    if (
        options.get("token")
        or options["offset"] + options["limit"] > OPENALEX_SEARCH_WINDOW
        or any(c in query for c in _S2_BULK_OPERATORS)
        or any(w.startswith("-") or w in _OPENALEX_OPERATOR_WORDS for w in words)
    ):
        return QUERY_S2_ONLY
    return QUERY


def s2_year_range(start: int | None, end: int | None) -> str | None:
    """Build S2's ``year`` filter from two optional bounds.

    Args:
        start: Earliest publication year, inclusive.
        end: Latest publication year, inclusive.

    Returns:
        ``"2020-2024"``, ``"2020-"`` or ``"-2024"``, or None without either.
    """
    if start is None and end is None:
        return None
    return f"{'' if start is None else start}-{'' if end is None else end}"


def with_external_ids(fields: str) -> str:
    """Return *fields* with ``externalIds`` added when it lacks it.

    Args:
        fields: Comma-separated S2 field names.

    Returns:
        The field names, ``externalIds`` among them.
    """
    return fields if "externalIds" in fields.split(",") else f"{fields},externalIds"


def openalex_search_filter(options: Mapping[str, Any]) -> str | None:
    """Spell a search's year and citation bounds as an OpenAlex ``filter``.

    Years become a ``publication_year`` range or bound and a positive
    minimum citation count a ``cited_by_count:>`` bound, the forms recorded
    in ``docs/design/reference/openalex-search-and-graph.md``.

    Args:
        options: The search's options; ``year_start``, ``year_end`` and
            ``min_citations`` are read, each optional.

    Returns:
        The comma-joined filter, or None when the search has no bound.
    """
    parts = []
    start, end = options.get("year_start"), options.get("year_end")
    if start is not None and end is not None:
        parts.append(f"publication_year:{start}-{end}")
    elif start is not None:
        parts.append(f"publication_year:>{start - 1}")
    elif end is not None:
        parts.append(f"publication_year:<{end + 1}")
    if (least := options.get("min_citations") or 0) > 0:
        parts.append(f"cited_by_count:>{least - 1}")
    return ",".join(parts) or None


_OPENALEX_UNREACHABLE: dict[str, Any] = {
    "error": "upstream_error",
    "source": "openalex",
    "status": None,
    "retryable": True,
    "detail": (
        "OpenAlex could not be reached; the request was fine, so retry this call later."
    ),
}


_OPENALEX_UNREADABLE: dict[str, Any] = {
    "error": "upstream_error",
    "source": "openalex",
    "status": None,
    "retryable": True,
    "detail": (
        "OpenAlex answered in a form the server could not read; retry this call later."
    ),
}


def _openalex_status_payload(status: int) -> dict[str, Any]:
    """Return the refusal for an OpenAlex error status other than 403 or 429.

    Args:
        status: The status OpenAlex answered with.

    Returns:
        ``upstream_error``, retryable for a 5xx only.
    """
    if status >= 500:
        retryable = True
        detail = (
            "OpenAlex failed to answer; the request was fine, so retry this call later."
        )
    else:
        retryable = False
        detail = (
            "OpenAlex rejected the request, so retrying it unchanged will not "
            "help. Check the identifier."
        )
    return {
        "error": "upstream_error",
        "source": "openalex",
        "status": status,
        "retryable": retryable,
        "detail": detail,
    }


class OpenAlexPaperProvider(Provider):
    """OpenAlex, as a provider of paper records.

    Args:
        service: The service whose OpenAlex client and cache it uses.
    """

    name = "openalex"
    capabilities: tuple[Capability, ...] = (
        Capability(
            "paper",
            "lookup",
            frozenset({DOI, ARXIV, PMID, PMCID, OPENALEX}),
            cost="free",
        ),
        Capability(
            "paper",
            "lookup.batch",
            frozenset({DOI, ARXIV, PMID, PMCID, OPENALEX}),
            cost="list",
        ),
        Capability("paper", KNOWN_ITEM_OP, frozenset({TITLE}), cost="search"),
        Capability("paper", TOPICAL_OP, frozenset({QUERY}), cost="search"),
        Capability("paper", FILTERED_OP, frozenset({QUERY}), cost="search"),
    )

    def __init__(self, service: Service) -> None:
        self._service = service

    #: OpenAlex is asked once whatever its position; it never waits.
    waits = False

    async def _search(self, request: Request) -> dict[str, Any]:
        """Run a relevance search in OpenAlex; return the page in S2's shape.

        One request of ``offset + limit`` works, cut to the page asked for;
        the route keeps ``offset + limit`` within
        :data:`OPENALEX_SEARCH_WINDOW`.

        Args:
            request: The query, the field set and ``options``.

        Returns:
            ``total`` (OpenAlex's count), ``data`` and ``source``. Each paper
            keeps ``externalIds``, its DOI and OpenAlex id among them,
            because it has no S2 ``paperId`` to be looked up by.
        """
        options = request.options
        offset, limit = options["offset"], options["limit"]
        params: dict[str, Any] = {
            "search": request.identifier,
            "per_page": max(1, offset + limit),
        }
        if filters := openalex_search_filter(options):
            params["filter"] = filters
        answer = await self._service.openalex.search_works(params)
        fields = with_external_ids(request.fields)
        return {
            "total": answer["meta"]["count"],
            "data": [
                work_to_paper(work, fields)
                for work in answer["results"][offset : offset + limit]
            ],
            "source": self.name,
        }

    async def _list(self, request: Request) -> dict[str, Any]:
        """List works whose title or abstract holds the query, in S2's shape.

        ``search.title_and_abstract`` matches where S2's bulk search does;
        works dated after today are left out, because OpenAlex holds some
        dated in the future. One request of ``offset + limit`` works, cut to
        the page asked for.

        Args:
            request: The query, the field set and ``options``: ``sort``,
                ``limit``, ``offset`` and the optional year and citation
                bounds.

        Returns:
            ``total`` (OpenAlex's count), ``data`` and ``source``, and
            ``next_offset`` while the count goes past the page and the page
            ends within :data:`OPENALEX_SEARCH_WINDOW`.
        """
        options = request.options
        offset, limit = options["offset"], options["limit"]
        today = datetime.now(UTC).date().isoformat()
        bounds = openalex_search_filter(options)
        params: dict[str, Any] = {
            "search.title_and_abstract": request.identifier,
            "filter": f"{bounds},to_publication_date:{today}"
            if bounds
            else f"to_publication_date:{today}",
            "per_page": max(1, offset + limit),
        }
        if sort := OPENALEX_SORTS[options["sort"]]:
            params["sort"] = sort
        answer = await self._service.openalex.search_works(params)
        total = answer["meta"]["count"]
        fields = with_external_ids(request.fields)
        page: dict[str, Any] = {
            "total": total,
            "data": [
                work_to_paper(work, fields)
                for work in answer["results"][offset : offset + limit]
            ],
            "source": self.name,
        }
        end = offset + limit
        if end < min(total, OPENALEX_SEARCH_WINDOW):
            page["next_offset"] = end
        return page

    def unavailable(self, capability: Capability) -> Refused | None:
        """Refuse without a request while the budget holds *capability*'s class.

        A lookup is a free call, so only a refusal that cooled every cost
        class holds it; a spent daily budget or a search limit does not
        (#950). A search is also held while the credits are under the reserve.

        Args:
            capability: The capability asked, whose cost class is checked.

        Returns:
            A throttle refusal with its remaining seconds, or None.
        """
        wait = self._service.openalex.budget.blocked(capability.cost)
        if wait is None:
            return None
        return Refused(
            self.name,
            openalex_refusal_payload(OpenAlexRefusedError(429, None, local=True)),
            wait,
        )

    async def call(
        self,
        capability: Capability,
        request: Request,
        *,
        last: bool,  # noqa: ARG002  # one request either way, never a retry
    ) -> Outcome:
        """Look the identifier up in OpenAlex, through the shared cache, or search.

        Args:
            capability: The capability asked: a lookup, a known-item search,
                or a topical or filtered search.
            request: What is asked.
            last: Unused: OpenAlex is asked once whatever its position.

        Returns:
            The outcome of the lookup.
        """
        record: dict[str, Any] | None
        try:
            if capability.operation == TOPICAL_OP:
                record = await self._search(request)
            elif capability.operation == FILTERED_OP:
                record = await self._list(request)
            elif capability.operation == KNOWN_ITEM_OP:
                work = await self._service.openalex.search_title(request.identifier)
                record = (
                    None
                    if work is None
                    else {**work_to_paper(work, request.fields), "source": self.name}
                )
            else:
                record = await openalex_lookup(
                    request.identifier, request.fields, self._service
                )
        except (OpenAlexRefusedError, httpx.HTTPError) as exc:
            return openalex_refusal(
                exc, request.identifier, operation=capability.operation
            )
        except (KeyError, ValueError) as exc:
            logger.warning(
                "openalex_unreadable operation=%s detail=%s",
                capability.operation,
                type(exc).__name__,
            )
            return Refused(self.name, dict(_OPENALEX_UNREADABLE))
        if record is None:
            return Absent(self.name)
        return Answered(self.name, record)


_CROSSREF_THROTTLED: dict[str, Any] = {
    "error": "rate_limited",
    "source": "crossref",
    "status": 429,
    "retryable": True,
}


def _crossref_failure(exc: Exception) -> dict[str, Any]:
    """Return CrossRef's refusal payload for an error status or a failed request.

    A lost connection or an unreadable answer has no status and may pass.
    """
    status = (
        exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
    )
    return {
        "error": "upstream_error",
        "source": "crossref",
        "status": status,
        "retryable": status is None or status >= 500,
    }


class CrossrefPaperProvider(Provider):
    """CrossRef, as a provider of known-item search (#951).

    It spends no credits, only its public pool's one query a second, so a
    known-item route asks it before OpenAlex.

    Args:
        service: The service whose CrossRef client it uses.
    """

    name = "crossref"
    capabilities: tuple[Capability, ...] = (
        Capability("paper", KNOWN_ITEM_OP, frozenset({TITLE}), cost="list"),
    )
    #: Asked once whatever its position; a throttle is not waited out.
    waits = False

    def __init__(self, service: Service) -> None:
        self._service = service

    def unavailable(
        self,
        capability: Capability,  # noqa: ARG002  # one capability, one pool
    ) -> Refused | None:
        """Refuse without a request while CrossRef's queries cool down.

        Args:
            capability: The capability asked.

        Returns:
            A throttle refusal with its remaining seconds, or None.
        """
        limiter = self._service.crossref.list_limiter
        if not limiter.cooling_down():
            return None
        return Refused(
            self.name,
            {**_CROSSREF_THROTTLED, "status": None},
            limiter.cooldown_remaining(),
        )

    async def call(
        self,
        capability: Capability,  # noqa: ARG002  # known-item search only
        request: Request,
        *,
        last: bool,  # noqa: ARG002  # one request either way
    ) -> Outcome:
        """Ask CrossRef's ``query.bibliographic`` for the title, once.

        Args:
            capability: The capability asked.
            request: The title, and the field set to shape the hit to.
            last: Unused: CrossRef is asked once whatever its position.

        Returns:
            CrossRef's first work, or absence when it found none.
        """
        crossref = self._service.crossref
        try:
            work = await crossref.match_bibliographic(request.identifier)
        except RateLimitedError as exc:
            # Unchained, the cooldown refused it and CrossRef was not asked.
            status = 429 if exc.__cause__ else None
            return Refused(
                self.name,
                {**_CROSSREF_THROTTLED, "status": status},
                crossref.list_limiter.cooldown_remaining(),
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.warning(
                "crossref_error operation=title_match detail=%s", type(exc).__name__
            )
            return Refused(self.name, _crossref_failure(exc))
        if work is None:
            return Absent(self.name)
        record = crossref_work_to_paper(work, request.fields)
        return Answered(self.name, {**record, "source": self.name})


def openalex_refusal(
    exc: OpenAlexRefusedError | httpx.HTTPError,
    identifier: str,
    *,
    log: bool = True,
    operation: str = "paper_lookup",
) -> Refused:
    """Read what an OpenAlex lookup raised as OpenAlex's refusal.

    Args:
        exc: The refusal, error status or transport error.
        identifier: What the caller passed, for the log.
        log: Whether to log the error; False when it was already logged
            for another entry of the same failed request.
        operation: What OpenAlex was asked, for the log.

    Returns:
        The refusal, with the payload the caller reports.
    """
    if isinstance(exc, OpenAlexRefusedError):
        return Refused(
            OpenAlexPaperProvider.name,
            openalex_refusal_payload(exc),
            exc.retry_after_s,
        )
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if log:
            logger.warning(
                "openalex_error operation=%s identifier=%s status=%s",
                operation,
                identifier,
                status,
            )
        return Refused(OpenAlexPaperProvider.name, _openalex_status_payload(status))
    if log:
        logger.warning(
            "openalex_transport_error operation=%s identifier=%s detail=%s",
            operation,
            identifier,
            type(exc).__name__,
        )
    return Refused(OpenAlexPaperProvider.name, dict(_OPENALEX_UNREACHABLE))


async def lookup_batch(
    service: Service, identifiers: list[str], fields: str
) -> list[RouteResult]:
    """Resolve many paper identifiers along the ``paper.lookup.batch`` route.

    Each entry is routed as :class:`Registry` routes one lookup, over the
    providers of the route that take its kind, in route order. Each provider
    answers the entries still open in as few requests as it allows: S2 in one
    ``/paper/batch`` request, OpenAlex in list calls
    (:func:`openalex_batch`). When no provider after S2 in an entry's route
    can answer now (S2 is its last provider, or OpenAlex's budget holds the
    batch), the request waits on S2 and can defer the calling tool to a job, as a single
    lookup would; the other entries ride in the same request, which costs
    the call no time. Otherwise S2 is skipped while it is held and asked
    once without waiting.

    Args:
        service: The service whose clients and registry answer.
        identifiers: The caller's paper identifiers.
        fields: The S2 field set, which OpenAlex records are mapped onto too.

    Returns:
        One route result per identifier, in order.
    """
    held = _held_batch_providers(service)
    routes = [
        [
            provider.name
            for provider, _ in service.registry.route(
                PAPER_LOOKUP_BATCH, input_kind(identifier)
            )
        ]
        for identifier in identifiers
    ]
    order = service.registry.order(PAPER_LOOKUP_BATCH)
    outcomes: dict[str, dict[int, Outcome]] = {}
    answered: set[int] = set()
    for name in order:
        positions = [
            i for i, route in enumerate(routes) if name in route and i not in answered
        ]
        if name == S2PaperProvider.name:
            # S2 waits for an entry no provider after it can answer now (#989).
            later = {
                i
                for i in positions
                if any(p not in held for p in routes[i][routes[i].index(name) + 1 :])
            }
            found = await _s2_batch(service, identifiers, positions, later, fields)
        else:
            found = await _openalex_batch(service, identifiers, positions, fields)
        outcomes[name] = found
        answered |= {i for i, o in found.items() if isinstance(o, Answered)}
    results = [
        _route_result(*(outcomes[name].get(i) for name in order))
        for i in range(len(identifiers))
    ]
    await augment_from_s2(results, fields, service)
    return results


def _held_batch_providers(service: Service) -> set[str]:
    """Name the batch route's providers that never wait and cannot answer now.

    Args:
        service: The service whose registry holds the route.

    Returns:
        The names; S2, which waits, is never among them.
    """
    return {
        provider.name
        for provider, capability in service.registry.route(PAPER_LOOKUP_BATCH, DOI)
        if not provider.waits and provider.unavailable(capability) is not None
    }


async def _openalex_batch(
    service: Service, identifiers: list[str], positions: list[int], fields: str
) -> dict[int, Outcome]:
    """Ask OpenAlex for the entries at *positions*, in as few list calls as it allows.

    Args:
        service: The service whose OpenAlex client answers.
        identifiers: The caller's paper identifiers.
        positions: The entries still open that OpenAlex takes.
        fields: The S2 field set the records are mapped onto.

    Returns:
        OpenAlex's outcome for each entry at *positions*.
    """
    if not positions:
        return {}
    entries = await openalex_batch([identifiers[i] for i in positions], fields, service)
    logged: set[int] = set()
    return {
        i: _openalex_outcome(entry, identifiers[i], logged)
        for i, entry in zip(positions, entries, strict=True)
    }


def _openalex_outcome(entry: BatchEntry, identifier: str, logged: set[int]) -> Outcome:
    """Read one :func:`openalex_batch` entry as OpenAlex's outcome.

    A failed list call ends every entry it carried with the same error, which
    is logged once, under the first of them; *logged* holds the ids of the
    errors already logged.
    """
    if isinstance(entry, OpenAlexRefusedError | httpx.HTTPError):
        first = id(entry) not in logged
        logged.add(id(entry))
        return openalex_refusal(entry, identifier, log=first)
    if entry is None:
        return Absent(OpenAlexPaperProvider.name)
    return Answered(OpenAlexPaperProvider.name, entry)


def _route_result(*outcomes: Outcome | None) -> RouteResult:
    """Combine one entry's outcomes, in route order, as the registry would."""
    consulted: list[str] = []
    for outcome in outcomes:
        if isinstance(outcome, Answered):
            return RouteResult(outcome, (), tuple(consulted))
        if outcome is not None:
            consulted.append(outcome.provider)
    refusals = tuple(o for o in outcomes if isinstance(o, Refused))
    return RouteResult(None, refusals, tuple(consulted))


async def _s2_batch(
    service: Service,
    identifiers: list[str],
    positions: list[int],
    fallback: set[int],
    fields: str,
) -> dict[int, Outcome]:
    """Ask S2 for the identifiers at *positions*, by the routing rule.

    One request answers every entry. It waits on S2 when an entry has S2 as
    its last provider, and is otherwise skipped or sent once.

    Args:
        service: The service whose S2 client answers.
        identifiers: The caller's paper identifiers.
        positions: The entries S2 takes.
        fallback: The entries a later provider can answer if S2 does not.
        fields: The S2 field set.

    Returns:
        S2's outcome for each entry at *positions*.
    """
    if not positions:
        return {}
    if not fallback.issuperset(positions):
        return await _s2_batch_waiting(service, identifiers, positions, fields)
    provider = S2PaperProvider(service)
    refusal = provider.unavailable(provider.capabilities[1])
    if refusal is None:
        try:
            records = await service.s2.batch_resolve(
                [identifiers[i] for i in positions], fields=fields, retry=False
            )
            return _s2_outcomes(positions, records)
        except RateLimitedError as exc:
            payload = s2_status_payload(429) if exc.__cause__ else _unasked(429)
            refusal = Refused(
                S2PaperProvider.name, payload, service.s2.limiter.cooldown_remaining()
            )
        except (httpx.HTTPStatusError, httpx.TransportError) as exc:
            refusal = _s2_batch_refusal(exc, len(positions))
    return dict.fromkeys(positions, refusal)


async def _s2_batch_waiting(
    service: Service, identifiers: list[str], positions: list[int], fields: str
) -> dict[int, Outcome]:
    """Ask S2 for the entries at *positions*, retrying and waiting on a throttle.

    Args:
        service: The service whose S2 client answers.
        identifiers: The caller's paper identifiers.
        positions: The entries to ask for.
        fields: The S2 field set.

    Returns:
        S2's outcome for each entry at *positions*.
    """
    try:
        records = await service.s2.batch_resolve(
            [identifiers[i] for i in positions], fields=fields
        )
    except (httpx.HTTPStatusError, httpx.TransportError) as exc:
        return dict.fromkeys(positions, _s2_batch_refusal(exc, len(positions)))
    return _s2_outcomes(positions, records)


def _s2_outcomes(
    positions: list[int], records: list[PaperRecord | None]
) -> dict[int, Outcome]:
    """Pair S2's batch answer with the entries it was asked for."""
    return {
        i: Answered(S2PaperProvider.name, dict(record))
        if record is not None
        else Absent(S2PaperProvider.name)
        for i, record in zip(positions, records, strict=True)
    }


def _s2_batch_refusal(
    exc: httpx.HTTPStatusError | httpx.TransportError, size: int
) -> Refused:
    """Read a failed S2 batch request as S2's refusal of every entry in it."""
    if isinstance(exc, httpx.HTTPStatusError):
        return Refused(S2PaperProvider.name, s2_error_payload(exc))
    logger.warning(
        "s2_transport_error operation=paper_batch size=%s detail=%s",
        size,
        type(exc).__name__,
    )
    return Refused(S2PaperProvider.name, _unasked(503))


#: A known-item hit's fields: the DOI keeps a CrossRef or OpenAlex hit,
#: which has no S2 ``paperId``, something a caller can look up.
_KNOWN_ITEM_FIELDS = FIELD_SETS["compact"] + ",externalIds"


async def match_known_item(service: Service, title: str) -> RouteResult:
    """Find the one paper *title* names, along the known-item route (#951).

    Each source on the route is asked once, never waiting: a throttled one
    is skipped, and the first that answers serves. Its hit is the closest
    title it has, a candidate the caller still checks.

    Args:
        service: The service whose registry holds the route.
        title: A title or citation string.

    Returns:
        The route's result; an answer is shaped to the ``compact`` field set
        plus ``externalIds``, so a hit without an S2 ``paperId`` still names
        its DOI, and names its ``source``.
    """
    return await service.registry.ask(
        PAPER_KNOWN_ITEM, Request(title, TITLE, _KNOWN_ITEM_FIELDS)
    )


def paper_registry(service: Service) -> Registry:
    """Build the registry of paper providers for *service*.

    Args:
        service: The service the providers draw their clients from.

    Returns:
        The registry, with the routes :func:`paper_routes` gives for the
        service's configuration.
    """
    config = service.config
    return Registry(
        [
            S2PaperProvider(service),
            OpenAlexPaperProvider(service),
            CrossrefPaperProvider(service),
        ],
        paper_routes(
            config.routes,
            s2_keyed=config.s2_api_key is not None,
            openalex_keyed=config.openalex_api_key is not None,
        ),
    )


def paper_routes(
    override: str | None, *, s2_keyed: bool, openalex_keyed: bool
) -> dict[str, tuple[str, ...]]:
    """Return the automatic routes with each route *override* names replaced.

    Args:
        override: ``SCHOLAR_MCP_ROUTES``, such as ``paper.lookup=s2,openalex``,
            or None.
        s2_keyed: Whether the deployment has a Semantic Scholar key.
        openalex_keyed: Whether the deployment has an OpenAlex key.

    Returns:
        Each paper capability's route.

    Raises:
        ValueError: When the override is malformed, or names an unknown
            capability or provider, or a provider that does not serve the
            capability.
    """
    routes = parse_routes(override)
    check_routes(
        routes,
        {
            provider.name: provider.capabilities
            for provider in (
                S2PaperProvider,
                OpenAlexPaperProvider,
                CrossrefPaperProvider,
            )
        },
    )
    automatic = default_paper_routes(s2_keyed=s2_keyed, openalex_keyed=openalex_keyed)
    return {**automatic, **routes}
