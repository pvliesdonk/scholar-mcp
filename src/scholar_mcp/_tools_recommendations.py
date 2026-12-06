"""Recommendations MCP tool."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Literal

import httpx
from fastmcp import FastMCP
from fastmcp.dependencies import Depends

from ._s2_client import (
    FIELD_SETS,
    RECOMMEND_LIMIT_MAX,
    clamp_limit,
    s2_error_payload,
)
from ._s2_jobs import register_s2_tool
from ._server_deps import get_service
from .domain import Service

if TYPE_CHECKING:
    from fastmcp_pvl_core import Jobs, JobsConfig

logger = logging.getLogger(__name__)


async def recommend_papers(
    positive_ids: list[str],
    negative_ids: list[str] | None = None,
    limit: int = 10,
    fields: Literal["compact", "standard", "full"] = "standard",
    service: Service = Depends(get_service),
) -> dict[str, Any]:
    """Recommend papers based on positive (and optionally negative) examples.

    Returns at most 500 recommendations; a larger ``limit`` is capped at 500.

    Answers directly in normal use. Should the call run long it continues in
    the background and returns a job handle to poll with ``get_job_result``.

    Draws on the shared Semantic Scholar rate budget.

    Args:
        positive_ids: 1-5 S2 paper IDs to use as positive examples.
        negative_ids: Optional S2 paper IDs to steer away from.
        limit: Number of recommendations to return (max 500).
        fields: Field set preset for returned records.
        service: Injected service.

    Returns:
        ``{"recommendations": [...]}``, or an error mapping.
    """
    if not positive_ids:
        return {
            "error": "validation_error",
            "detail": "positive_ids must contain at least 1 ID",
        }

    try:
        recommendations = await service.s2.recommend(
            positive_ids[:5],
            negative_ids=negative_ids,
            limit=clamp_limit(limit, RECOMMEND_LIMIT_MAX),
            fields=FIELD_SETS[fields],
        )
    except httpx.HTTPStatusError as exc:
        return s2_error_payload(exc)
    return {"recommendations": recommendations}


# The reference page these tools are listed on (scripts/gen_reference.py).
_GROUP = "group:recommendations"


def register_recommendation_tools(
    mcp: FastMCP, jobs: Jobs, jobs_config: JobsConfig | None = None
) -> None:
    """Register recommendation tools on *mcp*.

    Args:
        mcp: FastMCP application instance.
        jobs: Shared jobs mechanics; an S2 throttle defers the same call
            while it keeps retrying.
    """
    register_s2_tool(
        mcp,
        jobs,
        jobs_config=jobs_config,
        tags={_GROUP},
        annotations={
            "title": "Recommend Papers",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    )(recommend_papers)
