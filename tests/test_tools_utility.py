"""Tests for batch_resolve and enrich_paper tools."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import (
    Jobs,
    JobsConfig,
    ServerConfig,
    build_jobs,
    register_job_tools,
)

from scholar_mcp._epo_client import EpoClient
from scholar_mcp._tools_utility import enrich_paper, register_utility_tools
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.jobs import config_of
from tests.fixtures.mocks import install
from tests.fixtures.openalex_works import (
    ATTENTION_DOI,
    attention_work,
    attention_work_url,
    nature_work,
    nature_work_url,
)
from tests.fixtures.routes import s2_first

S2_BASE = "https://api.semanticscholar.org/graph/v1"
OA_BASE = "https://api.openalex.org"

_BIBLIO_RESULT = {
    "title": "Test Patent",
    "abstract": "Test abstract.",
    "applicants": {"original": [], "standardised": ["TEST CORP"]},
    "inventors": {"original": [], "standardised": []},
    "publication_number": "EP.1234567.A1",
    "publication_date": "2020-01-15",
    "filing_date": "2019-06-01",
    "priority_date": "2019-01-15",
    "family_id": "12345678",
    "classifications": ["H04L29/06"],
    "url": "https://worldwide.espacenet.com/patent/search/family/12345678/publication/EP1234567A1",
}


def _make_epo_client(
    *,
    biblio_result: dict[str, Any] | None = None,
    raise_on_biblio: Exception | None = None,
) -> EpoClient:
    """Return a mock EpoClient with configurable responses."""
    mock_ops = MagicMock()
    client = EpoClient(consumer_key="k", consumer_secret="s", _client=mock_ops)
    if raise_on_biblio is not None:
        install(client, "get_biblio", AsyncMock(side_effect=raise_on_biblio))
    else:
        install(
            client,
            "get_biblio",
            AsyncMock(return_value=biblio_result or _BIBLIO_RESULT),
        )
    return client


@pytest.fixture
def mcp(service: Service, slow_jobs: Jobs) -> FastMCP:
    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_utility_tools(app, slow_jobs)
    return app


@pytest.fixture
def mcp_with_epo(service: Service, slow_jobs: Jobs) -> FastMCP:
    """FastMCP instance with utility tools and a mock EpoClient wired in."""
    service.epo = _make_epo_client()

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_utility_tools(app, slow_jobs)
    return app


async def test_batch_resolve_all_found(mcp: FastMCP) -> None:
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"paperId": "p1", "title": "Paper 1"},
                    {"paperId": "p2", "title": "Paper 2"},
                ],
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["p1", "p2"]}
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 2
    assert data[0]["paper"]["paperId"] == "p1"


@pytest.mark.parametrize(
    "identifier", ["10.1038/Nature14539", "https://doi.org/10.1038/nature14539"]
)
async def test_batch_resolve_falls_back_for_a_doi_without_prefix(
    mcp: FastMCP, identifier: str
) -> None:
    """#486: a DOI is recognised as get_paper recognises it, not only DOI:."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        respx.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": [identifier]}
            )
    entry = json.loads(result.content[0].text)["results"][0]
    assert entry["source"] == "openalex"
    assert entry["paper"]["title"] == "Deep learning"


async def test_batch_resolve_openalex_fallback(mcp: FastMCP) -> None:
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/test").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": "W1",
                    "doi": "https://doi.org/10.1/test",
                    "title": "Found via OpenAlex",
                },
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["DOI:10.1/test"]}
            )
    data = json.loads(result.content[0].text)["results"]
    assert data[0].get("source") == "openalex"
    # The default preset is standard: the S2 keys, not the raw OpenAlex work.
    assert data[0]["paper"] == {
        "paperId": None,
        "title": "Found via OpenAlex",
        "year": None,
        "venue": None,
        "citationCount": None,
        "authors": [],
        "externalIds": {"DOI": "10.1/test", "OpenAlex": "W1"},
        "abstract": None,
    }


async def test_enrich_paper(mcp: FastMCP) -> None:
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/p1").mock(
            return_value=httpx.Response(
                200,
                json={"paperId": "p1", "externalIds": {"DOI": "10.1/test"}},
            )
        )
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/test").mock(
            return_value=httpx.Response(
                200,
                json={
                    "open_access": {"is_oa": True, "oa_status": "gold"},
                    "grants": [{"funder_display_name": "NSF"}],
                    "authorships": [],
                    "concepts": [],
                },
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "p1", "fields": ["oa_status", "funders"]},
            )
    data = json.loads(result.content[0].text)
    assert data["oa_status"] == "gold"
    assert data["funders"][0] == "NSF"


