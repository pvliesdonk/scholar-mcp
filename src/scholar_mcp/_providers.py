"""A registry of upstream providers, their capabilities, and routes over them.

A provider stands for one upstream service and declares the capabilities it
offers, for any record kind (``paper.lookup``, later ``book.lookup``). A
route is the ordered list of providers that serve one capability. Asking a
route follows one rule (``docs/design/providers.md``, "Routing rule"):

1. keep the providers that accept the request's input kind;
2. skip, without a request, a provider whose health says it cannot answer
   now (an upstream cooling down after a throttle), unless it is the last
   one left that can wait;
3. ask every remaining provider but the last once, and stop at the first
   that answers;
4. ask the last provider as tools always have, retries and deferral
   included.

The last provider is the last in the route that can answer now or can wait
out its upstream (#989). A provider that never waits and cannot answer now
is skipped even at the end of the route, so an earlier provider that can
wait is asked as the last; when no provider qualifies, the route's own last
provider is asked, so a route is never ended by health alone.

Nothing here names papers: record kinds declare their own providers.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Capability:
    """One kind of question a provider answers about one record kind.

    Attributes:
        kind: The record kind returned: ``paper``, ``book``, ...
        operation: What is asked: ``lookup``, ``search.topical``, ...
        inputs: The input kinds the provider accepts for it.
        cost: The provider's cost class for one call.
    """

    kind: str
    operation: str
    inputs: frozenset[str]
    cost: Literal["free", "list", "search"] = "free"

    @property
    def name(self) -> str:
        """The capability's name, ``<kind>.<operation>``."""
        return f"{self.kind}.{self.operation}"


@dataclass(frozen=True)
class Request:
    """What a route is asked.

    Attributes:
        identifier: The identifier, title or query as the caller passed it.
        input_kind: What kind of identifier it is (``doi``, ``arxiv``, ...).
        fields: The field set the record is shaped to.
        options: What else the capability takes, such as a search's
            filters and page; empty for a lookup.
    """

    identifier: str
    input_kind: str
    fields: str
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Answered:
    """The provider holds the record; it serves the call."""

    provider: str
    record: dict[str, Any]


@dataclass(frozen=True)
class Absent:
    """The provider answered that it does not hold the record."""

    provider: str


@dataclass(frozen=True)
class Refused:
    """The provider could not answer, so whether it holds the record is unknown.

    Attributes:
        provider: The provider's name.
        payload: The error fields a tool reports for this refusal.
        retry_after_s: When asking again may help, if the provider knows.
    """

    provider: str
    payload: dict[str, Any]
    retry_after_s: float | None = None


Outcome = Answered | Absent | Refused


class Provider(Protocol):
    """One upstream service behind the registry."""

    name: str
    capabilities: tuple[Capability, ...]
    #: Whether, asked as the last provider, it waits out a throttle.
    waits: bool

    def unavailable(self, capability: Capability) -> Refused | None:
        """Say, without a request, why the provider cannot answer *capability* now."""
        ...

    async def call(
        self, capability: Capability, request: Request, *, last: bool
    ) -> Outcome:
        """Ask the provider once, or as tools always have when *last*."""
        ...


@dataclass(frozen=True)
class RouteResult:
    """What a route ended in.

    Attributes:
        answered: The serving provider's answer, or None.
        refusals: Every provider that could not answer, in route order.
        consulted: Every provider asked or skipped before the route ended,
            the serving one excluded, so a caller can tell whether a
            provider already had its chance (#948).
    """

    answered: Answered | None
    refusals: tuple[Refused, ...]
    consulted: tuple[str, ...] = ()

    def error_payload(self, identifier: str) -> dict[str, Any]:
        """Return the tool's answer for a route nobody answered.

        Every provider absent is ``not_found``. Otherwise the first refusal
        in route order speaks, because a provider that could not answer may
        hold the record: ``retry_after_s`` is the earliest a refusal knows.

        Args:
            identifier: What the caller passed.

        Returns:
            The error mapping, with ``identifier``.
        """
        if not self.refusals:
            return {"error": "not_found", "identifier": identifier}
        payload = {"identifier": identifier, **self.refusals[0].payload}
        waits = [r.retry_after_s for r in self.refusals if r.retry_after_s]
        if waits:
            payload["retry_after_s"] = round(min(waits), 1)
        return payload


