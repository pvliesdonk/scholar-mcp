"""Tests for search_patents and get_patent MCP tools."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
import requests
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs, register_job_tools

from scholar_mcp._docling_client import DoclingClient
from scholar_mcp._epo_client import (
    EpoClient,
    EpoQuotaExhaustedError,
    EpoRateLimitedError,
    EpoUnavailableError,
)
from scholar_mcp._record_types import PatentRecord
from scholar_mcp._tools_patent import (
    _build_cql,
    _fetch_patent_sections,
    register_patent_tools,
)
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.conversions import converted
from tests.fixtures.jobs import config_of
from tests.fixtures.mocks import install, mocked
from tests.fixtures.routes import route

# ---------------------------------------------------------------------------
# Inline fixtures
# ---------------------------------------------------------------------------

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

_SEARCH_RESULT = {
    "total_count": 1,
    "references": [
        {"country": "EP", "number": "1234567", "kind": "A1"},
    ],
}


# ---------------------------------------------------------------------------
# _build_cql unit tests
# ---------------------------------------------------------------------------


def test_build_cql_basic_query() -> None:
    """A multi-word query matches all its words in title or abstract (#819)."""
    cql = _build_cql("machine learning")
    assert cql == 'ta all "machine learning"'


def test_build_cql_single_word_query_keeps_equality() -> None:
    """A one-word query needs no relation beyond ``=``."""
    assert _build_cql("battery") == 'ta="battery"'


def test_build_cql_query_words_match_in_any_order() -> None:
    """The words of #819's probes reach EPO as one all-words clause, not a phrase.

    ``ta="validation software bill of materials"`` matched 0 where the same
    words as ``software bill of materials`` matched 91: OPS read the quoted
    string as a phrase.
    """
    assert (
        _build_cql("validation software bill of materials")
        == 'ta all "validation software bill of materials"'
    )


def test_build_cql_quoted_run_is_a_phrase() -> None:
    """A double-quoted run in the query is matched as a phrase, the rest as words."""
    cql = _build_cql('"bill of materials"  sbom validation')
    assert cql == 'ta="bill of materials" AND ta all "sbom validation"'


def test_build_cql_query_of_only_a_phrase() -> None:
    """A query that is one quoted phrase produces only the phrase clause."""
    assert _build_cql('"software bill of materials"') == (
        'ta="software bill of materials"'
    )


def test_build_cql_blank_query_is_no_criterion() -> None:
    """A query with no words is no criterion, not an empty phrase."""
    with pytest.raises(ValueError, match="At least one search criterion"):
        _build_cql('  ""  ')


def test_build_cql_with_applicant() -> None:
    """Applicant name is appended as pa= field."""
    cql = _build_cql("neural networks", applicant="ACME Corp")
    assert 'ta all "neural networks"' in cql
    assert 'pa all "ACME Corp"' in cql
    assert " AND " in cql


def test_build_cql_with_inventor() -> None:
    """An inventor's names match in any order, as EPO stores surname first."""
    cql = _build_cql("polymer synthesis", inventor="Jane Doe")
    assert 'in all "Jane Doe"' in cql


def test_build_cql_with_cpc() -> None:
    """CPC classification code is appended as cpc= field."""
    cql = _build_cql("battery", cpc_classification="H01M10/00")
    assert 'cpc="H01M10/00"' in cql


def test_build_cql_with_jurisdiction() -> None:
    """Jurisdiction code is appended as quoted pn= field."""
    cql = _build_cql("fuel cell", jurisdiction="EP")
    assert 'pn="EP"' in cql


def test_build_cql_date_range_both() -> None:
    """Both date_from and date_to produce 'within' expression."""
    cql = _build_cql("solar panel", date_from="2020-01-01", date_to="2023-12-31")
    assert 'pd within "20200101,20231231"' in cql


def test_build_cql_date_range_from_only() -> None:
    """Only date_from produces >= expression."""
    cql = _build_cql("wind turbine", date_from="2021-06-01")
    assert "pd >= 20210601" in cql


def test_build_cql_date_range_to_only() -> None:
    """Only date_to produces <= expression."""
    cql = _build_cql("superconductor", date_to="2022-12-31")
    assert "pd <= 20221231" in cql


def test_build_cql_date_type_filing() -> None:
    """Filing date type uses ad= field."""
    cql = _build_cql("semiconductor", date_from="2020-01-01", date_type="filing")
    assert "ad >= 20200101" in cql


def test_build_cql_date_type_priority() -> None:
    """Priority date type uses prd= field."""
    cql = _build_cql("optical fiber", date_to="2021-12-31", date_type="priority")
    assert "prd <= 20211231" in cql


def test_build_cql_all_params() -> None:
    """All parameters produce a well-formed AND-joined CQL expression."""
    cql = _build_cql(
        "CRISPR",
        cpc_classification="C12N15/00",
        applicant="BioTech Inc",
        inventor="Alice Smith",
        date_from="2018-01-01",
        date_to="2023-12-31",
        date_type="publication",
        jurisdiction="WO",
    )
    parts = cql.split(" AND ")
    assert len(parts) == 6
    assert any('ta="CRISPR"' in p for p in parts)
    assert any('cpc="C12N15/00"' in p for p in parts)
    assert any('pa all "BioTech Inc"' in p for p in parts)
    assert any('in all "Alice Smith"' in p for p in parts)
    assert any("pd within" in p for p in parts)
    assert any('pn="WO"' in p for p in parts)


def test_build_cql_strips_dashes_from_dates() -> None:
    """Date strings like '2020-01-01' are normalised to '20200101'."""
    cql = _build_cql("test", date_from="2020-01-01")
    assert "20200101" in cql
    assert "-" not in cql.split("pd")[1]


def test_build_cql_quotes_cannot_break_out_of_a_clause() -> None:
    """A quote meant to close the string early yields only quoted terms."""
    cql = _build_cql('solar" OR ti="hack')
    assert cql == 'ta="OR ti=" AND ta all "solar hack"'


def test_build_cql_escapes_backslashes() -> None:
    """A backslash in the caller's words is escaped inside the CQL string."""
    assert _build_cql("solar\\ cell") == 'ta all "solar\\\\ cell"'


def test_build_cql_drops_quotes_from_names() -> None:
    """Quotes in an applicant name are dropped rather than ending the string."""
    assert _build_cql(applicant='ACME "Corp"') == 'pa all "ACME Corp"'


def test_build_cql_jurisdiction_escapes_injection() -> None:
    """Jurisdiction value is quoted and escaped to prevent CQL injection."""
    cql = _build_cql("test", jurisdiction="EP OR ti=*")
    # The injected payload should be inside quotes, not a separate clause
    assert 'pn="EP OR ti=*"' in cql


def test_build_cql_date_from_rejects_non_numeric() -> None:
    """date_from with non-numeric content raises ValueError."""
    with pytest.raises(ValueError, match="Invalid date_from"):
        _build_cql("test", date_from="20200101 OR ti=hack")


def test_build_cql_date_to_rejects_non_numeric() -> None:
    """date_to with non-numeric content raises ValueError."""
    with pytest.raises(ValueError, match="Invalid date_to"):
        _build_cql("test", date_to="not-a-date")


def test_build_cql_inventor_only_omits_ta() -> None:
    """Inventor-only search produces just in= without a ta= clause."""
    cql = _build_cql(inventor="Smith")
    assert cql == 'in="Smith"'
    assert "ta=" not in cql


def test_build_cql_applicant_only_omits_ta() -> None:
    """Applicant-only search produces just pa= without a ta= clause."""
    cql = _build_cql(applicant="ACME Corp")
    assert cql == 'pa all "ACME Corp"'
    assert "ta" not in cql


def test_build_cql_no_criteria_raises() -> None:
    """Calling _build_cql with no criteria raises ValueError."""
    with pytest.raises(ValueError, match="At least one search criterion"):
        _build_cql()


# ---------------------------------------------------------------------------
# FastMCP fixture helpers
# ---------------------------------------------------------------------------


def _make_epo_client(
    *,
    search_result: dict[str, Any] | None = None,
    biblio_result: dict[str, Any] | None = None,
    claims_result: str = "1. A method for testing.",
    description_result: str = "Test description text.",
    family_result: list[dict[str, str]] | None = None,
    legal_result: list[dict[str, str]] | None = None,
    citations_result: dict[str, Any] | None = None,
    raise_on_search: Exception | None = None,
    raise_on_biblio: Exception | None = None,
) -> EpoClient:
    """Return a mock EpoClient with configurable responses."""
    mock_ops = MagicMock()
    client = EpoClient(consumer_key="k", consumer_secret="s", _client=mock_ops)
    if raise_on_search is not None:
        install(client, "search", AsyncMock(side_effect=raise_on_search))
    else:
        install(
            client, "search", AsyncMock(return_value=search_result or _SEARCH_RESULT)
        )
    if raise_on_biblio is not None:
        install(client, "get_biblio", AsyncMock(side_effect=raise_on_biblio))
    else:
        install(
            client,
            "get_biblio",
            AsyncMock(return_value=biblio_result or _BIBLIO_RESULT),
        )
    install(client, "get_claims", AsyncMock(return_value=claims_result))
    install(client, "get_description", AsyncMock(return_value=description_result))
    install(
        client,
        "get_family",
        AsyncMock(
            return_value=family_result
            or [
                {
                    "country": "EP",
                    "number": "1234567",
                    "kind": "A1",
                    "date": "2020-01-15",
                }
            ]
        ),
    )
    install(
        client,
        "get_legal",
        AsyncMock(
            return_value=legal_result
            or [{"date": "2020-01-15", "code": "PUB", "description": "Published"}]
        ),
    )
    install(
        client,
        "get_citations",
        AsyncMock(return_value=citations_result or {"patent_refs": [], "npl_refs": []}),
    )
    return client


@pytest.fixture
def epo_client() -> EpoClient:
    """Default mock EpoClient for tests."""
    return _make_epo_client()


@pytest.fixture
def mcp_with_epo(service: Service, epo_client: EpoClient, slow_jobs: Jobs) -> FastMCP:
    """FastMCP instance with patent tools and a mock EpoClient wired in."""
    service.epo = epo_client

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)
    return app