async def test_batch_resolve_upstream_error(mcp: FastMCP) -> None:
    """#942: an S2 failure ends each entry only S2 can answer, not the call."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(500, text="Internal Server Error")
        )
        async with Client(mcp) as client:
            result = await client.call_tool("batch_resolve", {"identifiers": ["p1"]})
    entry = json.loads(result.content[0].text)["results"][0]
    assert entry["identifier"] == "p1"
    assert entry["error"] == "upstream_error"
    assert entry["status"] == 500


async def test_batch_resolve_not_found_no_doi(mcp: FastMCP) -> None:
    """batch_resolve returns not_found when S2 returns None and no DOI prefix."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["some_id"]}
            )
    data = json.loads(result.content[0].text)["results"]
    assert data[0]["error"] == "not_found"
    assert data[0]["identifier"] == "some_id"


async def test_batch_resolve_retries_on_429(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """A rate limit is retried in-client rather than queued."""
    call_count = 0

    def _side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(200, json=[{"paperId": "p1", "title": "Paper 1"}])

    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(side_effect=_side_effect)

        @asynccontextmanager
        async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
            yield {"service": service}

        app = tasks_server("test", lifespan=lifespan)
        register_utility_tools(app, slow_jobs)

        async with Client(app) as client:
            result = await client.call_tool("batch_resolve", {"identifiers": ["p1"]})

    data = json.loads(result.content[0].text)
    # Assert the retry actually happened and produced the record. Checking
    # only that "queued" is absent would pass just as well if the retry were
    # deleted and the 429 surfaced as an error payload.
    assert call_count == 2, "expected the 429 to be retried in-client"
    assert data["results"][0]["paper"]["paperId"] == "p1"


async def test_enrich_paper_doi_prefix(mcp: FastMCP) -> None:
    """enrich_paper handles DOI: prefix without calling S2."""
    with respx.mock:
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/test").mock(
            return_value=httpx.Response(
                200,
                json={
                    "open_access": {"is_oa": False, "oa_status": "closed"},
                    "grants": [],
                    "authorships": [],
                    "concepts": [],
                },
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "DOI:10.1/test", "fields": ["oa_status"]},
            )
    data = json.loads(result.content[0].text)
    assert data["doi"] == "10.1/test"
    assert data["oa_status"] == "closed"


async def test_enrich_paper_s2_http_error(mcp: FastMCP) -> None:
    """A 5xx from S2 is an upstream error, not a missing paper (#945).

    ``badid`` is a kind only S2 resolves, so S2 is the route's only provider.
    """
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/badid").mock(
            return_value=httpx.Response(500, text="Server Error")
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "badid", "fields": ["oa_status"]},
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["retryable"] is True


async def test_enrich_paper_resolves_an_arxiv_id_while_s2_is_held(
    service: Service,
) -> None:
    """#945: with S2 first but cooling down, OpenAlex resolves the id."""
    s2_first(service)
    service.s2.limiter.cooldown(60)
    work = {**attention_work(), "open_access": {"is_oa": True, "oa_status": "green"}}
    with respx.mock(assert_all_called=False) as router:
        s2 = router.route(host="api.semanticscholar.org")
        router.get(attention_work_url()).mock(
            return_value=httpx.Response(200, json=work)
        )
        result = await enrich_paper("arXiv:1706.03762", ["oa_status"], service)
    assert not s2.called
    assert result["doi"] == ATTENTION_DOI
    assert result["oa_status"] == "green"


async def test_enrich_paper_takes_a_bare_doi_without_a_lookup(
    service: Service,
) -> None:
    """#945: a DOI is the enrichment key already, so no provider is asked."""
    with respx.mock(assert_all_called=False) as router:
        s2 = router.route(host="api.semanticscholar.org")
        enrich = router.get(nature_work_url()).mock(
            return_value=httpx.Response(200, json=nature_work())
        )
        result = await enrich_paper(
            nature_work()["doi"].removeprefix("https://doi.org/"),
            ["oa_status"],
            service,
        )
    assert not s2.called
    assert enrich.call_count == 1
    assert "error" not in result


