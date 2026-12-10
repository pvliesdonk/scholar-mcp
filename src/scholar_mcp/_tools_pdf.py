"""PDF download and conversion MCP tools."""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
import os
import re
import socket
import uuid
from contextlib import aclosing
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlparse

import httpx
from fastmcp import Context, FastMCP
from fastmcp.dependencies import CurrentContext, Depends
from fastmcp.exceptions import ToolError
from fastmcp_pvl_core import register_long_running_tool

from ._access_links import build_access_links, parse_access_link_templates
from ._docling_client import Conversion, DoclingClient
from ._library_copies import LibraryCopies, LibraryCopy, entry_fields, markdown_stem
from ._paper_cache import resolve_paper
from ._paper_providers import PAPER_LOOKUP, input_kind
from ._pdf_url_resolver import ResolvedPdf, iter_alternative_pdfs
from ._providers import Request, RouteResult
from ._rate_limiter import S2_RETRY_CONTEXT, RateLimitedError
from ._s2_augmenter import augment_from_s2
from ._s2_client import PAPER_RECORD_FIELDS
from ._s2_jobs import register_s2_tool
from ._server_deps import get_service
from ._text_window import DEFAULT_MAX_TEXT_CHARS, page_text, require_find
from ._url_guard import BlockedDestinationError, get_public
from .domain import Service

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from fastmcp_pvl_core import Jobs, JobsConfig

    from ._library import LibraryEntry
    from ._record_types import PaperRecord

logger = logging.getLogger(__name__)
_PDF_HEADER = b"%PDF-"
_ACCESS_LINKS_NOTE = (
    "This server could not fetch the PDF. access_links lead to the paper "
    "where the user's own licence access may apply: offer them to the user, "
    "or open one yourself if you can browse the web from the user's network."
)


def _pdf_cache_identity(file_stat: os.stat_result) -> tuple[int, int, int, int, int]:
    """Return fields that change when a cache file is replaced or rewritten."""
    return (
        file_stat.st_dev,
        file_stat.st_ino,
        file_stat.st_size,
        file_stat.st_mtime_ns,
        file_stat.st_ctime_ns,
    )


def _cached_pdf_is_valid(path: Path) -> bool:
    """Accept a cache hit only when its file begins with the PDF header."""
    try:
        with path.open("rb") as cached_pdf:
            opened = os.fstat(cached_pdf.fileno())
            has_header = cached_pdf.read(len(_PDF_HEADER)) == _PDF_HEADER
        current = path.stat()
    except FileNotFoundError:
        return False

    return _pdf_cache_identity(opened) == _pdf_cache_identity(current) and has_header


def _pdf_identity(path: Path) -> tuple[int, int, int, int, int] | None:
    """Return *path*'s cache identity, or ``None`` when it does not exist."""
    try:
        return _pdf_cache_identity(path.stat())
    except FileNotFoundError:
        return None


async def _cache_markdown(
    md_path: Path,
    markdown: str,
    pdf_path: Path,
    identity: tuple[int, int, int, int, int] | None,
) -> None:
    """Cache *markdown* unless *pdf_path* changed while it was converted.

    ``create_upload_link(replace=true)`` deletes a paper's PDF and Markdown
    (#546). A conversion already running would otherwise write the old
    document's text afterwards, and it would be served for the right PDF.

    Args:
        md_path: Where the Markdown is cached.
        markdown: The converted text.
        pdf_path: The PDF it was converted from.
        identity: ``_pdf_identity(pdf_path)`` taken before the PDF was read.
    """
    if await asyncio.to_thread(_pdf_identity, pdf_path) != identity:
        logger.info("md_cache_skipped reason=pdf_changed path=%s", pdf_path)
        return
    await asyncio.to_thread(md_path.write_text, markdown, encoding="utf-8")


def _write_pdf_cache(path: Path, content: bytes) -> None:
    """Publish a verified download atomically so readers never see partial bytes."""
    temporary_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary_path.write_bytes(content)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _with_access_links(
    service: Service, paper: PaperRecord, payload: dict[str, Any]
) -> dict[str, Any]:
    """Add the operator's access links to a no-PDF payload, when any apply.

    Args:
        service: Domain service, for the configured link templates.
        paper: The paper whose PDF could not be fetched.
        payload: The error payload to extend.

    Returns:
        ``payload``, with ``access_links`` and a ``note`` when at least one
        configured template could be filled for this paper.
    """
    templates = parse_access_link_templates(service.config.access_links)
    links = build_access_links(paper, templates)
    if links:
        payload["access_links"] = links
        payload["note"] = _ACCESS_LINKS_NOTE
    return payload


def _vlm_extras(docling: DoclingClient, use_vlm: bool) -> dict[str, Any]:
    """Return the ``vlm_skip_reason`` key when docling reports one.

    Spread into a result dict so the key is present only when there is a
    reason, which is the shape callers already expect.

    Args:
        docling: The configured docling client.
        use_vlm: Whether the caller asked for VLM enrichment.

    Returns:
        A single-key mapping, or an empty one when there is nothing to report.
    """
    reason = docling.vlm_skip_reason(use_vlm)
    return {"vlm_skip_reason": reason} if reason else {}


