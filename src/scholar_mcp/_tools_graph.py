"""Citation graph MCP tools.

S2 endpoint reference: ``docs/design/reference/semantic-scholar-api.md``.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends

from ._doi_fallback import openalex_lookup
from ._openalex_client import OpenAlexRefusedError
from ._s2_client import (
    FIELD_SETS,
    PAGE_LIMIT_MAX,
    PAPER_RECORD_FIELDS,
    clamp_limit,
    log_s2_error,
    s2_error_payload,
)
from ._s2_jobs import register_s2_tool
from ._server_deps import get_service
from .domain import Service

if TYPE_CHECKING:
    from fastmcp_pvl_core import Jobs, JobsConfig

logger = logging.getLogger(__name__)

# Pagination limits for client-side min_citations filtering.
# Citation order is not verified. A matching paper may occur beyond the
# first page, so the client-side threshold needs a bounded deep scan.
_S2_PAGE_SIZE = 1000
_MAX_UPSTREAM_SCAN = 10_000  # get_citations tool
_MAX_PER_NODE_SCAN = 5_000  # get_citation_graph BFS per node


@dataclass
class _FilteredScan:
    """Outcome of paginating S2 while filtering on citation count.

    Attributes:
        items: The citations that met the threshold, in upstream order.
        scanned: How many upstream records were examined.
        exhausted: True when S2 ran out of data before the scan cap.
        error: A caller-facing error mapping when the scan failed.
    """

    items: list[dict[str, Any]]
    scanned: int
    exhausted: bool
    error: dict[str, Any] | None = None


# One discovered neighbour: its id, its graph node, and the edge reaching it.
_Triple = tuple[str, dict[str, object], dict[str, object]]


@dataclass(frozen=True)
class _UpstreamFailure:
    """One upstream request that failed while walking the graph.

    A walk absorbs individual failures rather than aborting, so the caller
    needs a record of what was never fetched; otherwise a missing edge is
    indistinguishable from an edge that does not exist.

    Attributes:
        operation: What was being fetched, phrased for the caller-facing
            warning (``seed metadata``, ``citations``, ``references``).
        status: The upstream HTTP status, or ``None`` for a transport-level
            failure that never produced a response.
    """

    operation: str
    status: int | None


def _failure_from(
    exc: httpx.HTTPError, operation: str, identifier: str
) -> _UpstreamFailure:
    """Log an upstream failure and describe it for the caller.

    Args:
        exc: The error raised by the S2 client.
        operation: What was being fetched, for the caller-facing warning.
        identifier: The paper the request was for, for the log line only.

    Returns:
        The failure record to accumulate into the walk.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        log_s2_error(exc)
        return _UpstreamFailure(operation, exc.response.status_code)
    logger.warning(
        "s2_transport_error operation=%s identifier=%s detail=%s",
        operation,
        identifier,
        type(exc).__name__,
    )
    return _UpstreamFailure(operation, None)


def _partial_warning(failures: list[_UpstreamFailure]) -> str:
    """Describe the failed requests so a caller does not read a gap as fact.

    Args:
        failures: Every upstream failure the walk absorbed; must be non-empty.

    Returns:
        A single caller-facing sentence naming the count, the statuses and
        the operations affected.
    """
    statuses = sorted({f.status for f in failures if f.status is not None})
    causes = [f"HTTP {status}" for status in statuses]
    if any(f.status is None for f in failures):
        causes.append("transport errors")
    operations = sorted({f.operation for f in failures})
    return (
        f"Partial result: {len(failures)} Semantic Scholar request(s) failed "
        f"({', '.join(causes)}) while fetching {', '.join(operations)}. "
        "The missing papers are unknown, not absent -- do not read this "
        "result as a complete answer."
    )


def _partial_signal(failures: list[_UpstreamFailure]) -> dict[str, Any]:
    """Build the completeness fields both traversal tools report.

    ``partial`` is always present, including as ``False``: the point of the
    signal is to let a caller tell a gap from an absence, and only an
    affirmative "this answer is complete" does that.

    Args:
        failures: Upstream failures absorbed while building the answer.

    Returns:
        ``{"partial": bool, "failed_requests": int}``.
    """
    return {"partial": bool(failures), "failed_requests": len(failures)}


def _with_partial(
    payload: dict[str, Any], failures: list[_UpstreamFailure]
) -> dict[str, Any]:
    """Attach the completeness fields and any warning to a flat payload.

    Args:
        payload: The answer built so far, mutated in place.
        failures: Upstream failures absorbed while building it.

    Returns:
        The same mapping, carrying the signal.
    """
    payload.update(_partial_signal(failures))
    if failures:
        payload["warning"] = _partial_warning(failures)
    return payload