async def test_enrich_paper_no_doi(mcp: FastMCP) -> None:
    """enrich_paper returns no_doi when S2 paper has no DOI."""
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/nodoi").mock(
            return_value=httpx.Response(
                200,
                json={"paperId": "nodoi", "externalIds": {}},
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "nodoi", "fields": ["oa_status"]},
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "no_doi"
    assert data["identifier"] == "nodoi"


async def test_enrich_paper_not_found_in_openalex(mcp: FastMCP) -> None:
    """enrich_paper returns not_found_in_openalex when OA has no data."""
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/p1").mock(
            return_value=httpx.Response(
                200,
                json={"paperId": "p1", "externalIds": {"DOI": "10.1/missing"}},
            )
        )
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/missing").mock(
            return_value=httpx.Response(404)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "p1", "fields": ["oa_status"]},
            )
    data = json.loads(result.content[0].text)
    assert data["error"] == "not_found_in_openalex"
    assert data["doi"] == "10.1/missing"


async def test_enrich_paper_affiliations_and_concepts(mcp: FastMCP) -> None:
    """enrich_paper returns affiliations and concepts fields."""
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/p2").mock(
            return_value=httpx.Response(
                200,
                json={"paperId": "p2", "externalIds": {"DOI": "10.1/aff"}},
            )
        )
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/aff").mock(
            return_value=httpx.Response(
                200,
                json={
                    "authorships": [
                        {
                            "institutions": [
                                {"display_name": "MIT"},
                                {"display_name": "Stanford"},
                            ]
                        }
                    ],
                    "concepts": [
                        {"display_name": "AI", "score": 0.95},
                        {"display_name": "NLP", "score": 0.85},
                    ],
                    "grants": [],
                    "open_access": {},
                },
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "p2", "fields": ["affiliations", "concepts"]},
            )
    data = json.loads(result.content[0].text)
    assert "MIT" in data["affiliations"]
    assert "Stanford" in data["affiliations"]
    assert data["concepts"][0]["name"] == "AI"
    assert data["concepts"][0]["score"] == 0.95
    assert data["concepts"][1]["name"] == "NLP"


async def test_enrich_paper_retries_on_429(
    service: Service,
    slow_jobs: Jobs,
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
            json={"paperId": "p1", "externalIds": {"DOI": "10.1/q"}},
        )

    with respx.mock:
        respx.get(f"{S2_BASE}/paper/p1").mock(side_effect=_side_effect)
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/q").mock(
            return_value=httpx.Response(
                200,
                json={
                    "open_access": {"is_oa": True, "oa_status": "gold"},
                    "grants": [],
                    "authorships": [],
                    "concepts": [],
                },
            )
        )

        @asynccontextmanager
        async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
            yield {"service": service}

        app = tasks_server("test", lifespan=lifespan)
        register_utility_tools(app, slow_jobs)

        async with Client(app) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "p1", "fields": ["oa_status"]},
            )

    data = json.loads(result.content[0].text)
    # Assert the enrichment landed. `"queued" not in data` alone would be
    # vacuous here: an exhausted 429 returns an error payload, which has no
    # "queued" key either.
    assert call_count == 2, "expected the 429 to be retried in-client"
    assert data["oa_status"] == "gold"


# ---------------------------------------------------------------------------
# batch_resolve patent support tests
# ---------------------------------------------------------------------------