class Registry:
    """The providers and the route of each capability.

    Args:
        providers: Every provider, by name.
        routes: Capability name to the provider names that serve it, in order.
    """

    def __init__(
        self, providers: Sequence[Provider], routes: Mapping[str, Sequence[str]]
    ) -> None:
        self._providers = {p.name: p for p in providers}
        self._routes = {name: tuple(order) for name, order in routes.items()}

    @property
    def routes(self) -> dict[str, tuple[str, ...]]:
        """Each capability's provider names, in order."""
        return dict(self._routes)

    def order(self, name: str) -> tuple[str, ...]:
        """Return the provider names of *name*'s route, in order.

        Args:
            name: The capability name.

        Returns:
            The names, empty for a capability without a route.
        """
        return self._routes.get(name, ())

    def route(self, name: str, input_kind: str) -> list[tuple[Provider, Capability]]:
        """Return the providers that serve *name* for *input_kind*, in order.

        Args:
            name: The capability name, such as ``paper.lookup``.
            input_kind: The kind of the request's identifier.

        Returns:
            Each provider with the capability it declares, routing rule step 1.
        """
        found = []
        for provider_name in self._routes.get(name, ()):
            provider = self._providers[provider_name]
            for capability in provider.capabilities:
                if capability.name == name and input_kind in capability.inputs:
                    found.append((provider, capability))
                    break
        return found

    async def ask(self, name: str, request: Request) -> RouteResult:
        """Ask *name*'s route for *request* by the routing rule.

        Args:
            name: The capability name.
            request: What is asked.

        Returns:
            The first answer, or every refusal when none answered.
        """
        route = self.route(name, request.input_kind)
        health = [provider.unavailable(capability) for provider, capability in route]
        final = _last_asked(route, health)
        refusals: list[Refused] = []
        consulted: list[str] = []
        for position, (provider, capability) in enumerate(route):
            last = position == final
            # The last provider keeps today's behaviour, waiting included,
            # so a route of one provider is never cut short by its health.
            # Every provider after the last asked has a refusal by then.
            skipped = None if last else health[position]
            if skipped is not None:
                logger.info(
                    "provider_skipped capability=%s provider=%s", name, provider.name
                )
                refusals.append(skipped)
                consulted.append(provider.name)
                continue
            outcome = await provider.call(capability, request, last=last)
            if isinstance(outcome, Answered):
                return RouteResult(outcome, tuple(refusals), tuple(consulted))
            if isinstance(outcome, Refused):
                refusals.append(outcome)
            consulted.append(provider.name)
        return RouteResult(None, tuple(refusals), tuple(consulted))


def _last_asked(
    route: Sequence[tuple[Provider, Capability]], health: Sequence[Refused | None]
) -> int:
    """Return the position of the provider asked as the last (routing rule step 4).

    It is the last provider that can answer now or can wait; failing both,
    the route's own last provider.
    """
    for position in range(len(route) - 1, -1, -1):
        if health[position] is None or route[position][0].waits:
            return position
    return len(route) - 1


def parse_routes(text: str | None) -> dict[str, tuple[str, ...]]:
    """Parse a routes override, ``capability=provider,provider;...``.

    Spaces around names are ignored, as is a trailing ``;``. This checks the
    syntax only; :func:`check_routes` checks the names.

    Args:
        text: The override, or None or blank for none.

    Returns:
        Each named capability's route, in order.

    Raises:
        ValueError: When an entry has no ``=``, no capability or no provider,
            or names a capability or a provider twice.
    """
    routes: dict[str, tuple[str, ...]] = {}
    for entry in (text or "").split(";"):
        if not entry.strip():
            continue
        name, sep, order = (part.strip() for part in entry.partition("="))
        providers = tuple(p.strip() for p in order.split(","))
        if not sep or not name or not all(providers):
            raise ValueError(
                f"{entry.strip()!r} is not capability=provider[,provider...]"
            )
        if name in routes:
            raise ValueError(f"{name!r} is named twice")
        if len(set(providers)) != len(providers):
            raise ValueError(f"{name!r} names a provider twice")
        routes[name] = providers
    return routes


def check_routes(
    routes: Mapping[str, Sequence[str]],
    capabilities: Mapping[str, Sequence[Capability]],
) -> None:
    """Check that every route names known capabilities and capable providers.

    Args:
        routes: Capability name to the provider names that serve it.
        capabilities: Each provider's name to the capabilities it declares.

    Raises:
        ValueError: Naming the first unknown capability, unknown provider,
            or provider that does not declare the capability.
    """
    known = {c.name for caps in capabilities.values() for c in caps}
    for name, order in routes.items():
        if name not in known:
            raise ValueError(
                f"unknown capability {name!r}; known: {', '.join(sorted(known))}"
            )
        for provider in order:
            if provider not in capabilities:
                raise ValueError(
                    f"unknown provider {provider!r} for {name!r}; "
                    f"known: {', '.join(sorted(capabilities))}"
                )
            if all(c.name != name for c in capabilities[provider]):
                raise ValueError(f"{provider!r} does not serve {name!r}")
