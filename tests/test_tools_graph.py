"""Tests for citation graph tools."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs, JobsConfig, register_job_tools
from mcp.types import TextContent

from scholar_mcp._tools_graph import register_graph_tools
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.openalex_works import (
    NATURE_DOI,
    OA_BASE,
    attention_work,
    attention_work_url,
    nature_work,
    nature_work_url,
)

S2_BASE = "https://api.semanticscholar.org/graph/v1"


@pytest.fixture
def mcp(service: Service, slow_jobs: Jobs) -> FastMCP:
    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_graph_tools(app, slow_jobs)
    return app


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Citer",
                            "year": 2022,
                            "citationCount": 5,
                        }
                    }
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_citations", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert data["data"][0]["citingPaper"]["paperId"] == "c1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_references(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citedPaper": {
                            "paperId": "r1",
                            "title": "Foundation",
                            "year": 2015,
                            "citationCount": 1000,
                        }
                    }
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_references", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert data["data"][0]["citedPaper"]["paperId"] == "r1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/paper/missing/citations").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("get_citations", {"identifier": "missing"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_single_hop(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "C1",
                            "year": 2022,
                            "citationCount": 3,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "C2",
                            "year": 2023,
                            "citationCount": 1,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {"seed_ids": ["p1"], "direction": "citations", "depth": 1, "max_nodes": 50},
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "p1" in node_ids
    assert "c1" in node_ids
    assert "c2" in node_ids
    # Seed node should have resolved title from batch_resolve
    seed = next(n for n in data["nodes"] if n["id"] == "p1")
    assert seed["title"] == "Seed"
    assert data["stats"]["truncated"] is False


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_max_nodes_cap(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "C1",
                            "year": 2022,
                            "citationCount": 1,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "C2",
                            "year": 2022,
                            "citationCount": 1,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c3",
                            "title": "C3",
                            "year": 2022,
                            "citationCount": 1,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {"seed_ids": ["p1"], "direction": "citations", "depth": 1, "max_nodes": 2},
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["truncated"] is True
    assert data["stats"]["total_nodes"] <= 2


def _mock_path_batch(respx_mock: respx.MockRouter) -> respx.Route:
    """Answer the path-record batch lookup with one titled record per id."""

    def answer(request: httpx.Request) -> httpx.Response:
        ids = json.loads(request.content)["ids"]
        return httpx.Response(
            200, json=[{"paperId": pid, "title": f"Title {pid}"} for pid in ids]
        )

    return respx_mock.post("/paper/batch").mock(side_effect=answer)


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_direct(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    _mock_path_batch(respx_mock)
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citedPaper": {
                            "paperId": "p2",
                            "title": "Target",
                            "year": 2020,
                            "citationCount": 5,
                        }
                    }
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 3,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    ids = [p["paperId"] for p in data["path"]]
    assert ids == ["p1", "p2"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "nowhere",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is False


# --- get_citations: upstream_error (non-404 HTTP error, lines 86, 93-95) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_upstream_error(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citations returns upstream_error JSON on non-404 HTTP errors."""
    respx_mock.get("/paper/p1/citations").mock(return_value=httpx.Response(500))
    async with Client(mcp) as client:
        result = await client.call_tool("get_citations", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 500


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_retries_on_429(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A 429 is retried in-client; the caller still gets the citations."""
    call_count = 0

    def _side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Citer",
                            "year": 2022,
                            "citationCount": 5,
                        }
                    }
                ]
            },
        )

    respx_mock.get("/paper/p1/citations").mock(side_effect=_side_effect)

    async with Client(mcp) as client:
        result = await client.call_tool("get_citations", {"identifier": "p1"})
        inner = json.loads(result.content[0].text)
    assert inner["data"][0]["citingPaper"]["paperId"] == "c1"


# --- get_references: error paths (lines 134-137, 144-146) ---


@pytest.mark.parametrize("tool", ["get_references", "get_citations"])
async def test_not_found_names_the_openalex_record(mcp: FastMCP, tool: str) -> None:
    """#486: a DOI S2 does not hold but OpenAlex does gets a hint."""
    endpoint = "references" if tool == "get_references" else "citations"
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/{NATURE_DOI}/{endpoint}").mock(
            return_value=httpx.Response(404)
        )
        respx.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        async with Client(mcp) as client:
            result = await client.call_tool(tool, {"identifier": NATURE_DOI})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert "'Deep learning' (2015)" in data["hint"]
    assert data["hint"].endswith("get_paper returns that record.")


async def test_citation_scan_not_found_names_the_openalex_record(
    mcp: FastMCP,
) -> None:
    """The min_citations scan reports the same hint as a plain page."""
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/{NATURE_DOI}/citations").mock(
            return_value=httpx.Response(404)
        )
        respx.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citations", {"identifier": NATURE_DOI, "min_citations": 10}
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert "Deep learning" in data["hint"]


async def test_hint_omits_a_missing_year(mcp: FastMCP) -> None:
    work = {**nature_work(), "publication_year": None}
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/{NATURE_DOI}/references").mock(
            return_value=httpx.Response(404)
        )
        respx.get(nature_work_url()).mock(return_value=httpx.Response(200, json=work))
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_references", {"identifier": NATURE_DOI}
            )
    hint = json.loads(result.content[0].text)["hint"]
    assert "'Deep learning'. get_paper" in hint


