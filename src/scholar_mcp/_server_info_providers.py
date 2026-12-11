"""The ``providers`` block of ``get_server_info``: who answers, and their health.

``routes`` gives each capability's providers in the order they are asked,
after ``SCHOLAR_MCP_ROUTES``. ``health`` gives each provider's key and, while
the server runs, how long it is still skipped: S2 after a throttle
(``cooling_down_s``) or after failing to answer (``failing_s``) (#947). An
agent that sees an OpenAlex-served record can read here whether OpenAlex
comes first or S2 was held. OpenAlex's health adds the credits left today,
prepaid included, and how long each cost class is still held (#950).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp.server.dependencies import get_context

from ._openalex_budget import COST_CLASSES
from ._paper_providers import paper_routes
from ._server_deps import config_for

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from .domain import Service


def _running_service() -> Service | None:
    """The running service, or ``None`` before the lifespan has run."""
    service: Service | None = get_context().lifespan_context.get("service")
    return service


def _s2_hold(service: Service | None) -> dict[str, float | None]:
    """How long S2 is still skipped, or ``None`` each without a service."""
    if service is None:
        return {"cooling_down_s": None, "failing_s": None}
    return {
        "cooling_down_s": round(service.s2.limiter.cooldown_remaining(), 1),
        "failing_s": round(service.s2.failure_hold.remaining(), 1),
    }


def _openalex_budget(service: Service | None) -> dict[str, Any]:
    """OpenAlex's credits left and per-class holds, ``None`` each without a service."""
    if service is None:
        return {"credits_left": None, "cooling_down_s": None}
    budget = service.openalex.budget
    credits = budget.credits_left()
    return {
        "credits_left": None if credits is None else round(credits),
        "cooling_down_s": {
            cost: round(budget.cooling_down(cost), 1) for cost in COST_CLASSES
        },
    }


def providers_block(mcp: FastMCP) -> dict[str, Any]:
    """Report each capability's route and each provider's health.

    Args:
        mcp: The server ``get_server_info`` is registered on.

    Returns:
        ``routes``, capability name to provider names in order, and
        ``health``: ``s2`` with ``keyed``, ``cooling_down_s`` and
        ``failing_s`` (seconds still skipped, ``None`` before the server
        runs), and ``openalex`` with ``keyed``, ``credits_left`` (today's
        credits plus the prepaid balance, ``None`` until OpenAlex has
        answered) and ``cooling_down_s`` per cost class (``free``, ``list``,
        ``search``).
    """
    config = config_for(mcp)
    service = _running_service()
    s2_keyed = config.s2_api_key is not None
    openalex_keyed = config.openalex_api_key is not None
    routes = (
        service.registry.routes
        if service
        else paper_routes(
            config.routes, s2_keyed=s2_keyed, openalex_keyed=openalex_keyed
        )
    )
    return {
        "routes": {name: list(order) for name, order in routes.items()},
        "health": {
            "s2": {"keyed": s2_keyed, **_s2_hold(service)},
            "openalex": {"keyed": openalex_keyed, **_openalex_budget(service)},
        },
    }