async def test_batch_resolve_detects_patent(
    mcp_with_epo: FastMCP,
) -> None:
    """batch_resolve auto-detects patent numbers and routes to EPO."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "batch_resolve",
            {"identifiers": ["EP1234567A1"]},
        )
    data = json.loads(result.content[0].text)["results"]
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["source_type"] == "patent"
    assert "patent" in data[0]
    assert data[0]["patent"]["title"] == "Test Patent"


async def test_batch_resolve_mixed_papers_and_patents(
    mcp_with_epo: FastMCP, service: Service
) -> None:
    """batch_resolve handles mixed paper and patent identifiers."""
    s2_first(service)
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[{"paperId": "p1", "title": "Paper 1"}],
            )
        )
        async with Client(mcp_with_epo) as client:
            result = await client.call_tool(
                "batch_resolve",
                {"identifiers": ["DOI:10.1234/test", "EP1234567A1"]},
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 2
    # First is a paper (DOI)
    assert "paper" in data[0]
    assert data[0]["identifier"] == "DOI:10.1234/test"
    # Second is a patent
    assert data[1]["source_type"] == "patent"
    assert "patent" in data[1]
    assert data[1]["identifier"] == "EP1234567A1"


async def test_batch_resolve_patent_epo_not_configured(
    mcp: FastMCP,
) -> None:
    """batch_resolve returns epo_not_configured when EPO client is None."""
    async with Client(mcp) as client:
        result = await client.call_tool(
            "batch_resolve",
            {"identifiers": ["EP1234567A1"]},
        )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    assert data[0]["error"] == "epo_not_configured"
    assert data[0]["source_type"] == "patent"


async def test_batch_resolve_patent_resolve_failed(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """batch_resolve returns resolve_failed when EPO raises an exception."""
    service.epo = _make_epo_client(raise_on_biblio=RuntimeError("EPO down"))

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_utility_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "batch_resolve",
            {"identifiers": ["EP1234567A1"]},
        )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    assert data[0]["error"] == "resolve_failed"
    assert data[0]["source_type"] == "patent"


async def test_batch_resolve_patent_not_found_empty_biblio(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """batch_resolve returns not_found when biblio has no title or applicants."""
    service.epo = _make_epo_client(
        biblio_result={"title": "", "applicants": {"original": [], "standardised": []}}
    )

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_utility_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "batch_resolve",
            {"identifiers": ["EP1234567A1"]},
        )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    assert data[0]["error"] == "not_found"
    assert data[0]["source_type"] == "patent"


async def test_batch_resolve_preserves_order_with_patents(
    mcp_with_epo: FastMCP,
) -> None:
    """batch_resolve preserves original order when mixing papers and patents."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"paperId": "p1", "title": "Paper 1"},
                    {"paperId": "p2", "title": "Paper 2"},
                ],
            )
        )
        async with Client(mcp_with_epo) as client:
            result = await client.call_tool(
                "batch_resolve",
                {
                    "identifiers": [
                        "p1",
                        "EP1234567A1",
                        "p2",
                    ]
                },
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 3
    assert data[0]["identifier"] == "p1"
    assert "paper" in data[0]
    assert data[1]["identifier"] == "EP1234567A1"
    assert data[1]["source_type"] == "patent"
    assert data[2]["identifier"] == "p2"
    assert "paper" in data[2]


async def test_batch_resolve_patent_throttled_degrades_that_entry(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """An EPO throttle degrades that entry rather than queueing the batch."""
    from scholar_mcp._epo_client import EpoRateLimitedError

    service.epo = _make_epo_client(raise_on_biblio=EpoRateLimitedError("red"))

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_utility_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "batch_resolve",
            {"identifiers": ["EP1234567A1"]},
        )
    data = json.loads(result.content[0].text)["results"]
    assert data[0]["source_type"] == "patent"
    # A throttle that outlasts the backoff degrades this entry rather than
    # failing the batch, and names the state instead of the generic
    # "resolve_failed" every EPO failure used to collapse into.
    assert data[0]["error"] == "rate_limited"
    assert data[0]["retryable"] is True


OL_BASE = "https://openlibrary.org"

_OL_EDITION = {
    "title": "Design Patterns",
    "publishers": ["Addison-Wesley"],
    "publish_date": "1994",
    "isbn_10": ["0201633612"],
    "isbn_13": ["9780201633610"],
    "number_of_pages": 395,
    "works": [{"key": "/works/OL1168083W"}],
    "key": "/books/OL1429049M",
    "subjects": ["Software patterns"],
}


async def test_batch_resolve_isbn(mcp: FastMCP) -> None:
    """ISBN: prefixed identifiers are routed to Open Library, not S2."""
    with respx.mock:
        respx.get(f"{OL_BASE}/isbn/9780201633610.json").mock(
            return_value=httpx.Response(200, json=_OL_EDITION)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve",
                {"identifiers": ["ISBN:9780201633610"]},
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    assert data[0]["source_type"] == "book"
    assert data[0]["book"]["title"] == "Design Patterns"
    assert data[0]["book"]["isbn_13"] == "9780201633610"


async def test_batch_resolve_isbn_not_found(mcp: FastMCP) -> None:
    """ISBN: identifier returns not_found when Open Library has no match."""
    with respx.mock:
        respx.get(f"{OL_BASE}/isbn/9780000000000.json").mock(
            return_value=httpx.Response(404)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve",
                {"identifiers": ["ISBN:9780000000000"]},
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    assert data[0]["error"] == "not_found"
    assert data[0]["source_type"] == "book"


@pytest.mark.parametrize(
    "failure",
    [
        {"side_effect": httpx.ConnectError("reset")},
        {"return_value": httpx.Response(503)},
    ],
    ids=["connect", "503"],
)
async def test_batch_resolve_isbn_open_library_unreachable(
    mcp: FastMCP, failure: dict[str, Any]
) -> None:
    """One unanswered lookup marks its own entry, retryable, not the batch."""
    with respx.mock:
        respx.get(f"{OL_BASE}/isbn/9780201633610.json").mock(**failure)
        respx.get(f"{OL_BASE}/isbn/9780000000000.json").mock(
            return_value=httpx.Response(404)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve",
                {"identifiers": ["ISBN:9780201633610", "ISBN:9780000000000"]},
            )
    first, second = json.loads(result.content[0].text)["results"]
    assert first["error"] == "upstream_error"
    assert first["retryable"] is True
    assert first["identifier"] == "ISBN:9780201633610"
    assert first["source_type"] == "book"
    assert second["error"] == "not_found"


async def test_batch_resolve_mixed_papers_and_isbn(mcp: FastMCP) -> None:
    """batch_resolve handles a mix of paper IDs and ISBNs in correct order."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200, json=[{"paperId": "abc", "title": "Paper A"}]
            )
        )
        respx.get(f"{OL_BASE}/isbn/9780201633610.json").mock(
            return_value=httpx.Response(200, json=_OL_EDITION)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve",
                {"identifiers": ["abc", "ISBN:9780201633610"]},
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 2
    assert data[0]["identifier"] == "abc"
    assert "paper" in data[0]
    assert data[1]["identifier"] == "ISBN:9780201633610"
    assert data[1]["source_type"] == "book"


# ---------------------------------------------------------------------------
# batch_resolve chapter integration tests
# ---------------------------------------------------------------------------


async def test_batch_resolve_chapter_hint_parsed(
    mcp: FastMCP, service: Service
) -> None:
    """batch_resolve attaches parsed chapter_info when chapter hints exist."""
    s2_first(service)
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[{"paperId": "p1", "title": "Deep Learning"}],
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve",
                {"identifiers": ["DOI:10.1/ch3 Ch. 3, pp. 45-67"]},
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    assert "paper" in data[0]
    assert "chapter_info" in data[0]
    ci = data[0]["chapter_info"]
    assert ci["citation_source"] == "parsed"
    assert ci["chapter_number"] == 3
    assert ci["page_start"] == 45
    assert ci["page_end"] == 67


async def test_batch_resolve_chapter_parent_title_and_isbn(
    mcp: FastMCP, service: Service
) -> None:
    """parent_title and isbn from citation text flow into chapter_info."""
    s2_first(service)
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[{"paperId": "p1", "title": "Chapter Title"}],
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve",
                {
                    "identifiers": [
                        "DOI:10.1/ch5 Ch. 5, pp. 100-120, "
                        "In: Deep Learning, ISBN: 978-0-262-03561-3"
                    ]
                },
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    ci = data[0]["chapter_info"]
    assert ci["citation_source"] == "parsed"
    assert ci["chapter_number"] == 5
    assert ci["page_start"] == 100
    assert ci["page_end"] == 120
    assert ci["parent_title"] == "Deep Learning"
    assert ci["isbn"] == "9780262035613"


async def test_batch_resolve_no_chapter_info(mcp: FastMCP) -> None:
    """batch_resolve does not attach chapter_info for plain identifiers."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200,
                json=[{"paperId": "p1", "title": "Regular Paper"}],
            )
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve",
                {"identifiers": ["p1"]},
            )
    data = json.loads(result.content[0].text)["results"]
    assert len(data) == 1
    assert "paper" in data[0]
    assert "chapter_info" not in data[0]


@pytest.mark.respx(base_url=S2_BASE)
async def test_batch_resolve_promotes_when_slow(
    respx_mock: respx.MockRouter, service: Service, jobs: Jobs
) -> None:
    """A slow batch is promoted and the ordered results arrive by polling."""

    async def slow(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return httpx.Response(200, json=[{"paperId": "b1", "title": "Batched"}])

    respx_mock.post("/paper/batch").mock(side_effect=slow)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_utility_tools(app, jobs, config_of(jobs))
    register_job_tools(app, jobs)

    async with PlainClient(app) as client:
        result = await client.call_tool("batch_resolve", {"identifiers": ["b1"]})
        handle = json.loads(result.content[0].text)
        assert handle["status"] == "working"
        assert handle["poll_with"] == "get_job_result"

        for _ in range(40):
            polled = await client.call_tool(
                "get_job_result", {"job_id": handle["job_id"]}
            )
            settled = json.loads(polled.content[0].text)
            if settled["status"] != "working":
                break
            await asyncio.sleep(0.05)

    assert settled["status"] == "completed"
    assert settled["result"]["results"][0]["paper"]["paperId"] == "b1"


async def test_batch_resolve_reports_quota_exhaustion_per_entry(
    service: Service, slow_jobs: Jobs
) -> None:
    """An exhausted EPO quota names itself in that entry, and only that entry.

    Two behaviours meet here. The condition must not be swallowed into the
    generic `"resolve_failed"` — the swallow fixed for the single-patent
    tools in #313, which this module still had. And it must not propagate
    either: this tool resolves identifiers independently, so failing the
    whole batch over one patent would lose the papers alongside it.
    """
    from scholar_mcp._epo_client import EpoQuotaExhaustedError

    epo = MagicMock(spec=EpoClient)
    epo.get_biblio = AsyncMock(side_effect=EpoQuotaExhaustedError)
    service.epo = epo

    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[{"paperId": "ok1"}])
        )

        @asynccontextmanager
        async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
            yield {"service": service}

        app = tasks_server("test", lifespan=lifespan)
        register_utility_tools(app, slow_jobs)

        async with Client(app) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["ok1", "EP1234567A1"]}
            )

    entries = json.loads(result.content[0].text)["results"]
    assert entries[0]["paper"]["paperId"] == "ok1", "the paper must survive"
    assert entries[1]["error"] == "epo_unavailable"
    assert entries[1]["retryable"] is False