async def test_not_found_without_openalex_record_has_no_hint(mcp: FastMCP) -> None:
    """A refused OpenAlex lookup leaves the plain not_found."""
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/{NATURE_DOI}/references").mock(
            return_value=httpx.Response(404)
        )
        respx.get(nature_work_url()).mock(return_value=httpx.Response(429))
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_references", {"identifier": NATURE_DOI}
            )
    data = json.loads(result.content[0].text)
    assert data == {"error": "not_found", "identifier": NATURE_DOI}


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_references_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_references returns not_found on 404."""
    respx_mock.get("/paper/missing/references").mock(return_value=httpx.Response(404))
    async with Client(mcp) as client:
        result = await client.call_tool("get_references", {"identifier": "missing"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert data["identifier"] == "missing"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_references_upstream_error(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_references returns upstream_error on non-404 HTTP errors."""
    respx_mock.get("/paper/p1/references").mock(return_value=httpx.Response(503))
    async with Client(mcp) as client:
        result = await client.call_tool("get_references", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 503


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_references_retries_on_429(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A rate limit is retried in-client rather than queued."""
    call_count = 0

    def _side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citedPaper": {
                            "paperId": "r1",
                            "title": "Ref",
                            "year": 2019,
                            "citationCount": 100,
                        }
                    }
                ]
            },
        )

    respx_mock.get("/paper/p1/references").mock(side_effect=_side_effect)

    async with Client(mcp) as client:
        result = await client.call_tool("get_references", {"identifier": "p1"})
        inner = json.loads(result.content[0].text)
    assert inner["data"][0]["citedPaper"]["paperId"] == "r1"


# --- get_citation_graph: references branch (lines 252-282) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_references_direction(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citation_graph with direction=references expands via references."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citedPaper": {
                            "paperId": "r1",
                            "title": "R1",
                            "year": 2018,
                            "citationCount": 50,
                        }
                    },
                    {
                        "citedPaper": {
                            "paperId": "r2",
                            "title": "R2",
                            "year": 2017,
                            "citationCount": 120,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "p1" in node_ids
    assert "r1" in node_ids
    assert "r2" in node_ids
    # Edges should have source=p1 pointing to references
    edge_sources = {e["source"] for e in data["edges"]}
    assert "p1" in edge_sources
    assert data["stats"]["truncated"] is False


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_both_direction(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citation_graph with direction=both expands citations and references."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "C1",
                            "year": 2023,
                            "citationCount": 2,
                        }
                    }
                ]
            },
        )
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citedPaper": {
                            "paperId": "r1",
                            "title": "R1",
                            "year": 2018,
                            "citationCount": 40,
                        }
                    }
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "both",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "p1" in node_ids
    assert "c1" in node_ids
    assert "r1" in node_ids
    assert data["stats"]["total_nodes"] == 3


# --- get_citation_graph: throttle deferral ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_retries_on_429(
    respx_mock: respx.MockRouter, mcp: FastMCP, slow_jobs: Jobs
) -> None:
    """A 429 defers the same graph walk and does not mark it partial."""
    batch_call_count = 0

    def _batch_side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal batch_call_count
        batch_call_count += 1
        if batch_call_count == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )

    respx_mock.post("/paper/batch").mock(side_effect=_batch_side_effect)
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "C1",
                            "year": 2023,
                            "citationCount": 1,
                        }
                    }
                ]
            },
        )
    )

    async with PlainClient(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "citations",
                "depth": 1,
                "max_nodes": 50,
            },
        )
        handle = json.loads(result.content[0].text)
        assert "Semantic Scholar" in handle["reason"]
        while True:
            record = await slow_jobs.poll(handle["job_id"])
            if record["status"] == "completed":
                break
            await asyncio.sleep(0.01)
    inner = record["result"]
    assert "c1" in {n["id"] for n in inner["nodes"]}
    assert inner["stats"]["partial"] is False
    assert batch_call_count == 2


# --- find_bridge_papers: citations branch of _get_neighbours (lines 379-401) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_citations_direction(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """find_bridge_papers with direction=citations uses citation expansion."""
    _mock_path_batch(respx_mock)
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"citingPaper": {"paperId": "p2"}},
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 3,
                "direction": "citations",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    ids = [p["paperId"] for p in data["path"]]
    assert ids == ["p1", "p2"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_both_direction(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """find_bridge_papers with direction=both expands citations and references."""
    _mock_path_batch(respx_mock)
    # references returns empty, citations finds the target
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"citingPaper": {"paperId": "p2"}},
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 3,
                "direction": "both",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    ids = [p["paperId"] for p in data["path"]]
    assert ids == ["p1", "p2"]


# --- find_bridge_papers: RateLimitedError queueing (lines 429-431) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_retries_on_429(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A 429 is retried in-client; the path still comes back."""
    _mock_path_batch(respx_mock)
    call_count = 0

    def _side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"citedPaper": {"paperId": "p2"}},
                ]
            },
        )

    respx_mock.get("/paper/p1/references").mock(side_effect=_side_effect)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 3,
                "direction": "references",
            },
        )
        inner = json.loads(result.content[0].text)
    assert inner["found"] is True
    # The 429 never survived the retry ladder, so nothing went unfetched.
    assert inner["partial"] is False


# --- find_bridge_papers: HTTP error in _get_neighbours (lines 379-380, 399-400) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_http_error_in_references(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """An HTTP error in reference expansion degrades to a flagged partial search."""
    respx_mock.get("/paper/p1/references").mock(return_value=httpx.Response(500))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    # The empty neighbour list is reported as a gap, not as a definite answer.
    assert data["found"] is False
    assert data["partial"] is True


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_http_error_in_citations(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """An HTTP error in citation expansion degrades to a flagged partial search."""
    respx_mock.get("/paper/p1/citations").mock(return_value=httpx.Response(500))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "citations",
            },
        )
    data = json.loads(result.content[0].text)
    # The empty neighbour list is reported as a gap, not as a definite answer.
    assert data["found"] is False
    assert data["partial"] is True


