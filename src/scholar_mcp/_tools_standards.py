"""Standards search, lookup, and identifier resolution MCP tools."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import TYPE_CHECKING, Any

from fastmcp import FastMCP
from fastmcp.dependencies import Depends
from fastmcp_pvl_core import register_long_running_tool, tool_boundary

from ._library_copies import LibraryCopies, LibraryCopy, StandardHolding, markdown_stem
from ._record_types import StandardRecord
from ._server_deps import get_service
from ._standards_client import StandardsUpstreamError, resolve_identifier_local
from ._text_window import DEFAULT_MAX_TEXT_CHARS, page_text, require_find
from ._tools_pdf import _paper_markdown
from .domain import Service


def _upstream_error_payload(
    failures: list[StandardsUpstreamError], identifier: str
) -> dict[str, Any]:
    """Map sources that never answered to a payload distinct from not_found.

    ``not_found`` tells an LLM caller to stop asking about this identifier. A
    request that was refused has to say the opposite, so a 429 is reported as
    ``rate_limited`` with ``retryable``, the shape ``get_book_excerpt`` and the
    EPO tools already emit.

    ``status`` and ``detail`` describe the first failure, which is the only
    one a resolved identifier can produce. The fallback walk can collect
    several, so ``failed_bodies`` names them all and shares its vocabulary
    with ``search_standards``. The live sources (NIST, IETF, W3C, ETSI)
    raise; the synced ones answer from the local cache (#453).

    Args:
        failures: The upstream failures gathered for this lookup.
        identifier: The identifier that was being looked up.

    Returns:
        The caller-facing error mapping.
    """
    first = failures[0]
    bodies = [f.body for f in failures]
    if first.status == 429:
        return {
            "error": "rate_limited",
            "identifier": identifier,
            "body": first.body,
            "failed_bodies": bodies,
            "retryable": True,
        }
    return {
        "error": "upstream_error",
        "identifier": identifier,
        "body": first.body,
        "failed_bodies": bodies,
        "status": first.status,
        "detail": first.detail,
    }


def _failure_warning(failures: list[StandardsUpstreamError]) -> str:
    """Name the sources that gave no usable answer, and why, for a partial result.

    Deliberately a ``warning`` rather than an ``error``: a caller
    pattern-matching on ``error`` would throw away the results that did
    arrive.

    Args:
        failures: The failures gathered during the search.

    Each source carries its ``detail`` beside the status: a 200 whose body
    could not be read is a failure only the detail explains (#477).

    Args:
        failures: The failures gathered during the search.

    Returns:
        One sentence naming each source, its status, and what went wrong.
    """
    named = "; ".join(_describe_failure(f) for f in failures)
    return (
        f"Incomplete: no usable answer from {named}. Results from the other "
        "sources are unaffected, and the missing ones may still hold matches."
    )


def _describe_failure(failure: StandardsUpstreamError) -> str:
    """Render one failure as ``BODY (HTTP 200: detail)``.

    Args:
        failure: The upstream failure.

    Returns:
        The body name, followed by its status and detail in parentheses.
    """
    status = f"HTTP {failure.status}" if failure.status else "no response"
    reason = f"{status}: {failure.detail}" if failure.detail else status
    return f"{failure.body} ({reason})"


if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp_pvl_core import Jobs

    from ._docling_client import DoclingClient

logger = logging.getLogger(__name__)


async def _cached_as_given(service: Service, identifier: str) -> StandardRecord | None:
    """Return the cached record stored under ``identifier`` exactly, if any.

    The resolver rewrites some identifiers a dump writes in full: it strips
    the "Std" of ``IEEE Std 1588-2008`` and turns ``ISO/IEC/IEEE 60559:2011``
    into ``ISO/IEC/IEEE 60559-2011``. Read the cache under the identifier as
    given first, so a synced record is found by its own identifier (#645).

    Args:
        service: Domain service holding the cache.
        identifier: The identifier as the caller gave it, stripped.

    Returns:
        The cached record, or None when nothing is stored under that text.
    """
    record = await service.cache.get_standard(identifier)
    if record is not None:
        logger.debug("standard_cache_hit_as_given identifier=%s", identifier)
    return record


async def resolve_standard_identifier(
    raw: str,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Normalise a messy standard citation string to its canonical form.

    Tries local patterns first, which is fast and offline. Falls back to querying
    source APIs when local patterns don't match. Returns all candidates
    when the input is ambiguous.

    A cold catalogue makes this slow: the first call after a fresh install or
    a cleared cache downloads and parses each body's index, which runs well
    past the soft deadline. Such a call returns a job handle to poll with
    ``get_job_result`` rather than the result itself.

    A ``warning`` beside a null ``record`` means the source never answered, so
    the standard may well exist and the canonical form is still usable. Only a
    null ``record`` with no ``warning`` means the sources looked and found
    nothing.

    Examples:
        resolve_standard_identifier("rfc9000")
        resolve_standard_identifier("nist 800-53")
        resolve_standard_identifier("WCAG2.1")

    Args:
        raw: Raw citation string as it appears in a paper reference.

    Returns:
        A mapping with ``canonical``, ``body``, and ``record`` when
        unambiguous;
        ``{"ambiguous": true, "candidates": [...]}`` when multiple matches;
        ``{"canonical": null, "body": null, "record": null}`` when unresolvable.
    """
    raw = raw.strip()

    # 1. Check alias cache first
    cached_canonical = await service.cache.get_standard_alias(raw)
    if cached_canonical is not None:
        cached_record = await service.cache.get_standard(cached_canonical)
        if cached_record is not None:
            return {
                "canonical": cached_canonical,
                "body": cached_record.get("body"),
                "record": cached_record,
            }

    # 2. A record stored under the text as given, before the resolver
    # rewrites it.
    as_given = await _cached_as_given(service, raw)
    if as_given is not None:
        return {"canonical": raw, "body": as_given.get("body"), "record": as_given}

    # 3. Try local regex
    resolved = resolve_identifier_local(raw)
    if resolved is not None:
        canonical, body = resolved
        record, failures = await service.standards.get_with_failures(canonical)
        if record is not None:
            await service.cache.set_standard_alias(raw, canonical)
            await service.cache.set_standard(canonical, record)
            return {"canonical": canonical, "body": body, "record": record}
        if failures:
            # The identifier resolved, but nobody could say whether it exists.
            # A bare null record here reads as "no such standard".
            return {
                "canonical": canonical,
                "body": body,
                "record": None,
                "warning": _failure_warning(failures),
            }
        return {"canonical": canonical, "body": body, "record": None}

    # 4. API fallback — search all sources
    candidates = await service.standards.resolve(raw)
    if not candidates:
        return {"canonical": None, "body": None, "record": None}
    if len(candidates) == 1:
        record = candidates[0]
        canonical = record.get("identifier", "")
        body = record.get("body", "")
        await service.cache.set_standard_alias(raw, canonical)
        await service.cache.set_standard(canonical, record)
        return {"canonical": canonical, "body": body, "record": record}

    return {"ambiguous": True, "candidates": candidates}


async def search_standards(
    query: str,
    body: str | None = None,
    limit: int = 10,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Search technical standards by identifier, title, or free text.

    Covers NIST, IETF, W3C and ETSI, asked live, and ISO, IEC, IEEE, Common
    Criteria (CC) and CEN/CENELEC, read from the server's local catalogue,
    which may not hold every one of their standards. ``get_standard`` fetches
    an ISO, IEC or IEEE standard by its identifier even when the catalogue
    lacks it.

    Results come ranked with the current edition first. An identifier equal
    to the query leads. The standard's own editions precede other documents
    whose number contains the query. Title-only matches come last.

    A cold catalogue makes this slow: the first call after a fresh install or
    a cleared cache downloads and parses each body's index, which runs well
    past the soft deadline. Such a call returns a job handle to poll with
    ``get_job_result`` rather than the result itself.

    Every answer states its own completeness. ``partial`` is always present,
    and when it is true ``failed_bodies`` names each source that did not
    answer and ``warning`` describes it. A partial answer is deliberately not
    an ``error``: the results that did arrive are usable, and the bodies in
    ``failed_bodies`` may still hold matches worth asking for again.

    Examples:
        search_standards("TLS 1.3")
        search_standards("800-53", body="NIST")
        search_standards("accessibility", body="W3C", limit=5)
        search_standards("IoT security", body="ETSI")
        search_standards("industrial communication networks", body="IEC")

    Args:
        query: Identifier, title, or free text. For the catalogue bodies,
            each word must occur in the identifier or the title, in any
            order.
        body: One body to search: ``NIST``, ``IETF``, ``W3C``, ``ETSI``,
            ``ISO``, ``IEC``, ``IEEE``, ``CC`` or ``CEN``. Omit to search
            all of them.
        limit: Maximum results (max 50).

    Returns:
        ``{"results": [...]}``, the matching ``StandardRecord`` entries.
    """
    limit = max(1, min(limit, 50))
    cache_key = hashlib.sha256(f"{query}:{body}:{limit}".encode()).hexdigest()

    cached = await service.cache.get_standards_search(cache_key)
    if cached is not None:
        logger.debug("standards_search_cache_hit key=%s", cache_key[:16])
        # Only complete answers are cached, so a hit is complete by
        # construction. The keys are still stated: a caller can rely on them
        # being present rather than inferring completeness from their absence.
        return {"results": cached, "partial": False, "failed_bodies": []}

    results, failures = await service.standards.search_with_failures(
        query, body=body, limit=limit
    )
    if not failures:
        await service.cache.set_standards_search(cache_key, results)
        return {"results": results, "partial": False, "failed_bodies": []}

    # A partial result is never cached: stored without its flag, the next call
    # would read it as a complete answer.
    logger.warning(
        "standards_search_partial query=%s bodies=%s",
        query,
        [f.body for f in failures],
    )
    return {
        "results": results,
        "partial": True,
        "failed_bodies": [f.body for f in failures],
        "warning": _failure_warning(failures),
    }


async def get_standard(
    identifier: str,
    fetch_full_text: bool = False,
    text_offset: int = 0,
    max_chars: int | None = DEFAULT_MAX_TEXT_CHARS,
    find: str | None = None,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Retrieve a standard by identifier (canonical or fuzzy).

    Resolves fuzzy inputs (such as ``rfc9000`` or ``nist 800-53 rev 5``) to
    their canonical form before fetching. With ``fetch_full_text=True`` and
    docling configured, converts the full text: the operator's library copy
    when there is one, otherwise the download at ``full_text_url``.

    With ``fetch_full_text=True`` the docling conversion takes minutes, so
    such a call returns a job handle to poll with ``get_job_result`` rather
    than the record itself. Without it, and on a cache hit, the record comes
    back directly.

    A conversion that fails still returns the record, with the reason in
    ``full_text_error``; a ``full_text_url``, when present, can be fetched
    by hand. No ``full_text`` and no ``full_text_error`` means none was on
    offer, or docling is not configured. Neither is worth retrying.

    A ``library`` object means the operator's personal library holds this
    standard: its ``citekey`` and whether the document is on the server
    (``file_exists``). When that copy can be converted,
    ``full_text_available`` is true even if ``full_text_url`` is null, and
    ``fetch_full_text=True`` converts it. ``preview: true`` marks a preview,
    which is not the standard's text and is never converted.

    ``not_found`` means the source answered and holds no such standard: stop
    asking about that identifier. A lookup that never got an answer says so
    instead, as ``rate_limited`` (with ``retryable``) or ``upstream_error``
    with the status and what went wrong. Both are worth retrying: the
    standard may well exist.

    Full text is returned in pages of at most 20,000 characters. When
    ``next_offset`` is present, call this tool again with that value as
    ``text_offset``. The cached conversion makes later pages inexpensive.
    Set ``max_chars`` to null only when the client can accept the complete
    document in one response.

    Examples:
        get_standard("RFC 9000")
        get_standard("NIST SP 800-53 Rev. 5")
        get_standard("rfc9000")
        get_standard("WCAG 2.1", fetch_full_text=True)

    Args:
        identifier: Canonical or fuzzy standard identifier. NIST SP and
            NISTIR publications are catalogued per revision, so include it,
            as in ``NIST SP 800-53 Rev. 5``. ``search_standards`` lists the
            published revisions.
        fetch_full_text: If True and docling is configured, convert the
            full text: the library copy, or the PDF/HTML download.
        text_offset: Character offset at which the full-text page starts.
        max_chars: Maximum full-text characters to return, capped at 20,000.
            Pass ``null`` for the complete text.
        find: Word or phrase to look for in the full text, such as a
            quotation to check. The page then starts just before the first
            match at or after ``text_offset``, and ``find_matches`` lists up
            to 20 matches with their ``offset`` and ``end``; pass the last
            one's ``end`` as ``text_offset`` for the rest. Matching ignores
            case, extra spaces and line breaks, quote and dash style, soft
            hyphens, and hyphens and dashes between letters; ``exact`` marks
            a verbatim match.
            ``find_total`` 0 means no match from ``text_offset`` on.

    Returns:
        The ``StandardRecord``, or ``{"error": "not_found"}`` if unresolvable.
        With ``fetch_full_text=True``, either ``full_text`` or
        ``full_text_error`` is present. A standard the personal library
        holds carries ``library`` (``citekey``, ``file_exists``, and
        ``preview: true`` for a preview); for a copy that is not a preview
        and is a readable PDF, ``full_text_available`` is true and the full
        text is converted from that copy, whether or not ``full_text_url``
        is set. With ``find`` and ``full_text``, ``find_total`` counts the
        matches and ``find_matches`` lists up to 20, each with ``field``,
        ``offset``, ``end``, ``exact`` and ``context``.
    """
    require_find(find, "get_standard")
    identifier = identifier.strip()
    canonical, cached, aliased = await _canonical_for_lookup(service, identifier)

    if cached is None:
        cached = await service.cache.get_standard(canonical)
    if cached is not None:
        logger.debug("standard_cache_hit identifier=%s", canonical)
        payload = await _standard_payload(cached, service, fetch_full_text)
        return page_text(
            payload,
            "full_text",
            text_offset=text_offset,
            max_chars=max_chars,
            find=find,
        )

    record, failures = await service.standards.get_with_failures(canonical)
    if record is None:
        # Nothing is cached on this path, so the retry the payload invites is
        # not served a poisoned entry.
        if failures:
            return _upstream_error_payload(failures, identifier)
        return {"error": "not_found", "identifier": identifier}

    await service.cache.set_standard(canonical, record)
    if not aliased:
        await service.cache.set_standard_alias(identifier, canonical)
    payload = await _standard_payload(record, service, fetch_full_text)
    return page_text(
        payload, "full_text", text_offset=text_offset, max_chars=max_chars, find=find
    )


async def _canonical_for_lookup(
    service: Service, identifier: str
) -> tuple[str, StandardRecord | None, bool]:
    """Resolve *identifier* to the key ``get_standard`` reads and caches under.

    The alias cache comes first, then a record stored under the text as
    given, then the local resolver; an identifier none of them knows is used
    as it is.

    Args:
        service: The server's services.
        identifier: The identifier as the caller wrote it, stripped.

    Returns:
        The canonical identifier, the record already found under the text as
        given (or None), and whether an alias for it is already cached.
    """
    cached_canonical = await service.cache.get_standard_alias(identifier)
    if cached_canonical is not None:
        return cached_canonical, None, True
    as_given = await _cached_as_given(service, identifier)
    if as_given is not None:
        return identifier, as_given, False
    resolved = resolve_identifier_local(identifier)
    return (resolved[0] if resolved else identifier), None, False


async def _standard_payload(
    record: StandardRecord,
    service: Service,
    fetch_full_text: bool,
) -> dict[str, Any]:
    """Return *record* as ``get_standard`` answers it, before paging.

    Args:
        record: The standard's record.
        service: The server's services.
        fetch_full_text: Whether to fetch and convert the full text.

    Returns:
        The record, with ``full_text`` or ``full_text_error`` when asked,
        and ``library`` when the personal library holds the standard.
    """
    copies = await LibraryCopies.open(service.library)
    holding = await copies.standard_holding(record)
    if fetch_full_text:
        result = await _full_text(record, service, holding)
    else:
        result = dict(record)
    if holding is not None:
        result = _with_holding(result, holding)
    return result


def _with_holding(result: dict[str, Any], holding: StandardHolding) -> dict[str, Any]:
    """Mark a returned record as held by the operator's library.

    A read-time annotation on the copy being returned: the cached record is
    never changed. ``full_text_available`` turns true only for a copy that
    ``fetch_full_text`` can convert, never for a preview.

    Args:
        result: The record as ``get_standard`` returns it, a fresh dict.
        holding: The library entry the record matched.

    Returns:
        *result* carrying ``library``.
    """
    result["library"] = holding.marker()
    if holding.convertible:
        result["full_text_available"] = True
    return result


async def _full_text(
    record: StandardRecord, service: Service, holding: StandardHolding | None
) -> dict[str, Any]:
    """Attach the full text, from the library copy when there is a usable one.

    Args:
        record: The standard's record.
        service: The server's services.
        holding: The library entry the record matched, or None.

    Returns:
        The record, with ``full_text`` or ``full_text_error`` when either
        source produced one.
    """
    copy = holding.copy() if holding is not None else None
    if copy is None or service.docling is None:
        return await _handle_full_text(record, service)
    md_dir = service.config.cache_dir / "md"
    return await _library_full_text(record, service.docling, md_dir, copy)


async def _library_full_text(
    record: StandardRecord, docling: DoclingClient, md_dir: Path, copy: LibraryCopy
) -> dict[str, Any]:
    """Convert the operator's copy of a standard, instead of downloading it.

    The Markdown is cached under the name ``fetch_and_convert`` and
    ``convert_pdf_to_markdown`` give a library document, made from the
    entry's citekey and the document as it is now, so the three share one
    conversion of an unchanged document and a replaced one is converted
    again. Nothing is written to the full-text table, which is keyed by
    ``full_text_url``.

    Args:
        record: The standard's record.
        docling: The configured docling client.
        md_dir: The cache's Markdown folder.
        copy: The library copy to convert.

    Returns:
        The record, with ``full_text`` or ``full_text_error``.
    """
    await asyncio.to_thread(md_dir.mkdir, parents=True, exist_ok=True)
    stem = await asyncio.to_thread(markdown_stem, copy.entry.citekey, copy.path)
    converted = await _paper_markdown(docling, copy.path, md_dir, stem, False)
    if isinstance(converted, dict):
        return {**record, "full_text_error": converted.get("detail", "")}
    return {**record, "full_text": converted[0].markdown}


# The single source of get_sync_status's model-facing text; see its docstring.
_SYNC_STATUS_DESCRIPTION = (
    "Report the last standards sync run for each standards body. "
    'Returns `{"runs": [...]}`, one row per body with body, upstream_ref, '
    "added, updated, unchanged, withdrawn, removed (records deleted because "
    "the upstream source no longer lists them), errors (non-fatal error "
    "strings from the latest run; empty on success), started_at and "
    "finished_at (Unix seconds). runs is empty when no sync has run yet."
)


async def get_sync_status(
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Report the last sync run for each standards body.

    The model-facing description is ``_SYNC_STATUS_DESCRIPTION``, passed at
    registration: this tool has no model-visible parameters, so FastMCP
    would otherwise ship this whole docstring, section headings included.

    Returns:
        The runs payload ``_SYNC_STATUS_DESCRIPTION`` describes.
    """
    runs = await service.cache.list_sync_runs()
    return {"runs": runs}


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:standards"


def register_standards_tools(mcp: FastMCP, jobs: Jobs) -> None:
    """Register standards tools on *mcp*.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics, used by three of the four tools here.
            ``get_standard`` with ``fetch_full_text=True`` runs a docling
            conversion that takes minutes; ``search_standards`` and
            ``resolve_standard_identifier`` reach each body's catalogue,
            which on a cold cache is downloaded and parsed in full. Only
            ``get_sync_status`` is a plain cache read.
    """
    register_long_running_tool(
        mcp,
        jobs,
        tags={_GROUP},
        annotations={
            "title": "Resolve Standard Identifier",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    )(resolve_standard_identifier)
    register_long_running_tool(
        mcp,
        jobs,
        tags={_GROUP},
        annotations={
            "title": "Search Standards",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(search_standards)
    register_long_running_tool(
        mcp,
        jobs,
        tags={_GROUP},
        annotations={
            "title": "Get Standard",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(get_standard)
    mcp.tool(
        description=_SYNC_STATUS_DESCRIPTION,
        tags={_GROUP},
        annotations={
            "title": "Get Sync Status",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    )(tool_boundary(get_sync_status))


async def _handle_full_text(
    record: StandardRecord,
    service: Service,
) -> dict[str, Any]:
    """Attach the standard's full text, converting it via docling if needed.

    Text converted before is served from its own cache table, keyed by
    ``full_text_url``. A fresh conversion is stored there too, never in the
    standards row: that row is the metadata record every other read returns,
    and a document written into it came back from calls that never asked for
    one (#479).

    If docling is not configured, no full_text_url is present, or the download
    fails, returns the record as-is so the caller can use full_text_url to
    fetch manually.

    Args:
        record: StandardRecord dict.
        service: Domain service with an optional docling client.

    Returns:
        The StandardRecord, with ``full_text`` populated when the conversion
        succeeded. A failure returns the record plus ``full_text_error``
        rather than an error response: ``full_text_url`` is still there for
        the caller to fetch by hand, which is more useful than losing the
        metadata too.
    """
    url = record.get("full_text_url")
    if not record.get("full_text_available") or not url:
        return dict(record)

    cached_text = await service.cache.get_standard_full_text(url)
    if cached_text is not None:
        return {**record, "full_text": cached_text}

    if service.docling is None:
        logger.debug(
            "full_text_requested_but_docling_not_configured id=%s",
            record.get("identifier"),
        )
        return dict(record)

    filename = url.rsplit("/", 1)[-1] or "standard.pdf"

    try:
        content = await service.standards.download(url)
        markdown = await service.docling.convert(content, filename)
    except Exception as exc:
        logger.warning(
            "full_text_conversion_failed id=%s err=%s", record.get("identifier"), exc
        )
        # Mark the failure. Without it this is indistinguishable from "no
        # full text on offer" and from "docling not configured" -- three
        # different situations returning the same record with no full_text.
        return {**record, "full_text_error": str(exc)}

    try:
        await service.cache.set_standard_full_text(url, markdown)
    except Exception as exc:
        # The conversion succeeded and the markdown is in hand; a cache
        # write that fails must not throw it away.
        logger.warning(
            "standard_full_text_cache_write_failed id=%s err=%s",
            record.get("identifier"),
            exc,
        )
    return {**record, "full_text": markdown}
