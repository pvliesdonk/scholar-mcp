"""Pin a service's paper routes for a test about one provider's behaviour."""

from __future__ import annotations

import dataclasses

from scholar_mcp._paper_providers import paper_registry
from scholar_mcp.domain import Service

#: ``SCHOLAR_MCP_ROUTES`` for S2 before OpenAlex on both paper routes, the
#: order before #949.
S2_FIRST_ROUTES = "paper.lookup=s2,openalex;paper.lookup.batch=s2,openalex"


def route(service: Service, routes: str) -> None:
    """Give *service* the ``SCHOLAR_MCP_ROUTES`` value *routes*.

    Args:
        service: The service whose registry is rebuilt.
        routes: The override, such as ``paper.lookup=s2,openalex``.
    """
    service.config = dataclasses.replace(service.config, routes=routes)
    service.registry = paper_registry(service)


def s2_first(service: Service) -> None:
    """Put S2 before OpenAlex on both paper routes, the order before #949.

    For a test of how a route moves on from S2: S2's failover, hold and
    retry. A test of the default order leaves the routes alone.

    Args:
        service: The service whose registry is rebuilt.
    """
    route(service, S2_FIRST_ROUTES)