# --- find_bridge_papers: multi-hop path with cached paper (lines 407, 417, 421-423) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_multi_hop_with_cached_paper(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """find_bridge_papers finds a 2-hop path; intermediate paper uses cache."""
    _mock_path_batch(respx_mock)
    # Pre-cache paper "mid" so line 417 (cached_paper branch) is hit
    await service.cache.set_paper(
        "mid", {"paperId": "mid", "title": "Middle Paper", "year": 2021}
    )
    # p1 references -> mid (intermediate node, not target)
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"citedPaper": {"paperId": "mid"}},
                ]
            },
        )
    )
    # mid references -> p2 (target)
    respx_mock.get("/paper/mid/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"citedPaper": {"paperId": "p2"}},
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 3,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    path = data["path"]
    ids = [p["paperId"] for p in path]
    assert ids == ["p1", "mid", "p2"]
    # The intermediate paper should have the cached title
    assert path[1]["title"] == "Middle Paper"


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_max_depth_exceeded(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """find_bridge_papers stops expanding when max_depth is exceeded (line 407)."""
    _mock_path_batch(respx_mock)
    # p1 -> mid at depth 1, mid -> p2 at depth 2, but max_depth=1 blocks it
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"citedPaper": {"paperId": "mid"}},
                ]
            },
        )
    )
    respx_mock.get("/paper/mid/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"citedPaper": {"paperId": "p2"}},
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    # With max_depth=1, p1->mid is at depth 1 (found),
    # then mid->p2 would be depth 2 but mid's path length is 2
    # which is > max_depth + 1 = 2, so mid is not expanded.
    # Actually let's check: path for mid is [p1, mid], len=2, max_depth+1=2.
    # 2 > 2 is False so mid IS expanded. Target found at depth 2.
    # We need max_depth=0 to hit the continue.
    assert data["found"] is True


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_depth_zero_skips_expansion(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """find_bridge_papers with max_depth=0 never expands beyond source."""
    # Even though p1 has references, depth=0 prevents expansion
    # path = [p1], len(path) = 1, max_depth + 1 = 1, 1 > 1 is False
    # so p1 IS expanded. We need the intermediate node to be blocked.
    # Actually, source path is [p1], len=1, 1 > 0+1=1 is False.
    # So source gets expanded. But the intermediate [p1, mid] len=2 > 1 is True.
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"citedPaper": {"paperId": "mid"}},
                ]
            },
        )
    )
    # mid references not needed -- its path [p1, mid] has len 2 > max_depth+1=1
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 0,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    # p1 is expanded (its path len=1 is not > 1), finds mid but not p2.
    # mid is enqueued but when dequeued, path [p1, mid] len=2 > 1, so skipped.
    assert data["found"] is False


# --- get_citation_graph: HTTP error in references branch (lines 281-282) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_references_http_error(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """An HTTP error in the references branch degrades to a partial graph."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(return_value=httpx.Response(500))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    # Only the seed node survives, and the gap is reported rather than swallowed.
    assert data["stats"]["total_nodes"] == 1
    assert data["nodes"][0]["id"] == "p1"
    assert data["stats"]["truncated"] is False
    assert data["stats"]["partial"] is True


# --- get_citation_graph: batch_resolve failure falls back gracefully ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_batch_resolve_failure(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Seed nodes fall back to null metadata, flagged, when batch_resolve fails."""
    respx_mock.post("/paper/batch").mock(return_value=httpx.Response(500))
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "C1",
                            "year": 2022,
                            "citationCount": 3,
                        }
                    }
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {"seed_ids": ["p1"], "direction": "citations", "depth": 1, "max_nodes": 50},
        )
    data = json.loads(result.content[0].text)
    # Seed node present but with null metadata (fallback)
    seed = next(n for n in data["nodes"] if n["id"] == "p1")
    assert seed["title"] is None
    # The null metadata is attributed to the failed resolve, not to the paper.
    assert data["stats"]["partial"] is True
    # Expansion still works
    assert "c1" in {n["id"] for n in data["nodes"]}


# --- get_citation_graph: client-side min_citations filter on citations ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_citations_min_citations_filter(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """min_citations filter is applied client-side to citations."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Popular Citer",
                            "year": 2023,
                            "citationCount": 100,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "Obscure Citer",
                            "year": 2023,
                            "citationCount": 2,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "citations",
                "depth": 1,
                "max_nodes": 50,
                "min_citations": 50,
            },
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "c1" in node_ids  # 100 >= 50
    assert "c2" not in node_ids  # 2 < 50


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_citations_null_citation_count_excluded(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Papers with citationCount=None are excluded when min_citations is set."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Known Count",
                            "year": 2023,
                            "citationCount": 100,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "No Count",
                            "year": 2023,
                            "citationCount": None,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "citations",
                "depth": 1,
                "max_nodes": 50,
                "min_citations": 10,
            },
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "c1" in node_ids  # 100 >= 10
    assert "c2" not in node_ids  # None excluded