async def _not_found(identifier: str, service: Service) -> dict[str, Any]:
    """Say Semantic Scholar has no paper under *identifier*, and what else to try.

    For a DOI, arXiv id, PMID, PMCID or OpenAlex id OpenAlex knows (#486,
    #922), the payload carries a ``hint`` naming the paper and pointing at
    ``get_paper``, which returns OpenAlex's record.

    Args:
        identifier: What the caller passed.
        service: Injected service.

    Returns:
        ``{"error": "not_found", "identifier": ...}``, plus ``hint`` when
        OpenAlex knows the paper and its title.
    """
    payload: dict[str, Any] = {"error": "not_found", "identifier": identifier}
    try:
        known = await openalex_lookup(identifier, "title,year", service)
    except (OpenAlexRefusedError, httpx.HTTPError):
        # The hint is optional; the not_found answer stands without it.
        logger.debug("openalex_hint_skipped identifier=%s", identifier, exc_info=True)
        return payload
    if known is not None and known.get("title"):
        year = f" ({known['year']})" if known.get("year") else ""
        payload["hint"] = (
            f"Semantic Scholar has no paper under this identifier, but OpenAlex "
            f"knows it "
            f"as '{known['title']}'{year}. get_paper returns that record."
        )
    return payload


async def _scan_citations_for_threshold(
    service: Service,
    identifier: str,
    *,
    fields: str,
    year: str | None,
    fos: str | None,
    min_citations: int,
    needed: int,
) -> _FilteredScan:
    """Page through citations, keeping those above *min_citations*.

    S2's citations endpoint has no ``minCitationCount``, and returns results
    newest-first, so the highly-cited papers a caller wants are usually deep
    in the list. This walks up to :data:`_MAX_UPSTREAM_SCAN` records to find
    them.

    Args:
        service: Injected service.
        identifier: The cited paper.
        fields: Comma-separated S2 field set.
        year: Optional year-range filter.
        fos: Optional fields-of-study filter.
        min_citations: Threshold a citing paper must meet.
        needed: How many matches are required before stopping.

    Returns:
        The scan outcome; ``error`` is set when the upstream call failed.
    """
    items: list[dict[str, Any]] = []
    scanned = 0
    while len(items) < needed and scanned < _MAX_UPSTREAM_SCAN:
        batch = min(_S2_PAGE_SIZE, _MAX_UPSTREAM_SCAN - scanned)
        try:
            page = await service.s2.get_citations(
                identifier,
                fields=fields,
                limit=batch,
                offset=scanned,
                year=year,
                fieldsOfStudy=fos,
            )
        except httpx.HTTPStatusError as exc:
            error = (
                await _not_found(identifier, service)
                if exc.response.status_code == 404
                else s2_error_payload(exc)
            )
            return _FilteredScan(items, scanned, False, error)
        data = page.get("data") or []
        items.extend(
            item
            for item in data
            if (cc := item.get("citingPaper", {}).get("citationCount")) is not None
            and cc >= min_citations
        )
        scanned += len(data)
        if len(data) < batch:
            return _FilteredScan(items, scanned, True)
    return _FilteredScan(items, scanned, False)


