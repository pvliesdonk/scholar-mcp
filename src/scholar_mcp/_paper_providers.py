"""The paper providers behind the registry: Semantic Scholar and OpenAlex.

``paper.lookup`` is routed S2 first, then OpenAlex (#940). While S2 cools
down after a throttle the route skips it without a request, and otherwise
asks it once, without retrying, so a paper OpenAlex holds is answered at once
whatever state S2 is in. That holds for a DOI, an arXiv id, a PMID and a
PMCID (#941). An OpenAlex work id goes to OpenAlex alone. An identifier only
S2 resolves has a route of S2 alone, so it waits on S2 and defers to a job
exactly as before.

Each provider reads its client from the service when called, not when
built, so a test that replaces ``service.s2`` or ``service.openalex``
replaces the provider's client too.
"""

from __future__ import annotations

import logging
from functools import partial
from typing import TYPE_CHECKING, Any

import httpx

from ._doi_fallback import (
    ARXIV,
    DOI,
    OPENALEX,
    PMCID,
    PMID,
    identifier_kind,
    openalex_lookup,
)
from ._openalex_client import OpenAlexRefusedError, openalex_refusal_payload
from ._paper_cache import PaperFetcher, resolve_paper
from ._providers import (
    Absent,
    Answered,
    Capability,
    Outcome,
    Refused,
    Registry,
    Request,
)
from ._rate_limiter import RateLimitedError
from ._s2_client import s2_error_payload, s2_status_payload

if TYPE_CHECKING:
    from ._protocols import CacheProtocol
    from .domain import Service

logger = logging.getLogger(__name__)

PAPER_LOOKUP = "paper.lookup"

#: Input kind of an identifier only S2 resolves (its own id, ``ACM:``,
#: ``CorpusId:`` ...); the kinds OpenAlex also takes come from
#: :func:`~scholar_mcp._doi_fallback.identifier_kind`.
S2_NATIVE = "s2"

#: The automatic route of each paper capability. S2 stays first in #940;
#: OpenAlex first is a separate change (#949).
PAPER_ROUTES = {PAPER_LOOKUP: ("s2", "openalex")}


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


class S2PaperProvider:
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
    )

    def __init__(self, service: Service) -> None:
        self._service = service

    def unavailable(self) -> Refused | None:
        """Refuse without a request while S2's shared cooldown holds.

        Returns:
            A throttle refusal with the cooldown's remaining seconds, or None.
        """
        limiter = self._service.s2.limiter
        if not limiter.cooling_down():
            return None
        return Refused(self.name, _unasked(429), limiter.cooldown_remaining())

    async def call(
        self,
        capability: Capability,  # noqa: ARG002  # one capability so far
        request: Request,
        *,
        last: bool,
    ) -> Outcome:
        """Look the paper up in S2, through the paper cache.

        Args:
            capability: The capability asked.
            request: What is asked.
            last: Whether S2 ends the route. Only then may it retry a throttle
                and so defer the calling tool to a job.

        Returns:
            The outcome of the lookup.
        """
        s2, cache = self._service.s2, self._service.cache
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


_OPENALEX_UNREACHABLE: dict[str, Any] = {
    "error": "upstream_error",
    "source": "openalex",
    "status": None,
    "retryable": True,
    "detail": (
        "OpenAlex could not be reached; the request was fine, so retry this call later."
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


class OpenAlexPaperProvider:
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
    )

    def __init__(self, service: Service) -> None:
        self._service = service

    def unavailable(self) -> Refused | None:
        """OpenAlex keeps no health yet; its budget tracking is #950.

        Returns:
            None.
        """
        return None

    async def call(
        self,
        capability: Capability,  # noqa: ARG002  # one capability so far
        request: Request,
        *,
        last: bool,  # noqa: ARG002  # one request either way, never a retry
    ) -> Outcome:
        """Look the identifier up in OpenAlex, through the shared cache.

        Args:
            capability: The capability asked.
            request: What is asked.
            last: Unused: OpenAlex is asked once whatever its position.

        Returns:
            The outcome of the lookup.
        """
        try:
            record = await openalex_lookup(
                request.identifier, request.fields, self._service
            )
        except OpenAlexRefusedError as exc:
            return Refused(self.name, openalex_refusal_payload(exc))
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            logger.warning(
                "openalex_error operation=paper_lookup identifier=%s status=%s",
                request.identifier,
                status,
            )
            return Refused(self.name, _openalex_status_payload(status))
        except httpx.TransportError as exc:
            logger.warning(
                "openalex_transport_error operation=paper_lookup identifier=%s "
                "detail=%s",
                request.identifier,
                type(exc).__name__,
            )
            return Refused(self.name, dict(_OPENALEX_UNREACHABLE))
        if record is None:
            return Absent(self.name)
        return Answered(self.name, record)


def paper_registry(service: Service) -> Registry:
    """Build the registry of paper providers for *service*.

    Args:
        service: The service the providers draw their clients from.

    Returns:
        The registry, with :data:`PAPER_ROUTES`.
    """
    return Registry(
        [S2PaperProvider(service), OpenAlexPaperProvider(service)], PAPER_ROUTES
    )