async def _pdf_candidates(
    service: Service, located: _Located, http_client: httpx.AsyncClient
) -> AsyncGenerator[ResolvedPdf, None]:
    """Yield a paper's PDF URLs in trial order, each URL once.

    The open-access URL of the source that served the record comes first,
    then the alternative sources. Alternatives are resolved lazily, so a
    working first URL costs no Unpaywall lookup.

    Args:
        service: Domain service, for the Unpaywall contact email.
        located: The resolved paper record and the source that served it.
        http_client: Client shared with the downloads, for Unpaywall.

    Yields:
        Each distinct candidate URL with its source.
    """
    seen: set[str] = set()
    paper = located.paper
    oa_url: str | None = (paper.get("openAccessPdf") or {}).get("url")
    if oa_url:
        seen.add(oa_url)
        yield ResolvedPdf(url=oa_url, source=f"{located.source}_oa")
    async for alt in iter_alternative_pdfs(
        paper, contact_email=service.config.contact_email, http_client=http_client
    ):
        if alt.url not in seen:
            seen.add(alt.url)
            yield alt


async def _get(
    client: httpx.AsyncClient, url: str, *, allow_private: bool
) -> httpx.Response:
    """GET ``url``, following redirects, through the public-destination guard.

    Args:
        client: The HTTP client to download with.
        url: The URL to fetch.
        allow_private: The operator's ``pdf_fetch_allow_private`` setting;
            when true, any destination is fetched without the check.

    Returns:
        The final response, whatever its status.

    Raises:
        BlockedDestinationError: The URL or a redirect hop resolves to a
            non-public address.
        httpx.HTTPError: The request failed.
        socket.gaierror: A host does not resolve.
    """
    if allow_private:
        return await client.get(url, follow_redirects=True)
    return await get_public(client, url)


async def _download_pdf(
    client: httpx.AsyncClient, candidate: ResolvedPdf, *, allow_private: bool
) -> bytes | dict[str, Any]:
    """Download one candidate and check that it is a PDF.

    Candidate URLs come from upstream metadata, so a candidate that resolves
    to a non-public address is refused like a caller-chosen URL (#573), and
    the next candidate is tried.

    Args:
        client: The HTTP client to download with.
        candidate: The URL to fetch and the source it came from.
        allow_private: The operator's ``pdf_fetch_allow_private`` setting.

    Returns:
        The PDF bytes, or an attempt record naming the source, the URL and
        why it yielded no PDF (``download_failed`` or ``not_pdf``).
    """
    attempt: dict[str, Any] = {"source": candidate.source, "url": candidate.url}
    try:
        r = await _get(client, candidate.url, allow_private=allow_private)
        r.raise_for_status()
    except BlockedDestinationError as exc:
        logger.info(
            "pdf_candidate_blocked source=%s url=%s target=%s address=%s",
            candidate.source,
            candidate.url,
            exc.url,
            exc.address,
        )
        return {
            **attempt,
            "error": "download_failed",
            "detail": (
                f"Refused: '{exc.url}' does not point to a public internet "
                "address, and this server downloads only from public hosts."
            ),
        }
    except (httpx.HTTPError, socket.gaierror) as exc:
        return {**attempt, "error": "download_failed", "detail": str(exc)}
    if not r.content.startswith(_PDF_HEADER):
        return {
            **attempt,
            "error": "not_pdf",
            "detail": "Downloaded content does not begin with the PDF header %PDF-.",
        }
    return r.content


def _stem_of(identifier: str) -> str:
    """Return *identifier* as a file stem: every ``/`` becomes ``_``."""
    return identifier.replace("/", "_")


@dataclass(frozen=True)
class _Located:
    """A resolved paper record and the source that served it.

    Attributes:
        paper: The record.
        source: ``s2`` or ``openalex``.
    """

    paper: PaperRecord
    source: str


async def paper_pdf_stems(
    service: Service, paper: PaperRecord, identifier: str
) -> list[str]:
    """Return the stems a paper's PDF may be cached under, the one to store first.

    One paper keeps one file whichever source served its record. An S2
    record names the file by ``paperId``; a record without one (an
    OpenAlex record, #943) looks the ``paperId`` up in the alias table,
    which keeps every identifier S2 has resolved, and names the file by
    it when known. Otherwise the file is named by the record's DOI,
    lower-cased, else its arXiv id, else the caller's identifier. Every
    one of these is probed, so a file stored under another of them is
    found too.

    Args:
        service: Domain service, for the alias cache.
        paper: The resolved record.
        identifier: The caller's identifier.

    Returns:
        The candidate stems, without repeats; the first is where a new file
        is stored.
    """
    external = paper.get("externalIds") or {}
    doi = str(external.get("DOI") or "").lower()
    arxiv = str(external.get("ArXiv") or "")
    named = [f"DOI:{doi}" if doi else "", f"ARXIV:{arxiv}" if arxiv else ""]
    paper_ids = [paper.get("paperId")]
    for raw in (identifier, *named):
        if raw:
            paper_ids.append(await service.cache.get_alias(raw))
    stems = [*paper_ids, *(_stem_of(raw) for raw in (*named, identifier))]
    return list(dict.fromkeys(stem for stem in stems if stem))


