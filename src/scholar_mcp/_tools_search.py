"""Search and retrieval MCP tools.

How Semantic Scholar's relevance search treats a query, which the
``search_papers`` ``query`` description and its long-query ``hint`` are
written from, is recorded in ``docs/design/reference/semantic-scholar-api.md``
("Relevance search queries").
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends

from ._access_links import build_access_links, parse_access_link_templates
from ._library_copies import mark_record
from ._paper_providers import (
    PAPER_FILTERED,
    PAPER_LOOKUP,
    PAPER_TOPICAL,
    filtered_kind,
    input_kind,
    topical_kind,
)
from ._providers import Request
from ._s2_augmenter import augment_from_s2
from ._s2_client import (
    FIELD_SETS,
    PAPER_RECORD_FIELDS,
    SEARCH_LIMIT_MAX,
    clamp_limit,
    s2_error_payload,
)
from ._s2_jobs import register_s2_tool
from ._server_deps import get_service
from .domain import Service

if TYPE_CHECKING:
    from fastmcp_pvl_core import Jobs, JobsConfig


# A query of this many terms or more that matched fewer than _FEW_MATCHES
# papers gets a hint (#832). A heuristic from three observations: 4 terms
# matched 4,726 papers, 9 terms 9 unrelated ones, a 19-word question none.
_LONG_QUERY_TERMS = 6
_FEW_MATCHES = 10


def _long_query_hint(query: str, total: int) -> str | None:
    """Return advice for a long query that matched few papers, or ``None``.

    Semantic Scholar's relevance search narrows with every added term, so a
    long query's empty or near-empty result does not show that the papers
    are absent.

    Args:
        query: The query sent to Semantic Scholar.
        total: The number of papers it reported matching.

    Returns:
        The hint for the result's ``hint`` key, or ``None`` when the query
        is short or matched enough papers.
    """
    terms = len(query.split())
    if terms < _LONG_QUERY_TERMS or total >= _FEW_MATCHES:
        return None
    if total == 0:
        found = f"No papers matched this {terms}-term query"
        then = "before concluding that there are none"
    else:
        papers = "paper" if total == 1 else "papers"
        found = f"Only {total} {papers} matched this {terms}-term query"
        then = "if these are not the papers you meant"
    return (
        f"{found}. Each added term narrows the match, so call search_papers "
        f"again with 3 to 5 distinctive keywords {then}."
    )


# Bulk search answers with up to this many papers per request, whatever
# ``limit`` asks for (#831; measured in
# docs/design/reference/semantic-scholar-api.md, "Bulk search").
BULK_PAGE_SIZE = 1000

# Characters of bulk query syntax: a query using any of them was shaped on
# purpose, so _bulk_phrase_hint leaves it alone.
_BULK_OPERATORS = frozenset('"|()*~')


def _bulk_phrase_hint(query: str) -> str | None:
    """Return advice to quote a multi-word bulk query, or ``None``.

    Bulk search requires each word of an unquoted query anywhere in the title
    or abstract and ranks nothing, so the most-cited matches of a concept's
    separate words are often off topic: unquoted ``software bill of
    materials`` led with a 2003 firewall book, quoted it led with SBOM papers.
    A query that already uses the syntax (a phrase, ``|``, a ``-`` exclusion,
    a prefix, parentheses) was shaped on purpose and gets no hint.

    Args:
        query: The query sent to Semantic Scholar.

    Returns:
        The hint for the result's ``hint`` key, or ``None`` when the query
        is one word or uses the bulk query syntax.
    """
    words = query.split()
    if len(words) < 2 or any(c in query for c in _BULK_OPERATORS):
        return None
    if any(word[0] in "+-" for word in words):
        return None
    return (
        "Each word of this query matched anywhere in the title or abstract. "
        "If these papers are off topic, call search_papers_bulk again with "
        'the concept quoted as a phrase, such as "software bill of materials".'
    )


def _bulk_page(
    result: dict[str, Any], limit: int, offset: int, token: str | None
) -> dict[str, Any]:
    """Cut the slice a bulk search call asked for from Semantic Scholar's page.

    While the page holds papers past the slice, ``next_offset`` is set and
    the *token* that named this page goes with it, so the next call reads
    the same page. Once the slice reaches the end of the page, S2's new
    ``token`` is passed on alone, for the next page from its start.

    Args:
        result: Semantic Scholar's bulk response: ``data``, ``total`` and,
            when more papers match, ``token``.
        limit: Papers to return.
        offset: Index of the first paper within the page.
        token: The continuation token this call was made with, if any.

    Returns:
        ``{"data", "total"}`` plus ``next_offset`` (and ``token`` when the
        page was named by one), or S2's ``token`` when more pages follow.
    """
    papers = result.get("data") or []
    start = max(0, offset)
    end = start + max(0, limit)
    page: dict[str, Any] = {"data": papers[start:end], "total": result.get("total")}
    if end < len(papers):
        page["next_offset"] = end
        if token:
            page["token"] = token
    elif result.get("token"):
        page["token"] = result["token"]
    return page


def _covers_author_page(cached: dict[str, Any], needed: int) -> bool:
    """Return whether a cached author record reaches as far as a page needs.

    A record is authoritative when it carries at least *needed* publications,
    or when it already holds every publication the author has. The second
    case matters because a cached record shorter than the page is not
    necessarily incomplete: the author may simply have fewer papers.

    Args:
        cached: The cached author record.
        needed: How far into the publication list the page reaches,
            ``offset + limit``.

    Returns:
        True when the record can be served without a live request.
    """
    papers = cached.get("papers") or []
    total = cached.get("paperCount")
    wanted = min(needed, total) if isinstance(total, int) else needed
    return len(papers) >= wanted


def _author_page(data: dict[str, Any], limit: int, offset: int = 0) -> dict[str, Any]:
    """Return a copy of *data* holding one page of its ``papers`` list.

    ``/author/{id}`` returns every publication, so pages are cut here (#490).
    ``next_offset`` is set when publications remain past the page. A negative
    *limit* or *offset* is treated as zero.

    Args:
        data: An author record, cached or freshly fetched.
        limit: Publications per page.
        offset: Index of the first publication on the page.

    Returns:
        A copy of *data* holding at most *limit* publications.
    """
    page = dict(data)
    papers = page.get("papers")
    if isinstance(papers, list):
        start = max(0, offset)
        end = start + max(0, limit)
        page["papers"] = papers[start:end]
        if end < len(papers):
            page["next_offset"] = end
    return page


async def search_papers(
    query: str,
    fields: Literal["compact", "standard", "full"] = "compact",
    limit: int = 10,
    offset: int = 0,
    year_start: int | None = None,
    year_end: int | None = None,
    fields_of_study: list[str] | None = None,
    venue: str | None = None,
    min_citations: int | None = None,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Search for papers matching a query, ranked by relevance.

    Use search_papers_bulk for the most-cited or the newest papers on a topic.

    Usually completes in a few seconds. Returns at most 100 papers per call;
    a larger ``limit`` is capped at 100, so page further with ``offset``.

    Answers directly in normal use. Should the call run long it continues in
    the background and returns a job handle to poll with ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget. While Semantic Scholar
    is throttled, OpenAlex may answer instead; ``source`` names which did.
    An OpenAlex paper has no ``paperId``: look it up by the DOI in its
    ``externalIds``.

    Args:
        query: A few distinctive keywords, such as ``SBOM completeness
            accuracy embedded``. Each added term narrows the match, so a long
            query or a whole question can return a few unrelated papers or
            none. Plain text, no query syntax.
        fields: Field set preset: ``compact``, ``standard`` or ``full``.
        limit: Maximum results to return (max 100).
        offset: Pagination offset.
        year_start: Earliest publication year (inclusive).
        year_end: Latest publication year (inclusive).
        fields_of_study: Filter by fields, such as ``["Computer Science"]``.
        venue: Filter by venue name.
        min_citations: Minimum citation count.
        service: Injected service.

    Returns:
        A mapping with ``data`` (list of papers), ``total`` and ``source``,
        ``s2`` or ``openalex``. A Semantic Scholar query of six or more terms
        that matched fewer than ten papers also carries ``hint``, advice to
        retry with fewer keywords. When neither source could answer, an
        error mapping instead, with ``retry_after_s`` when a throttle says
        how long it holds.
    """
    options = {
        "limit": clamp_limit(limit, SEARCH_LIMIT_MAX),
        "offset": max(0, offset),
        "year_start": year_start,
        "year_end": year_end,
        "fields_of_study": ",".join(fields_of_study) if fields_of_study else None,
        "venue": venue,
        "min_citations": min_citations,
    }
    request = Request(query, topical_kind(options), FIELD_SETS[fields], options)
    routed = await service.registry.ask(PAPER_TOPICAL, request)
    if routed.answered is None:
        return routed.error_payload(query)
    result = routed.answered.record
    if result.get("source") != "s2":
        return result
    total = result.get("total")
    hint = _long_query_hint(
        query, total if isinstance(total, int) else len(result.get("data") or [])
    )
    return {**result, "hint": hint} if hint else result


async def search_papers_bulk(
    query: str,
    sort: Literal["citations", "newest", "none"] = "citations",
    fields: Literal["compact", "standard"] = "compact",
    limit: int = 20,
    offset: int = 0,
    year_start: int | None = None,
    year_end: int | None = None,
    min_citations: int | None = None,
    token: str | None = None,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Find papers whose title or abstract contains the query, most cited or newest first.

    Use it for the most-cited or the latest papers on a topic, or to collect
    many papers at once; use search_papers for the papers most relevant to a
    question. Matches are not ranked by relevance, so quote a concept of
    several words as a phrase to keep the papers on topic.

    Returns at most 1,000 papers per call; a larger ``limit`` is capped at
    1000, so read on by passing back the ``next_offset`` and ``token`` a result carries.

    Answers directly in normal use. Should the call run long it continues in
    the background and returns a job handle to poll with ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget, one request per call
    however many papers it returns. While Semantic Scholar is throttled,
    OpenAlex may answer from its first 100 matches instead; ``source`` names
    which did. An OpenAlex paper has no ``paperId``: look it up by the DOI
    in its ``externalIds``.

    Args:
        query: Words that must all appear in the title or abstract, such as
            ``"software bill of materials" vulnerability``. Supports
            ``"phrase"``, ``|`` for or, ``-`` to exclude a word, ``*`` after
            a prefix, and parentheses.
        sort: ``citations`` (most cited first), ``newest`` (latest
            publication date first) or ``none`` (no particular order).
        fields: ``compact`` (title, year, venue, citation count, id) or
            ``standard`` (adds authors, external ids and the abstract, about
            ten times the size per paper).
        limit: Papers to return (max 1000). Every call fetches its 1,000
            matches afresh, so ask for all you need in one call.
        offset: Position within the current set of 1,000 matches; pass
            ``next_offset`` from the previous result.
        year_start: Earliest publication year (inclusive).
        year_end: Latest publication year (inclusive).
        min_citations: Minimum citation count.
        token: ``token`` from the previous result, whenever it carried one;
            keep the query, sort and filters the same.
        service: Injected service.

    Returns:
        A mapping with ``data`` (papers), ``total``, the source's estimate of
        the papers matched, and ``source``, ``s2`` or ``openalex``.
        ``next_offset`` is present while the current 1,000 matches hold more
        papers, with ``token`` when those matches were read with one; at
        their end, ``token`` alone names the next 1,000. An OpenAlex answer
        reads no further than its first 100 matches and carries no
        ``token``. A first call with an unquoted query of several words and
        no query syntax also carries ``hint``, advice to quote the concept.
        When neither source could answer, an error mapping instead, with
        ``retry_after_s`` when a throttle says how long it holds.
    """
    limit, offset = clamp_limit(limit, BULK_PAGE_SIZE), max(0, offset)
    options: dict[str, Any] = {
        "sort": sort,
        "limit": limit,
        "offset": offset,
        "token": token,
        "year_start": year_start,
        "year_end": year_end,
        "min_citations": min_citations,
    }
    request = Request(query, filtered_kind(query, options), FIELD_SETS[fields], options)
    routed = await service.registry.ask(PAPER_FILTERED, request)
    if routed.answered is None:
        return routed.error_payload(query)
    page = routed.answered.record
    if page.get("source") == "s2":
        page = _bulk_page(page, limit, offset, token)
        page["source"] = "s2"
    # A token or an offset continues a query the first page already hinted.
    hint = None if token or offset else _bulk_phrase_hint(query)
    return {**page, "hint": hint} if hint else page


async def get_paper(
    identifier: str,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Fetch full metadata for a single paper.

    A cached paper answers immediately. Otherwise the record is fetched and
    enriched; should that run long it continues in the background and returns
    a job handle to poll with ``get_job_result``.

    When the server's personal library (documents the operator obtained by
    hand) holds the paper, matched by its DOI or arXiv ID, the record also
    carries ``library``: the entry's ``citekey`` plus a ``file_exists`` flag
    checked when the call is made.

    A DOI, arXiv ID, PMID or PMCID is answered by OpenAlex or Semantic
    Scholar, each answering what the other lacks or cannot answer now,
    without waiting for a throttled one. A Semantic Scholar paper ID is
    answered by Semantic Scholar alone, an OpenAlex work ID by OpenAlex
    alone. Every record names the source that served it in ``source``,
    ``"s2"`` or ``"openalex"``; an OpenAlex record has the same shape, with
    Semantic Scholar's ``paperId``, ``tldr`` and ``fieldsOfStudy`` when it
    can supply them, and null otherwise.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: Paper identifier: DOI, S2 paper ID, arXiv ID
            (prefix with ``ARXIV:``), ACM ID (``ACM:``), PubMed ID
            (``PMID:``), PubMed Central ID (``PMCID:``), or OpenAlex work ID
            (``W...``, as a record's ``externalIds.OpenAlex`` gives it).
        service: Injected service.

    Returns:
        A mapping with full paper metadata and ``source``, or
        ``{"error": "not_found", "identifier": "..."}`` when no source holds
        the paper. When a source that may hold it could not answer, the
        error is that source's: ``rate_limited`` (with ``retryable: true``
        and, when known, ``retry_after_s``), ``upstream_error`` or
        ``openalex_unavailable``, with ``identifier``. The
        mapping also carries ``access_links``, labelled routes to the paper
        that the server itself never opens, when the paper has the
        identifiers a configured route needs. By default that is the
        doi.org link, so a paper without a DOI gets none. A paper the
        personal library holds also carries ``library``, ``{"citekey", "file_exists"}``; any other paper has no such key.
    """
    paper = await _cached_paper(identifier, service)
    if paper is not None:
        source = "s2"
    else:
        request = Request(identifier, input_kind(identifier), PAPER_RECORD_FIELDS)
        result = await service.registry.ask(PAPER_LOOKUP, request)
        if result.answered is None:
            return result.error_payload(identifier)
        await augment_from_s2([result], PAPER_RECORD_FIELDS, service)
        paper, source = result.answered.record, result.answered.provider

    await service.enrichment.enrich([paper], service, tags=frozenset({"papers"}))
    # ``source`` is added to the answer, never to the cached record.
    return await _present_paper({**paper, "source": source}, service)


async def _cached_paper(identifier: str, service: Service) -> dict[str, Any] | None:
    """Return the cached S2 record for *identifier*, or None.

    Read before the route is asked, so a cached paper answers while the
    route skips S2 without asking it: in a cooldown, or a failure hold.

    Args:
        identifier: What the caller passed.
        service: Injected service.

    Returns:
        A copy of the cached record, or None.
    """
    paper_id = await service.cache.get_alias(identifier) or identifier
    cached = await service.cache.get_paper(paper_id)
    return dict(cached) if cached else None


async def _present_paper(result: dict[str, Any], service: Service) -> dict[str, Any]:
    """Add the access links and the library mark to a paper record.

    Args:
        result: The paper record, a copy the caller may change.
        service: Injected service.

    Returns:
        The record as ``get_paper`` returns it.
    """
    # Built on every read, never cached, so a config change applies at once.
    templates = parse_access_link_templates(service.config.access_links)
    links = build_access_links(result, templates)
    if links:
        result["access_links"] = links
    return await mark_record(service.library, result, "paper")


async def get_author(
    identifier: str,
    limit: int = 20,
    offset: int = 0,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Fetch author profile and publications, or search by name.

    If *identifier* looks like a numeric S2 author ID, fetches the author
    directly. Otherwise performs a name search and returns up to 5 candidates
    for disambiguation.

    A direct lookup returns one page of publications, ``limit`` long from
    ``offset``; ``next_offset`` is present when more follow. Semantic Scholar
    can list fewer publications than ``paperCount``, so the last page may end
    short of that count.

    Answers directly in normal use. Should the call run long it continues in
    the background and returns a job handle to poll with ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: S2 author ID (numeric string) or free-text author name.
        limit: Publications per page (only used for direct ID lookup).
        offset: Publication page offset (only used for direct ID lookup).
        service: Injected service.

    Returns:
        A mapping with author data and a paginated ``papers`` list, plus
        ``next_offset`` when more publications follow, or
        ``{"candidates": [...]}`` for name searches.
    """
    if identifier.isdigit():
        cached = await service.cache.get_author(identifier)
        if cached is not None and _covers_author_page(
            cached, max(0, offset) + max(0, limit)
        ):
            return _author_page(cached, limit, offset)
        try:
            data = await service.s2.get_author(identifier)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return {"error": "not_found", "identifier": identifier}
            return s2_error_payload(exc)
        await service.cache.set_author(identifier, data)
        return _author_page(data, limit, offset)

    # Name search — return candidates for disambiguation
    try:
        candidates = await service.s2.search_authors(identifier, limit=5)
    except httpx.HTTPStatusError as exc:
        return s2_error_payload(exc)
    return {"candidates": candidates}


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:papers"


def register_search_tools(
    mcp: FastMCP, jobs: Jobs, jobs_config: JobsConfig | None = None
) -> None:
    """Register search and retrieval tools on *mcp*.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics. These tools defer promptly on an S2
            throttle, then continue retrying through the job.
    """
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Search Papers",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(search_papers)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Search Papers in Bulk",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(search_papers_bulk)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Get Paper",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(get_paper)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Get Author",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(get_author)