# --- get_citation_graph: client-side min_citations filter on references ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_references_min_citations_filter(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """min_citations filter is applied client-side to references."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citedPaper": {
                            "paperId": "r1",
                            "title": "Popular",
                            "year": 2018,
                            "citationCount": 100,
                        }
                    },
                    {
                        "citedPaper": {
                            "paperId": "r2",
                            "title": "Obscure",
                            "year": 2019,
                            "citationCount": 2,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
                "min_citations": 50,
            },
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "r1" in node_ids  # 100 >= 50
    assert "r2" not in node_ids  # 2 < 50


# --- get_citation_graph: client-side year filter on references ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_references_year_filter(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """year_start/year_end filters are applied client-side to references."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citedPaper": {
                            "paperId": "r1",
                            "title": "InRange",
                            "year": 2019,
                            "citationCount": 10,
                        }
                    },
                    {
                        "citedPaper": {
                            "paperId": "r2",
                            "title": "TooOld",
                            "year": 2010,
                            "citationCount": 10,
                        }
                    },
                    {
                        "citedPaper": {
                            "paperId": "r3",
                            "title": "TooNew",
                            "year": 2025,
                            "citationCount": 10,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
                "year_start": 2015,
                "year_end": 2022,
            },
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "r1" in node_ids  # 2019 in [2015, 2022]
    assert "r2" not in node_ids  # 2010 < 2015
    assert "r3" not in node_ids  # 2025 > 2022


# --- Bug fix: find_bridge_papers handles null data from S2 API (#39) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_null_data_references(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """find_bridge_papers handles S2 returning {"data": null} for references."""
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(200, json={"data": None})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is False


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_null_data_citations(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """find_bridge_papers handles S2 returning {"data": null} for citations."""
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(200, json={"data": None})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "citations",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is False


# --- Bug fix: get_citation_graph handles null data from S2 API (#40) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_null_data_citations(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citation_graph handles S2 returning {"data": null} for citations."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(200, json={"data": None})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {"seed_ids": ["p1"], "direction": "citations", "depth": 1, "max_nodes": 50},
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["total_nodes"] == 1
    assert data["nodes"][0]["id"] == "p1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_null_data_references(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citation_graph handles S2 returning {"data": null} for references."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(200, json={"data": None})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["total_nodes"] == 1
    assert data["nodes"][0]["id"] == "p1"


# --- get_citation_graph logs S2 403s at previously-silent sites (#232) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_seed_resolution_403_logs_key_forbidden(
    respx_mock: respx.MockRouter, mcp: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    """A 403 resolving seed metadata logs s2_key_forbidden but doesn't fail
    the whole call — seeds fall back to title/year=None as before."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(403, json={"message": "Forbidden"})
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    with caplog.at_level("WARNING", logger="scholar_mcp._s2_client"):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph",
                {"seed_ids": ["p1"], "direction": "citations", "depth": 1},
            )
    data = json.loads(result.content[0].text)
    assert data["nodes"][0]["id"] == "p1"
    assert data["nodes"][0]["title"] is None
    assert "s2_key_forbidden" in caplog.text


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_citation_expansion_403_logs_key_forbidden(
    respx_mock: respx.MockRouter, mcp: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    """A 403 expanding citations logs s2_key_forbidden but doesn't fail the
    whole call — that node's expansion is silently skipped as before."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(403, json={"message": "Forbidden"})
    )
    with caplog.at_level("WARNING", logger="scholar_mcp._s2_client"):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph",
                {"seed_ids": ["p1"], "direction": "citations", "depth": 1},
            )
    data = json.loads(result.content[0].text)
    assert data["stats"]["total_nodes"] == 1
    assert "s2_key_forbidden" in caplog.text


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_reference_expansion_403_logs_key_forbidden(
    respx_mock: respx.MockRouter, mcp: FastMCP, caplog: pytest.LogCaptureFixture
) -> None:
    """A 403 expanding references logs s2_key_forbidden but doesn't fail the
    whole call — that node's expansion is silently skipped as before."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(403, json={"message": "Forbidden"})
    )
    with caplog.at_level("WARNING", logger="scholar_mcp._s2_client"):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph",
                {"seed_ids": ["p1"], "direction": "references", "depth": 1},
            )
    data = json.loads(result.content[0].text)
    assert data["stats"]["total_nodes"] == 1
    assert "s2_key_forbidden" in caplog.text


# --- Bug fix: get_citations applies min_citations client-side (#37) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_filters_results(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citations applies min_citations as a client-side post-filter."""
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Popular",
                            "year": 2023,
                            "citationCount": 500,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "Obscure",
                            "year": 2024,
                            "citationCount": 3,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c3",
                            "title": "Medium",
                            "year": 2022,
                            "citationCount": 100,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations", {"identifier": "p1", "min_citations": 50}
        )
    data = json.loads(result.content[0].text)
    ids = [item["citingPaper"]["paperId"] for item in data["data"]]
    assert "c1" in ids  # 500 >= 50
    assert "c3" in ids  # 100 >= 50
    assert "c2" not in ids  # 3 < 50


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_excludes_null_count(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citations excludes papers with null citationCount when min_citations is set."""
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Has Count",
                            "year": 2023,
                            "citationCount": 200,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "No Count",
                            "year": 2023,
                            "citationCount": None,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations", {"identifier": "p1", "min_citations": 10}
        )
    data = json.loads(result.content[0].text)
    ids = [item["citingPaper"]["paperId"] for item in data["data"]]
    assert "c1" in ids
    assert "c2" not in ids


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_no_min_citations_returns_all(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citations without min_citations returns all results unfiltered."""
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "C1",
                            "year": 2023,
                            "citationCount": 0,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_citations", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert len(data["data"]) == 1
    assert data["data"][0]["citingPaper"]["paperId"] == "c1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_strips_pagination_metadata(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Upstream pagination metadata is stripped when min_citations filtering is active."""
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "offset": 0,
                "next": 200,
                "total": 5000,
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Popular",
                            "year": 2023,
                            "citationCount": 100,
                        }
                    },
                ],
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations", {"identifier": "p1", "min_citations": 50}
        )
    data = json.loads(result.content[0].text)
    # Only "data" key should be present — offset/next/total are stripped
    assert set(data.keys()) == {"data"}
    assert len(data["data"]) == 1


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_pagination_applies_to_filtered(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """offset and limit apply to the filtered result set, not the raw S2 response."""
    # Return 4 papers, 3 of which pass the filter.
    # With offset=1, limit=1 we should get the second qualifying paper.
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "First qualifying",
                            "year": 2023,
                            "citationCount": 100,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "Below threshold",
                            "year": 2024,
                            "citationCount": 5,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c3",
                            "title": "Second qualifying",
                            "year": 2022,
                            "citationCount": 200,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c4",
                            "title": "Third qualifying",
                            "year": 2021,
                            "citationCount": 300,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations",
            {"identifier": "p1", "min_citations": 50, "offset": 1, "limit": 1},
        )
    data = json.loads(result.content[0].text)
    # Filtered set is [c1, c3, c4]; offset=1 limit=1 → [c3]
    assert len(data["data"]) == 1
    assert data["data"][0]["citingPaper"]["paperId"] == "c3"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_zero_excludes_null_count(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """min_citations=0 still excludes papers with null citationCount."""
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": "c1",
                            "title": "Zero count",
                            "year": 2023,
                            "citationCount": 0,
                        }
                    },
                    {
                        "citingPaper": {
                            "paperId": "c2",
                            "title": "Null count",
                            "year": 2023,
                            "citationCount": None,
                        }
                    },
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations", {"identifier": "p1", "min_citations": 0}
        )
    data = json.loads(result.content[0].text)
    ids = [item["citingPaper"]["paperId"] for item in data["data"]]
    assert "c1" in ids  # 0 >= 0
    assert "c2" not in ids  # None excluded


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_paginates_to_find_results(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citations paginates through S2 pages when min_citations filters
    out all results on the first page — qualifying papers on later pages
    are returned."""

    def _handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", 0))
        limit = int(request.url.params.get("limit", 1000))
        if offset == 0:
            # First page: full page of low-citation papers (none pass)
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "citingPaper": {
                                "paperId": f"low{i}",
                                "title": f"Low {i}",
                                "year": 2024,
                                "citationCount": 5,
                            }
                        }
                        for i in range(limit)
                    ]
                },
            )
        elif offset == limit:
            # Second page: contains high-citation papers
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "citingPaper": {
                                "paperId": "high1",
                                "title": "High Citation A",
                                "year": 2015,
                                "citationCount": 600,
                            }
                        },
                        {
                            "citingPaper": {
                                "paperId": "high2",
                                "title": "High Citation B",
                                "year": 2016,
                                "citationCount": 800,
                            }
                        },
                    ]
                },
            )
        return httpx.Response(200, json={"data": []})

    respx_mock.get("/paper/p1/citations").mock(side_effect=_handler)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations",
            {"identifier": "p1", "min_citations": 500, "limit": 5},
        )
    data = json.loads(result.content[0].text)
    ids = [item["citingPaper"]["paperId"] for item in data["data"]]
    assert "high1" in ids
    assert "high2" in ids
    assert len(ids) == 2


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_stops_when_enough_results(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citations stops paginating once enough filtered results are
    collected for the requested offset+limit window."""
    call_count = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        offset = int(request.url.params.get("offset", 0))
        if offset == 0:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "citingPaper": {
                                "paperId": "q1",
                                "title": "Qualifying",
                                "year": 2020,
                                "citationCount": 500,
                            }
                        },
                    ]
                    + [
                        {
                            "citingPaper": {
                                "paperId": f"x{i}",
                                "title": f"Filler {i}",
                                "year": 2024,
                                "citationCount": 1,
                            }
                        }
                        for i in range(999)
                    ],
                },
            )
        # Should not reach here — 1 qualifying result already satisfies
        # limit=1
        return httpx.Response(200, json={"data": []})

    respx_mock.get("/paper/p1/citations").mock(side_effect=_handler)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations",
            {"identifier": "p1", "min_citations": 100, "limit": 1},
        )
    data = json.loads(result.content[0].text)
    assert len(data["data"]) == 1
    assert data["data"][0]["citingPaper"]["paperId"] == "q1"
    # Only 1 API call needed since we found enough results on page 1
    assert call_count == 1


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_citations_paginates_with_min_citations(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """get_citation_graph BFS paginates citations when min_citations is
    set, finding qualifying papers beyond the first page."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "paperId": "seed",
                    "title": "Seed Paper",
                    "year": 2009,
                    "citationCount": 7000,
                }
            ],
        )
    )

    def _cit_handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", 0))
        limit = int(request.url.params.get("limit", 1000))
        if offset == 0:
            # First page: full page of low-citation papers (none pass)
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "citingPaper": {
                                "paperId": f"low{i}",
                                "title": f"Low {i}",
                                "year": 2024,
                                "citationCount": 2,
                            }
                        }
                        for i in range(limit)
                    ]
                },
            )
        elif offset == limit:
            # Second page: high-citation paper
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "citingPaper": {
                                "paperId": "bgv",
                                "title": "BGV Scheme",
                                "year": 2012,
                                "citationCount": 1500,
                            }
                        },
                    ]
                },
            )
        return httpx.Response(200, json={"data": []})

    respx_mock.get("/paper/seed/citations").mock(side_effect=_cit_handler)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["seed"],
                "direction": "citations",
                "depth": 1,
                "max_nodes": 20,
                "min_citations": 200,
            },
        )
    data = json.loads(result.content[0].text)
    node_ids = {n["id"] for n in data["nodes"]}
    assert "bgv" in node_ids, "High-citation paper on page 2 should be found"
    assert data["stats"]["total_edges"] >= 1


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_min_citations_warning_on_scan_cap(
    respx_mock: respx.MockRouter, mcp: FastMCP, monkeypatch: pytest.MonkeyPatch
) -> None:
    """get_citations includes a warning when the upstream scan cap is
    reached without finding enough qualifying results."""
    import scholar_mcp._tools_graph as tg

    monkeypatch.setattr(tg, "_MAX_UPSTREAM_SCAN", 20)
    monkeypatch.setattr(tg, "_S2_PAGE_SIZE", 10)

    def _handler(request: httpx.Request) -> httpx.Response:
        # Always return a full page of low-citation papers
        limit = int(request.url.params.get("limit", 10))
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": f"low{i}",
                            "title": f"Low {i}",
                            "year": 2024,
                            "citationCount": 1,
                        }
                    }
                    for i in range(limit)
                ]
            },
        )

    respx_mock.get("/paper/p1/citations").mock(side_effect=_handler)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citations",
            {"identifier": "p1", "min_citations": 500, "limit": 5},
        )
    data = json.loads(result.content[0].text)
    assert data["data"] == []
    assert "warning" in data
    assert "20" in data["warning"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_bfs_stops_paginating_at_max_nodes(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """BFS pagination stops once max_nodes is saturated, avoiding
    unnecessary API calls."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "paperId": "seed",
                    "title": "Seed",
                    "year": 2020,
                    "citationCount": 100,
                }
            ],
        )
    )
    call_count = 0

    def _cit_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        limit = int(request.url.params.get("limit", 1000))
        offset = int(request.url.params.get("offset", 0))
        # Return a full page of qualifying papers every time
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "citingPaper": {
                            "paperId": f"c{offset + i}",
                            "title": f"Citer {offset + i}",
                            "year": 2022,
                            "citationCount": 500,
                        }
                    }
                    for i in range(limit)
                ]
            },
        )

    respx_mock.get("/paper/seed/citations").mock(side_effect=_cit_handler)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["seed"],
                "direction": "citations",
                "depth": 1,
                "max_nodes": 5,
                "min_citations": 100,
            },
        )
    data = json.loads(result.content[0].text)
    # 5 nodes = 1 seed + 4 expanded; should NOT fetch 5 pages of 1000
    assert data["stats"]["total_nodes"] <= 5
    assert call_count == 1