# ---------------------------------------------------------------------------
# search_patents tool tests
# ---------------------------------------------------------------------------


async def test_search_patents_returns_results(
    mcp_with_epo: FastMCP,
) -> None:
    """search_patents returns EPO search results as JSON."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool("search_patents", {"query": "machine learning"})
    data = json.loads(result.content[0].text)
    assert data["total_count"] == 1
    assert data["references"][0]["country"] == "EP"


async def test_search_patents_no_criteria_returns_error(
    mcp_with_epo: FastMCP,
) -> None:
    """search_patents with no criteria returns an invalid_query error."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool("search_patents", {})
    data = json.loads(result.content[0].text)
    assert data["error"] == "invalid_query"


async def test_search_patents_uses_cache(
    service: Service, epo_client: EpoClient, slow_jobs: Jobs
) -> None:
    """search_patents returns cached result without calling EPO API."""
    cql = 'ta all "cached query"'
    # Cache key includes CQL + range (default offset=0, limit=10 → range_begin=1, range_end=10)
    cache_key = f"{cql}|1-10"
    cached_data = {"total_count": 99, "references": []}
    await service.cache.set_patent_search(cache_key, cached_data)

    service.epo = epo_client

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("search_patents", {"query": "cached query"})
    data = json.loads(result.content[0].text)
    assert data["total_count"] == 99
    # EPO API should not have been called
    mocked(epo_client.search).assert_not_called()


async def test_search_patents_different_offsets_different_cache_entries(
    service: Service,
) -> None:
    """Different offsets produce distinct cache entries so pages don't collide."""
    from scholar_mcp._tools_patent import _build_cql

    cql = _build_cql("battery")
    page1_key = f"{cql}|1-5"
    page2_key = f"{cql}|6-10"
    page1_data = {"total_count": 100, "references": [{"page": 1}]}
    page2_data = {"total_count": 100, "references": [{"page": 2}]}

    await service.cache.set_patent_search(page1_key, page1_data)
    await service.cache.set_patent_search(page2_key, page2_data)

    cached1 = await service.cache.get_patent_search(page1_key)
    cached2 = await service.cache.get_patent_search(page2_key)

    assert cached1 is not None
    assert cached2 is not None
    assert cached1["references"][0]["page"] == 1
    assert cached2["references"][0]["page"] == 2
    # They must be independent entries
    assert cached1 != cached2


async def test_search_patents_retries_when_throttled(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """A throttled search is retried rather than handed back as an error."""
    call_count = 0

    async def _flaky_search(*args, **kwargs):  # type: ignore[no-untyped-def]  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise EpoRateLimitedError("yellow")
        return _SEARCH_RESULT

    epo = _make_epo_client()
    epo.search = _flaky_search  # type: ignore[method-assign]
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("search_patents", {"query": "throttled query"})
        inner = json.loads(result.content[0].text)

    assert call_count == 2, "expected the throttled first attempt to be retried"
    assert inner["total_count"] == 1


async def test_search_patents_with_filters(
    service: Service, epo_client: EpoClient, slow_jobs: Jobs
) -> None:
    """search_patents passes CQL filters to EPO client."""
    service.epo = epo_client

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        await client.call_tool(
            "search_patents",
            {
                "query": "battery",
                "applicant": "Tesla Inc",
                "cpc_classification": "H01M10/00",
                "jurisdiction": "EP",
            },
        )
    # Verify that the CQL passed to the EPO client contains the expected clauses
    call_args = mocked(epo_client.search).call_args
    cql_used = (
        call_args.args[0] if call_args.args else call_args.kwargs.get("cql_query", "")
    )
    assert 'ta="battery"' in cql_used
    assert 'pa all "Tesla Inc"' in cql_used
    assert 'cpc="H01M10/00"' in cql_used
    assert 'pn="EP"' in cql_used


async def test_search_patents_range_from_limit_offset(
    service: Service, epo_client: EpoClient, slow_jobs: Jobs
) -> None:
    """search_patents maps limit/offset to range_begin/range_end."""
    service.epo = epo_client

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        await client.call_tool(
            "search_patents", {"query": "test", "limit": 5, "offset": 10}
        )
    call_args = mocked(epo_client.search).call_args
    assert call_args.kwargs.get("range_begin") == 11  # offset+1 (1-based)
    assert call_args.kwargs.get("range_end") == 15  # offset+limit


# ---------------------------------------------------------------------------
# get_patent tool tests
# ---------------------------------------------------------------------------


async def test_get_patent_returns_biblio(
    mcp_with_epo: FastMCP,
) -> None:
    """get_patent returns bibliographic data as JSON."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP1234567A1"})
        data = json.loads(result.content[0].text)

    assert data["patent_number"] == "EP.1234567.A1"


async def test_get_patent_caches_result(
    service: Service, epo_client: EpoClient, slow_jobs: Jobs
) -> None:
    """get_patent stores biblio result in cache after first fetch."""
    service.epo = epo_client

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        await client.call_tool("get_patent", {"patent_number": "EP1234567A1"})

    cached = await service.cache.get_patent("EP.1234567.A1")
    assert cached is not None
    assert cached["title"] == "Test Patent"


async def test_get_patent_cache_hit_skips_api(
    service: Service, epo_client: EpoClient, slow_jobs: Jobs
) -> None:
    """get_patent returns cached biblio without calling EPO API."""
    cached_biblio: PatentRecord = {
        "title": "Cached Patent",
        "applicants": {"original": [], "standardised": ["CACHED CORP"]},
        "publication_number": "EP.9999999.B1",
    }
    await service.cache.set_patent("EP.9999999.B1", cached_biblio)

    service.epo = epo_client

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP9999999B1"})
    data = json.loads(result.content[0].text)
    assert data["biblio"]["title"] == "Cached Patent"
    mocked(epo_client.get_biblio).assert_not_called()


async def test_get_patent_invalid_number_returns_error(
    mcp_with_epo: FastMCP,
) -> None:
    """get_patent returns error JSON for an unparseable patent number."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool("get_patent", {"patent_number": "NOT_A_PATENT"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "invalid_patent_number"
    assert "detail" in data


async def test_get_patent_default_sections_biblio_only(
    service: Service, epo_client: EpoClient, slow_jobs: Jobs
) -> None:
    """get_patent defaults to sections=['biblio'] when none provided."""
    service.epo = epo_client

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP1234567A1"})
    data = json.loads(result.content[0].text)
    assert "biblio" in data
    # No other sections in Phase 1
    assert "claims" not in data
    assert "description" not in data


async def test_get_patent_with_claims_section(
    mcp_with_epo: FastMCP,
) -> None:
    """get_patent with sections=['biblio', 'claims'] returns both."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["biblio", "claims"]},
        )
    data = json.loads(result.content[0].text)
    assert "biblio" in data
    assert "claims" in data
    assert "method for testing" in data["claims"]


async def test_get_patent_claims_only(
    mcp_with_epo: FastMCP,
) -> None:
    """get_patent with sections=['claims'] returns claims without biblio."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["claims"]},
        )
    data = json.loads(result.content[0].text)
    assert "biblio" not in data
    assert "claims" in data