async def test_enrich_paper_reports_a_sustained_rate_limit_as_retryable(
    service: Service,
) -> None:
    """A persistent 429 returns a retryable result before job expiry."""
    config = JobsConfig(soft_deadline_s=1, result_ttl_s=0.18)
    jobs = build_jobs(ServerConfig(kv_store_url="memory://"), config)
    with respx.mock:
        respx.get(f"{S2_BASE}/paper/p1").mock(return_value=httpx.Response(429))

        @asynccontextmanager
        async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
            yield {"service": service}

        app = tasks_server("test", lifespan=lifespan)
        register_utility_tools(app, jobs, config)

        async with PlainClient(app) as client:
            result = await client.call_tool(
                "enrich_paper", {"identifier": "p1", "fields": ["oa_status"]}
            )
            handle = json.loads(result.content[0].text)
            while True:
                record = await jobs.poll(handle["job_id"])
                if record["status"] == "completed":
                    break
                await asyncio.sleep(0.01)

    data = record["result"]
    assert data["error"] == "rate_limited"
    assert data["retryable"] is True


async def test_enrich_paper_direct_call_reports_exhausted_429(
    service: Service,
) -> None:
    """Direct Python calls retain a retryable result after finite S2 retries."""
    with respx.mock:
        route = respx.get(f"{S2_BASE}/paper/p1").mock(return_value=httpx.Response(429))
        result = await enrich_paper("p1", ["oa_status"], service)

    assert route.call_count == 4
    assert result["error"] == "rate_limited"
    assert result["identifier"] == "p1"
    assert result["retryable"] is True
    assert result["source"] == "s2"