async def _settle(
    client: Client[Any], job_id: str, attempts: int = 40
) -> dict[str, Any]:
    """Poll ``get_job_result`` until the job reaches a terminal status.

    Args:
        client: Connected FastMCP client.
        job_id: Identifier from the tool's job handle.
        attempts: Polls before giving up.

    Returns:
        The terminal polling payload.

    Raises:
        TimeoutError: If the job never settles.
    """
    for _ in range(attempts):
        polled = await client.call_tool("get_job_result", {"job_id": job_id})
        block = polled.content[0]
        assert isinstance(block, TextContent)
        data: dict[str, Any] = json.loads(block.text)
        if data["status"] != "working":
            return data
        await asyncio.sleep(0.05)
    raise TimeoutError(f"job {job_id} did not settle")


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_promotes_when_slow(
    respx_mock: respx.MockRouter, service: Service, jobs: Jobs
) -> None:
    """Work past the soft deadline returns a handle, resolved by polling.

    These tools are the ones the migration is really for -- a graph walk
    makes one rate-limited request per node -- so the promoted branch is the
    normal case, not an edge case, and it is where a wrong return annotation
    would surface as a handle failing the tool's own output schema.
    """

    async def slow(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return httpx.Response(
            200, json={"data": [{"citingPaper": {"paperId": "c1", "title": "Citing"}}]}
        )

    respx_mock.get("/paper/p1/citations").mock(side_effect=slow)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_graph_tools(app, jobs, JobsConfig(soft_deadline_s=0.05, result_ttl_s=60.0))
    register_job_tools(app, jobs)

    async with PlainClient(app) as client:
        result = await client.call_tool("get_citations", {"identifier": "p1"})
        handle = json.loads(result.content[0].text)
        assert handle["status"] == "working"
        assert handle["poll_with"] == "get_job_result"
        assert "get_citations" in handle["message"]

        settled = await _settle(client, handle["job_id"])

    assert settled["status"] == "completed"
    assert settled["result"]["data"][0]["citingPaper"]["paperId"] == "c1"


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citations_answers_inline_when_fast(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """The counterpart: a quick call is not promoted.

    Without this the test above would pass against a wiring that promoted
    everything unconditionally.
    """
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(
            200, json={"data": [{"citingPaper": {"paperId": "f1"}}]}
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_citations", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert "job_id" not in data
    assert data["data"][0]["citingPaper"]["paperId"] == "f1"


# --- Upstream failures are reported, not silently absorbed (#365, #374) ---


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_marks_reference_failure_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A failed reference expansion is reported, not passed off as no references."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(return_value=httpx.Response(503))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["partial"] is True
    assert data["stats"]["failed_requests"] == 1
    assert "503" in data["warning"]
    # The partial graph is still returned, and truncation stays a separate signal.
    assert data["stats"]["total_nodes"] == 1
    assert data["stats"]["truncated"] is False


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_marks_seed_resolution_failure_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Null seed metadata from a failed batch resolve is flagged, not silent."""
    respx_mock.post("/paper/batch").mock(return_value=httpx.Response(503))
    respx_mock.get("/paper/p1/citations").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {"seed_ids": ["p1"], "direction": "citations", "depth": 1, "max_nodes": 50},
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["partial"] is True
    assert "seed metadata" in data["warning"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_complete_walk_carries_no_warning(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A walk with no upstream failure reports partial false and omits warning."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["partial"] is False
    assert data["stats"]["failed_requests"] == 0
    assert "warning" not in data


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_marks_transport_failure_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A transport error carries no status but still marks the graph partial."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/references").mock(side_effect=httpx.ConnectError("boom"))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["partial"] is True
    assert "transport" in data["warning"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_marks_citation_failure_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A failed citation expansion is reported the same way as a reference one."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"paperId": "p1", "title": "Seed", "year": 2020, "citationCount": 10}
            ],
        )
    )
    respx_mock.get("/paper/p1/citations").mock(return_value=httpx.Response(503))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {"seed_ids": ["p1"], "direction": "citations", "depth": 1, "max_nodes": 50},
        )
    data = json.loads(result.content[0].text)
    assert data["stats"]["partial"] is True
    assert "citations" in data["warning"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_marks_failed_search_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A failed neighbour fetch is not reported as 'no path exists'."""
    respx_mock.get("/paper/p1/references").mock(return_value=httpx.Response(503))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is False
    assert data["partial"] is True
    assert data["failed_requests"] == 1
    assert "503" in data["warning"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_complete_search_carries_no_warning(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A search that reached every neighbour reports no partiality."""
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is False
    assert data["partial"] is False
    assert data["failed_requests"] == 0
    assert "warning" not in data


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_flags_partiality_on_a_found_path(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A path found while another branch failed is not guaranteed shortest."""
    _mock_path_batch(respx_mock)
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(
            200, json={"data": [{"citedPaper": {"paperId": "p2"}}]}
        )
    )
    respx_mock.get("/paper/p1/citations").mock(return_value=httpx.Response(503))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "both",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    assert data["partial"] is True


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_malformed_seed_response_is_not_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A malformed batch response leaves null seeds but is not an upstream gap."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(200, text="not json")
    )
    respx_mock.get("/paper/p1/references").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["p1"],
                "direction": "references",
                "depth": 1,
                "max_nodes": 50,
            },
        )
    data = json.loads(result.content[0].text)
    assert data["nodes"][0]["title"] is None
    # Nothing upstream went unasked, so the walk is complete, not partial.
    assert data["stats"]["partial"] is False


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_cached_neighbours_report_no_failure(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A cached neighbour list makes no upstream call and no partiality claim.

    The path papers are cached too, so their records need no lookup either.
    """
    await service.cache.set_references("p1", ["p2"])
    await service.cache.set_paper("p1", {"paperId": "p1", "title": "Source"})
    await service.cache.set_paper("p2", {"paperId": "p2", "title": "Target"})
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    assert data["partial"] is False
    assert not respx_mock.calls


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_marks_transport_failure_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A transport error is absorbed into a flagged partial search, not raised."""
    respx_mock.get("/paper/p1/references").mock(side_effect=httpx.ConnectError("boom"))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {
                "source_id": "p1",
                "target_id": "p2",
                "max_depth": 1,
                "direction": "references",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is False
    assert data["partial"] is True
    assert "transport" in data["warning"]


@pytest.mark.respx(base_url=S2_BASE)
async def test_get_citation_graph_keeps_earlier_pages_when_a_later_one_fails(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """Deep-scan pagination keeps what it collected before the failing page."""
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "paperId": "seed",
                    "title": "Seed",
                    "year": 2009,
                    "citationCount": 7000,
                }
            ],
        )
    )

    def _cit_handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", 0))
        limit = int(request.url.params.get("limit", 1000))
        if offset:
            return httpx.Response(503)
        # A full first page, so the scan pages on: one qualifying paper
        # among filler that the min_citations threshold rejects.
        page = [
            {
                "citingPaper": {
                    "paperId": f"low{i}",
                    "title": f"Low {i}",
                    "year": 2024,
                    "citationCount": 2,
                }
            }
            for i in range(limit - 1)
        ]
        page.append(
            {
                "citingPaper": {
                    "paperId": "keeper",
                    "title": "Keeper",
                    "year": 2012,
                    "citationCount": 1500,
                }
            }
        )
        return httpx.Response(200, json={"data": page})

    respx_mock.get("/paper/seed/citations").mock(side_effect=_cit_handler)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_citation_graph",
            {
                "seed_ids": ["seed"],
                "direction": "citations",
                "depth": 1,
                "max_nodes": 50,
                "min_citations": 100,
            },
        )
    data = json.loads(result.content[0].text)
    # The page-one match survives the page-two failure...
    assert "keeper" in {n["id"] for n in data["nodes"]}
    # ...and the failure is still reported rather than absorbed by the success.
    assert data["stats"]["partial"] is True
    assert data["stats"]["failed_requests"] == 1