@dataclass(frozen=True)
class _PaperPdf:
    """A paper's PDF on disk, where it came from and what describes it.

    Attributes:
        path: The PDF: a cache file, or the library document itself.
        source: ``cache``, ``library`` or the download source.
        paper: The Semantic Scholar record, or ``None`` when the library
            answered without one.
        entry: The library entry when ``source`` is ``library``.
    """

    path: Path
    source: str
    paper: PaperRecord | None = None
    entry: LibraryEntry | None = None

    def library_fields(self) -> dict[str, Any]:
        """Return the result keys that identify a library copy.

        Returns:
            Empty unless the PDF is a library copy; then its ``citekey``,
            and the entry's own fields under ``library_entry`` when there is
            no Semantic Scholar record to describe the paper.
        """
        if self.entry is None:
            return {}
        if self.paper is not None:
            return {"citekey": self.entry.citekey}
        return {
            "citekey": self.entry.citekey,
            "library_entry": entry_fields(self.entry),
        }

    def markdown_stem(self) -> str:
        """Return the file stem this PDF's Markdown is cached under.

        A library copy is statted (:func:`markdown_stem`), so async callers
        run this through :func:`asyncio.to_thread`.

        Returns:
            The PDF's own stem (the paper id) for a cache or downloaded
            PDF; for a library copy, a name derived from its citekey and
            the document as it is now.
        """
        if self.entry is None:
            return self.path.stem
        return markdown_stem(self.entry.citekey, self.path)

    def description(self) -> dict[str, Any]:
        """Return the result keys that say which paper this is.

        Returns:
            ``metadata`` (the Semantic Scholar record) when there is one,
            plus :meth:`library_fields`.
        """
        metadata = {} if self.paper is None else {"metadata": self.paper}
        return {**metadata, **self.library_fields()}


@dataclass(frozen=True)
class _NoPdf:
    """Why a paper's PDF could not be had.

    Attributes:
        paper: The Semantic Scholar record, or ``None`` when the paper did
            not resolve.
        payload: The error mapping for the caller.
    """

    paper: PaperRecord | None
    payload: dict[str, Any]


def _library_keys(paper: PaperRecord, identifier: str) -> list[str]:
    """Return the identifiers a resolved paper is looked up by in the library.

    Args:
        paper: The resolved Semantic Scholar record.
        identifier: The caller's identifier.

    Returns:
        The caller's identifier, then the record's DOI and arXiv identifier
        where it has them.
    """
    external = paper.get("externalIds") or {}
    keys = [identifier, external.get("DOI"), external.get("ArXiv")]
    return [key for key in keys if key]


async def _ensure_paper_pdf(
    service: Service, located: _Located, identifier: str, library: LibraryCopies
) -> _PaperPdf | dict[str, Any]:
    """Find a resolved paper's PDF and make sure the file is on disk.

    Looks in the cache, then the personal library, then downloads: the
    open-access URL of the source that served the record, then each
    alternative source, stopping
    at the first response that is a PDF.

    Args:
        service: Domain service, for the cache directory and contact email.
        located: The resolved paper record and the source that served it.
        identifier: The caller's identifier, used to name the file
            (:func:`paper_pdf_stems`) and to look the paper up in the
            library.
        library: This call's view of the personal library.

    Returns:
        The PDF, or an error mapping when no URL resolved or no candidate
        yielded a PDF. A PDF already in the cache reports source ``"cache"``;
        it is checked before any source is resolved, so a closed-access paper
        whose PDF was uploaded (#546) is found too. A library copy reports
        source ``"library"`` and is the operator's file, read in place. A
        failure after one or more downloads reports the last source tried in
        ``error`` and ``pdf_source``, and every source in ``attempts``.
    """
    paper = located.paper
    pdf_dir = service.config.cache_dir / "pdfs"
    paths = [
        pdf_dir / f"{stem}.pdf"
        for stem in await paper_pdf_stems(service, paper, identifier)
    ]
    for cached in paths:
        if await asyncio.to_thread(_cached_pdf_is_valid, cached):
            logger.info("pdf_already_exists path=%s", cached)
            return _PaperPdf(cached, "cache", paper)
    path = paths[0]
    copy = await library.find(_library_keys(paper, identifier))
    if copy is not None:
        logger.info(
            "pdf_from_library citekey=%s path=%s", copy.entry.citekey, copy.path
        )
        return _PaperPdf(copy.path, "library", paper, copy.entry)
    attempts: list[dict[str, Any]] = []
    async with (
        httpx.AsyncClient(timeout=120.0) as client,
        aclosing(_pdf_candidates(service, located, client)) as candidates,
    ):
        async for candidate in candidates:
            outcome = await _download_pdf(
                client,
                candidate,
                allow_private=service.config.pdf_fetch_allow_private,
            )
            if isinstance(outcome, bytes):
                pdf_dir.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(_write_pdf_cache, path, outcome)
                logger.info(
                    "pdf_downloaded path=%s bytes=%d source=%s attempts=%d",
                    path,
                    len(outcome),
                    candidate.source,
                    len(attempts) + 1,
                )
                return _PaperPdf(path, candidate.source, paper)
            attempts.append(outcome)
    return _with_access_links(service, paper, _no_pdf_payload(paper, attempts))


# How long a call that already holds the library copy lets the Semantic
# Scholar record lookup run before answering without the record.
_LIBRARY_RECORD_TIMEOUT_S = 5.0


async def _throttled(identifier: str) -> PaperRecord:
    """Stand in for the Semantic Scholar lookup while a cooldown is running.

    Raises:
        RateLimitedError: Always: the shared limiter is holding requests.
    """
    raise RateLimitedError


async def _bounded_record(service: Service, identifier: str) -> PaperRecord:
    """Resolve *identifier* through the paper cache and one bounded S2 request.

    No request is made while the shared limiter is cooling down after a
    throttle. Otherwise Semantic Scholar is asked once, a 429 is not retried,
    and the whole lookup is cut off after ``_LIBRARY_RECORD_TIMEOUT_S``. The
    lookup runs without the tool's S2 retry context, so a wait for the
    limiter is never reported as throttling, which would turn the call into
    a background job.

    Args:
        service: Domain service, for the paper cache and S2 client.
        identifier: The caller's identifier.

    Returns:
        The Semantic Scholar record.

    Raises:
        RateLimitedError: Semantic Scholar is throttling.
        httpx.HTTPError: The request failed or returned an error status.
        ValueError: The response was not JSON.
        TimeoutError: The lookup did not finish within the bound.
    """
    fetch = (
        _throttled
        if service.s2.limiter.cooling_down()
        else partial(service.s2.get_paper, retry=False)
    )
    context = contextvars.copy_context()
    context.run(S2_RETRY_CONTEXT.set, None)
    task = asyncio.create_task(
        resolve_paper(service.cache, fetch, identifier), context=context
    )
    return await asyncio.wait_for(task, _LIBRARY_RECORD_TIMEOUT_S)


