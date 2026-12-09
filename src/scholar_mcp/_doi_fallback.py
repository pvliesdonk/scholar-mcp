"""Look up a DOI in OpenAlex when Semantic Scholar does not hold it (#486).

S2 holds some papers without their DOI, and others not at all, so its
``DOI:`` lookup answers 404 for a DOI OpenAlex knows. The paper tools then
fall back to the OpenAlex work, mapped to the S2 record shape with
:func:`~scholar_mcp._openalex_client.work_to_paper`. The fallback spends no
S2 requests.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ._library import normalize_doi
from ._openalex_client import work_to_paper

if TYPE_CHECKING:
    from .domain import Service

# A bare DOI starts with the directory indicator "10." (ISO 26324).
_DOI_START = "10."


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