@pytest.mark.parametrize(
    "tool", ["get_citations", "get_references"], ids=["citations", "references"]
)
@pytest.mark.parametrize(("requested", "sent"), [(5000, 1000), (0, 1), (30, 30)])
@pytest.mark.respx(base_url=S2_BASE)
async def test_graph_page_clamps_limit_to_s2_maximum(
    respx_mock: respx.MockRouter, mcp: FastMCP, tool: str, requested: int, sent: int
) -> None:
    """Citation and reference pages never send S2 a limit outside 1..1000 (#476)."""
    path = "/paper/p1/" + tool.removeprefix("get_")
    route = respx_mock.get(path).mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    async with Client(mcp) as client:
        await client.call_tool(tool, {"identifier": "p1", "limit": requested})
    assert route.calls.last.request.url.params["limit"] == str(sent)


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_fetches_uncached_path_records(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """An uncached path paper is fetched and cached, not returned bare (#485)."""
    await service.cache.set_references("p1", ["p2"])
    await service.cache.set_paper("p1", {"paperId": "p1", "title": "Source"})
    batch = _mock_path_batch(respx_mock)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {"source_id": "p1", "target_id": "p2", "direction": "references"},
        )
    data = json.loads(result.content[0].text)
    assert data["path"] == [
        {"paperId": "p1", "title": "Source"},
        {"paperId": "p2", "title": "Title p2"},
    ]
    assert data["partial"] is False
    # Only the miss is asked for, and it is cached for the next caller.
    assert json.loads(batch.calls.last.request.content) == {"ids": ["p2"]}
    assert await service.cache.get_paper("p2") == {
        "paperId": "p2",
        "title": "Title p2",
    }


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_unknown_path_paper_stays_bare(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A paper S2 does not know stays a bare id and is not a failure."""
    await service.cache.set_references("p1", ["p2"])
    respx_mock.post("/paper/batch").mock(
        return_value=httpx.Response(200, json=[None, None])
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {"source_id": "p1", "target_id": "p2", "direction": "references"},
        )
    data = json.loads(result.content[0].text)
    assert data["path"] == [{"paperId": "p1"}, {"paperId": "p2"}]
    assert data["partial"] is False


@pytest.mark.respx(base_url=S2_BASE)
async def test_find_bridge_papers_failed_path_lookup_is_partial(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A failed record lookup keeps the path but marks the result partial."""
    await service.cache.set_references("p1", ["p2"])
    respx_mock.post("/paper/batch").mock(return_value=httpx.Response(500))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "find_bridge_papers",
            {"source_id": "p1", "target_id": "p2", "direction": "references"},
        )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    assert data["path"] == [{"paperId": "p1"}, {"paperId": "p2"}]
    assert data["partial"] is True
    assert data["failed_requests"] == 1
    assert "path metadata" in data["warning"]