# ---------------------------------------------------------------------------
# #478: the OpenAlex fallback answers in the requested S2 field set
# ---------------------------------------------------------------------------

# Trimmed from api.openalex.org/works/doi:10.1038/nature14539 (2026-09-28),
# with a short abstract and a PDF location added to exercise those paths.
_OA_WORK = {
    "id": "https://openalex.org/W2919115771",
    "doi": "https://doi.org/10.1038/nature14539",
    "title": "Deep learning",
    "display_name": "Deep learning",
    "publication_year": 2015,
    "cited_by_count": 85142,
    "referenced_works_count": 54,
    "ids": {
        "openalex": "https://openalex.org/W2919115771",
        "doi": "https://doi.org/10.1038/nature14539",
        "mag": "2919115771",
        "pmid": "https://pubmed.ncbi.nlm.nih.gov/26017442",
    },
    "primary_location": {"source": {"display_name": "Nature"}},
    "best_oa_location": {"pdf_url": "https://hal.science/hal-04206682/document"},
    "open_access": {"is_oa": True, "oa_status": "green"},
    "authorships": [
        {"author": {"display_name": "Yann LeCun"}},
        {"author": {"display_name": "Yoshua Bengio"}},
    ],
    "abstract_inverted_index": {
        "Deep": [0],
        "learning": [1, 4],
        "is": [2],
        "about": [3],
    },
    "mesh": [{"descriptor_name": "Algorithms"}] * 3,
}


