"""Look up a DOI in OpenAlex when Semantic Scholar does not hold it (#486).

S2 holds some papers without their DOI, and others not at all, so its
``DOI:`` lookup answers 404 for a DOI OpenAlex knows. The paper tools then
fall back to the OpenAlex work, mapped to the S2 record shape with
:func:`~scholar_mcp._openalex_client.work_to_paper`. The fallback spends no
S2 requests.

:func:`openalex_lookup` serves ``get_paper``'s OpenAlex provider and takes an
arXiv id, a PMID, a PMCID and an OpenAlex work id besides a DOI (#941).
:func:`openalex_batch` looks many of them up for ``batch_resolve`` and
``generate_citations`` (#942). :func:`openalex_paper` stays DOI-only for the
graph tools.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import TYPE_CHECKING, Any

import httpx

from ._library import normalize_arxiv_id, normalize_doi
from ._openalex_client import OpenAlexRefusedError, doi_list_chunks, work_to_paper

if TYPE_CHECKING:
    from .domain import Service

logger = logging.getLogger(__name__)

# A bare DOI starts with the directory indicator "10." (ISO 26324).
_DOI_START = "10."

#: Identifier kinds OpenAlex can look up, as :func:`identifier_kind` names
#: them; every other identifier is Semantic Scholar's alone.
DOI = "doi"
ARXIV = "arxiv"
PMID = "pmid"
PMCID = "pmcid"
OPENALEX = "openalex"

# ``ARXIV:``, ``PMID:`` and ``PMCID:`` as get_paper takes them, any case.
_PREFIXED = re.compile(r"(?i)^(arxiv|pmid|pmcid):\s*(\S+)$")
# An OpenAlex work id, bare (as ``externalIds.OpenAlex`` carries it), after
# ``OpenAlex:`` or as its openalex.org URL.
_OPENALEX_ID = re.compile(r"(?i)^(?:openalex:|https?://openalex\.org/)?(w\d+)$")
# The DOI prefix arXiv registers for every paper. OpenAlex answers a lookup by
# that DOI with the same work as its ``arxiv:`` form, which costs a credit
# where the DOI singleton is free (docs/design/reference/openalex-works.md).
_ARXIV_DOI_PREFIX = "10.48550/arxiv."


def doi_of(identifier: str) -> str | None:
    """Return the DOI a paper identifier names, or None.

    Args:
        identifier: What the caller passed: ``DOI:10.…``, a bare ``10.…``,
            a ``https://doi.org/`` URL, or another identifier.

    Returns:
        The DOI, lower-cased, without prefix; ``None`` for any other
        identifier.
    """
    doi = normalize_doi(identifier)
    return doi if doi and doi.startswith(_DOI_START) else None


def identifier_kind(identifier: str) -> tuple[str, str] | None:
    """Return the kind of a paper identifier OpenAlex can look up, and its value.

    Args:
        identifier: What the caller passed.

    Returns:
        ``(kind, value)``: the DOI lower-cased without prefix, the arXiv id
        without prefix or version, the PMID or PMCID digits, or the OpenAlex
        work id upper-cased. None for an identifier OpenAlex cannot look up.
    """
    doi = doi_of(identifier)
    if doi is not None:
        return DOI, doi
    text = identifier.strip()
    openalex = _OPENALEX_ID.match(text)
    if openalex:
        return OPENALEX, openalex.group(1).upper()
    prefixed = _PREFIXED.match(text)
    if prefixed is None:
        return None
    kind, value = prefixed.group(1).lower(), prefixed.group(2)
    if kind == ARXIV:
        arxiv = normalize_arxiv_id(value)
        return (ARXIV, arxiv) if arxiv else None
    digits = value.upper().removeprefix("PMC") if kind == PMCID else value
    return (kind, digits) if digits.isdigit() else None


def _openalex_key(kind: str, value: str) -> tuple[str, str]:
    """Return the cache key and the singleton path of one OpenAlex lookup.

    A DOI keeps its existing cache key, the DOI itself. An arXiv id is looked
    up by arXiv's DOI, so it shares that row. Other ids are keyed as OpenAlex
    writes them in a lookup (``pmid:<n>``, ``pmcid:<n>``, ``W...``), which no
    DOI can collide with.
    """
    if kind == ARXIV:
        kind, value = DOI, f"{_ARXIV_DOI_PREFIX}{value}"
    if kind == DOI:
        return value, f"https://doi.org/{value}"
    key = value if kind == OPENALEX else f"{kind}:{value}"
    return key, key


async def openalex_lookup(
    identifier: str, fields: str, service: Service
) -> dict[str, Any] | None:
    """Return the OpenAlex record for any identifier OpenAlex can look up.

    Unlike :func:`openalex_paper`, it takes an arXiv id, a PMID, a PMCID and
    an OpenAlex work id as well as a DOI, and an error status OpenAlex
    answers is raised rather than read as absence.

    Args:
        identifier: What the caller passed.
        fields: The S2 field set the record is mapped onto.
        service: Injected service.

    Returns:
        The S2-shaped record with ``source: "openalex"`` and a null
        ``paperId``; None when OpenAlex cannot look *identifier* up or has
        no work under it.

    Raises:
        OpenAlexRefusedError: When OpenAlex throttles or rejects the request.
        httpx.HTTPStatusError: When OpenAlex answers with another error status.
    """
    parsed = identifier_kind(identifier)
    if parsed is None:
        return None
    key, path = _openalex_key(*parsed)
    work = await service.cache.get_openalex(key)
    if work is None:
        work = await service.openalex.get_work(path)
        if work is None:
            return None
        await service.cache.set_openalex(key, work)
    return _record(work, fields)


def _record(work: dict[str, Any], fields: str) -> dict[str, Any]:
    """Map an OpenAlex work onto the S2 record shape, naming its source."""
    return {**work_to_paper(work, fields), "source": "openalex"}


#: What one entry of :func:`openalex_batch` ends in: a record, None for no
#: work, or the error OpenAlex answered with.
BatchEntry = dict[str, Any] | None | OpenAlexRefusedError | httpx.HTTPError

# Singleton lookups a batch runs at once: OpenAlex allows 10 requests a second
# without a key and 30 with one, shared by every caller on the IP or the key.
_SINGLETONS_AT_ONCE = 3

# Characters OpenAlex's filter syntax reserves, so a DOI holding one is looked
# up on its own rather than in a list.
_FILTER_RESERVED = frozenset(",|")


async def openalex_batch(
    identifiers: list[str], fields: str, service: Service
) -> list[BatchEntry]:
    """Look many identifiers up in OpenAlex, in as few requests as it allows.

    A cached work answers first. Two or more DOIs, arXiv ids among them as
    arXiv's DOI, go in list calls of up to 100 (1 credit each), fewer when
    long DOIs would make the URL too long for OpenAlex. A DOI the list does
    not return, which may name a work under another DOI, and a work whose
    author list the list cut short, are then looked up on their own, as are
    a PMID, a PMCID and an OpenAlex id, and so are the DOIs of a list call
    OpenAlex rejects with an error status other than a refusal. At most three
    singletons run at once.

    Args:
        identifiers: What the caller passed, each one OpenAlex can look up.
        fields: The S2 field set the records are mapped onto.
        service: Injected service.

    Returns:
        One entry per identifier, in order: the record, None when OpenAlex
        has no such work, or the error OpenAlex answered with.
    """
    out: list[BatchEntry] = [None] * len(identifiers)
    listed: dict[str, list[int]] = {}
    alone: list[int] = []
    for i, identifier in enumerate(identifiers):
        parsed = identifier_kind(identifier)
        if parsed is None:
            continue
        key, path = _openalex_key(*parsed)
        cached = await service.cache.get_openalex(key)
        if cached is not None:
            out[i] = _record(cached, fields)
        elif path.startswith("https://doi.org/") and not _FILTER_RESERVED & set(key):
            listed.setdefault(key, []).append(i)
        else:
            alone.append(i)
    for chunk in doi_list_chunks(list(listed)):
        if len(chunk) == 1:
            # A lone DOI costs no credit on its own and one in a list call.
            alone += listed[chunk[0]]
            continue
        alone += await _list_dois(chunk, listed, out, fields, service)
    await _look_up_alone(identifiers, alone, out, fields, service)
    return out


async def _list_dois(
    chunk: list[str],
    listed: dict[str, list[int]],
    out: list[BatchEntry],
    fields: str,
    service: Service,
) -> list[int]:
    """Answer one list call's DOIs in *out*; return the entries left to look up.

    Args:
        chunk: Up to 100 DOIs.
        listed: Each DOI's positions in the batch.
        out: The batch's entries, filled in place.
        fields: The S2 field set the records are mapped onto.
        service: Injected service.

    Returns:
        The positions whose DOI the list did not answer in full.
    """
    positions = [i for doi in chunk for i in listed[doi]]
    try:
        works = await service.openalex.get_works_by_dois(chunk)
    except httpx.HTTPStatusError as exc:
        if not exc.response.is_client_error:
            return _fail(positions, out, exc)
        # A rejected list call says nothing about any one DOI: look each up.
        logger.warning(
            "openalex_doi_list_rejected status=%s size=%s",
            exc.response.status_code,
            len(chunk),
        )
        return positions
    except (OpenAlexRefusedError, httpx.HTTPError) as exc:
        return _fail(positions, out, exc)
    found: dict[str, dict[str, Any]] = {}
    for work in works:
        own = normalize_doi(str(work.get("doi") or ""))
        if own in listed and not work.get("is_authors_truncated"):
            found[own] = work
    rest: list[int] = []
    for doi in chunk:
        hit = found.get(doi)
        if hit is None:
            rest += listed[doi]
            continue
        await service.cache.set_openalex(doi, hit)
        for i in listed[doi]:
            out[i] = _record(hit, fields)
    return rest


def _fail(
    positions: list[int],
    out: list[BatchEntry],
    exc: OpenAlexRefusedError | httpx.HTTPError,
) -> list[int]:
    """End each entry at *positions* with *exc*; none is left to look up."""
    for i in positions:
        out[i] = exc
    return []


async def _look_up_alone(
    identifiers: list[str],
    positions: list[int],
    out: list[BatchEntry],
    fields: str,
    service: Service,
) -> None:
    """Look each identifier at *positions* up on its own, a few at a time."""
    gate = asyncio.Semaphore(_SINGLETONS_AT_ONCE)

    async def one(i: int) -> None:
        async with gate:
            try:
                out[i] = await openalex_lookup(identifiers[i], fields, service)
            except (OpenAlexRefusedError, httpx.HTTPError) as exc:
                out[i] = exc

    await asyncio.gather(*(one(i) for i in positions))


async def openalex_work(doi: str, service: Service) -> dict[str, Any] | None:
    """Return the OpenAlex work for *doi*, from the shared cache when held.

    Args:
        doi: The DOI, without a ``https://doi.org/`` prefix.
        service: Injected service.

    Returns:
        The work, or None when OpenAlex has none.

    Raises:
        OpenAlexRefusedError: When OpenAlex throttles or rejects the request.
    """
    work = await service.cache.get_openalex(doi)
    if work is None:
        work = await service.openalex.get_by_doi(doi)
        if work is not None:
            await service.cache.set_openalex(doi, work)
    return work


async def openalex_paper(
    identifier: str, fields: str, service: Service
) -> dict[str, Any] | None:
    """Return the OpenAlex record for the DOI an identifier names.

    Args:
        identifier: What the caller passed.
        fields: The S2 field set the record is mapped onto.
        service: Injected service.

    Returns:
        The S2-shaped record with ``source: "openalex"`` and a null
        ``paperId``; None when *identifier* names no DOI or OpenAlex does not
        know it.

    Raises:
        OpenAlexRefusedError: When OpenAlex throttles or rejects the request.
    """
    doi = doi_of(identifier)
    if doi is None:
        return None
    work = await openalex_work(doi, service)
    if work is None:
        return None
    return {**work_to_paper(work, fields), "source": "openalex"}