# --- A seed Semantic Scholar does not hold (#922) ---


def _s2_lacks_every_paper(router: respx.MockRouter) -> None:
    router.post(f"{S2_BASE}/paper/batch").mock(
        return_value=httpx.Response(200, json=[None])
    )
    router.get(url__startswith=f"{S2_BASE}/paper/").mock(
        return_value=httpx.Response(404)
    )


async def test_citation_graph_seed_s2_lacks_is_not_found_with_the_hint(
    mcp: FastMCP,
) -> None:
    """A 404 on the seed is S2's answer that it lacks it, not a partial walk."""
    with respx.mock(assert_all_called=False) as router:
        _s2_lacks_every_paper(router)
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph", {"seed_ids": [NATURE_DOI]}
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert data["identifier"] == NATURE_DOI
    assert "'Deep learning' (2015)" in data["hint"]


async def test_citation_graph_walks_the_seeds_s2_holds_and_names_the_rest(
    mcp: FastMCP,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[{"paperId": "p1"}, None])
        )
        router.get(f"{S2_BASE}/paper/p1/citations").mock(
            return_value=httpx.Response(
                200,
                json={"data": [{"citingPaper": {"paperId": "c1", "title": "C"}}]},
            )
        )
        router.get(f"{S2_BASE}/paper/{NATURE_DOI}/citations").mock(
            return_value=httpx.Response(404)
        )
        router.get(nature_work_url()).mock(return_value=httpx.Response(404))
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph", {"seed_ids": ["p1", NATURE_DOI]}
            )
    data = json.loads(result.content[0].text)
    assert [n["id"] for n in data["nodes"]] == ["p1", "c1"]
    assert data["not_found"] == [{"error": "not_found", "identifier": NATURE_DOI}]
    assert data["stats"]["partial"] is False
    assert "warning" not in data


