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
from ._paper_cache import resolve_paper
from ._s2_client import FIELD_SETS, SEARCH_LIMIT_MAX, clamp_limit, s2_error_payload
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
    sort: Literal["relevance", "citations", "year"] = "relevance",
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Search Semantic Scholar for papers matching a query.

    Usually completes in a few seconds. Returns at most 100 papers per call;
    a larger ``limit`` is capped at 100, so page further with ``offset``.

    Answers directly in normal use. Should the call run long it continues in
    the background and returns a job handle to poll with ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget.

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
        sort: Sort order: ``relevance``, ``citations`` or ``year``.
        service: Injected service.

    Returns:
        A mapping with ``data`` (list of papers) and ``total``. A query of six
        or more terms that matched fewer than ten papers also carries
        ``hint``, advice to retry with fewer keywords.
    """
    year: str | None = None
    if year_start is not None and year_end is not None:
        year = f"{year_start}-{year_end}"
    elif year_start is not None:
        year = f"{year_start}-"
    elif year_end is not None:
        year = f"-{year_end}"

    s2_sort = {
        "relevance": None,
        "citations": "citationCount:desc",
        "year": "publicationDate:desc",
    }.get(sort)
    fos = ",".join(fields_of_study) if fields_of_study else None

    try:
        result = await service.s2.search_papers(
            query,
            fields=FIELD_SETS[fields],
            limit=clamp_limit(limit, SEARCH_LIMIT_MAX),
            offset=offset,
            year=year,
            fieldsOfStudy=fos,
            venue=venue,
            minCitationCount=min_citations,
            sort=s2_sort,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return {"error": "not_found", "identifier": query}
        return s2_error_payload(exc)
    total = result.get("total")
    hint = _long_query_hint(
        query, total if isinstance(total, int) else len(result.get("data") or [])
    )
    return {**result, "hint": hint} if hint else result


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

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: Paper identifier: DOI, S2 paper ID, arXiv ID
            (prefix with ``ARXIV:``), ACM ID (``ACM:``), or PubMed ID
            (``PMID:``).
        service: Injected service.

    Returns:
        A mapping with full paper metadata, or
        ``{"error": "not_found", "identifier": "..."}`` if not found. The
        mapping also carries ``access_links``, labelled routes to the paper
        that the server itself never opens, when the paper has the
        identifiers a configured route needs. By default that is the
        doi.org link, so a paper without a DOI gets none. A paper the
        personal library holds also carries ``library``, ``{"citekey", "file_exists"}``; any other paper has no such key.
    """
    try:
        paper = await resolve_paper(service.cache, service.s2.get_paper, identifier)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return {"error": "not_found", "identifier": identifier}
        return s2_error_payload(exc)

    await service.enrichment.enrich([paper], service, tags=frozenset({"papers"}))
    result = dict(paper)
    # Built on every read, never cached, so a config change applies at once.
    templates = parse_access_link_templates(service.config.access_links)
    links = build_access_links(paper, templates)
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