async def _resolve_via_openalex(
    mcp: FastMCP, work: dict[str, Any], fields: str, doi: str = "10.1038/nature14539"
) -> dict[str, Any]:
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        respx.get(f"{OA_BASE}/works/https://doi.org/{doi}").mock(
            return_value=httpx.Response(200, json=work)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": [f"DOI:{doi}"], "fields": fields}
            )
    entry = json.loads(result.content[0].text)["results"][0]
    assert entry["source"] == "openalex"
    return cast("dict[str, Any]", entry["paper"])


async def test_openalex_fallback_compact_has_exactly_the_compact_keys(
    mcp: FastMCP,
) -> None:
    paper = await _resolve_via_openalex(mcp, _OA_WORK, "compact")
    assert paper == {
        "paperId": None,
        "title": "Deep learning",
        "year": 2015,
        "venue": "Nature",
        "citationCount": 85142,
    }


async def test_openalex_fallback_standard_maps_authors_ids_and_abstract(
    mcp: FastMCP,
) -> None:
    paper = await _resolve_via_openalex(mcp, _OA_WORK, "standard")
    assert paper["authors"] == [
        {"authorId": None, "name": "Yann LeCun"},
        {"authorId": None, "name": "Yoshua Bengio"},
    ]
    assert paper["externalIds"] == {
        "DOI": "10.1038/nature14539",
        "MAG": "2919115771",
        "PubMed": "26017442",
        "OpenAlex": "W2919115771",
    }
    assert paper["abstract"] == "Deep learning is about learning"
    assert "mesh" not in paper


async def test_openalex_fallback_full_takes_only_a_pdf_url(mcp: FastMCP) -> None:
    paper = await _resolve_via_openalex(mcp, _OA_WORK, "full")
    assert paper["openAccessPdf"] == {
        "url": "https://hal.science/hal-04206682/document",
        "status": "GREEN",
        "license": None,
    }
    assert paper["referenceCount"] == 54
    assert paper["tldr"] is None
    assert paper["fieldsOfStudy"] is None

    # A landing page is not a PDF: no pdf_url means no openAccessPdf (#484).
    landing_only = {
        **_OA_WORK,
        "best_oa_location": {"pdf_url": None, "landing_page_url": "https://x.org/"},
        "referenced_works_count": None,
        "referenced_works": ["https://openalex.org/W1", "https://openalex.org/W2"],
    }
    paper = await _resolve_via_openalex(mcp, landing_only, "full", doi="10.1/landing")
    assert paper["openAccessPdf"] is None
    assert paper["referenceCount"] == 2


async def test_openalex_fallback_tolerates_missing_objects(mcp: FastMCP) -> None:
    sparse = {
        "id": "https://openalex.org/W1",
        "title": "Sparse",
        "primary_location": None,
        "best_oa_location": None,
        "ids": None,
        "authorships": None,
        "abstract_inverted_index": None,
    }
    paper = await _resolve_via_openalex(mcp, sparse, "full")
    assert paper["venue"] is None
    assert paper["authors"] == []
    assert paper["externalIds"] == {"OpenAlex": "W1"}
    assert paper["abstract"] is None
    assert paper["openAccessPdf"] is None
    assert paper["referenceCount"] is None


async def test_openalex_fallback_reads_the_openalex_cache(
    mcp: FastMCP, service: Service
) -> None:
    """A work already cached for enrichment answers without a request."""
    await service.cache.set_openalex("10.1038/nature14539", _OA_WORK)
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        oa_route = respx.get(f"{OA_BASE}/works/https://doi.org/10.1038/nature14539")
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["DOI:10.1038/nature14539"]}
            )
    assert not oa_route.called
    paper = json.loads(result.content[0].text)["results"][0]["paper"]
    assert paper["title"] == "Deep learning"


