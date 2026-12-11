"""The NPL resolution pipeline's identifier batch (#710, #997)."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from scholar_mcp._npl_resolution import resolve_npl_refs
from scholar_mcp._paper_providers import lookup_batch
from scholar_mcp._providers import Answered, RouteResult
from scholar_mcp._rate_limiter import RateLimitedError
from scholar_mcp._s2_client import FIELD_SETS
from scholar_mcp.domain import Service
from tests.fixtures.openalex_works import NATURE_DOI, nature_work, nature_work_url
from tests.fixtures.routes import route

_REFS = [
    {"raw": "LECUN: Deep learning. https://doi.org/10.1038/nature14539"},
    {"raw": "A book, 1990"},
]

S2_BATCH = "https://api.semanticscholar.org/graph/v1/paper/batch"


async def test_failed_batch_leaves_references_unresolved(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failing lookup is best-effort: entries keep their DOI, no paper."""
    lookup = AsyncMock(side_effect=httpx.ConnectError("down"))
    with caplog.at_level(logging.WARNING):
        entries = await resolve_npl_refs(
            _REFS, lookup_papers=lookup, resolve_book=None, patent_id="EP.1.A1"
        )
    assert entries[0] == {
        "raw": _REFS[0]["raw"],
        "doi": "10.1038/nature14539",
        "confidence": None,
    }
    assert "paper" not in entries[1]
    assert "npl_resolution_failed patent=EP.1.A1" in caplog.messages


async def test_throttled_batch_propagates() -> None:
    """A throttle reaches the tool, which defers the whole call."""
    lookup = AsyncMock(side_effect=RateLimitedError())
    with pytest.raises(RateLimitedError):
        await resolve_npl_refs(
            _REFS, lookup_papers=lookup, resolve_book=None, patent_id="EP.1.A1"
        )


async def test_without_a_lookup_no_identifier_is_kept() -> None:
    entries = await resolve_npl_refs(
        _REFS, lookup_papers=None, resolve_book=None, patent_id="EP.1.A1"
    )
    assert entries[0] == {"raw": _REFS[0]["raw"], "confidence": None}


async def test_a_resolved_reference_names_its_source() -> None:
    """Only identified references are looked up, and the answer names its source."""
    record = {"paperId": None, "title": "Deep learning"}
    lookup = AsyncMock(return_value=[RouteResult(Answered("openalex", record), ())])
    entries = await resolve_npl_refs(
        _REFS, lookup_papers=lookup, resolve_book=None, patent_id="EP.1.A1"
    )
    assert lookup.await_args is not None
    assert lookup.await_args.args[0] == [f"DOI:{NATURE_DOI}"]
    assert entries[0] == {
        "raw": _REFS[0]["raw"],
        "paper": record,
        "source": "openalex",
        "confidence": "high",
    }


async def test_openalex_resolves_a_cited_doi_while_s2_throttles(
    service: Service,
) -> None:
    """A cited DOI follows the batch lookup route instead of waiting for S2."""
    route(service, "paper.lookup.batch=openalex,s2")
    with respx.mock(assert_all_called=False) as router:
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        router.post(S2_BATCH).mock(return_value=httpx.Response(429))
        entries = await resolve_npl_refs(
            _REFS[:1],
            lookup_papers=lambda ids: lookup_batch(service, ids, FIELD_SETS["compact"]),
            resolve_book=None,
            patent_id="EP.1.A1",
        )
    assert entries[0]["source"] == "openalex"
    assert entries[0]["paper"]["title"] == "Deep learning"
    assert entries[0]["confidence"] == "high"
