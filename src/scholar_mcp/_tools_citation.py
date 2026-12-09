"""Citation generation MCP tool."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Literal, cast

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends

from ._citation_formatter import format_bibtex, format_csl_json, format_ris
from ._doi_fallback import openalex_paper
from ._openalex_client import OpenAlexRefusedError, openalex_refusal_payload
from ._patent_numbers import is_patent_number
from ._s2_client import FIELD_SETS, s2_error_payload
from ._s2_jobs import register_s2_tool
from ._server_deps import get_service
from ._tools_utility import _resolve_patent
from .domain import Service

if TYPE_CHECKING:
    from fastmcp_pvl_core import Jobs, JobsConfig

    from ._citation_formatter import CitationRecord
    from ._record_types import PaperRecord

logger = logging.getLogger(__name__)

# publicationTypes is requested on top of the preset because entry-type
# inference is the only consumer; widening FIELD_SETS["full"] would change
# what get_paper and every fields="full" caller return.
_CITATION_FIELDS = FIELD_SETS["full"] + ",publicationTypes"

_FORMATTERS = {
    "bibtex": format_bibtex,
    "csl-json": format_csl_json,
    "ris": format_ris,
}


async def _resolve_papers(
    paper_ids: list[str], enrich: bool, service: Service
) -> list[PaperRecord | None]:
    """Resolve paper identifiers through Semantic Scholar.

    Args:
        paper_ids: Paper identifiers; S2 is not called when this is empty.
        enrich: Whether to run the papers enrichment (OpenAlex, CrossRef and
            its book-chapter mapping) on the found papers, in place.
        service: Injected service.

    Returns:
        One record per identifier, ``None`` where S2 found nothing.

    Raises:
        httpx.HTTPStatusError: When S2 answers with an HTTP error.
    """
    if not paper_ids:
        return []
    # batch_resolve does not pre-screen the cache (consistent
    # with the batch_resolve tool in _tools_utility.py).
    results: list[PaperRecord | None] = await service.s2.batch_resolve(
        paper_ids, fields=_CITATION_FIELDS
    )
    found = [p for p in results if p is not None]
    if enrich and found:
        await service.enrichment.enrich(found, service, tags=frozenset({"papers"}))
    return results


async def _fill_from_openalex(
    papers: dict[int, PaperRecord | None],
    paper_ids: list[str],
    enrich: bool,
    service: Service,
) -> dict[int, str]:
    """Fill each paper S2 did not find from OpenAlex, by its DOI, in place.

    Args:
        papers: Position to S2 record, ``None`` where S2 found nothing.
        paper_ids: The caller's identifiers.
        enrich: Whether to run the papers enrichment on the filled records.
        service: Injected service.

    Returns:
        Position to failure reason, for a paper OpenAlex refused to look up.
    """
    missing = [i for i, paper in papers.items() if paper is None]
    outcomes = await asyncio.gather(
        *(openalex_paper(paper_ids[i], _CITATION_FIELDS, service) for i in missing),
        return_exceptions=True,
    )
    reasons: dict[int, str] = {}
    filled: list[PaperRecord] = []
    for idx, outcome in zip(missing, outcomes, strict=True):
        if isinstance(outcome, OpenAlexRefusedError):
            reasons[idx] = openalex_refusal_payload(outcome)["error"]
        elif isinstance(outcome, BaseException):
            raise outcome
        elif outcome is not None:
            record = cast("PaperRecord", outcome)
            papers[idx] = record
            filled.append(record)
    if enrich and filled:
        await service.enrichment.enrich(filled, service, tags=frozenset({"papers"}))
    return reasons


async def _resolve_patents(
    indices: list[int], paper_ids: list[str], service: Service
) -> dict[int, dict[str, Any]]:
    """Resolve patent numbers through EPO, concurrently.

    Args:
        indices: Positions in *paper_ids* that hold patent numbers.
        paper_ids: The caller's identifiers.
        service: Injected service.

    Returns:
        Position to ``batch_resolve``-style entry, holding ``patent`` or
        ``error``.
    """
    resolved = await asyncio.gather(
        *(_resolve_patent(i, paper_ids[i], service) for i in indices)
    )
    return dict(resolved)


def _collect(
    paper_ids: list[str],
    papers: dict[int, PaperRecord | None],
    patents: dict[int, dict[str, Any]],
    paper_reasons: dict[int, str],
) -> tuple[list[CitationRecord], list[dict[str, Any]]]:
    """Put the resolved records and the failures back in input order.

    Args:
        paper_ids: The caller's identifiers.
        papers: Position to paper record, ``None`` where none was found.
        patents: Position to EPO entry.
        paper_reasons: Position to the reason a paper failed, where it is
            not ``not found``.

    Returns:
        ``(records, errors)``; each error has ``identifier`` and ``reason``.
    """
    records: list[CitationRecord] = []
    errors: list[dict[str, Any]] = []
    for idx, raw in enumerate(paper_ids):
        if idx in patents:
            entry = patents[idx]
            record: CitationRecord | None = entry.get("patent")
            reason = entry.get("error", "not_found")
        else:
            record = papers.get(idx)
            reason = paper_reasons.get(idx, "not found")
        if record is not None:
            records.append(record)
        else:
            errors.append({"identifier": raw, "reason": reason})
    return records, errors


async def generate_citations(
    paper_ids: list[str],
    citation_format: Literal["bibtex", "csl-json", "ris"] = "bibtex",
    enrich: bool = True,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Generate formatted citations for papers and patents.

    Papers are resolved through Semantic Scholar, a DOI it does not hold
    through OpenAlex, and can be enriched with OpenAlex and CrossRef
    metadata. Patent numbers such as ``EP1234567A1``
    may be mixed into ``paper_ids``; they are resolved through EPO and come
    out as patent entries. Entries keep the order of ``paper_ids``. The output is BibTeX,
    CSL-JSON or RIS.

    Enrichment fans out per paper, so a large batch can take a while; such a
    call answers with a job handle to poll using ``get_job_result`` instead
    of the citations themselves.

    Resolving papers draws on the shared Semantic Scholar rate budget; patent
    numbers do not.

    Args:
        paper_ids: Paper identifiers (S2 IDs, DOIs, arXiv IDs, etc.) and
            patent numbers (``EP1234567A1``, ``US11234567B2``), in the order
            the citations should appear. Maximum 100.
        citation_format: Output format: ``bibtex``, ``csl-json`` or ``ris``.
        enrich: Look up OpenAlex and CrossRef metadata for papers with a
            DOI: fills a missing venue, and cites a book chapter in its
            book with editors and pages. False skips the lookups.
        service: Injected service.

    Returns:
        ``{"format": ..., "output": ...}`` where ``output`` is the formatted
        text: papers as ``@article``-style entries, a book chapter found
        through CrossRef (``enrich`` only) as BibTeX ``@incollection``, CSL
        ``chapter`` or RIS ``CHAP``, and patents as biblatex ``@patent``,
        CSL ``patent`` or RIS ``PAT`` entries. Unresolved
        identifiers are included as comments in the comment style of the
        chosen format, each with its reason: ``not found`` for a paper
        (``rate_limited`` or ``openalex_unavailable`` when OpenAlex refused
        the lookup of a DOI Semantic Scholar does not hold), or
        the EPO outcome for a patent (``not_found``, ``epo_not_configured``,
        ``rate_limited``, ``epo_unavailable``, ``invalid_patent_number``,
        ``resolve_failed``).

        When nothing resolves, ``{"error": "no_papers_resolved", "failed":
        [...], "errors": [{"identifier": ..., "reason": ...}, ...]}``. Other
        failures return an error mapping.

        The key is ``output`` rather than ``citations`` because the CSL-JSON
        formatter emits its own ``citations`` key, which would collide.
    """
    if not paper_ids:
        return {"error": "paper_ids must not be empty"}

    if len(paper_ids) > 100:
        return {"error": "paper_ids must contain at most 100 identifiers"}

    patent_indices = [i for i, raw in enumerate(paper_ids) if is_patent_number(raw)]
    patent_set = set(patent_indices)
    paper_indices = [i for i in range(len(paper_ids)) if i not in patent_set]

    try:
        s2_results = await _resolve_papers(
            [paper_ids[i] for i in paper_indices], enrich, service
        )
    except httpx.HTTPStatusError as exc:
        return s2_error_payload(exc)

    papers = dict(zip(paper_indices, s2_results, strict=True))
    paper_reasons = await _fill_from_openalex(papers, paper_ids, enrich, service)
    patents = await _resolve_patents(patent_indices, paper_ids, service)
    records, errors = _collect(paper_ids, papers, patents, paper_reasons)

    if not records:
        return {
            "error": "no_papers_resolved",
            "failed": [e["identifier"] for e in errors],
            "errors": errors,
        }

    formatter = _FORMATTERS[citation_format]
    return {"format": citation_format, "output": formatter(records, errors)}


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:citations"


def register_citation_tools(
    mcp: FastMCP, jobs: Jobs, jobs_config: JobsConfig | None = None
) -> None:
    """Register citation generation tools on *mcp*.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics; enrichment over a large batch can
            outrun the soft deadline and is then promoted.
    """
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Generate Citations",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(generate_citations)