async def test_openalex_fallback_miss_is_not_found_and_not_cached(
    mcp: FastMCP, service: Service
) -> None:
    """A DOI neither S2 nor OpenAlex knows is not_found, and nothing is cached."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/missing").mock(
            return_value=httpx.Response(404)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["DOI:10.1/missing"]}
            )
    entry = json.loads(result.content[0].text)["results"][0]
    assert entry == {"identifier": "DOI:10.1/missing", "error": "not_found"}
    assert await service.cache.get_openalex("10.1/missing") is None


@pytest.mark.parametrize(
    ("status", "error", "retryable"),
    [(429, "rate_limited", True), (403, "openalex_unavailable", False)],
    ids=["throttled", "key-rejected"],
)
async def test_enrich_paper_openalex_refusal_is_not_not_found(
    mcp: FastMCP, service: Service, status: int, error: str, retryable: bool
) -> None:
    """A refused OpenAlex call is reported as such, never as not_found_in_openalex."""
    with respx.mock:
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/x").mock(
            return_value=httpx.Response(status, json={"error": "key_not_activated"})
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "enrich_paper",
                {"identifier": "DOI:10.1/x", "fields": ["oa_status"]},
            )
    data = json.loads(result.content[0].text)
    assert data == {"error": error, "doi": "10.1/x", "retryable": retryable}
    assert await service.cache.get_openalex("10.1/x") is None


@pytest.mark.parametrize(
    ("status", "error", "retryable"),
    [(429, "rate_limited", True), (403, "openalex_unavailable", False)],
    ids=["throttled", "key-rejected"],
)
async def test_openalex_fallback_refusal_is_not_not_found(
    mcp: FastMCP, service: Service, status: int, error: str, retryable: bool
) -> None:
    """batch_resolve reports a refused OpenAlex fallback, not not_found."""
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[None])
        )
        respx.get(f"{OA_BASE}/works/https://doi.org/10.1/x").mock(
            return_value=httpx.Response(status)
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["DOI:10.1/x"]}
            )
    entry = json.loads(result.content[0].text)["results"][0]
    assert entry == {
        "identifier": "DOI:10.1/x",
        "error": error,
        "retryable": retryable,
    }
    assert await service.cache.get_openalex("10.1/x") is None


def _ops_404() -> Exception:
    """The HTTPError python-epo-ops-client raises for a 404."""
    import requests

    response = requests.Response()
    response.status_code = 404
    return requests.HTTPError("404 Client Error", response=response)


async def test_batch_resolve_patent_404_is_not_found(
    service: Service, slow_jobs: Jobs, caplog: pytest.LogCaptureFixture
) -> None:
    """#728: OPS's 404 for a nonexistent publication is not_found, at INFO."""
    import logging

    service.epo = _make_epo_client(raise_on_biblio=_ops_404())

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_utility_tools(app, slow_jobs)
    with caplog.at_level(logging.INFO, logger="scholar_mcp._tools_utility"):
        async with Client(app) as client:
            result = await client.call_tool(
                "batch_resolve", {"identifiers": ["EP99999999A1"]}
            )
    entry = json.loads(result.content[0].text)["results"][0]
    assert entry["error"] == "not_found"
    assert entry["source_type"] == "patent"
    records = [r for r in caplog.records if r.getMessage().startswith("batch_patent")]
    assert [(r.levelname, r.getMessage()) for r in records] == [
        ("INFO", "batch_patent_not_found id=EP99999999A1")
    ]


@pytest.mark.parametrize(
    "s2_id",
    [
        "ca1234567890abcdef1234567890abcdef123456",
        "de0f3b9c2a1e4d5b6c7a8e9f0a1b2c3d4e5f6a7b",
    ],
)
async def test_batch_resolve_routes_hex_s2_id_to_s2(
    mcp_with_epo: FastMCP, s2_id: str
) -> None:
    """#699: a 40-hex S2 id that starts like an office code never reaches EPO."""
    with respx.mock:
        route = respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(
                200, json=[{"paperId": s2_id, "title": "An S2 paper"}]
            )
        )
        async with Client(mcp_with_epo) as client:
            result = await client.call_tool("batch_resolve", {"identifiers": [s2_id]})
        assert json.loads(route.calls.last.request.content)["ids"] == [s2_id]
    data = json.loads(result.content[0].text)["results"]
    assert data[0]["paper"]["title"] == "An S2 paper"
    assert data[0].get("source_type") != "patent"