async def _library_answer(
    service: Service, identifier: str, copy: LibraryCopy
) -> PaperRecord | _PaperPdf:
    """Resolve a paper the library holds, answering from the library on failure.

    The record lookup is bounded (:func:`_bounded_record`), so the library
    copy answers within seconds even when Semantic Scholar does not know the
    identifier, is throttling, answers with something that is not a record
    or cannot be reached.

    Args:
        service: Domain service, for the paper cache and S2 client.
        identifier: The caller's identifier.
        copy: The library copy the identifier matched.

    Returns:
        The Semantic Scholar record, or the library copy without one.
    """
    try:
        return await _bounded_record(service, identifier)
    except (RateLimitedError, httpx.HTTPError, ValueError, TimeoutError) as exc:
        reason = _unresolved_reason(exc)
        # A 404 is an answer; anything else means S2 is degraded, which the
        # operator sees at WARNING apart from the library answer itself.
        if reason != "not_found":
            logger.warning(
                "library_record_lookup_failed citekey=%s reason=%s",
                copy.entry.citekey,
                reason,
            )
        logger.info(
            "pdf_from_library_without_record citekey=%s path=%s reason=%s",
            copy.entry.citekey,
            copy.path,
            reason,
        )
        return _PaperPdf(copy.path, "library", None, copy.entry)


def _unresolved_reason(exc: Exception) -> str:
    """Name why Semantic Scholar gave no record, for the log.

    Args:
        exc: What the one-shot lookup raised.

    Returns:
        ``not_found`` for a 404, ``throttled`` for a 429 or a running
        cooldown, ``timeout`` past the bound, ``http_<status>`` for another
        error status, else the exception's class name.
    """
    if isinstance(exc, RateLimitedError):
        return "throttled"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return "not_found" if status == 404 else f"http_{status}"
    return type(exc).__name__


async def lookup_paper(service: Service, identifier: str) -> RouteResult:
    """Resolve *identifier* along the ``paper.lookup`` route for its PDF.

    A record another source served is filled in from S2 as ``get_paper``
    fills it (#948), so its ``paperId`` names a PDF stored under S2's id
    (#977). That is skipped while S2 is held, and never waits on S2. A
    record's ``paperId`` is recorded as its DOI's alias, so a PDF stored
    under it is found by DOI while S2 is held later.

    Args:
        service: Domain service.
        identifier: The caller's identifier.

    Returns:
        How the route ended, its record filled in where S2 could.
    """
    request = Request(identifier, input_kind(identifier), PAPER_RECORD_FIELDS)
    result = await service.registry.ask(PAPER_LOOKUP, request)
    await augment_from_s2([result], PAPER_RECORD_FIELDS, service)
    if result.answered is not None:
        await _remember_s2_name(service, result.answered.record)
    return result


async def _remember_s2_name(service: Service, record: dict[str, Any]) -> None:
    """Record the record's ``paperId`` as its DOI's alias, when it has both."""
    paper_id = record.get("paperId")
    doi = (record.get("externalIds") or {}).get("DOI")
    if paper_id and doi:
        await service.cache.set_alias(f"DOI:{str(doi).lower()}", str(paper_id))


async def _locate_paper_pdf(service: Service, identifier: str) -> _PaperPdf | _NoPdf:
    """Resolve a paper and find its PDF; shared by both paper fetch tools.

    The personal library is looked up by the caller's identifier before
    Semantic Scholar is asked. A match is served from the library unless the
    paper's PDF is already in the cache, and serves even when Semantic
    Scholar cannot resolve the identifier. Without a match, the paper is
    resolved along the ``paper.lookup`` route, so OpenAlex answers while
    S2 is held (#943), and the library is looked up again by the record's
    DOI and arXiv identifier.

    Args:
        service: Domain service.
        identifier: The caller's identifier.

    Returns:
        The PDF, or why there is none.
    """
    library = await LibraryCopies.open(service.library)
    held = await library.find([identifier])
    if held is not None:
        resolved = await _library_answer(service, identifier, held)
        if isinstance(resolved, _PaperPdf):
            return resolved
        located = _Located(resolved, "s2")
    else:
        result = await lookup_paper(service, identifier)
        if result.answered is None:
            return _NoPdf(None, result.error_payload(identifier))
        record = cast("PaperRecord", result.answered.record)
        located = _Located(record, result.answered.provider)
    fetched = await _ensure_paper_pdf(service, located, identifier, library)
    if isinstance(fetched, _PaperPdf):
        return fetched
    return _NoPdf(located.paper, fetched)


def _no_pdf_payload(
    paper: PaperRecord, attempts: list[dict[str, Any]]
) -> dict[str, Any]:
    """Build the error mapping for a paper whose PDF could not be obtained.

    Args:
        paper: The resolved Semantic Scholar paper record.
        attempts: One record per candidate tried, in order; empty when no
            candidate URL was known.

    Returns:
        ``no_oa_pdf`` when nothing was tried; otherwise the last attempt's
        ``error``, ``detail`` and ``pdf_source``, plus every attempt.
    """
    if not attempts:
        return {
            "error": "no_oa_pdf",
            "paper_id": paper.get("paperId"),
            "title": paper.get("title"),
        }
    last = attempts[-1]
    return {
        "error": last["error"],
        "detail": last["detail"],
        "pdf_source": last["source"],
        "attempts": attempts,
    }


