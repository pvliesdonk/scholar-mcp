"""Utility MCP tools: batch_resolve and enrich_paper."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from fastmcp import FastMCP
from fastmcp.dependencies import Depends
from requests.exceptions import HTTPError

from ._book_enrichment import resolve_book_by_isbn
from ._chapter_parser import hint_to_dict, parse_chapter_hint
from ._doi_fallback import DOI, identifier_kind
from ._epo_client import EPO_REPORTED_ERRORS, epo_error_payload, with_epo_retry
from ._epo_xml import biblio_has_data
from ._library_copies import LibraryCopies
from ._openalex_client import OpenAlexRefusedError, openalex_refusal_payload
from ._openlibrary_client import (
    OpenLibraryUnavailableError,
    openlibrary_unavailable_payload,
)
from ._paper_providers import PAPER_LOOKUP, input_kind, lookup_batch
from ._patent_numbers import is_patent_number, normalize
from ._providers import Request
from ._s2_client import FIELD_SETS, PAPER_RECORD_FIELDS
from ._s2_jobs import register_s2_tool
from ._server_deps import get_service
from .domain import Service

if TYPE_CHECKING:
    from fastmcp_pvl_core import Jobs, JobsConfig

    from ._providers import RouteResult

logger = logging.getLogger(__name__)


def _attach_chapter_info(result: dict[str, Any], raw: str) -> None:
    """Attach chapter_info to *result* when parsed hints exist.

    The enrichment pipeline resolves the parent book separately; this
    function only records heuristic hints extracted from the raw
    identifier string (chapter number, page range, parent title, ISBN).

    Args:
        result: Mutable paper result dict to enrich in-place.
        raw: Raw identifier string potentially containing chapter hints.
    """
    hint = parse_chapter_hint(raw)
    if not hint.has_chapter_info:
        return
    result["chapter_info"] = hint_to_dict(hint)


@dataclass
class _Groups:
    """Identifiers sorted by which upstream can resolve them.

    Each list of indices records where its entries sat in the caller's
    original list, so results can be merged back in order after the three
    groups resolve concurrently.

    Attributes:
        paper_indices: Positions of paper identifiers.
        paper_ids: The paper identifiers themselves.
        patent_indices: Positions of patent numbers.
        patent_raws: The patent numbers themselves.
        isbn_indices: Positions of ISBNs.
        isbn_raws: The ISBNs, with the ``ISBN:`` prefix stripped.
    """

    paper_indices: list[int] = field(default_factory=list)
    paper_ids: list[str] = field(default_factory=list)
    patent_indices: list[int] = field(default_factory=list)
    patent_raws: list[str] = field(default_factory=list)
    isbn_indices: list[int] = field(default_factory=list)
    isbn_raws: list[str] = field(default_factory=list)


def _classify(identifiers: list[str]) -> _Groups:
    """Sort identifiers into the three groups that resolve independently.

    Args:
        identifiers: The caller's raw identifier list.

    Returns:
        The populated :class:`_Groups`.
    """
    groups = _Groups()
    for i, raw in enumerate(identifiers):
        if raw.startswith("ISBN:"):
            groups.isbn_indices.append(i)
            groups.isbn_raws.append(raw[5:])
        elif is_patent_number(raw):
            groups.patent_indices.append(i)
            groups.patent_raws.append(raw)
        else:
            groups.paper_indices.append(i)
            groups.paper_ids.append(raw)
    return groups


def _paper_entry(raw: str, route: RouteResult) -> dict[str, Any]:
    """Build the result entry for one paper identifier.

    Args:
        raw: The raw identifier.
        route: How its lookup ended.

    Returns:
        The entry: ``paper`` and the ``source`` that served it, or the error
        :meth:`RouteResult.error_payload` gives.
    """
    if route.answered is None:
        return route.error_payload(raw)
    # The entry names the source once; the paper keeps only its own fields.
    paper = {k: v for k, v in route.answered.record.items() if k != "source"}
    entry: dict[str, Any] = {
        "identifier": raw,
        "paper": paper,
        "source": route.answered.provider,
    }
    _attach_chapter_info(entry, raw)
    return entry


def _patent_failure(raw: str, exc: Exception) -> dict[str, Any]:
    """Say why one patent of a batch could not be resolved.

    Args:
        raw: The raw patent number.
        exc: What normalising or fetching it raised.

    Returns:
        The error fields of the entry: ``invalid_patent_number`` for an
        unparseable number, ``not_found`` for a publication OPS does not have
        (its 404, #728), the EPO payload for a throttle, an exhausted quota
        or an unanswered request,
        and ``resolve_failed`` for anything else.
    """
    if isinstance(exc, ValueError):
        return {"error": "invalid_patent_number"}
    if isinstance(exc, EPO_REPORTED_ERRORS):
        return epo_error_payload(exc)
    response = getattr(exc, "response", None)
    if (
        isinstance(exc, HTTPError)
        and response is not None
        and response.status_code == 404
    ):
        logger.info("batch_patent_not_found id=%s", raw)
        return {"error": "not_found"}
    logger.warning("batch_patent_resolve_failed id=%s", raw)
    return {"error": "resolve_failed"}


async def _resolve_patent(
    idx: int, raw: str, service: Service
) -> tuple[int, dict[str, Any]]:
    """Build the result entry for one patent number.

    Unlike the single-patent tools, a reportable EPO state degrades just this
    entry rather than failing the whole batch: the caller asked about many
    identifiers independently, and the entry can say exactly what happened.

    Args:
        idx: Position in the caller's original list.
        raw: The raw patent number.
        service: Injected service.

    Returns:
        ``(idx, entry)`` so the caller can restore the original order.
    """
    epo = service.epo
    if epo is None:
        return idx, {
            "identifier": raw,
            "error": "epo_not_configured",
            "source_type": "patent",
        }
    try:
        doc = normalize(raw)
        biblio = await with_epo_retry(lambda: epo.get_biblio(doc))
    except Exception as exc:
        return idx, {
            "identifier": raw,
            "source_type": "patent",
            **_patent_failure(raw, exc),
        }
    if not biblio_has_data(biblio):
        return idx, {
            "identifier": raw,
            "error": "not_found",
            "source_type": "patent",
        }
    return idx, {"identifier": raw, "patent": biblio, "source_type": "patent"}


async def _resolve_isbn(
    idx: int, raw_isbn: str, service: Service
) -> tuple[int, dict[str, Any]]:
    """Build the result entry for one ISBN.

    Args:
        idx: Position in the caller's original list.
        raw_isbn: The ISBN with its ``ISBN:`` prefix already stripped.
        service: Injected service.

    Returns:
        ``(idx, entry)`` so the caller can restore the original order.
    """
    identifier = f"ISBN:{raw_isbn}"
    try:
        book = await resolve_book_by_isbn(raw_isbn, service)
    except OpenLibraryUnavailableError:
        return idx, {
            **openlibrary_unavailable_payload(identifier),
            "source_type": "book",
        }
    if book is None:
        return idx, {
            "identifier": identifier,
            "error": "not_found",
            "source_type": "book",
        }
    return idx, {"identifier": identifier, "book": book, "source_type": "book"}


async def batch_resolve(
    identifiers: list[str],
    fields: Literal["compact", "standard", "full"] = "standard",
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Resolve a list of paper, patent, or book identifiers to full records.

    Papers resolve through OpenAlex or Semantic Scholar, each answering what
    the other lacks or cannot answer now. A DOI, arXiv ID, PMID or PMCID
    goes to either, a Semantic Scholar paper ID to Semantic Scholar alone,
    and an OpenAlex work ID to OpenAlex alone.
    Each paper entry names its ``source``, ``"s2"`` or
    ``"openalex"``; an OpenAlex paper has the same keys as an S2 one for the
    requested ``fields``, with Semantic Scholar's ``paperId`` (and, for
    ``full``, ``tldr`` and ``fieldsOfStudy``) when it can supply them, and
    null otherwise.
    Patent numbers (such as ``EP1234567A1``) are auto-detected and resolved via
    the EPO OPS API when configured. ISBNs (prefixed ``ISBN:``) are
    resolved via Open Library.

    Identifiers fan out across three upstream sources, so a large batch runs long
    and is then handed back as a job handle to poll with ``get_job_result``
    rather than the records themselves.

    When the server's personal library (documents the operator obtained by
    hand) holds a paper or book, its record carries ``library``: the entry's
    ``citekey`` plus a ``file_exists`` flag checked when the call is made.
    Papers match by the DOI or arXiv ID in their ``externalIds``, which the
    ``compact`` field set leaves out; books match by ISBN.

    Paper identifiers draw on the shared Semantic Scholar rate budget; patent
    numbers and ISBNs do not.

    Args:
        identifiers: List of S2 IDs, DOIs (prefixed ``DOI:``), plain DOIs,
            ``ARXIV:``, ``PMID:`` or ``PMCID:`` IDs, OpenAlex work IDs,
            patent numbers (such as ``EP1234567A1`` or ``US11234567B2``),
            or ISBNs (prefixed ``ISBN:``, such as ``ISBN:9780201633610``).
        fields: Field set preset (applies to paper results only).
        service: Injected service.

    Returns:
        ``{"results": [...]}`` in the caller's original order. Paper entries
        have a ``paper`` key, patent entries a ``patent`` key and
        ``source_type: "patent"``, book entries a ``book`` key and
        ``source_type: "book"``. Unresolved entries have an ``error`` key:
        ``not_found`` when no source holds the paper, else the error of a
        source that may hold it but could not answer (``rate_limited``, with
        ``retry_after_s`` when known, ``upstream_error`` or
        ``openalex_unavailable``).
        A paper or book record the personal library holds also carries
        ``library``, ``{"citekey", "file_exists"}``; any other
        record has no such key.
    """
    groups = _classify(identifiers)

    routes: list[RouteResult] = []
    if groups.paper_ids:
        routes = await lookup_batch(service, groups.paper_ids, FIELD_SETS[fields])
    papers = {
        groups.paper_indices[j]: _paper_entry(groups.paper_ids[j], route)
        for j, route in enumerate(routes)
    }

    resolved = await asyncio.gather(
        *(
            _resolve_patent(groups.patent_indices[j], raw, service)
            for j, raw in enumerate(groups.patent_raws)
        ),
        *(
            _resolve_isbn(groups.isbn_indices[j], raw, service)
            for j, raw in enumerate(groups.isbn_raws)
        ),
    )

    result_map: dict[int, dict[str, Any]] = {**papers, **dict(resolved)}
    results = [result_map[i] for i in range(len(identifiers))]
    await _mark_library_copies(results, service)
    return {"results": results}


async def _mark_library_copies(results: list[dict[str, Any]], service: Service) -> None:
    """Give each paper and book record the personal library holds a marker.

    One library snapshot serves the whole batch, and each matched document is
    checked once. The record is replaced by a copy carrying ``library``,
    never changed in place: it may be the cache's own object. Each entry is
    a mapping this call built, so it is updated in place.

    Args:
        results: The batch's entries, in the caller's order.
        service: Injected service.
    """
    copies = await LibraryCopies.open(service.library)
    slots = [
        (entry, kind)
        for entry in results
        for kind in ("paper", "book")
        if kind in entry
    ]
    holdings = await copies.holdings(
        copies.entry_for(kind, entry[kind]) for entry, kind in slots
    )
    for (entry, kind), holding in zip(slots, holdings, strict=True):
        if holding is not None:
            entry[kind] = {**entry[kind], "library": holding}


def _select_enrichment_fields(
    oa_data: dict[str, Any], fields: list[str]
) -> dict[str, Any]:
    """Pick the requested enrichment fields out of an OpenAlex record.

    Args:
        oa_data: The OpenAlex work record.
        fields: Which enrichment fields the caller asked for.

    Returns:
        A mapping holding only the requested fields.
    """
    result: dict[str, Any] = {}
    if "affiliations" in fields:
        result["affiliations"] = [
            inst["display_name"]
            for authorship in oa_data.get("authorships", [])
            for inst in authorship.get("institutions", [])
        ]
    if "funders" in fields:
        result["funders"] = [
            g.get("funder_display_name") for g in oa_data.get("grants", [])
        ]
    if "oa_status" in fields:
        oa_info = oa_data.get("open_access", {})
        result["oa_status"] = oa_info.get("oa_status")
        result["is_oa"] = oa_info.get("is_oa")
    if "concepts" in fields:
        result["concepts"] = [
            {"name": c.get("display_name"), "score": c.get("score")}
            for c in oa_data.get("concepts", [])
        ]
    return result


async def enrich_paper(
    identifier: str,
    fields: list[Literal["affiliations", "funders", "oa_status", "concepts"]],
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Fetch OpenAlex metadata to supplement Semantic Scholar data.

    A DOI is used as given. Any other identifier is resolved to its DOI
    through OpenAlex or Semantic Scholar, each answering what the other
    lacks or cannot answer now. OpenAlex is then queried for the requested
    enrichment fields. Results are cached for 30 days.

    A cached record answers immediately. Should the lookup run long it
    continues in the background and returns a job handle to poll with
    ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: DOI, S2 paper ID, arXiv ID (``ARXIV:``), PubMed ID
            (``PMID:``), PubMed Central ID (``PMCID:``) or OpenAlex work ID.
        fields: One or more of: affiliations, funders, oa_status, concepts.
        service: Injected service.

    Returns:
        A mapping with the requested fields plus ``doi``, or an error mapping.
    """
    found = await _doi_of(service, identifier)
    if isinstance(found, dict):
        return found
    doi = found
    if not doi:
        return {"error": "no_doi", "identifier": identifier}

    oa_data = await service.cache.get_openalex(doi)
    if oa_data is None:
        try:
            oa_data = await service.openalex.get_by_doi(doi)
        except OpenAlexRefusedError as exc:
            return {"doi": doi, **openalex_refusal_payload(exc)}
        if oa_data is None:
            return {"error": "not_found_in_openalex", "doi": doi}
        await service.cache.set_openalex(doi, oa_data)

    return {"doi": doi, **_select_enrichment_fields(oa_data, list(fields))}


async def _doi_of(service: Service, identifier: str) -> str | dict[str, Any] | None:
    """Return *identifier*'s DOI, resolving it along the route when needed.

    A DOI in any spelling is read without a request. Anything else is
    looked up along the ``paper.lookup`` route (#945), so OpenAlex answers
    while S2 is held.

    Args:
        service: Domain service, for the registry.
        identifier: The caller's identifier.

    Returns:
        The DOI, lower-cased; None when the paper has none; or the route's
        error payload when no source answered.
    """
    parsed = identifier_kind(identifier)
    if parsed and parsed[0] == DOI:
        return parsed[1]
    request = Request(identifier, input_kind(identifier), PAPER_RECORD_FIELDS)
    result = await service.registry.ask(PAPER_LOOKUP, request)
    if result.answered is None:
        return result.error_payload(identifier)
    doi = (result.answered.record.get("externalIds") or {}).get("DOI")
    return str(doi).lower() if doi else None


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:cross-source"


def register_utility_tools(
    mcp: FastMCP, jobs: Jobs, jobs_config: JobsConfig | None = None
) -> None:
    """Register utility tools on *mcp*.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics. Both tools fan out across upstreams, so
            either can outrun the soft deadline and be promoted.
    """
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Batch Resolve Identifiers",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(batch_resolve)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Enrich Paper",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(enrich_paper)