async def test_get_patent_citations_section_works(
    mcp_with_epo: FastMCP,
) -> None:
    """citations section is now available and returns citation data."""
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["biblio", "citations"]},
        )
    data = json.loads(result.content[0].text)
    assert "biblio" in data
    assert "citations" in data
    assert "notice" not in data


async def test_get_patent_empty_biblio_returns_error(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """get_patent returns error JSON when EPO returns empty/minimal biblio."""
    empty_biblio = {
        "title": "",
        "abstract": "",
        "applicants": {"original": [], "standardised": []},
        "inventors": {"original": [], "standardised": []},
        "publication_number": "",
        "publication_date": "",
        "filing_date": "",
        "priority_date": "",
        "family_id": "",
        "classifications": [],
        "url": "",
    }
    epo = _make_epo_client(biblio_result=empty_biblio)
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP1234567A1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "patent_not_found"
    assert "detail" in data
    # Empty result should not be cached
    cached = await service.cache.get_patent("EP.1234567.A1")
    assert cached is None


async def test_get_patent_not_found_without_biblio_section(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """get_patent returns not-found even when only non-biblio sections are requested."""
    empty_biblio = {
        "title": "",
        "abstract": "",
        "applicants": {"original": [], "standardised": []},
        "inventors": {"original": [], "standardised": []},
        "publication_number": "",
        "publication_date": "",
        "filing_date": "",
        "priority_date": "",
        "family_id": "",
        "classifications": [],
        "url": "",
    }
    epo = _make_epo_client(biblio_result=empty_biblio)
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["claims"]},
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "patent_not_found"


async def test_get_patent_retries_when_throttled(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """A throttled get_patent is retried, not queued; the record comes back."""
    call_count = 0

    async def _flaky_biblio(*args, **kwargs):  # type: ignore[no-untyped-def]  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise EpoRateLimitedError("red")
        return _BIBLIO_RESULT

    epo = _make_epo_client()
    epo.get_biblio = _flaky_biblio  # type: ignore[method-assign]
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP1234567A1"})
        data = json.loads(result.content[0].text)

    assert call_count == 2, "expected the throttled first attempt to be retried"
    assert data["patent_number"] == "EP.1234567.A1"


async def test_get_patent_no_epo_client_returns_error(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """get_patent returns error JSON when EPO client is not configured."""
    service.epo = None

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP1234567A1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_not_configured"


async def test_search_patents_no_epo_client_returns_error(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """search_patents returns error JSON when EPO client is not configured."""
    service.epo = None

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool("search_patents", {"query": "test"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_not_configured"


# ---------------------------------------------------------------------------
# _fetch_patent_sections unit tests
# ---------------------------------------------------------------------------


async def test_fetch_all_sections(service: Service) -> None:
    """All five sections are fetched concurrently and returned."""
    from scholar_mcp._patent_numbers import DocdbNumber

    epo = _make_epo_client()
    doc = DocdbNumber("EP", "1234567", "A1")
    result = await _fetch_patent_sections(
        doc=doc,
        sections=["biblio", "claims", "description", "family", "legal"],
        epo=epo,
        cache=service.cache,
    )
    assert result["patent_number"] == "EP.1234567.A1"
    assert result["biblio"]["title"] == "Test Patent"
    assert "method for testing" in result["claims"]
    assert "Test description" in result["description"]
    assert len(result["family"]) == 1
    assert len(result["legal"]) == 1


async def test_fetch_sections_uses_cache(service: Service) -> None:
    """Cached sections are returned without calling EPO API."""
    from scholar_mcp._patent_numbers import DocdbNumber

    epo = _make_epo_client()
    await service.cache.set_patent_claims("EP.1234567.A1", "Cached claims")
    doc = DocdbNumber("EP", "1234567", "A1")
    result = await _fetch_patent_sections(
        doc=doc,
        sections=["claims"],
        epo=epo,
        cache=service.cache,
    )
    assert result["claims"] == "Cached claims"
    mocked(epo.get_claims).assert_not_called()


async def test_fetch_sections_caches_results(service: Service) -> None:
    """Fetched sections are stored in cache."""
    from scholar_mcp._patent_numbers import DocdbNumber

    epo = _make_epo_client()
    doc = DocdbNumber("EP", "1234567", "A1")
    await _fetch_patent_sections(
        doc=doc,
        sections=["claims", "description", "family", "legal"],
        epo=epo,
        cache=service.cache,
    )
    assert await service.cache.get_patent_claims("EP.1234567.A1") is not None
    assert await service.cache.get_patent_description("EP.1234567.A1") is not None
    assert await service.cache.get_patent_family("EP.1234567.A1") is not None
    assert await service.cache.get_patent_legal("EP.1234567.A1") is not None


async def test_get_patent_all_sections_via_tool(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """get_patent tool returns all five sections via MCP client."""
    epo = _make_epo_client()
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {
                "patent_number": "EP1234567A1",
                "sections": ["biblio", "claims", "description", "family", "legal"],
            },
        )
    data = json.loads(result.content[0].text)
    assert "biblio" in data
    assert "claims" in data
    assert "description" in data
    assert "family" in data
    assert "legal" in data


# ---------------------------------------------------------------------------
# citations section tests
# ---------------------------------------------------------------------------


async def test_get_patent_citations_section(
    service: Service,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """get_patent with sections=['citations'] returns citation data."""
    route(service, "paper.lookup.batch=s2")
    citations_data = {
        "patent_refs": [{"country": "US", "number": "9876543", "kind": "B2"}],
        "npl_refs": [
            {"raw": "Smith, doi:10.1234/test", "doi": "10.1234/test"},
            {"raw": "Unknown reference", "doi": None},
        ],
    }
    epo = _make_epo_client(citations_result=citations_data)
    service.epo = epo
    # S2 knows no paper for the DOI. Stubbed so the NPL path never reaches the
    # live API: an anonymous, throttled call here once cost CI minutes (#548).
    batch_resolve = AsyncMock(return_value=[None])
    monkeypatch.setattr(service.s2, "batch_resolve", batch_resolve)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["citations"]},
        )
    data = json.loads(result.content[0].text)
    assert "citations" in data
    assert len(data["citations"]["patent_refs"]) == 1
    assert len(data["citations"]["npl_refs"]) == 2
    # Only the reference with a DOI is sent to S2; it resolves to nothing, so
    # the entry keeps its DOI and has no paper.
    assert batch_resolve.await_args is not None
    assert batch_resolve.await_args.args[0] == ["DOI:10.1234/test"]
    first = data["citations"]["npl_refs"][0]
    assert first["confidence"] is None
    assert first["doi"] == "10.1234/test"
    assert "paper" not in first


async def test_citations_npl_resolution_with_s2(
    service: Service,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NPL references with DOIs are resolved via S2 when available."""
    route(service, "paper.lookup.batch=s2")
    citations_data = {
        "patent_refs": [],
        "npl_refs": [
            {"raw": "Smith, doi:10.1234/test", "doi": "10.1234/test"},
            {"raw": "No DOI here", "doi": None},
        ],
    }
    epo = _make_epo_client(citations_result=citations_data)
    service.epo = epo

    # Mock S2 batch_resolve to return a paper for the DOI
    batch_resolve = AsyncMock(
        return_value=[{"paperId": "abc123", "title": "Smith Paper"}]
    )
    monkeypatch.setattr(service.s2, "batch_resolve", batch_resolve)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["citations"]},
        )
    data = json.loads(result.content[0].text)
    npl = data["citations"]["npl_refs"]
    # First NPL had a DOI -> resolved with high confidence
    assert npl[0]["confidence"] == "high"
    assert npl[0]["paper"]["paperId"] == "abc123"
    # Second NPL had no DOI -> unresolved
    assert npl[1]["confidence"] is None
    assert "paper" not in npl[1]


async def test_get_patent_npl_resolution_reads_the_doi_from_raw_text(
    service: Service,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A DOI in https://doi.org/ or "DOI 10." form is resolved (#482).

    The stored ``doi`` is ``None``, as in citations parsed and cached before
    the fix, so resolution has to read the DOI from ``raw`` itself.
    """
    route(service, "paper.lookup.batch=s2")
    citations_data = {
        "patent_refs": [],
        "npl_refs": [
            {
                "raw": "LECUN: Deep learning. https://doi.org/10.1038/nature14539 "
                "[abgerufen am 2018-12-17]",
                "doi": None,
            },
            {"raw": "Lee KB (2017), DOI 10.1109/TSM.2017.2676245", "doi": None},
        ],
    }
    service.epo = _make_epo_client(citations_result=citations_data)
    batch_resolve = AsyncMock(
        return_value=[{"paperId": "p1", "title": "Deep learning"}, None]
    )
    monkeypatch.setattr(service.s2, "batch_resolve", batch_resolve)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["citations"]},
        )
    npl = json.loads(result.content[0].text)["citations"]["npl_refs"]
    batch_resolve.assert_awaited_once()
    assert batch_resolve.await_args is not None
    assert batch_resolve.await_args.args[0] == [
        "DOI:10.1038/nature14539",
        "DOI:10.1109/TSM.2017.2676245",
    ]
    assert npl[0]["paper"]["paperId"] == "p1"
    assert npl[0]["confidence"] == "high"
    assert npl[1]["doi"] == "10.1109/TSM.2017.2676245"
    assert npl[1]["confidence"] is None


# ---------------------------------------------------------------------------
# get_citing_patents tests
# ---------------------------------------------------------------------------


async def test_get_citing_patents_returns_results(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """get_citing_patents finds patents citing a paper."""
    epo = _make_epo_client(
        search_result={
            "total_count": 1,
            "references": [{"country": "EP", "number": "9999999", "kind": "A1"}],
        },
    )
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_citing_patents",
            {"paper_id": "10.1234/test"},
        )
    data = json.loads(result.content[0].text)
    assert data["paper_id"] == "10.1234/test"
    assert len(data["patents"]) == 1
    assert data["patents"][0]["match_source"] == "epo_search"
    assert data["total_count"] == 1
    assert "note" in data


async def test_get_citing_patents_empty_results(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """get_citing_patents returns empty list when no patents found."""
    epo = _make_epo_client(
        search_result={"total_count": 0, "references": []},
    )
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_citing_patents",
            {"paper_id": "10.9999/nonexistent"},
        )
    data = json.loads(result.content[0].text)
    assert data["patents"] == []
    assert data["total_count"] == 0


async def test_get_citing_patents_no_epo_returns_error(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """get_citing_patents returns error when EPO not configured."""
    service.epo = None

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_citing_patents",
            {"paper_id": "10.1234/test"},
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_not_configured"


async def test_get_citing_patents_throttle_survives_retries(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """A throttle that never clears is reported, not raised at the caller."""
    epo = _make_epo_client(raise_on_search=EpoRateLimitedError("red"))
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_citing_patents",
            {"paper_id": "10.1234/test"},
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "rate_limited"
    assert data["retryable"] is True


# ---------------------------------------------------------------------------
# NPL chapter info tests
# ---------------------------------------------------------------------------


async def test_npl_chapter_info_parsed(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """NPL ref with chapter pattern gets chapter_info attached."""
    citations_data = {
        "patent_refs": [],
        "npl_refs": [
            {
                "raw": "Smith et al., Ch. 5, pp. 100-150, In: Advanced Methods, 2020",
                "doi": None,
            },
        ],
    }
    epo = _make_epo_client(citations_result=citations_data)
    service.epo = epo
    service.s2.match_title = AsyncMock(return_value=None)  # type: ignore[method-assign]

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["citations"]},
        )
    data = json.loads(result.content[0].text)
    npl = data["citations"]["npl_refs"]
    assert len(npl) == 1
    assert "chapter_info" in npl[0]
    ci = npl[0]["chapter_info"]
    assert ci["citation_source"] == "parsed"
    assert ci["chapter_number"] == 5
    assert ci["page_start"] == 100
    assert ci["page_end"] == 150
    assert ci["parent_title"] == "Advanced Methods"


async def test_npl_no_chapter_info(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """NPL ref without chapter patterns has no chapter_info key."""
    citations_data = {
        "patent_refs": [],
        "npl_refs": [
            {"raw": "Smith et al., Journal of Testing, 2020", "doi": None},
        ],
    }
    epo = _make_epo_client(citations_result=citations_data)
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["citations"]},
        )
    data = json.loads(result.content[0].text)
    npl = data["citations"]["npl_refs"]
    assert len(npl) == 1
    assert "chapter_info" not in npl[0]


async def test_npl_chapter_info_with_s2_resolution(
    service: Service,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """NPL chapter_info is attached even when S2 resolution succeeds."""
    route(service, "paper.lookup.batch=s2")
    citations_data = {
        "patent_refs": [],
        "npl_refs": [
            {
                "raw": "Smith, Ch. 3, pp. 45-67, doi:10.1234/test",
                "doi": "10.1234/test",
            },
        ],
    }
    epo = _make_epo_client(citations_result=citations_data)
    service.epo = epo

    # Mock S2 batch_resolve to return a paper for the DOI
    batch_resolve = AsyncMock(
        return_value=[{"paperId": "abc123", "title": "Smith Paper"}]
    )
    monkeypatch.setattr(service.s2, "batch_resolve", batch_resolve)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async with Client(app) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["citations"]},
        )
    data = json.loads(result.content[0].text)
    npl = data["citations"]["npl_refs"]
    assert npl[0]["confidence"] == "high"
    assert npl[0]["paper"]["paperId"] == "abc123"
    assert "chapter_info" in npl[0]
    ci = npl[0]["chapter_info"]
    assert ci["citation_source"] == "parsed"
    assert ci["chapter_number"] == 3
    assert ci["page_start"] == 45
    assert ci["page_end"] == 67


async def test_npl_chapter_info_without_a_paper_lookup(
    service: Service,
) -> None:
    """NPL chapter_info is attached when no paper lookup is given."""
    from scholar_mcp._patent_numbers import DocdbNumber

    citations_data = {
        "patent_refs": [],
        "npl_refs": [
            {
                "raw": "Deep Learning, Ch. 3, pp. 45-67",
                "doi": None,
            },
        ],
    }
    epo = _make_epo_client(citations_result=citations_data)
    doc = DocdbNumber("EP", "1234567", "A1")
    result = await _fetch_patent_sections(
        doc=doc,
        sections=["citations"],
        epo=epo,
        cache=service.cache,
        lookup_papers=None,
    )
    npl = result["citations"]["npl_refs"]
    assert len(npl) == 1
    assert npl[0]["confidence"] is None
    assert "chapter_info" in npl[0]
    ci = npl[0]["chapter_info"]
    assert ci["citation_source"] == "parsed"
    assert ci["chapter_number"] == 3
    assert ci["page_start"] == 45
    assert ci["page_end"] == 67


# ---------------------------------------------------------------------------
# fetch_patent_pdf tests
# ---------------------------------------------------------------------------


def _make_image_inquiry_xml(link: str, pages: int = 5) -> bytes:
    """Build a minimal EPO image inquiry XML response.

    The format elements carry the MIME type as text inside
    ``document-format-options``, which is what EPO sends; see the verbatim
    captures in ``tests/fixtures/epo``. This builder previously emitted a
    ``desc`` attribute on a direct child, a shape no real response uses,
    which is why the tests passed while the tool never found a PDF (#371).
    """
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<ops:world-patent-data xmlns:ops="http://ops.epo.org" xmlns:exch="http://www.epo.org/exchange">
  <ops:document-inquiry>
    <ops:inquiry-result>
      <ops:document-instance desc="FullDocument" link="{link}" number-of-pages="{pages}">
        <ops:document-format-options>
          <ops:document-format>application/pdf</ops:document-format>
          <ops:document-format>application/tiff</ops:document-format>
        </ops:document-format-options>
      </ops:document-instance>
    </ops:inquiry-result>
  </ops:document-inquiry>
</ops:world-patent-data>
""".encode()


def test_fetch_patent_pdf_no_epo_client(service: Service, slow_jobs: Jobs) -> None:
    """Returns error when EPO is not configured."""

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert "error" in data
    assert "epo" in data["error"].lower() or "configured" in data["error"].lower()


def test_fetch_patent_pdf_invalid_number(service: Service, slow_jobs: Jobs) -> None:
    """Returns error for unparseable patent number."""
    service.epo = _make_epo_client()

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "NOTAPATENT"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert "error" in data


def test_fetch_patent_pdf_promotes_when_slow(service: Service, jobs: Jobs) -> None:
    """A slow EPO download is promoted, and the result arrives by polling."""
    epo = _make_epo_client()

    async def slow_get_pdf(*args: object, **kwargs: object) -> bytes:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return b"%PDF-1.4 fake pdf content"

    epo.get_pdf = slow_get_pdf  # type: ignore[method-assign]
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, jobs, config_of(jobs))
    register_job_tools(app, jobs)

    async def run() -> dict[str, Any]:
        async with PlainClient(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
            handle = json.loads(result.content[0].text)
            assert handle["status"] == "working"
            assert handle["poll_with"] == "get_job_result"
            assert "fetch_patent_pdf" in handle["message"]

            for _ in range(50):
                polled = await client.call_tool(
                    "get_job_result", {"job_id": handle["job_id"]}
                )
                data = json.loads(polled.content[0].text)
                if data["status"] != "working":
                    return cast("dict[str, Any]", data)
                await asyncio.sleep(0.05)
        raise TimeoutError("job did not settle")

    settled = asyncio.run(run())
    assert settled["status"] == "completed"
    assert settled["result"]["pdf_path"].endswith(".pdf")


def test_fetch_patent_pdf_cache_hit_returns_pdf_path(
    service: Service, slow_jobs: Jobs
) -> None:
    """fetch_patent_pdf returns cached PDF path immediately when file already exists."""
    epo = _make_epo_client()
    service.epo = epo

    # Pre-create the cached PDF file so the cache-hit branch fires
    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        # #402: the file was cached under one spelling; ask for it by
        # another the tool advertises. Both must reach the same stem.
        patent_number = "EP 3491801 B1"
        stem = "patent_EP3491801B1"
        (pdf_dir / f"{stem}.pdf").write_bytes(b"%PDF-1.4 cached")

        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": patent_number}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert "pdf_path" in data
    assert data.get("queued") is not True
    # EPO get_pdf was never called because of the cache hit
    epo.get_pdf = AsyncMock()  # type: ignore[method-assign]


def test_fetch_patent_pdf_execute_downloads_pdf(
    service: Service, slow_jobs: Jobs
) -> None:
    """_execute() downloads PDF from EPO and stores it when cache is empty."""
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(return_value=b"%PDF-1.4 fresh")  # type: ignore[method-assign]
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    result = asyncio.run(run())
    assert "pdf_path" in result
    epo.get_pdf.assert_called_once()


def test_fetch_patent_pdf_execute_pdf_not_available(
    service: Service, slow_jobs: Jobs
) -> None:
    """_execute() returns pdf_not_available error when EPO raises ValueError."""
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(side_effect=ValueError("No PDF available for EP3491801B1"))  # type: ignore[method-assign]
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    result = asyncio.run(run())
    assert result.get("error") == "pdf_not_available"


def _make_mock_docling(
    *,
    convert_result: str = "# Patent\n\nMarkdown content.",
    vlm_available: bool = False,
    vlm_skip_reason: str | None = None,
) -> MagicMock:
    """Return a MagicMock DoclingClient for use in patent PDF tests."""
    mock = MagicMock(spec=DoclingClient)
    mock.vlm_available = vlm_available
    mock.convert_outcome = AsyncMock(
        return_value=converted(convert_result, vlm_skip_reason=vlm_skip_reason)
    )
    mock.vlm_skip_reason = MagicMock(return_value=vlm_skip_reason)
    return mock


def test_fetch_patent_pdf_cache_hit_with_docling_and_cached_md(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """Cache hit returns markdown inline when both PDF and MD are already cached."""
    epo = _make_epo_client()
    service.epo = epo
    service.docling = _make_mock_docling()

    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    md_dir = service.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        patent_number = "EP3491801B1"
        stem = "patent_EP3491801B1"

        (pdf_dir / f"{stem}.pdf").write_bytes(b"%PDF-1.4 cached")
        (md_dir / f"{stem}.md").write_text("# Cached Markdown", encoding="utf-8")

        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf",
                {
                    "patent_number": patent_number,
                    "text_offset": 2,
                    "max_chars": 6,
                },
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert "pdf_path" in data
    assert data.get("markdown") == "Cached"
    assert data.get("text_total_chars") == 17
    assert data.get("next_offset") == 8
    assert data.get("vlm_used") is False
    assert data.get("queued") is not True
    # No EPO call and no docling conversion — both were cached
    service.docling.convert_outcome.assert_not_called()


def test_fetch_patent_pdf_execute_with_docling_converts_to_markdown(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """_execute() downloads PDF and converts it to markdown via docling."""
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(return_value=b"%PDF-1.4 fresh")  # type: ignore[method-assign]
    service.epo = epo
    service.docling = _make_mock_docling(convert_result="# Patent Markdown")

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    result = asyncio.run(run())
    assert "pdf_path" in result
    assert result.get("markdown") == "# Patent Markdown"
    assert result.get("vlm_used") is False
    service.docling.convert_outcome.assert_called_once()


def test_fetch_patent_pdf_cache_hit_docling_no_md_converts(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """A cached PDF with no cached markdown still runs the conversion."""
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(return_value=b"%PDF-1.4 fresh")  # type: ignore[method-assign]
    service.epo = epo
    service.docling = _make_mock_docling(convert_result="# Freshly Converted")

    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        patent_number = "EP3491801B1"
        stem = "patent_EP3491801B1"

        # PDF exists, but no md file — so it falls through to queue
        (pdf_dir / f"{stem}.pdf").write_bytes(b"%PDF-1.4 cached")

        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": patent_number}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    result = asyncio.run(run())
    assert result.get("markdown") == "# Freshly Converted"
    # PDF was not re-downloaded (already existed); docling was called
    epo.get_pdf.assert_not_called()
    service.docling.convert_outcome.assert_called_once()


def test_fetch_patent_pdf_cache_hit_with_vlm_skip_reason(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """Cache hit includes vlm_skip_reason when VLM is not available."""
    epo = _make_epo_client()
    service.epo = epo
    mock_docling = _make_mock_docling()
    mock_docling.vlm_skip_reason = MagicMock(return_value="VLM not configured")
    service.docling = mock_docling

    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    md_dir = service.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        patent_number = "EP3491801B1"
        stem = "patent_EP3491801B1"

        (pdf_dir / f"{stem}.pdf").write_bytes(b"%PDF-1.4")
        (md_dir / f"{stem}.md").write_text("# Cached", encoding="utf-8")

        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": patent_number}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert data.get("vlm_skip_reason") == "VLM not configured"


def test_fetch_patent_pdf_execute_docling_convert_exception(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """_execute() returns pdf_path only when docling conversion raises."""
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(return_value=b"%PDF-1.4 fresh")  # type: ignore[method-assign]
    service.epo = epo
    mock_docling = _make_mock_docling()
    mock_docling.convert_outcome = AsyncMock(
        side_effect=RuntimeError("docling timeout")
    )
    service.docling = mock_docling

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    result = asyncio.run(run())
    # Falls back to just pdf_path when docling fails
    assert "pdf_path" in result
    assert "markdown" not in result


def test_fetch_patent_pdf_execute_with_vlm_skip_reason(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """_execute() includes vlm_skip_reason in result when VLM is not available."""
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(return_value=b"%PDF-1.4 fresh")  # type: ignore[method-assign]
    service.epo = epo
    mock_docling = _make_mock_docling(
        convert_result="# Patent content", vlm_skip_reason="VLM not configured"
    )
    service.docling = mock_docling

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    result = asyncio.run(run())
    assert result.get("vlm_skip_reason") == "VLM not configured"
    assert "markdown" in result


def test_fetch_patent_pdf_execute_with_docling_cached_md(
    service: Service,
    slow_jobs: Jobs,
) -> None:
    """_execute() reads markdown from cache when md_path already exists."""
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(return_value=b"%PDF-1.4 fresh")  # type: ignore[method-assign]
    service.epo = epo
    service.docling = _make_mock_docling()

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        patent_number = "EP3491801B1"
        stem = "patent_EP3491801B1"

        md_dir = service.config.cache_dir / "md"
        md_dir.mkdir(parents=True, exist_ok=True)
        (md_dir / f"{stem}.md").write_text("# Pre-cached MD", encoding="utf-8")

        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": patent_number}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    result = asyncio.run(run())
    assert result.get("markdown") == "# Pre-cached MD"
    # convert should not be called since md was already cached
    service.docling.convert_outcome.assert_not_called()


def test_fetch_patent_pdf_throttled_returns_retryable_guidance(
    service: Service, slow_jobs: Jobs
) -> None:
    """A throttle that outlasts the backoff is reported, not raised.

    `with_epo_retry` waits it out first; when it never clears, the caller
    needs the guidance as a payload rather than a bare ToolError.
    """
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(  # type: ignore[method-assign]
        side_effect=EpoRateLimitedError("red", service="pdf")
    )
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert data["error"] == "rate_limited"
    assert data["retryable"] is True
    assert "minute" in data["hint"]


def test_fetch_patent_pdf_quota_exhausted_is_not_retryable(
    service: Service, slow_jobs: Jobs
) -> None:
    """Daily-quota exhaustion is terminal: reported, and never retried.

    Waiting cannot clear it before tomorrow, so spending the backoff on it
    would cost the caller minutes for the same answer.
    """
    epo = _make_epo_client()
    epo.get_pdf = AsyncMock(side_effect=EpoQuotaExhaustedError)  # type: ignore[method-assign]
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf", {"patent_number": "EP3491801B1"}
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert data["error"] == "epo_unavailable"
    assert data["retryable"] is False
    assert "tomorrow" in data["detail"]


def _citing_app(service: Service, jobs: Jobs, epo: EpoClient) -> FastMCP:
    """Build an app exposing the patent tools over *epo*.

    Args:
        service: Domain service yielded from the app's lifespan.
        jobs: Jobs mechanics to register against.
        epo: The EPO client the service should use.

    Returns:
        The configured :class:`FastMCP` instance.
    """
    service.epo = epo

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, jobs, config_of(jobs))
    return app


async def test_get_citing_patents_reports_quota_exhaustion_from_search(
    service: Service, slow_jobs: Jobs
) -> None:
    """An exhausted quota during the search is reported, not swallowed.

    `_get_citing_patents` catches broadly around the search so a malformed
    identifier degrades to an empty result. Quota exhaustion must escape that
    net: answering it with `{"patents": [], "note": "...try a different
    identifier format"}` would tell the caller to retry with different input,
    when nothing about the input is wrong and nothing will work until
    tomorrow.
    """
    epo = _make_epo_client(raise_on_search=EpoQuotaExhaustedError())

    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool(
            "get_citing_patents", {"paper_id": "10.1234/test"}
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_unavailable"
    assert data["retryable"] is False
    assert "patents" not in data


async def test_get_citing_patents_reports_quota_exhaustion_from_biblio(
    service: Service, slow_jobs: Jobs
) -> None:
    """The same holds for the per-result biblio fetch.

    That loop drops individual failures so one bad reference cannot lose the
    whole list. A quota failure is not per-reference, though: every remaining
    fetch will fail identically, so silently dropping them yields a short
    list that looks complete.
    """
    epo = _make_epo_client(raise_on_biblio=EpoQuotaExhaustedError())

    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool(
            "get_citing_patents", {"paper_id": "10.1234/test"}
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_unavailable"
    assert data["retryable"] is False


async def test_get_citing_patents_still_degrades_on_ordinary_failures(
    service: Service, slow_jobs: Jobs
) -> None:
    """Non-reportable errors keep their existing graceful degradation.

    The guard above must not turn every failure into a hard error; an
    unusable identifier should still come back as an empty result with the
    explanatory note.
    """
    epo = _make_epo_client(raise_on_search=ValueError("bad identifier"))

    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool(
            "get_citing_patents", {"paper_id": "not-an-identifier"}
        )
    data = json.loads(result.content[0].text)
    assert data["total_count"] == 0
    assert data["patents"] == []
    assert "note" in data
    assert "error" not in data


async def test_search_patents_reports_quota_exhaustion(
    service: Service, slow_jobs: Jobs
) -> None:
    """search_patents surfaces an exhausted quota as a terminal payload."""
    epo = _make_epo_client(raise_on_search=EpoQuotaExhaustedError())

    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool("search_patents", {"query": "anything"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_unavailable"
    assert data["retryable"] is False


async def test_get_patent_reports_quota_exhaustion(
    service: Service, slow_jobs: Jobs
) -> None:
    """get_patent surfaces an exhausted quota as a terminal payload."""
    epo = _make_epo_client(raise_on_biblio=EpoQuotaExhaustedError())

    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP1234567A1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_unavailable"
    assert data["retryable"] is False


def test_patent_pdf_stem_collapses_every_accepted_spelling() -> None:
    """One publication, one filename, whatever spelling the caller used (#402).

    The tool advertises three formats in its own ``patent_number`` description;
    all three have to reach the same cached file, or a differently-spelled
    second call re-downloads every page and re-runs the conversion.
    """
    from scholar_mcp._patent_numbers import normalize
    from scholar_mcp._tools_patent import _patent_pdf_stem

    assert _patent_pdf_stem(normalize("EP3491801B1")) == "patent_EP3491801B1"
    assert _patent_pdf_stem(normalize("EP 3491801 B1")) == "patent_EP3491801B1"
    assert _patent_pdf_stem(normalize("ep3491801b1")) == "patent_EP3491801B1"
    assert _patent_pdf_stem(normalize("US10123456B2")) == "patent_US10123456B2"


# ---------------------------------------------------------------------------
# get_patent: OPS 404 for a nonexistent publication (#475)
# ---------------------------------------------------------------------------


def _ops_http_error(status: int) -> requests.HTTPError:
    """Build the ``HTTPError`` python-epo-ops-client raises for *status*."""
    response = requests.Response()
    response.status_code = status
    return requests.HTTPError(f"{status} Client Error", response=response)


async def test_get_patent_ops_404_returns_patent_not_found(
    service: Service, slow_jobs: Jobs
) -> None:
    epo = _make_epo_client(raise_on_biblio=_ops_http_error(404))
    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP9999999B1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "patent_not_found"
    assert "EP.9999999.B1" in data["detail"]
    assert await service.cache.get_patent("EP.9999999.B1") is None


async def test_get_patent_ops_404_on_every_section_returns_patent_not_found(
    service: Service, slow_jobs: Jobs
) -> None:
    """Sibling sections 404 too for a nonexistent patent; not-found wins."""
    epo = _make_epo_client(raise_on_biblio=_ops_http_error(404))
    epo.get_claims = AsyncMock(side_effect=_ops_http_error(404))  # type: ignore[method-assign]
    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP9999999B1", "sections": ["claims"]},
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "patent_not_found"


async def test_get_patent_ops_server_error_is_not_not_found(
    service: Service, slow_jobs: Jobs
) -> None:
    """Only a 404 means not found; an unanswered request is an upstream error."""
    epo = _make_epo_client(raise_on_biblio=EpoUnavailableError("EPO answered 500"))
    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool("get_patent", {"patent_number": "EP9999999B1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert await service.cache.get_patent("EP.9999999.B1") is None


async def test_get_patent_section_error_on_existing_patent_still_fails(
    service: Service, slow_jobs: Jobs
) -> None:
    """A failing section on a patent that exists is not masked."""
    epo = _make_epo_client()
    epo.get_claims = AsyncMock(side_effect=EpoUnavailableError("EPO answered 500"))  # type: ignore[method-assign]
    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool(
            "get_patent", {"patent_number": "EP1234567A1", "sections": ["claims"]}
        )
    assert json.loads(result.content[0].text)["error"] == "upstream_error"


async def test_get_patent_unexpected_section_failure_still_fails(
    service: Service, slow_jobs: Jobs
) -> None:
    """A failure that is not an EPO condition still reaches the boundary."""
    epo = _make_epo_client()
    epo.get_claims = AsyncMock(side_effect=_ops_http_error(400))  # type: ignore[method-assign]
    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["claims"]},
            raise_on_error=False,
        )
    assert result.is_error


async def test_get_patent_prefers_a_reported_epo_error_over_a_sibling_failure(
    service: Service, slow_jobs: Jobs
) -> None:
    """An exhausted quota is reported even when another section failed first."""
    epo = _make_epo_client(raise_on_biblio=EpoQuotaExhaustedError())
    epo.get_claims = AsyncMock(side_effect=_ops_http_error(500))  # type: ignore[method-assign]
    async with Client(_citing_app(service, slow_jobs, epo)) as client:
        result = await client.call_tool(
            "get_patent", {"patent_number": "EP1234567A1", "sections": ["claims"]}
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "epo_unavailable"


@pytest.mark.parametrize(
    ("limit", "expected_end"),
    [(500, 100), (100, 100), (0, 1), (-3, 1)],
    ids=["above-max", "at-max", "zero", "negative"],
)
async def test_search_patents_clamps_limit_to_the_ops_range(
    service: Service,
    epo_client: EpoClient,
    slow_jobs: Jobs,
    limit: int,
    expected_end: int,
) -> None:
    """A limit outside 1..100 is clamped before it becomes the OPS range (#488)."""
    async with Client(_citing_app(service, slow_jobs, epo_client)) as client:
        await client.call_tool("search_patents", {"query": "battery", "limit": limit})
    call_args = mocked(epo_client.search).call_args
    assert call_args.kwargs["range_begin"] == 1
    assert call_args.kwargs["range_end"] == expected_end


async def test_fetch_sections_without_fulltext_are_null(service: Service) -> None:
    """#701: OPS answers 404 when it has no full text; the section is null."""
    from scholar_mcp._patent_numbers import DocdbNumber

    epo = _make_epo_client()
    epo.get_claims = AsyncMock(side_effect=_ops_http_error(404))  # type: ignore[method-assign]
    epo.get_description = AsyncMock(side_effect=_ops_http_error(404))  # type: ignore[method-assign]
    doc = DocdbNumber("US", "11234567", "B2")
    result = await _fetch_patent_sections(
        doc=doc, sections=["claims", "description"], epo=epo, cache=service.cache
    )
    assert result["claims"] is None
    assert result["description"] is None
    assert await service.cache.get_patent_claims("US.11234567.B2") is None
    assert await service.cache.get_patent_description("US.11234567.B2") is None


async def test_fetch_sections_other_fulltext_errors_propagate(service: Service) -> None:
    """A full-text failure other than 404 is not mistaken for missing text."""
    from scholar_mcp._patent_numbers import DocdbNumber

    epo = _make_epo_client()
    epo.get_claims = AsyncMock(side_effect=_ops_http_error(500))  # type: ignore[method-assign]
    doc = DocdbNumber("EP", "1234567", "A1")
    with pytest.raises(requests.HTTPError):
        await _fetch_patent_sections(
            doc=doc, sections=["claims"], epo=epo, cache=service.cache
        )


async def test_get_patent_pages_the_description(
    mcp_with_epo: FastMCP, epo_client: EpoClient
) -> None:
    """#44: a long description comes back in pages; claims stay whole."""
    description = "".join(f"[{i:04d}] {'x' * 95}\n\n" for i in range(300))
    epo_client.get_description = AsyncMock(return_value=description)  # type: ignore[method-assign]
    async with Client(mcp_with_epo) as client:
        first = json.loads(
            (
                await client.call_tool(
                    "get_patent",
                    {
                        "patent_number": "EP1234567A1",
                        "sections": ["claims", "description"],
                    },
                )
            )
            .content[0]
            .text
        )
        second = json.loads(
            (
                await client.call_tool(
                    "get_patent",
                    {
                        "patent_number": "EP1234567A1",
                        "sections": ["description"],
                        "text_offset": first["next_offset"],
                        "max_chars": None,
                    },
                )
            )
            .content[0]
            .text
        )
    assert first["text_total_chars"] == len(description)
    assert first["text_returned_chars"] == 20_000
    assert first["text_truncated"] is True
    assert first["claims"] == "1. A method for testing."
    assert first["description"] + second["description"] == description
    assert "next_offset" not in second
    epo_client.get_description.assert_awaited_once()  # second page from the cache


async def test_get_patent_without_description_has_no_paging_fields(
    mcp_with_epo: FastMCP,
) -> None:
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent", {"patent_number": "EP1234567A1", "sections": ["claims"]}
        )
    data = json.loads(result.content[0].text)
    assert "text_offset" not in data


def test_build_cql_empty_date_bound_adds_no_clause() -> None:
    """An empty date bound is no bound; it once emitted ``pd <= None`` (#710)."""
    assert _build_cql("battery", date_from="") == 'ta="battery"'
    with pytest.raises(ValueError, match="At least one search criterion"):
        _build_cql(date_from="", date_to="")


# ---------------------------------------------------------------------------
# find (#859)
# ---------------------------------------------------------------------------


async def test_get_patent_find_searches_description_and_whole_claims(
    mcp_with_epo: FastMCP, epo_client: EpoClient
) -> None:
    """Description matches lead; claims, searched whole, follow as "claims"."""
    description = "[0001] " + "x" * 500 + " a Method for TESTING here."
    epo_client.get_description = AsyncMock(return_value=description)  # type: ignore[method-assign]
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent",
            {
                "patent_number": "EP1234567A1",
                "sections": ["claims", "description"],
                "find": "method for testing",
                "text_offset": 10,
                "max_chars": 300,
            },
        )
    data = json.loads(result.content[0].text)
    assert data["find_total"] == 2
    described, claimed = data["find_matches"]
    assert (described["field"], described["offset"], described["end"]) == (
        "description",
        510,
        528,
    )
    assert described["exact"] is False
    assert data["text_offset"] == 510 - 150
    assert data["description"].startswith("x" * 147 + " a Method")
    assert (claimed["field"], claimed["offset"], claimed["end"]) == ("claims", 5, 23)
    assert claimed["exact"] is True


async def test_get_patent_find_in_claims_alone_adds_no_paging_fields(
    mcp_with_epo: FastMCP,
) -> None:
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent",
            {
                "patent_number": "EP1234567A1",
                "sections": ["claims"],
                "find": "A METHOD",
            },
        )
    data = json.loads(result.content[0].text)
    assert "text_offset" not in data
    assert data["find_total"] == 1
    assert data["find_matches"][0] == {
        "field": "claims",
        "offset": 3,
        "end": 11,
        "exact": False,
        "context": "1. A method for testing.",
    }


async def test_get_patent_biblio_only_has_no_find_fields(
    mcp_with_epo: FastMCP,
) -> None:
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent", {"patent_number": "EP1234567A1", "find": "method"}
        )
    data = json.loads(result.content[0].text)
    assert "find_total" not in data
    assert "find_matches" not in data


async def test_get_patent_refuses_an_empty_find_before_asking_epo(
    mcp_with_epo: FastMCP, epo_client: EpoClient
) -> None:
    async with Client(mcp_with_epo) as client:
        result = await client.call_tool(
            "get_patent",
            {"patent_number": "EP1234567A1", "sections": ["claims"], "find": ""},
            raise_on_error=False,
        )
    assert result.is_error
    assert "holds no text to search for" in result.content[0].text
    assert "Call get_patent again" in result.content[0].text
    mocked(epo_client.get_claims).assert_not_called()


def test_fetch_patent_pdf_cached_markdown_finds_a_string(
    service: Service, slow_jobs: Jobs
) -> None:
    service.epo = _make_epo_client()
    service.docling = _make_mock_docling()
    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    md_dir = service.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    stem = "patent_EP3491801B1"
    (pdf_dir / f"{stem}.pdf").write_bytes(b"%PDF-1.4 cached")
    (md_dir / f"{stem}.md").write_text("# Cached\n\nA wire-\nless link.", "utf-8")

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_patent_tools(app, slow_jobs)

    async def run() -> dict[str, Any]:
        async with Client(app) as client:
            result = await client.call_tool(
                "fetch_patent_pdf",
                {"patent_number": "EP3491801B1", "find": "wireless link"},
            )
        return cast("dict[str, Any]", json.loads(result.content[0].text))

    data = asyncio.run(run())
    assert data["find_total"] == 1
    match = data["find_matches"][0]
    assert (match["field"], match["offset"], match["end"]) == ("markdown", 12, 27)
    assert match["exact"] is False


# ---------------------------------------------------------------------------
# #893: an OPS server error or no response is a retryable upstream_error
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [_ops_http_error(500), requests.ConnectionError("reset")],
    ids=["500", "connect"],
)
@pytest.mark.parametrize(
    "call",
    [
        ("get_patent", {"patent_number": "US11234567B2"}),
        ("search_patents", {"query": "software bill of materials"}),
        ("get_citing_patents", {"paper_id": "10.1000/xyz"}),
        ("fetch_patent_pdf", {"patent_number": "EP3491801B1"}),
    ],
    ids=["get_patent", "search_patents", "get_citing_patents", "fetch_patent_pdf"],
)
async def test_ops_without_an_answer_is_a_retryable_upstream_error(
    service: Service,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
    call: tuple[str, dict[str, Any]],
    failure: Exception,
) -> None:
    mock_ops = MagicMock()
    mock_ops.published_data.side_effect = failure
    mock_ops.published_data_search.side_effect = failure
    # The OPS client is a mock and never authenticates.
    placeholder = "unused"
    epo = EpoClient(
        consumer_key=placeholder, consumer_secret=placeholder, _client=mock_ops
    )
    tool, arguments = call
    with caplog.at_level("INFO"):
        async with Client(_citing_app(service, slow_jobs, epo)) as client:
            result = await client.call_tool(tool, arguments)
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["source"] == "epo"
    assert data["retryable"] is True
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