async def fetch_paper_pdf(
    identifier: str,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Download the PDF of a paper.

    Looks first in this server's cache and in the operator's personal
    library, then tries the open-access URL of the record Semantic Scholar
    or OpenAlex returned; OpenAlex resolves a DOI, arXiv ID, PMID or PMCID
    while Semantic Scholar is throttled or lacks the paper. When that URL is
    missing, fails or serves something other than a PDF, it tries
    alternative sources, one after another: ArXiv (from ``externalIds``), PubMed
    Central, and Unpaywall (by DOI, requires ``SCHOLAR_MCP_CONTACT_EMAIL``).
    A failure lists every source tried under ``attempts``.

    A library copy is the operator's own file, returned in place with
    source ``library`` and the entry's ``citekey``; when Semantic Scholar
    has no record of the paper, ``library_entry`` carries the entry's own
    title, authors and identifiers.

    A PDF already in the cache or the library needs no download; a fresh
    download usually takes 10-30 seconds and may be returned as a
    background job handle instead.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: Paper identifier (DOI, S2 ID, ARXIV:, etc.).

    Returns:
        ``{"path": "...", "source": "..."}`` on success, or a
        structured error dict. The ``source`` field indicates where the
        PDF was obtained (``cache``, ``library``, ``s2_oa``, ``openalex_oa``, ``arxiv``,
        ``pmc``, ``unpaywall``). A library copy adds ``citekey``, and
        ``library_entry`` (the entry's citation key, entry type, title, authors,
        year and identifiers) when Semantic Scholar did not resolve the
        identifier or could not be reached.
    """
    located = await _locate_paper_pdf(service, identifier)
    if isinstance(located, _NoPdf):
        return located.payload
    return {
        "path": str(located.path),
        "source": located.source,
        **located.library_fields(),
    }


def _resolved(path: Path) -> Path:
    """Return *path* resolved, or made absolute when it cannot be resolved.

    Args:
        path: A local path from the caller.

    Returns:
        The path in the form the personal library stores document paths.
    """
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        # A symlink loop or an unsearchable folder: the library keeps such a
        # path as written, made absolute, so compare it that way too.
        return path.absolute()


async def _local_markdown_stem(service: Service, path: Path) -> str:
    """Return the Markdown cache stem for a local PDF.

    A personal-library document is keyed by its entry's citekey and the
    entry's document as it is now, as ``fetch_and_convert`` keys it, so two
    library documents that share a file name, or one named like a cached
    paper id, never share a conversion (#789), and a document replaced
    under the same citekey is converted again. The key is derived from the
    resolved path, the entry's ``file_path``, not the spelling the caller
    passed, so every form of the path shares one conversion. Any other PDF
    keeps its file stem.

    Args:
        service: The domain service, for its personal library.
        path: The PDF the caller named.

    Returns:
        ``markdown_stem(citekey, file_path)`` for a library document, else
        the file stem.
    """
    if service.library is None:
        return path.stem
    library = await LibraryCopies.open(service.library)
    resolved = await asyncio.to_thread(_resolved, path)
    entry = library.entry_at(resolved)
    if entry is None:
        return path.stem
    # entry_at matched the resolved path, so it is the entry's file_path.
    return await asyncio.to_thread(markdown_stem, entry.citekey, resolved)


async def convert_pdf_to_markdown(
    file_path: str,
    use_vlm: bool = False,
    text_offset: int = 0,
    max_chars: int | None = DEFAULT_MAX_TEXT_CHARS,
    find: str | None = None,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Convert a local PDF to Markdown using docling-serve.

    Works on any local PDF, including manually placed paywalled papers.
    Returns an error if the server does not have PDF conversion configured.

    Conversion typically takes 1-5 minutes depending on page count, so
    expect a background job handle rather than an inline result; a
    previously converted file is served from cache immediately.

    Tip: start with ``use_vlm=false`` (the default). Standard conversion
    handles most papers well. Only retry with ``use_vlm=true`` when the
    result has garbled formulas or missing figure descriptions.

    VLM and standard results are cached separately (``<stem>.md`` vs
    ``<stem>_vlm.md``). When VLM is requested but does not run, because it
    is not configured or every enrichment came back empty, the result is a
    standard conversion with ``vlm_used`` false and a ``vlm_skip_reason``,
    and a later ``use_vlm=true`` call tries the enrichment again.

    Markdown is returned in pages of at most 20,000 characters. When
    ``next_offset`` is present, call this tool again with that value as
    ``text_offset``; the cached conversion makes later pages inexpensive.
    Set ``max_chars`` to null only when the client can accept the complete
    document in one response.

    Args:
        file_path: Absolute path to the local PDF file.
        use_vlm: Use VLM enrichment for formulas and figures.
            Falls back to standard conversion when VLM does not run
            and reports why in ``vlm_skip_reason``.
        text_offset: Character offset at which the Markdown page starts.
        max_chars: Maximum Markdown characters to return, capped at 20,000.
            Pass ``null`` for the complete text.
        find: Word or phrase to look for in the Markdown, such as a
            quotation to check. The page then starts just before the first
            match at or after ``text_offset``, and ``find_matches`` lists up
            to 20 matches with their ``offset`` and ``end``; pass the last
            one's ``end`` as ``text_offset`` for the rest. Matching ignores
            case, extra spaces and line breaks, quote and dash style, soft
            hyphens, and hyphens and dashes between letters; ``exact`` marks
            a verbatim match.
            ``find_total`` 0 means no match from ``text_offset`` on.

    Returns:
        ``{"markdown": "...", "path": "...", "vlm_used": bool}``.
        With ``find``, ``find_total`` counts the matches and
        ``find_matches`` lists up to 20, each with ``field``, ``offset``,
        ``end``, ``exact`` and ``context``.
    """
    require_find(find, "convert_pdf_to_markdown")
    docling = service.docling
    if docling is None:
        return {"error": "docling_not_configured"}

    path = Path(file_path)
    if not path.exists():
        return {"error": "file_not_found", "path": file_path}

    # VLM and standard conversions use separate cache files.
    md_dir = service.config.cache_dir / "md"
    vlm_suffix = "_vlm" if use_vlm and docling.vlm_available else ""
    stem = await _local_markdown_stem(service, path)
    md_path = md_dir / f"{stem}{vlm_suffix}.md"
    if md_path.exists():
        cached = await asyncio.to_thread(md_path.read_text, encoding="utf-8")
        return page_text(
            {
                "markdown": cached,
                "path": str(md_path),
                "vlm_used": bool(vlm_suffix),
                **_vlm_extras(docling, use_vlm),
            },
            "markdown",
            text_offset=text_offset,
            max_chars=max_chars,
            find=find,
        )

    identity = await asyncio.to_thread(_pdf_identity, path)
    pdf_bytes = await asyncio.to_thread(path.read_bytes)
    try:
        outcome = await docling.convert_outcome(pdf_bytes, path.name, use_vlm=use_vlm)
    except Exception as exc:
        logger.exception("docling_convert_failed path=%s", file_path)
        return {"error": "docling_error", "detail": str(exc)}

    md_dir.mkdir(parents=True, exist_ok=True)
    md_path = md_dir / outcome.md_name(stem)
    await _cache_markdown(md_path, outcome.markdown, path, identity)
    return page_text(
        {
            "markdown": outcome.markdown,
            "path": str(md_path),
            **outcome.report(),
        },
        "markdown",
        text_offset=text_offset,
        max_chars=max_chars,
        find=find,
    )


async def _upload_hint(
    ctx: Context, service: Service, identifier: str
) -> dict[str, str]:
    """Point a failed fetch at create_upload_link, when this server offers it.

    The tool is registered only on an HTTP deployment with a public URL, and
    an operator can hide it; ``get_tool`` returns ``None`` for a hidden tool,
    so the hint never names a tool the model cannot call.
    """
    from ._tools_upload import UPLOAD_TOOL  # imports this module

    # The tool refuses without docling, so naming it then is a dead end.
    if service.docling is None or await ctx.fastmcp.get_tool(UPLOAD_TOOL) is None:
        return {}
    return {
        "upload": (
            f"If the user can download this PDF, call {UPLOAD_TOOL} with "
            f"identifier '{identifier}', send the file to the returned url, "
            "then call fetch_and_convert again."
        )
    }


async def _paper_markdown(
    docling: DoclingClient, pdf_path: Path, md_dir: Path, stem: str, use_vlm: bool
) -> tuple[Conversion, Path] | dict[str, Any]:
    """Return a paper PDF's Markdown, from the Markdown cache or by converting.

    A conversion is cached under the name its outcome gives, so one whose
    VLM enrichment failed never becomes the cached ``_vlm.md`` (#604).

    Args:
        docling: The configured docling client.
        pdf_path: The PDF to convert.
        md_dir: The Markdown cache directory.
        stem: The paper's cache stem.
        use_vlm: Whether the caller asked for VLM enrichment.

    Returns:
        The conversion and its cache path, or a ``conversion_failed`` error
        mapping.
    """
    vlm_used = use_vlm and docling.vlm_available
    md_path = md_dir / f"{stem}{'_vlm' if vlm_used else ''}.md"
    if md_path.exists():
        logger.debug("md_cache_hit path=%s", md_path)
        markdown = await asyncio.to_thread(md_path.read_text, encoding="utf-8")
        reason = docling.vlm_skip_reason(use_vlm)
        return Conversion(markdown, vlm_used, reason), md_path
    try:
        identity = await asyncio.to_thread(_pdf_identity, pdf_path)
        pdf_bytes = await asyncio.to_thread(pdf_path.read_bytes)
        outcome = await docling.convert_outcome(
            pdf_bytes, pdf_path.name, use_vlm=use_vlm
        )
    except Exception as exc:
        logger.exception("docling_convert_failed path=%s", pdf_path)
        return {"error": "conversion_failed", "detail": str(exc)}
    md_path = md_dir / outcome.md_name(stem)
    await _cache_markdown(md_path, outcome.markdown, pdf_path, identity)
    return outcome, md_path


async def fetch_and_convert(
    identifier: str,
    use_vlm: bool = False,
    text_offset: int = 0,
    max_chars: int | None = DEFAULT_MAX_TEXT_CHARS,
    find: str | None = None,
    service: Service = Depends(get_service),
    ctx: Context = CurrentContext(),
) -> dict[str, Any]:
    """Resolve a paper, download its PDF, and convert to Markdown.

    Looks first in this server's cache and in the operator's personal
    library, then tries the open-access URL of the record Semantic Scholar
    or OpenAlex returned (OpenAlex resolves a DOI, arXiv ID, PMID or PMCID
    while Semantic Scholar is throttled or lacks the paper), then
    alternative sources (ArXiv, PubMed Central, Unpaywall) until one serves
    a PDF; a failure lists every source tried under ``attempts``. Each stage
    fails gracefully: metadata is always returned if the paper resolves,
    even if PDF download or conversion fails.

    A library copy is reported as ``pdf_source`` ``library`` with the
    entry's ``citekey``; when Semantic Scholar has no record of the paper,
    ``library_entry`` carries the entry's own title, authors and
    identifiers in place of ``metadata``.

    The full pipeline typically takes 1-5 minutes, so expect a
    background job handle rather than an inline result.

    Tip: start with ``use_vlm=false`` (the default). Standard conversion
    handles most papers well. Only retry with ``use_vlm=true`` when the
    result has garbled formulas or missing figure descriptions.

    VLM and standard results are cached separately (``<name>.md`` vs
    ``<name>_vlm.md``). When VLM is requested but does not run, because it
    is not configured or every enrichment came back empty, the result is a
    standard conversion with ``vlm_used`` false and a ``vlm_skip_reason``,
    and a later ``use_vlm=true`` call tries the enrichment again.

    Markdown is returned in pages of at most 20,000 characters. When
    ``next_offset`` is present, call this tool again with that value as
    ``text_offset``; the cached conversion makes later pages inexpensive.
    Set ``max_chars`` to null only when the client can accept the complete
    document in one response.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        identifier: Paper identifier (DOI, S2 ID, ARXIV:, etc.).
        use_vlm: Use VLM enrichment for formula/figure extraction.
            Falls back to standard conversion when VLM does not run
            and reports why in ``vlm_skip_reason``.
        text_offset: Character offset at which the Markdown page starts.
        max_chars: Maximum Markdown characters to return, capped at 20,000.
            Pass ``null`` for the complete text.
        find: Word or phrase to look for in the Markdown, such as a
            quotation to check. The page then starts just before the first
            match at or after ``text_offset``, and ``find_matches`` lists up
            to 20 matches with their ``offset`` and ``end``; pass the last
            one's ``end`` as ``text_offset`` for the rest. Matching ignores
            case, extra spaces and line breaks, quote and dash style, soft
            hyphens, and hyphens and dashes between letters; ``exact`` marks
            a verbatim match.
            ``find_total`` 0 means no match from ``text_offset`` on.

    Returns:
        ``metadata`` and ``markdown`` on full success, or ``metadata``
        plus an ``error`` key if a stage fails. ``pdf_source`` names where
        the PDF came from (``cache``, ``library``, ``s2_oa``, ``openalex_oa``, ``arxiv``,
        ``pmc``, ``unpaywall``). A library copy adds ``citekey``; when
        Semantic Scholar did not resolve the identifier or could not be
        reached, ``library_entry`` (the entry's citation key, entry type, title,
        authors, year and identifiers) takes the place of ``metadata``.
        With ``find``, ``find_total`` counts the matches and
        ``find_matches`` lists up to 20, each with ``field``, ``offset``,
        ``end``, ``exact`` and ``context``.
    """
    require_find(find, "fetch_and_convert")
    located = await _locate_paper_pdf(service, identifier)
    if isinstance(located, _NoPdf):
        if located.paper is None:
            return located.payload
        return {
            "metadata": located.paper,
            **located.payload,
            **await _upload_hint(ctx, service, identifier),
        }
    described = {**located.description(), "pdf_path": str(located.path)}

    docling = service.docling
    if docling is None:
        return {**described, "error": "docling_not_configured"}

    md_dir = service.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    stem = await asyncio.to_thread(located.markdown_stem)
    converted = await _paper_markdown(docling, located.path, md_dir, stem, use_vlm)
    if isinstance(converted, dict):
        return {**described, **converted}
    outcome, md_path = converted

    return page_text(
        {
            **described,
            "markdown": outcome.markdown,
            "md_path": str(md_path),
            "pdf_source": located.source,
            **outcome.report(),
        },
        "markdown",
        text_offset=text_offset,
        max_chars=max_chars,
        find=find,
    )


async def _get_caller_url(url: str, *, allow_private: bool) -> httpx.Response:
    """Download a caller-chosen URL, refusing non-public destinations.

    Args:
        url: The URL the caller passed to ``fetch_pdf_by_url``.
        allow_private: The operator's ``pdf_fetch_allow_private`` setting;
            when true, any destination is fetched, as before #514.

    Returns:
        The final response, with a success status.

    Raises:
        ToolError: The URL or a redirect hop resolves to a non-public
            address (outcome 2: the caller must pass another URL).
        httpx.HTTPError: The download failed or returned an error status.
        socket.gaierror: A host does not resolve.
    """
    async with httpx.AsyncClient(timeout=120.0) as client:
        try:
            r = await _get(client, url, allow_private=allow_private)
        except BlockedDestinationError as exc:
            logger.info(
                "pdf_by_url_blocked url=%s target=%s address=%s",
                url,
                exc.url,
                exc.address,
            )
            hop = "" if exc.url == url else f" redirects to '{exc.url}', which"
            raise ToolError(
                f"url '{url}'{hop} does not point to a public internet "
                "address, and this server downloads only from public "
                "hosts. Pass fetch_pdf_by_url a publicly reachable url "
                "for the PDF instead.",
                log_level=logging.INFO,
            ) from None
        r.raise_for_status()
    return r


async def fetch_pdf_by_url(
    url: str,
    filename: str | None = None,
    use_vlm: bool = False,
    text_offset: int = 0,
    max_chars: int | None = DEFAULT_MAX_TEXT_CHARS,
    find: str | None = None,
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Download a PDF from a URL and optionally convert to Markdown.

    Use this when you have found an alternative PDF link (such as one
    on an author's homepage, a preprint server, or an institutional repository)
    that is not listed in Semantic Scholar's openAccessPdf field.

    The PDF is saved locally and, if docling-serve is configured,
    converted to Markdown automatically. Conversion typically takes 1-5
    minutes and is returned as a background job handle. An already
    downloaded and converted URL answers immediately.

    Markdown is returned in pages of at most 20,000 characters. When
    ``next_offset`` is present, call this tool again with that value as
    ``text_offset``; the cached conversion makes later pages inexpensive.
    Set ``max_chars`` to null only when the client can accept the complete
    document in one response.

    Args:
        url: Direct URL to a PDF file.
        filename: Optional filename stem for caching (such as
            ``"smith2024_attention"``). Derived from the URL if omitted.
        use_vlm: Use VLM enrichment for formulas and figures.
        text_offset: Character offset at which the Markdown page starts.
        max_chars: Maximum Markdown characters to return, capped at 20,000.
            Pass ``null`` for the complete text.
        find: Word or phrase to look for in the Markdown, such as a
            quotation to check. The page then starts just before the first
            match at or after ``text_offset``, and ``find_matches`` lists up
            to 20 matches with their ``offset`` and ``end``; pass the last
            one's ``end`` as ``text_offset`` for the rest. Matching ignores
            case, extra spaces and line breaks, quote and dash style, soft
            hyphens, and hyphens and dashes between letters; ``exact`` marks
            a verbatim match.
            ``find_total`` 0 means no match from ``text_offset`` on.

    Returns:
        ``pdf_path`` and optionally ``markdown`` / ``md_path``.
        With ``find``, ``find_total`` counts the matches and
        ``find_matches`` lists up to 20, each with ``field``, ``offset``,
        ``end``, ``exact`` and ``context``.
    """
    require_find(find, "fetch_pdf_by_url")
    # Intercept authenticated service URLs that need special handling
    netloc = urlparse(url).netloc
    if netloc == "ops.epo.org" or netloc.endswith(".ops.epo.org"):
        return {
            "error": "use_fetch_patent_pdf",
            "detail": (
                "EPO OPS URLs require authenticated access. "
                "Use the fetch_patent_pdf tool instead, passing the patent number "
                "(e.g. fetch_patent_pdf('EP3491801B1'))."
            ),
        }

    # Derive a safe filename stem.  When no explicit filename is
    # given, incorporate a short URL hash to avoid collisions when
    # different URLs share the same path component.
    if filename:
        stem = re.sub(r"[^\w\-]", "_", filename)
    else:
        path_part = urlparse(url).path.rsplit("/", 1)[-1]
        base = re.sub(r"[^\w\-]", "_", Path(path_part).stem or "download")
        stem = f"{base}_{hashlib.sha256(url.encode()).hexdigest()[:8]}"

    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = pdf_dir / f"{stem}.pdf"

    if not await asyncio.to_thread(_cached_pdf_is_valid, pdf_path):
        try:
            r = await _get_caller_url(
                url, allow_private=service.config.pdf_fetch_allow_private
            )
        except (httpx.HTTPError, socket.gaierror) as exc:
            return {"error": "download_failed", "detail": str(exc)}
        if not r.content.startswith(_PDF_HEADER):
            return {
                "error": "not_pdf",
                "detail": "Downloaded content does not begin with the PDF header %PDF-.",
            }
        await asyncio.to_thread(_write_pdf_cache, pdf_path, r.content)
        logger.info("pdf_by_url_downloaded path=%s bytes=%d", pdf_path, len(r.content))
    else:
        logger.info("pdf_by_url_cached path=%s", pdf_path)

    docling = service.docling
    if docling is None:
        return {"pdf_path": str(pdf_path)}

    md_dir = service.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)

    converted = await _paper_markdown(docling, pdf_path, md_dir, stem, use_vlm)
    if isinstance(converted, dict):
        return {"pdf_path": str(pdf_path), **converted}
    outcome, md_path = converted

    return page_text(
        {
            "pdf_path": str(pdf_path),
            "markdown": outcome.markdown,
            "md_path": str(md_path),
            **outcome.report(),
        },
        "markdown",
        text_offset=text_offset,
        max_chars=max_chars,
        find=find,
    )


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:full-text"


def register_pdf_tools(
    mcp: FastMCP, jobs: Jobs, jobs_config: JobsConfig | None = None
) -> None:
    """Register the PDF tools on *mcp*.

    Each tool is a module-level coroutine registered through the jobs layer.
    A call that finishes within
    ``SCHOLAR_MCP_JOBS_SOFT_DEADLINE_S`` returns its result inline and a
    slower one is promoted to a background job the caller polls with
    ``get_job_result``.  A cache hit therefore answers directly; only real
    downloads and conversions promote.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics for this server.
    """
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP, "write"},
        annotations={
            "title": "Fetch Paper PDF",
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(fetch_paper_pdf)
    register_long_running_tool(
        mcp,
        jobs,
        tags={_GROUP, "write"},
        annotations={
            "title": "Convert PDF to Markdown",
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(convert_pdf_to_markdown)
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP, "write"},
        annotations={
            "title": "Fetch and Convert Paper",
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(fetch_and_convert)
    register_long_running_tool(
        mcp,
        jobs,
        tags={_GROUP, "write"},
        annotations={
            "title": "Fetch PDF by URL",
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(fetch_pdf_by_url)
