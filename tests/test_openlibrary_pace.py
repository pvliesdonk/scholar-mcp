"""The Open Library pace stays within the limit for how requests identify."""

from __future__ import annotations

from contextlib import AsyncExitStack
from pathlib import Path

import pytest

from scholar_mcp.config import ProjectConfig
from scholar_mcp.domain import Service


async def _openlibrary_delay(config: ProjectConfig) -> float:
    """Open the clients for *config* and return Open Library's request spacing."""
    service = Service(config)
    async with AsyncExitStack() as stack:
        service._open_clients(stack)
        return service.openlibrary._limiter.delay


@pytest.mark.parametrize(
    ("contact_email", "limit_per_second"),
    [(None, 1.0), ("ops@example.org", 3.0)],
    ids=["unidentified", "identified"],
)
async def test_pace_stays_within_open_library_limit(
    tmp_path: Path, contact_email: str | None, limit_per_second: float
) -> None:
    config = ProjectConfig(cache_dir=tmp_path, contact_email=contact_email)
    delay = await _openlibrary_delay(config)
    assert 1 / delay <= limit_per_second


async def test_identified_requests_go_faster_than_unidentified(
    tmp_path: Path,
) -> None:
    unidentified = await _openlibrary_delay(ProjectConfig(cache_dir=tmp_path))
    identified = await _openlibrary_delay(
        ProjectConfig(cache_dir=tmp_path, contact_email="ops@example.org")
    )
    assert identified < unidentified