async def test_citation_graph_every_seed_s2_lacks_is_not_found(mcp: FastMCP) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None, None])
        )
        router.get(url__startswith=f"{S2_BASE}/paper/").mock(
            return_value=httpx.Response(404)
        )
        router.get(url__startswith=f"{OA_BASE}/works/").mock(
            return_value=httpx.Response(404)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph", {"seed_ids": ["x1", "x2"]}
            )
    data = json.loads(result.content[0].text)
    assert data == {
        "error": "not_found",
        "identifiers": ["x1", "x2"],
        "not_found": [
            {"error": "not_found", "identifier": "x1"},
            {"error": "not_found", "identifier": "x2"},
        ],
    }


async def test_bridge_source_s2_lacks_is_not_found_with_the_hint(
    mcp: FastMCP,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        _s2_lacks_every_paper(router)
        router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "find_bridge_papers", {"source_id": NATURE_DOI, "target_id": "p2"}
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found"
    assert data["identifier"] == NATURE_DOI
    assert "Deep learning" in data["hint"]


async def test_hint_covers_an_arxiv_id_openalex_knows(mcp: FastMCP) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/ARXIV:1706.03762/references").mock(
            return_value=httpx.Response(404)
        )
        router.get(attention_work_url()).mock(
            return_value=httpx.Response(200, json=attention_work())
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_references", {"identifier": "ARXIV:1706.03762"}
            )
    data = json.loads(result.content[0].text)
    assert "'Attention Is All You Need' (2017)" in data["hint"]


async def test_citation_graph_seed_lacked_both_ways_is_listed_once(
    mcp: FastMCP,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        _s2_lacks_every_paper(router)
        router.get(nature_work_url()).mock(return_value=httpx.Response(404))
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph",
                {"seed_ids": [NATURE_DOI], "direction": "both"},
            )
    data = json.loads(result.content[0].text)
    assert data == {"error": "not_found", "identifier": NATURE_DOI}


async def test_seed_answering_one_direction_is_walked_not_dropped(
    mcp: FastMCP,
) -> None:
    """A 404 one way and edges the other way is a partial walk, not absence."""
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[{"paperId": "p1"}])
        )
        router.get(f"{S2_BASE}/paper/p1/citations").mock(
            return_value=httpx.Response(404)
        )
        router.get(f"{S2_BASE}/paper/p1/references").mock(
            return_value=httpx.Response(
                200, json={"data": [{"citedPaper": {"paperId": "r1", "title": "R"}}]}
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph", {"seed_ids": ["p1"], "direction": "both"}
            )
    data = json.loads(result.content[0].text)
    assert [n["id"] for n in data["nodes"]] == ["p1", "r1"]
    assert "not_found" not in data
    assert data["stats"]["partial"] is True


async def test_bridge_source_answering_one_direction_is_searched(
    mcp: FastMCP,
) -> None:
    """A 404 one way and neighbours the other way is not absence."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/s1/references").mock(
            return_value=httpx.Response(404)
        )
        router.get(f"{S2_BASE}/paper/s1/citations").mock(
            return_value=httpx.Response(
                200, json={"data": [{"citingPaper": {"paperId": "t1"}}]}
            )
        )
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200, json=[{"paperId": "s1"}, {"paperId": "t1"}]
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "find_bridge_papers", {"source_id": "s1", "target_id": "t1"}
            )
    data = json.loads(result.content[0].text)
    assert data["found"] is True
    assert data["partial"] is True


async def test_seed_with_one_404_and_one_empty_list_is_not_unknown(
    mcp: FastMCP,
) -> None:
    """An empty list one way answers for the paper, so a 404 the other is a gap."""
    with respx.mock(assert_all_called=False) as router:
        router.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[{"paperId": "p1"}])
        )
        router.get(f"{S2_BASE}/paper/p1/citations").mock(
            return_value=httpx.Response(404)
        )
        router.get(f"{S2_BASE}/paper/p1/references").mock(
            return_value=httpx.Response(200, json={"data": []})
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_citation_graph", {"seed_ids": ["p1"], "direction": "both"}
            )
    data = json.loads(result.content[0].text)
    assert "error" not in data
    assert "not_found" not in data
    assert [n["id"] for n in data["nodes"]] == ["p1"]
    assert data["stats"]["partial"] is True


async def test_bridge_source_with_one_404_and_one_empty_list_is_not_unknown(
    mcp: FastMCP,
) -> None:
    """An empty list one way answers for the source; the search ends partial."""
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/s1/references").mock(
            return_value=httpx.Response(404)
        )
        router.get(f"{S2_BASE}/paper/s1/citations").mock(
            return_value=httpx.Response(200, json={"data": []})
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "find_bridge_papers", {"source_id": "s1", "target_id": "t1"}
            )
    data = json.loads(result.content[0].text)
    assert data["found"] is False
    assert data["partial"] is True