async def get_citations(
    identifier: str,
    fields: Literal["compact", "standard", "full"] = "compact",
    limit: int = 20,
    offset: int = 0,
    year_start: int | None = None,
    year_end: int | None = None,
    fields_of_study: list[str] | None = None,
    min_citations: int | None = None,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Fetch papers that cite the given paper (forward citations).

    Returns at most 1000 citing papers per call; a larger ``limit`` is capped
    at 1000, so page further with ``offset``.

    Paging deeply to satisfy ``min_citations`` can run long; such a call
    continues in the background and returns a job handle to poll with
    ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: Paper identifier (DOI, S2 ID, ARXIV:, etc.).
        fields: Field set preset for returned paper records.
        limit: Max results (pagination, max 1000).
        offset: Pagination offset.
        year_start: Filter citing papers published from this year.
        year_end: Filter citing papers published up to this year.
        fields_of_study: Filter by field of study.
        min_citations: Minimum citation count of citing papers.
            Applied client-side (S2 does not support this filter on
            the citations endpoint). Papers with unknown citation
            counts are excluded. Pagination (``offset``/``limit``)
            is applied to the filtered results. The tool paginates
            through up to 10 000 upstream results to find qualifying
            papers.

    Note:
        High-citation seed papers (>1 000 citations) tend to attract
        many survey and application-domain citing papers that reference
        the work only tangentially.  To focus on direct research
        lineage, combine ``min_citations`` with ``year_end`` to cap
        the expansion period, or use ``fields_of_study`` to restrict
        to a single discipline.

    Returns:
        JSON with ``data`` list of ``{"citingPaper": {...}}`` dicts.
        For a paper Semantic Scholar does not know, ``{"error": "not_found",
        "identifier": ...}``; when the identifier is a DOI OpenAlex knows,
        that mapping adds a ``hint`` naming the paper.
    """
    year: str | None = None
    if year_start is not None and year_end is not None:
        year = f"{year_start}-{year_end}"
    elif year_start is not None:
        year = f"{year_start}-"
    elif year_end is not None:
        year = f"-{year_end}"

    fos = ",".join(fields_of_study) if fields_of_study else None
    limit = clamp_limit(limit, PAGE_LIMIT_MAX)

    async def _execute() -> dict[str, Any]:
        if min_citations is not None:
            scan = await _scan_citations_for_threshold(
                service,
                identifier,
                fields=FIELD_SETS[fields],
                year=year,
                fos=fos,
                min_citations=min_citations,
                needed=offset + limit,
            )
            if scan.error is not None:
                return scan.error
            page_items = scan.items[offset : offset + limit]
            result: dict[str, Any] = {"data": page_items}
            # A short page when S2 is exhausted means the offset ran past the
            # matches, not that the scan cap truncated anything.
            if (
                not scan.exhausted
                and scan.scanned >= _MAX_UPSTREAM_SCAN
                and len(scan.items) < offset + limit
            ):
                result["warning"] = (
                    f"Scanned {scan.scanned} upstream results "
                    f"(cap: {_MAX_UPSTREAM_SCAN}); some qualifying "
                    "papers may exist beyond this window."
                )
            papers = [
                item.get("citingPaper", {})
                for item in page_items
                if item.get("citingPaper")
            ]
            await service.enrichment.enrich(papers, service, tags=frozenset({"papers"}))
            return result

        try:
            result = await service.s2.get_citations(
                identifier,
                fields=FIELD_SETS[fields],
                limit=limit,
                offset=offset,
                year=year,
                fieldsOfStudy=fos,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return await _not_found(identifier, service)
            return s2_error_payload(exc)
        data_list: list[dict[str, Any]] = result.get("data") or []
        citing_papers = [
            item.get("citingPaper", {}) for item in data_list if item.get("citingPaper")
        ]
        await service.enrichment.enrich(
            citing_papers, service, tags=frozenset({"papers"})
        )
        return result

    return await _execute()


async def get_references(
    identifier: str,
    fields: Literal["compact", "standard", "full"] = "compact",
    limit: int = 50,
    offset: int = 0,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Fetch papers referenced by the given paper (backward references).

    Returns at most 1000 references per call; a larger ``limit`` is capped at
    1000, so page further with ``offset``.

    Should the call run long it continues in the background and returns a
    job handle to poll with ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: Paper identifier (DOI, S2 ID, ARXIV:, etc.).
        fields: Field set preset for returned paper records.
        limit: Max results (max 1000).
        offset: Pagination offset.

    Returns:
        JSON with ``data`` list of ``{"citedPaper": {...}}`` dicts.
        For a paper Semantic Scholar does not know, ``{"error": "not_found",
        "identifier": ...}``; when the identifier is a DOI OpenAlex knows,
        that mapping adds a ``hint`` naming the paper.
    """
    limit = clamp_limit(limit, PAGE_LIMIT_MAX)

    async def _execute() -> dict[str, Any]:
        try:
            result = await service.s2.get_references(
                identifier,
                fields=FIELD_SETS[fields],
                limit=limit,
                offset=offset,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return await _not_found(identifier, service)
            return s2_error_payload(exc)
        papers = [
            item.get("citedPaper", {})
            for item in result.get("data") or []
            if item.get("citedPaper")
        ]
        await service.enrichment.enrich(papers, service, tags=frozenset({"papers"}))
        return result

    return await _execute()


@dataclass(frozen=True)
class _GraphFilters:
    """Filters applied while expanding a node's neighbours.

    Bundled rather than passed individually because the two expanders need
    the same six values, and a six-parameter helper is its own smell.

    Attributes:
        fields: Comma-separated S2 field set.
        year: Server-side year-range filter, where the endpoint supports it.
        fos: Server-side fields-of-study filter.
        min_citations: Client-side citation-count threshold.
        year_start: Client-side lower year bound, for the references
            endpoint, which applies no server-side filters at all.
        year_end: Client-side upper year bound, same reason.
        fetch_limit: Page size when no threshold forces deep pagination.
    """

    fields: str
    year: str | None
    fos: str | None
    min_citations: int | None
    year_start: int | None
    year_end: int | None
    fetch_limit: int


def _node_from(paper: dict[str, Any]) -> dict[str, object]:
    """Build a graph node from an S2 paper record.

    Args:
        paper: The S2 record.

    Returns:
        The node mapping.
    """
    return {
        "id": paper.get("paperId"),
        "title": paper.get("title"),
        "year": paper.get("year"),
        "citationCount": paper.get("citationCount"),
    }


async def _seed_nodes(
    service: Service, seed_batch: list[str]
) -> tuple[dict[str, dict[str, object]], _UpstreamFailure | None]:
    """Resolve seed metadata so seed nodes carry titles and years.

    A failure here is not fatal: the graph is still walkable from bare ids,
    so the seeds keep null metadata and the failure is reported alongside.

    Args:
        service: Injected service.
        seed_batch: Seed identifiers, already capped.

    Returns:
        The seed id to node mapping in the order given, and the upstream
        failure that left the metadata null, if there was one.
    """
    failure: _UpstreamFailure | None = None
    try:
        resolved = await service.s2.batch_resolve(
            seed_batch, fields=FIELD_SETS["compact"]
        )
    except httpx.HTTPError as exc:
        failure = _failure_from(exc, "seed metadata", ",".join(seed_batch))
        resolved = [None] * len(seed_batch)
    except ValueError:
        # A malformed identifier, not an upstream refusal: the walk still
        # proceeds from the bare id and nothing upstream went unasked.
        logger.warning("seed_resolution_rejected identifiers=%s", seed_batch)
        resolved = [None] * len(seed_batch)
    nodes: dict[str, dict[str, object]] = {
        seed_id: {
            "id": seed_id,
            "title": data.get("title") if data else None,
            "year": data.get("year") if data else None,
            "citationCount": data.get("citationCount") if data else None,
        }
        for seed_id, data in zip(seed_batch, resolved, strict=False)
    }
    return nodes, failure


async def _expand_citations(
    service: Service, paper_id: str, filters: _GraphFilters, room: int
) -> tuple[list[_Triple], _UpstreamFailure | None]:
    """Collect papers citing *paper_id*, newest-first, honouring the threshold.

    With ``min_citations`` set this pages deeply, because S2 returns
    citations newest-first while highly-cited papers are usually older.
    Upstream failures yield what was collected so far rather than aborting
    the walk, and are reported so the caller can tell a gap from an absence.

    Args:
        service: Injected service.
        paper_id: The node being expanded.
        filters: Active filters and page size.
        room: How many more nodes the graph can still hold.

    Returns:
        ``(id, node, edge)`` triples, and the upstream failure that cut the
        expansion short, if there was one.
    """
    found: list[_Triple] = []
    deep = filters.min_citations is not None
    scan_cap = _MAX_PER_NODE_SCAN if deep else filters.fetch_limit
    offset = 0
    try:
        while offset < scan_cap and len(found) < room:
            batch = min(
                _S2_PAGE_SIZE if deep else filters.fetch_limit, scan_cap - offset
            )
            result = await service.s2.get_citations(
                paper_id,
                fields=filters.fields,
                limit=batch,
                offset=offset,
                year=filters.year,
                fieldsOfStudy=filters.fos,
            )
            data = result.get("data") or []
            for item in data:
                paper = item.get("citingPaper", {})
                pid = paper.get("paperId")
                cites = paper.get("citationCount")
                if not pid:
                    continue
                if filters.min_citations is not None and (
                    cites is None or cites < filters.min_citations
                ):
                    continue
                found.append(
                    (
                        pid,
                        _node_from(paper),
                        {"source": pid, "target": paper_id, "direction": "cites"},
                    )
                )
            offset += len(data)
            if len(data) < batch or not deep:
                break
    except httpx.HTTPError as exc:
        return found, _failure_from(exc, "citations", paper_id)
    return found, None


def _passes_reference_filters(paper: dict[str, Any], filters: _GraphFilters) -> bool:
    """Check a referenced paper against the client-side filters.

    The references endpoint supports no server-side filtering, so every
    filter is applied here.

    Args:
        paper: The referenced S2 record.
        filters: Active filters.

    Returns:
        True when the paper should join the graph.
    """
    year = paper.get("year")
    cites = paper.get("citationCount")
    if filters.min_citations is not None and (
        cites is None or cites < filters.min_citations
    ):
        return False
    if filters.year_start is not None and (year is None or year < filters.year_start):
        return False
    return not (
        filters.year_end is not None and (year is None or year > filters.year_end)
    )


async def _expand_references(
    service: Service, paper_id: str, filters: _GraphFilters
) -> tuple[list[_Triple], _UpstreamFailure | None]:
    """Collect the papers *paper_id* references.

    An upstream failure yields no triples rather than aborting the walk, and
    is reported so the caller can tell a gap from an absence.

    Args:
        service: Injected service.
        paper_id: The node being expanded.
        filters: Active filters and page size.

    Returns:
        ``(id, node, edge)`` triples, and the upstream failure that produced
        an empty expansion, if there was one.
    """
    found: list[_Triple] = []
    try:
        result = await service.s2.get_references(
            paper_id, fields=filters.fields, limit=filters.fetch_limit, offset=0
        )
    except httpx.HTTPError as exc:
        return found, _failure_from(exc, "references", paper_id)
    for item in result.get("data") or []:
        paper = item.get("citedPaper", {})
        pid = paper.get("paperId")
        if not pid or not _passes_reference_filters(paper, filters):
            continue
        found.append(
            (
                pid,
                _node_from(paper),
                {"source": paper_id, "target": pid, "direction": "cites"},
            )
        )
    return found, None


@dataclass
class _Walk:
    """What a breadth-first expansion produced.

    Attributes:
        nodes: Discovered nodes, keyed by paper id, seeds first.
        edges: Every edge seen, before pruning to surviving nodes.
        depth_reached: Deepest hop actually expanded.
        truncated: True when ``max_nodes`` stopped the walk early.
        failures: Upstream requests the walk absorbed instead of aborting.
        unknown_seeds: Seeds Semantic Scholar answered 404 for, in order.
    """

    nodes: dict[str, dict[str, object]]
    edges: list[dict[str, object]]
    depth_reached: int
    truncated: bool
    failures: list[_UpstreamFailure]
    unknown_seeds: list[str]


def _kinds(direction: str) -> tuple[str, ...]:
    """The neighbour lists a *direction* asks Semantic Scholar for."""
    return ("references", "citations") if direction == "both" else (direction,)


def _all_not_found(failures: list[_UpstreamFailure], asked: int) -> bool:
    """Whether each of the *asked* neighbour requests answered 404.

    A direction that answered with an empty list is no 404, so one failure
    out of two requests says nothing about whether S2 holds the paper.
    """
    return len(failures) == asked and all(f.status == 404 for f in failures)


def _absorb(
    hop: list[_UpstreamFailure],
    paper_id: str,
    lacked: bool,
    walk: _Walk,
) -> None:
    """Record one node's failed expansions, or the seed S2 says it lacks.

    Args:
        hop: The node's failed expansions.
        paper_id: The node being expanded.
        lacked: Whether the node is a seed that found nothing and whose
            every expansion answered 404, so S2 lacks it.
        walk: The walk in progress; its failures or unknown seeds grow.
    """
    if lacked:
        walk.unknown_seeds.append(paper_id)
    else:
        walk.failures.extend(hop)


async def _expand_node(
    service: Service,
    paper_id: str,
    direction: str,
    filters: _GraphFilters,
    room: int,
) -> tuple[list[_Triple], list[_UpstreamFailure]]:
    """Expand one node in *direction*.

    Args:
        service: Injected service.
        paper_id: The node being expanded.
        direction: ``citations``, ``references`` or ``both``.
        filters: Active filters and page size.
        room: How many more nodes the graph can still hold.

    Returns:
        The ``(id, node, edge)`` triples found, and each failed expansion.
    """
    found: list[_Triple] = []
    hop: list[_UpstreamFailure] = []
    # Citations first, as the graph has always listed them.
    for kind in sorted(_kinds(direction)):
        if kind == "citations":
            triples, failure = await _expand_citations(service, paper_id, filters, room)
        else:
            triples, failure = await _expand_references(service, paper_id, filters)
        found += triples
        if failure:
            hop.append(failure)
    return found, hop


async def _walk_graph(
    service: Service,
    seeds: dict[str, dict[str, object]],
    *,
    direction: str,
    depth: int,
    max_nodes: int,
    filters: _GraphFilters,
) -> _Walk:
    """Expand outward from *seeds* until depth or the node budget runs out.

    Args:
        service: Injected service.
        seeds: Seed nodes, keyed by paper id.
        direction: ``citations``, ``references`` or ``both``.
        depth: Maximum hops to expand.
        max_nodes: Node budget; reaching it truncates the walk.
        filters: Active filters and page size.

    Returns:
        The :class:`_Walk` outcome.
    """
    walk = _Walk(
        nodes=dict(seeds),
        edges=[],
        depth_reached=0,
        truncated=False,
        failures=[],
        unknown_seeds=[],
    )
    queue: deque[tuple[str, int]] = deque((sid, 0) for sid in seeds)
    visited: set[str] = set(seeds)

    while queue:
        paper_id, current_depth = queue.popleft()
        if current_depth >= depth:
            continue
        walk.depth_reached = max(walk.depth_reached, current_depth + 1)

        found, hop = await _expand_node(
            service, paper_id, direction, filters, max_nodes - len(walk.nodes)
        )
        lacked = (
            current_depth == 0
            and not found
            and _all_not_found(hop, len(_kinds(direction)))
        )
        _absorb(hop, paper_id, lacked, walk)

        for pid, node, edge in found:
            walk.edges.append(edge)
            if len(walk.nodes) >= max_nodes:
                walk.truncated = True
                return walk
            walk.nodes.setdefault(pid, node)
            if pid not in visited:
                visited.add(pid)
                queue.append((pid, current_depth + 1))

    return walk


async def _unknown_seeds_answer(
    walk: _Walk, seed_count: int, service: Service
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Say which seeds Semantic Scholar lacks, dropping them from the graph.

    Args:
        walk: The finished walk; its unknown seeds leave ``walk.nodes``.
        seed_count: How many seeds the walk started from.
        service: Injected service.

    Returns:
        The whole answer when every seed is unknown, else None; and one
        :func:`_not_found` payload per unknown seed.
    """
    unknown = [await _not_found(seed, service) for seed in walk.unknown_seeds]
    for seed in walk.unknown_seeds:
        walk.nodes.pop(seed, None)
    if not unknown or len(unknown) < seed_count:
        return None, unknown
    if len(unknown) == 1:
        return unknown[0], unknown
    answer = {
        "error": "not_found",
        "identifiers": list(walk.unknown_seeds),
        "not_found": unknown,
    }
    return answer, unknown


async def get_citation_graph(
    seed_ids: list[str],
    direction: Literal["citations", "references", "both"] = "citations",
    depth: int = 1,
    max_nodes: int = 100,
    year_start: int | None = None,
    year_end: int | None = None,
    fields_of_study: list[str] | None = None,
    min_citations: int | None = None,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Traverse the citation graph from one or more seed papers.

    Performs BFS up to *depth* hops. Returns nodes (paper records) and
    directed edges. Hard-caps at *max_nodes* to prevent runaway expansion.

    Traversal makes one request per node against the shared Semantic Scholar
    rate budget, so anything past a shallow, narrow graph runs long: expect a
    job handle to poll with ``get_job_result`` rather than the graph itself.

    A Semantic Scholar throttle defers the same walk. Poll the job handle;
    the resumed graph does not mark the throttled request as partial.

    A failed upstream request does not abort the walk. When one happens,
    ``stats.partial`` is true, ``stats.failed_requests`` counts them, and a
    ``warning`` key explains what was not fetched. Treat such a graph as
    incomplete: a missing node or edge is unknown, not absent. This is
    distinct from ``stats.truncated``, which means ``max_nodes`` stopped an
    otherwise successful walk.

    A seed Semantic Scholar does not hold is left out of the graph and
    listed under ``not_found``; when no seed is held, the answer is
    ``not_found`` alone.

    Args:
        seed_ids: 1-10 paper identifiers to start from.
        direction: Expand via citations, references, or both.
        depth: Number of hops (1-3).
        max_nodes: Hard cap on total nodes returned.
        year_start: Filter expanded papers to this year and later.
        year_end: Filter expanded papers to this year and earlier.
        fields_of_study: Filter by field.
        min_citations: Minimum citation count of expanded papers.

    Note:
        High-citation seed papers (>1 000 citations) tend to attract
        many survey and application-domain citing papers that reference
        the work only tangentially.  To focus on direct research
        lineage, combine ``min_citations`` with ``year_end`` to cap
        the expansion period, or use ``fields_of_study`` to restrict
        to a single discipline.

    Returns:
        JSON ``{"nodes": [...], "edges": [...], "stats": {...}}``, where
        ``stats`` carries ``total_nodes``, ``total_edges``,
        ``depth_reached``, ``truncated``, ``partial`` and
        ``failed_requests``. A ``warning`` key joins the top level when
        ``partial`` is true, and ``not_found`` lists the seeds Semantic
        Scholar does not hold, each ``{"error": "not_found", "identifier"}``
        with a ``hint`` when OpenAlex knows the paper. When it holds none,
        the answer is that one entry, or for several seeds
        ``{"error": "not_found", "identifiers": [...], "not_found": [...]}``.
    """
    clamped_depth = max(1, min(depth, 3))

    year: str | None = None
    if year_start is not None and year_end is not None:
        year = f"{year_start}-{year_end}"
    elif year_start is not None:
        year = f"{year_start}-"
    elif year_end is not None:
        year = f"-{year_end}"
    fos = ",".join(fields_of_study) if fields_of_study else None

    async def _execute() -> dict[str, Any]:
        seed_batch = seed_ids[:10]
        # With client-side filters active, pull more candidates per node so
        # filtering does not exhaust the pool before reaching qualifying
        # papers. Applies to citations (S2 returns newest-first) and to
        # references (where every filter is client-side).
        has_client_filters = (
            min_citations is not None or year is not None or fos is not None
        )
        seeds, seed_failure = await _seed_nodes(service, seed_batch)
        walk = await _walk_graph(
            service,
            seeds,
            direction=direction,
            depth=clamped_depth,
            max_nodes=max_nodes,
            filters=_GraphFilters(
                fields=FIELD_SETS["compact"],
                year=year,
                fos=fos,
                min_citations=min_citations,
                year_start=year_start,
                year_end=year_end,
                fetch_limit=500 if has_client_filters else 50,
            ),
        )
        answer, unknown = await _unknown_seeds_answer(walk, len(seeds), service)
        if answer is not None:
            return answer

        node_list = list(walk.nodes.values())[:max_nodes]
        node_ids = {n["id"] for n in node_list}
        edge_list = [
            e for e in walk.edges if e["source"] in node_ids and e["target"] in node_ids
        ]

        await service.enrichment.enrich(node_list, service, tags=frozenset({"papers"}))
        failures = ([seed_failure] if seed_failure else []) + walk.failures
        # The completeness fields sit in stats beside truncated, which answers
        # the neighbouring question; the warning stays top-level, matching the
        # key get_citations already uses.
        result: dict[str, Any] = {
            "nodes": node_list,
            "edges": edge_list,
            "stats": {
                "total_nodes": len(node_list),
                "total_edges": len(edge_list),
                "depth_reached": walk.depth_reached,
                "truncated": walk.truncated,
                **_partial_signal(failures),
            },
        }
        if unknown:
            result["not_found"] = unknown
        if failures:
            result["warning"] = _partial_warning(failures)
        return result

    return await _execute()


async def _cached_neighbour_ids(
    service: Service, paper_id: str, *, kind: str
) -> tuple[list[str], _UpstreamFailure | None]:
    """Return one direction's neighbour ids, reading through the cache.

    Args:
        service: Injected service.
        paper_id: The paper whose neighbours are wanted.
        kind: ``"references"`` or ``"citations"``.

    Returns:
        The neighbour paper ids, and the upstream failure that left the list
        empty, if there was one. An empty list with no failure means the
        paper genuinely has no neighbours in that direction.
    """
    if kind == "references":
        cached = await service.cache.get_references(paper_id)
        fetch, item_key, store = (
            service.s2.get_references,
            "citedPaper",
            service.cache.set_references,
        )
    else:
        cached = await service.cache.get_citations(paper_id)
        fetch, item_key, store = (
            service.s2.get_citations,
            "citingPaper",
            service.cache.set_citations,
        )
    if cached is not None:
        return list(cached), None
    try:
        result = await fetch(paper_id, fields="paperId", limit=100, offset=0)
    except httpx.HTTPError as exc:
        return [], _failure_from(exc, kind, paper_id)
    ids = [
        item[item_key]["paperId"]
        for item in (result.get("data") or [])
        if item.get(item_key, {}).get("paperId")
    ]
    await store(paper_id, ids)
    return ids, None


async def _neighbours(
    service: Service, paper_id: str, direction: str
) -> tuple[list[str], list[_UpstreamFailure]]:
    """Return neighbour ids in the requested direction(s).

    Args:
        service: Injected service.
        paper_id: The paper whose neighbours are wanted.
        direction: ``references``, ``citations`` or ``both``.

    Returns:
        The neighbour paper ids, and every upstream failure absorbed while
        collecting them.
    """
    found: list[str] = []
    failures: list[_UpstreamFailure] = []
    for kind in _kinds(direction):
        ids, failure = await _cached_neighbour_ids(service, paper_id, kind=kind)
        found += ids
        if failure:
            failures.append(failure)
    return found, failures


async def _path_records(
    service: Service, path: list[str]
) -> tuple[list[dict[str, Any]], _UpstreamFailure | None]:
    """Turn a list of paper ids into full paper records.

    Records come from the paper cache; the ids it misses are fetched in one
    batch request with the fields ``get_paper`` caches, and cached, so every
    entry in a path has the same shape (#485). A paper Semantic Scholar does
    not know, or one a failed request left unfetched, stays a bare
    ``{"paperId": ...}``.

    Args:
        service: Injected service.
        path: Paper ids in path order.

    Returns:
        One record per id, and the upstream failure that left records bare,
        if there was one.
    """
    records: dict[str, dict[str, Any] | None] = {}
    for pid in path:
        cached = await service.cache.get_paper(pid)
        records[pid] = dict(cached) if cached else None
    misses = [pid for pid, record in records.items() if record is None]
    failure: _UpstreamFailure | None = None
    if misses:
        try:
            fetched = await service.s2.batch_resolve(misses, fields=PAPER_RECORD_FIELDS)
        except httpx.HTTPError as exc:
            failure = _failure_from(exc, "path metadata", ",".join(misses))
            fetched = []
        for pid, paper in zip(misses, fetched, strict=False):
            if paper and paper.get("paperId"):
                await service.cache.set_paper(paper["paperId"], paper)
                records[pid] = dict(paper)
    return [records[pid] or {"paperId": pid} for pid in path], failure


async def find_bridge_papers(
    source_id: str,
    target_id: str,
    max_depth: int = 4,
    direction: Literal["citations", "references", "both"] = "both",
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Find the shortest citation path between two papers.

    Uses BFS over the citation/reference graph. Uses cached
    citation and reference lists to minimise API calls.

    The search walks outward one request per node against the shared
    Semantic Scholar rate budget, so it commonly runs long and returns a job
    handle to poll with ``get_job_result`` rather than the path itself.

    A Semantic Scholar throttle defers the same search. Poll the job handle;
    the resumed search does not mark the throttled request as partial.

    A failed upstream request does not abort the search. When one happens,
    ``partial`` is true, ``failed_requests`` counts them, and a ``warning``
    key explains what was not fetched. A partial ``{"found": false}`` is not
    evidence that no path exists, and a partial ``{"found": true}`` path is
    not guaranteed to be the shortest one. A source Semantic Scholar does
    not hold answers ``not_found``.

    Args:
        source_id: Starting paper S2 ID.
        target_id: Target paper S2 ID.
        max_depth: Maximum hops to search (default 4).
        direction: Expand via citations, references, or both.

    Returns:
        JSON ``{"found": true, "path": [...]}`` or ``{"found": false}``,
        either way carrying ``partial`` and ``failed_requests``. A
        ``warning`` key joins them when ``partial`` is true. A source
        Semantic Scholar does not hold answers ``{"error": "not_found",
        "identifier": ...}``, with a ``hint`` when OpenAlex knows the paper.
    """

    async def _execute() -> dict[str, Any]:
        queue: deque[tuple[str, list[str]]] = deque([(source_id, [source_id])])
        visited: set[str] = {source_id}
        failures: list[_UpstreamFailure] = []

        while queue:
            current_id, path = queue.popleft()
            if len(path) > max_depth + 1:
                continue

            neighbours, hop_failures = await _neighbours(service, current_id, direction)
            lacked = current_id == source_id and not neighbours
            if lacked and _all_not_found(hop_failures, len(_kinds(direction))):
                return await _not_found(source_id, service)
            failures.extend(hop_failures)
            for neighbour_id in neighbours:
                if neighbour_id == target_id:
                    records, failure = await _path_records(service, [*path, target_id])
                    if failure:
                        failures.append(failure)
                    return _with_partial({"found": True, "path": records}, failures)
                if neighbour_id not in visited:
                    visited.add(neighbour_id)
                    queue.append((neighbour_id, [*path, neighbour_id]))

        return _with_partial({"found": False}, failures)

    return await _execute()


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:citation-graph"


def register_graph_tools(
    mcp: FastMCP, jobs: Jobs, jobs_config: JobsConfig | None = None
) -> None:
    """Register citation graph tools on *mcp*.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics. ``get_citation_graph`` and
            ``find_bridge_papers`` walk the graph breadth-first, one
            rate-limited request per node, so they routinely outrun the soft
            deadline and are promoted.
    """
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Get Citations",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(get_citations)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Get References",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(get_references)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Get Citation Graph",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(get_citation_graph)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Find Bridge Papers",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(find_bridge_papers)
