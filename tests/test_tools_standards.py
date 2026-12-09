"""Tests for standards MCP tools."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs

from scholar_mcp._docling_client import DoclingClient
from scholar_mcp._record_types import StandardRecord
from scholar_mcp._standards_client import StandardsClient
from scholar_mcp._tools_standards import register_standards_tools
from scholar_mcp.domain import Service
from tests.conftest import tasks_server

IETF_BASE = "https://datatracker.ietf.org"
ETSI_BASE = "https://www.etsi.org"
ETSI_DATA_PATH = "/custom/standardssearch/data.php"

# Shape of datatracker /api/v1/doc/relateddocument/?relationship=obs (#637)
# for an RFC nothing obsoletes.
NO_OBSOLETING_RFCS: dict = {"meta": {"next": None}, "objects": []}  # type: ignore[type-arg]

# Shape of datatracker /api/v1/doc/docevent/?type=published_rfc (#631).
RFC9000_PUB_EVENTS = {
    "meta": {"total_count": 1},
    "objects": [
        {
            "doc": "/api/v1/doc/document/rfc9000/",
            "time": "2021-05-27T15:32:44Z",
            "type": "published_rfc",
        }
    ],
}

SAMPLE_RFC_DOC = {
    "objects": [
        {
            "name": "rfc9000",
            "title": "QUIC: A UDP-Based Multiplexed and Secure Transport",
            "abstract": "This document defines QUIC.",
            "std_level": "/api/v1/name/stdlevelname/ps/",
        }
    ],
    "meta": {"total_count": 1},
}


@pytest.fixture
def mcp(service: Service, slow_jobs: Jobs) -> FastMCP:
    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_standards_tools(app, slow_jobs)
    return app


@pytest.mark.respx(base_url=IETF_BASE)
async def test_resolve_unambiguous(respx_mock: respx.MockRouter, mcp: FastMCP) -> None:
    """resolve_standard_identifier returns canonical + record for known RFC."""
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "resolve_standard_identifier", {"raw": "rfc9000"}
        )
    data = json.loads(result.content[0].text)
    assert data["canonical"] == "RFC 9000"
    assert data["body"] == "IETF"
    assert data["record"] is not None
    assert (
        data["record"]["title"] == "QUIC: A UDP-Based Multiplexed and Secure Transport"
    )


@respx.mock(assert_all_called=False)
async def test_resolve_unknown_returns_null(mcp: FastMCP) -> None:
    """resolve_standard_identifier returns nulls for unknown input."""
    # Mock all external endpoints so the test is hermetic
    respx.get(url__regex=r"datatracker\.ietf\.org").mock(
        return_value=httpx.Response(
            200, json={"objects": [], "meta": {"total_count": 0}}
        )
    )
    respx.get(url__regex=r"api\.github\.com").mock(return_value=httpx.Response(503))
    respx.get(url__regex=r"api\.w3\.org").mock(return_value=httpx.Response(404))
    respx.get(url__regex=r"www\.etsi\.org").mock(
        return_value=httpx.Response(200, json=[])
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "resolve_standard_identifier", {"raw": "totally unknown xyz"}
        )
    data = json.loads(result.content[0].text)
    assert data["canonical"] is None
    assert data["body"] is None
    assert data["record"] is None


async def test_resolve_uses_alias_cache(mcp: FastMCP, service: Service) -> None:
    """resolve_standard_identifier uses alias cache on repeated calls."""
    await service.cache.set_standard_alias("rfc9000", "RFC 9000")
    await service.cache.set_standard(
        "RFC 9000",
        {
            "identifier": "RFC 9000",
            "title": "QUIC",
            "body": "IETF",
            "full_text_available": True,
            "url": "https://rfc-editor.org/info/rfc9000",
        },
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "resolve_standard_identifier", {"raw": "rfc9000"}
        )
    data = json.loads(result.content[0].text)
    assert data["canonical"] == "RFC 9000"
    assert data["record"]["title"] == "QUIC"


# ---------------------------------------------------------------------------
# search_standards tests
# ---------------------------------------------------------------------------


@pytest.mark.respx(base_url=IETF_BASE)
async def test_search_standards_returns_results(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_standards", {"query": "QUIC transport", "body": "IETF"}
        )
    data = json.loads(result.content[0].text)["results"]
    assert isinstance(data, list)
    assert len(data) >= 1
    assert data[0]["body"] == "IETF"


@pytest.mark.respx(base_url=IETF_BASE)
async def test_search_standards_caches_results(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    async with Client(mcp) as client:
        await client.call_tool(
            "search_standards", {"query": "cache test", "body": "IETF"}
        )

    cache_key = hashlib.sha256(b"cache test:IETF:10").hexdigest()
    cached = await service.cache.get_standards_search(cache_key)
    assert cached is not None


@pytest.mark.respx(base_url=IETF_BASE)
async def test_search_standards_cache_hit_skips_network(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    service: Service,  # noqa: ARG001
) -> None:
    """Second search for same query uses cache, not API."""
    call_count = 0

    def side_effect(request):  # type: ignore[no-untyped-def]  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, json=SAMPLE_RFC_DOC)

    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(side_effect=side_effect)
    async with Client(mcp) as client:
        await client.call_tool("search_standards", {"query": "QUIC", "body": "IETF"})
        await client.call_tool("search_standards", {"query": "QUIC", "body": "IETF"})
    assert call_count == 1


# ---------------------------------------------------------------------------
# get_standard tests
# ---------------------------------------------------------------------------


@pytest.mark.respx(base_url=IETF_BASE)
async def test_get_standard_by_fuzzy_id(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_standard", {"identifier": "rfc9000"})
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "RFC 9000"
    assert data["body"] == "IETF"
    assert data["full_text_available"] is True


@pytest.mark.respx(base_url=IETF_BASE)
async def test_get_standard_caches_result(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    async with Client(mcp) as client:
        await client.call_tool("get_standard", {"identifier": "RFC 9000"})

    cached = await service.cache.get_standard("RFC 9000")
    assert cached is not None
    assert cached["title"] == "QUIC: A UDP-Based Multiplexed and Secure Transport"


@pytest.mark.respx(base_url=IETF_BASE)
async def test_get_standard_not_found(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(
            200, json={"objects": [], "meta": {"total_count": 0}}
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_standard", {"identifier": "RFC 99999"})
    data = json.loads(result.content[0].text)
    assert "error" in data


@pytest.mark.respx(base_url=ETSI_BASE)
async def test_get_standard_reports_upstream_failure_not_absence(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A refused lookup must not read as "ETSI publishes no such standard".

    ``not_found`` tells an LLM caller to stop asking about an identifier that
    exists, which is the opposite of what a refusal means (#401).
    """
    respx_mock.get(ETSI_DATA_PATH).mock(return_value=httpx.Response(403))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "ETSI EN 303 645"}
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 403
    assert data["body"] == "ETSI"
    assert data["detail"]
    # Same vocabulary as search_standards, and the list #453 will grow.
    assert data["failed_bodies"] == ["ETSI"]


@pytest.mark.respx(base_url=ETSI_BASE)
async def test_get_standard_reports_a_throttle_as_retryable(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A 429 is worth retrying, and says so, matching get_book_excerpt."""
    respx_mock.get(ETSI_DATA_PATH).mock(return_value=httpx.Response(429))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "ETSI EN 303 645"}
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "rate_limited"
    assert data["retryable"] is True


@pytest.mark.respx(base_url=ETSI_BASE)
async def test_get_standard_does_not_cache_a_failed_lookup(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """The retry the payload invites must not be served a poisoned entry."""
    respx_mock.get(ETSI_DATA_PATH).mock(return_value=httpx.Response(403))
    async with Client(mcp) as client:
        await client.call_tool("get_standard", {"identifier": "ETSI EN 303 645"})
    assert await service.cache.get_standard("ETSI EN 303 645") is None


@pytest.mark.respx(base_url=ETSI_BASE)
async def test_search_standards_reports_a_failing_body(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A body that never answered is named, and the answer says it is partial."""
    respx_mock.get(ETSI_DATA_PATH).mock(return_value=httpx.Response(403))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_standards", {"query": "IoT security", "body": "ETSI"}
        )
    data = json.loads(result.content[0].text)
    assert data["partial"] is True
    assert data["failed_bodies"] == ["ETSI"]
    assert data["warning"]
    # Deliberately not `error`: a caller matching on `error` would throw away
    # the results that did arrive (#375's reasoning).
    assert "error" not in data


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            httpx.Response(
                200, text="<html></html>", headers={"content-type": "text/html"}
            ),
            "ETSI (HTTP 200: answered with a non-JSON body, content-type: text/html)",
        ),
        (httpx.Response(403), "ETSI (HTTP 403: ETSI refused the request)"),
        (httpx.ConnectError("boom"), "ETSI (no response: request never reached"),
    ],
    ids=["200-html", "403", "network"],
)
@pytest.mark.parametrize("tool", ["search_standards", "resolve_standard_identifier"])
@pytest.mark.respx(base_url=ETSI_BASE)
async def test_failure_warning_says_what_went_wrong(
    respx_mock: respx.MockRouter,
    mcp: FastMCP,
    tool: str,
    response: httpx.Response | Exception,
    expected: str,
) -> None:
    """The warning carries the failure's detail, not just its status (#477).

    A bare "no answer from ETSI (200)" contradicts itself: the status says the
    source answered, and only the detail says the answer was unusable.
    """
    route = respx_mock.get(ETSI_DATA_PATH)
    if isinstance(response, Exception):
        route.mock(side_effect=response)
    else:
        route.mock(return_value=response)
    args = (
        {"query": "IoT security", "body": "ETSI"}
        if tool == "search_standards"
        else {"raw": "ETSI EN 303 645"}
    )
    async with Client(mcp) as client:
        result = await client.call_tool(tool, args)
    warning = json.loads(result.content[0].text)["warning"]
    assert expected in warning
    assert "no answer from" not in warning


@pytest.mark.respx(base_url=IETF_BASE)
async def test_search_standards_states_completeness_when_nothing_failed(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """``partial`` is present even when false.

    Only an affirmative "this answer is complete" lets a caller tell a gap
    from an absence.
    """
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "search_standards", {"query": "QUIC transport", "body": "IETF"}
        )
    data = json.loads(result.content[0].text)
    assert data["partial"] is False
    assert data["failed_bodies"] == []


@pytest.mark.respx(base_url=ETSI_BASE)
async def test_search_standards_does_not_cache_a_partial_result(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """A partial result cached without its flag reads as complete next call."""
    respx_mock.get(ETSI_DATA_PATH).mock(return_value=httpx.Response(403))
    async with Client(mcp) as client:
        await client.call_tool(
            "search_standards", {"query": "IoT security", "body": "ETSI"}
        )
    cache_key = hashlib.sha256(b"IoT security:ETSI:10").hexdigest()
    assert await service.cache.get_standards_search(cache_key) is None


@pytest.mark.respx(base_url=ETSI_BASE)
async def test_resolve_standard_identifier_warns_when_the_source_failed(
    respx_mock: respx.MockRouter, mcp: FastMCP
) -> None:
    """A null record must not be presented as fact when nobody could answer."""
    respx_mock.get(ETSI_DATA_PATH).mock(return_value=httpx.Response(403))
    async with Client(mcp) as client:
        result = await client.call_tool(
            "resolve_standard_identifier", {"raw": "ETSI EN 303 645"}
        )
    data = json.loads(result.content[0].text)
    assert data["canonical"] == "ETSI EN 303 645"
    assert data["record"] is None
    assert data["warning"]


async def test_get_standard_cache_hit_skips_network(
    mcp: FastMCP, service: Service
) -> None:
    """get_standard returns cached record without a network call."""
    cached_record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", cached_record)
    async with Client(mcp) as client:
        result = await client.call_tool("get_standard", {"identifier": "RFC 9000"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "QUIC"


async def test_get_standard_alias_cache_hit(mcp: FastMCP, service: Service) -> None:
    """get_standard resolves via alias cache when alias was previously stored."""
    await service.cache.set_standard_alias("rfc9000", "RFC 9000")
    await service.cache.set_standard(
        "RFC 9000",
        {
            "identifier": "RFC 9000",
            "title": "QUIC cached",
            "body": "IETF",
            "full_text_available": False,
            "url": "https://www.rfc-editor.org/info/rfc9000",
        },
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_standard", {"identifier": "rfc9000"})
    data = json.loads(result.content[0].text)
    assert data["title"] == "QUIC cached"


@pytest.mark.respx(base_url=IETF_BASE)
async def test_get_standard_fetch_full_text_after_fresh_fetch(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """get_standard with fetch_full_text=True works when record is not yet cached."""
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    mock_docling = MagicMock(spec=DoclingClient)
    mock_docling.convert = AsyncMock(return_value="# RFC 9000\n...")
    service.docling = mock_docling

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.rfc-editor.org/rfc/rfc9000.html").mock(
            return_value=httpx.Response(200, content=b"<html>content</html>")
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
            )
    data = json.loads(result.content[0].text)
    assert data.get("full_text") == "# RFC 9000\n..."


async def test_resolve_locally_resolved_but_not_found(
    mcp: FastMCP, service: Service
) -> None:
    """resolve_standard_identifier: regex resolves but source fetch returns None."""
    with (
        patch(
            "scholar_mcp._tools_standards.resolve_identifier_local",
            return_value=("RFC 99998", "IETF"),
        ),
        patch.object(service.standards, "get_with_failures", return_value=(None, [])),
    ):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "resolve_standard_identifier", {"raw": "RFC 99998"}
            )
    data = json.loads(result.content[0].text)
    assert data["canonical"] == "RFC 99998"
    assert data["record"] is None


async def test_resolve_api_fallback_single_candidate(
    mcp: FastMCP, service: Service
) -> None:
    """resolve_standard_identifier: API fallback returns a single unambiguous result."""
    candidate = {
        "identifier": "ETSI EN 303 645",
        "body": "ETSI",
        "title": "IoT Security",
        "full_text_available": False,
    }
    with patch.object(service.standards, "resolve", return_value=[candidate]):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "resolve_standard_identifier", {"raw": "iot security etsi"}
            )
    data = json.loads(result.content[0].text)
    assert data["canonical"] == "ETSI EN 303 645"
    assert data["body"] == "ETSI"


async def test_resolve_api_fallback_ambiguous(mcp: FastMCP, service: Service) -> None:
    """resolve_standard_identifier: multiple API candidates returns ambiguous response."""
    candidates = [
        {
            "identifier": "RFC 1",
            "body": "IETF",
            "title": "A",
            "full_text_available": False,
        },
        {
            "identifier": "RFC 2",
            "body": "IETF",
            "title": "B",
            "full_text_available": False,
        },
    ]
    with patch.object(service.standards, "resolve", return_value=candidates):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "resolve_standard_identifier", {"raw": "some ambiguous string"}
            )
    data = json.loads(result.content[0].text)
    assert data["ambiguous"] is True
    assert len(data["candidates"]) == 2


async def test_handle_full_text_already_converted(
    mcp: FastMCP, service: Service
) -> None:
    """_handle_full_text serves cached text, paged, without converting again."""
    record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", record)
    await service.cache.set_standard_full_text(
        "https://www.rfc-editor.org/rfc/rfc9000.html", "# already converted"
    )
    mock_docling = MagicMock(spec=DoclingClient)
    mock_docling.convert = AsyncMock(return_value="# should not be called")
    service.docling = mock_docling

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard",
            {
                "identifier": "RFC 9000",
                "fetch_full_text": True,
                "text_offset": 2,
                "max_chars": 7,
            },
        )
    data = json.loads(result.content[0].text)
    assert data["full_text"] == "already"
    assert data["text_total_chars"] == 19
    assert data["next_offset"] == 9
    mock_docling.convert.assert_not_called()


async def test_handle_full_text_download_error_returns_record(
    mcp: FastMCP, service: Service
) -> None:
    """_handle_full_text returns the plain record when the download raises."""
    record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", record)
    mock_docling = MagicMock(spec=DoclingClient)
    mock_docling.convert = AsyncMock(side_effect=RuntimeError("timeout"))
    service.docling = mock_docling

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.rfc-editor.org/rfc/rfc9000.html").mock(
            side_effect=RuntimeError("connection failed")
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
            )
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "RFC 9000"
    assert "full_text" not in data


# ---------------------------------------------------------------------------
# Full-text via docling tests
# ---------------------------------------------------------------------------


async def test_get_standard_fetch_full_text_with_docling(
    mcp: FastMCP, service: Service
) -> None:
    """get_standard with fetch_full_text=True and docling returns enriched record."""
    mock_docling = MagicMock(spec=DoclingClient)
    mock_docling.convert = AsyncMock(return_value="# RFC 9000\n...")

    record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", record)
    service.docling = mock_docling

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.rfc-editor.org/rfc/rfc9000.html").mock(
            return_value=httpx.Response(200, content=b"<html>RFC content</html>")
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
            )
    data = json.loads(result.content[0].text)
    assert data.get("full_text") == "# RFC 9000\n..."
    assert data["identifier"] == "RFC 9000"


async def test_get_standard_fetch_full_text_no_docling(
    mcp: FastMCP, service: Service
) -> None:
    """get_standard with fetch_full_text=True but no docling returns record only."""
    record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", record)
    # service.docling is None by default in test fixture

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
        )
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "RFC 9000"
    assert "full_text_url" in data


async def test_resolve_alias_cache_hit_but_record_cache_miss(
    mcp: FastMCP, service: Service
) -> None:
    """resolve_standard_identifier: alias in cache but record expired — falls through to regex."""
    # Alias entry exists but the record was evicted from cache
    await service.cache.set_standard_alias("rfc9000", "RFC 9000")
    # No record stored — the alias-cache branch falls through at line 63

    with patch.object(service.standards, "get_with_failures", return_value=(None, [])):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "resolve_standard_identifier", {"raw": "rfc9000"}
            )
    data = json.loads(result.content[0].text)
    # Falls through to regex which also gets None from standards.get
    assert data["canonical"] == "RFC 9000"
    assert data["record"] is None


@pytest.mark.respx(base_url=IETF_BASE)
async def test_get_standard_alias_cache_hit_record_not_cached(
    respx_mock: respx.MockRouter, mcp: FastMCP, service: Service
) -> None:
    """get_standard: alias resolves but record not cached — fetches fresh from source."""
    respx_mock.get("/api/v1/doc/docevent/").mock(
        return_value=httpx.Response(200, json=RFC9000_PUB_EVENTS)
    )
    respx_mock.get("/api/v1/doc/relateddocument/").mock(
        return_value=httpx.Response(200, json=NO_OBSOLETING_RFCS)
    )
    respx_mock.get("/api/v1/doc/document/").mock(
        return_value=httpx.Response(200, json=SAMPLE_RFC_DOC)
    )
    await service.cache.set_standard_alias("rfc9000", "RFC 9000")
    # No record in cache — goes to step 3 (API fetch)

    async with Client(mcp) as client:
        result = await client.call_tool("get_standard", {"identifier": "rfc9000"})
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "RFC 9000"


async def test_handle_full_text_conversion_failure_keeps_the_record(
    mcp: FastMCP, service: Service
) -> None:
    """A failed conversion returns the record, not an error.

    The metadata and ``full_text_url`` are still useful -- the caller can
    fetch the document by hand -- so losing them alongside the conversion
    would be the worse answer. This replaces a test asserting the old queue
    hop, which fired on a ``RateLimitedError`` the docling path never raised.
    """

    record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", record)
    mock_docling = MagicMock(spec=DoclingClient)
    mock_docling.convert = AsyncMock(side_effect=RuntimeError("docling exploded"))
    service.docling = mock_docling

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.rfc-editor.org/rfc/rfc9000.html").mock(
            return_value=httpx.Response(200, content=b"<html>content</html>")
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
            )
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "RFC 9000"
    assert "full_text" not in data
    assert data["full_text_url"].endswith("rfc9000.html")


# ---------------------------------------------------------------------------
# get_sync_status tests
# ---------------------------------------------------------------------------


async def test_get_sync_status_empty(mcp: FastMCP) -> None:
    """get_sync_status returns empty runs list when no sync has been run."""
    async with Client(mcp) as client:
        result = await client.call_tool("get_sync_status", {})
    payload = json.loads(result.content[0].text)
    assert payload == {"runs": []}


async def test_get_sync_status_reports_runs(mcp: FastMCP, service: Service) -> None:
    """get_sync_status returns one row per sync run."""
    import time as _time

    started = _time.time() - 5
    finished = _time.time()
    await service.cache.set_sync_run(
        body="ISO",
        upstream_ref="abc123",
        added=10,
        updated=0,
        unchanged=50_000,
        withdrawn=0,
        errors=[],
        started_at=started,
        finished_at=finished,
        removed=3,
    )
    async with Client(mcp) as client:
        result = await client.call_tool("get_sync_status", {})
    payload = json.loads(result.content[0].text)
    assert len(payload["runs"]) == 1
    row = payload["runs"][0]
    assert set(row) == {
        "body",
        "upstream_ref",
        "added",
        "updated",
        "unchanged",
        "withdrawn",
        "removed",
        "errors",
        "started_at",
        "finished_at",
    }
    assert row["body"] == "ISO"
    assert row["upstream_ref"] == "abc123"
    assert row["added"] == 10
    assert row["updated"] == 0
    assert row["unchanged"] == 50_000
    assert row["withdrawn"] == 0
    assert row["removed"] == 3
    assert row["errors"] == []
    assert isinstance(row["started_at"], float)
    assert isinstance(row["finished_at"], float)
    assert row["started_at"] < row["finished_at"]


async def test_handle_full_text_marks_the_failure(
    mcp: FastMCP, service: Service
) -> None:
    """A failed conversion is distinguishable from one that was never offered.

    Without a marker, three different situations return the same shape with
    no ``full_text``: docling unconfigured, no ``full_text_url`` on the
    record, and a conversion that actually failed. Only the last is worth
    retrying, so the caller needs to tell them apart.
    """
    record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", record)
    mock_docling = MagicMock(spec=DoclingClient)
    mock_docling.convert = AsyncMock(side_effect=RuntimeError("converter exploded"))
    service.docling = mock_docling

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.rfc-editor.org/rfc/rfc9000.html").mock(
            return_value=httpx.Response(200, content=b"<html>content</html>")
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
            )

    data = json.loads(result.content[0].text)
    assert "converter exploded" in data["full_text_error"]
    assert data["full_text_url"].endswith("rfc9000.html")


async def test_handle_full_text_survives_a_cache_write_failure(
    mcp: FastMCP, service: Service
) -> None:
    """A failed cache write does not throw away a successful conversion.

    The markdown is already in hand by then, and the conversion is the
    expensive part -- minutes of docling. Letting a locked or full SQLite
    propagate would cost the caller both the text and the record.
    """
    record: StandardRecord = {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }
    await service.cache.set_standard("RFC 9000", record)
    mock_docling = MagicMock(spec=DoclingClient)
    mock_docling.convert = AsyncMock(return_value="# QUIC\n\nConverted.")
    service.docling = mock_docling

    calls = {"n": 0}

    async def failing_set(*args: object, **kwargs: object) -> None:  # noqa: ARG001
        calls["n"] += 1
        raise RuntimeError("database is locked")

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://www.rfc-editor.org/rfc/rfc9000.html").mock(
            return_value=httpx.Response(200, content=b"<html>content</html>")
        )
        with patch.object(service.cache, "set_standard_full_text", failing_set):
            async with Client(mcp) as client:
                result = await client.call_tool(
                    "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
                )

    data = json.loads(result.content[0].text)
    assert calls["n"] == 1, "the write must have been attempted"
    assert "# QUIC" in data["full_text"], "the conversion must survive the failure"


# ---------------------------------------------------------------------------
# #479: converted text lives beside the record, never inside it
# ---------------------------------------------------------------------------

_RFC_URL = "https://www.rfc-editor.org/rfc/rfc9000.html"


def _rfc_record() -> dict[str, Any]:
    return {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": _RFC_URL,
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }


async def _fetch_full_text_once(mcp: FastMCP, service: Service) -> MagicMock:
    """Convert RFC 9000's text through a mocked docling, as a first caller would."""
    await service.cache.set_standard("RFC 9000", _rfc_record())  # type: ignore[arg-type]
    docling = MagicMock(spec=DoclingClient)
    docling.convert = AsyncMock(return_value="# RFC 9000\n\nconverted text")
    service.docling = docling
    with respx.mock(assert_all_called=False) as mock:
        mock.get(_RFC_URL).mock(return_value=httpx.Response(200, content=b"<html/>"))
        async with Client(mcp) as client:
            await client.call_tool(
                "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
            )
    return docling


async def test_get_standard_without_full_text_ignores_an_earlier_conversion(
    mcp: FastMCP, service: Service
) -> None:
    """The same call answers the same way whoever fetched the text before."""
    await _fetch_full_text_once(mcp, service)
    async with Client(mcp) as client:
        result = await client.call_tool("get_standard", {"identifier": "RFC 9000"})
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "RFC 9000"
    for key in ("full_text", "text_total_chars", "next_offset", "text_truncated"):
        assert key not in data


async def test_resolve_alias_hit_never_carries_full_text(
    mcp: FastMCP, service: Service
) -> None:
    """The alias-cache hit returns the stored record whole and unpaged."""
    await _fetch_full_text_once(mcp, service)
    await service.cache.set_standard_alias("rfc9000", "RFC 9000")
    async with Client(mcp) as client:
        result = await client.call_tool(
            "resolve_standard_identifier", {"raw": "rfc9000"}
        )
    data = json.loads(result.content[0].text)
    assert data["canonical"] == "RFC 9000"
    assert "full_text" not in data["record"]


async def test_converted_text_is_reused_without_touching_the_record_row(
    mcp: FastMCP, service: Service
) -> None:
    """A second full-text request is served from the text cache, not docling."""
    docling = await _fetch_full_text_once(mcp, service)
    stored = await service.cache.get_standard("RFC 9000")
    assert stored is not None
    assert "full_text" not in stored
    assert await service.cache.get_standard_full_text(_RFC_URL) == (
        "# RFC 9000\n\nconverted text"
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
        )
    assert json.loads(result.content[0].text)["full_text"] == (
        "# RFC 9000\n\nconverted text"
    )
    docling.convert.assert_awaited_once()


async def test_fetching_full_text_keeps_a_synced_row_synced(
    mcp: FastMCP, service: Service
) -> None:
    """Converting a synced CC standard's text must not unsync its row."""
    record: StandardRecord = {
        "identifier": "CC:2022 Part 1",
        "title": "Common Criteria Part 1",
        "body": "CC",
        "full_text_available": True,
        "full_text_url": "https://www.commoncriteriaportal.org/cc2022p1.pdf",
        "url": "https://www.commoncriteriaportal.org/",
    }
    await service.cache.set_standard(
        "CC:2022 Part 1",
        record,
        source="CC",
        synced=True,
    )
    docling = MagicMock(spec=DoclingClient)
    docling.convert = AsyncMock(return_value="# CC Part 1")
    service.docling = docling
    with respx.mock(assert_all_called=False) as mock:
        mock.get(record["full_text_url"]).mock(
            return_value=httpx.Response(200, content=b"%PDF")
        )
        async with Client(mcp) as client:
            await client.call_tool(
                "get_standard",
                {"identifier": "CC:2022 Part 1", "fetch_full_text": True},
            )
    assert "CC:2022 Part 1" in await service.cache.list_synced_standard_ids("CC")


async def test_full_text_request_for_a_paywalled_standard_returns_the_record(
    mcp: FastMCP, service: Service
) -> None:
    """No text on offer: the record comes back as-is, with nothing converted."""
    record = {**_rfc_record(), "full_text_available": False, "full_text_url": None}
    await service.cache.set_standard("RFC 9000", record)  # type: ignore[arg-type]
    docling = MagicMock(spec=DoclingClient)
    docling.convert = AsyncMock()
    service.docling = docling
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "RFC 9000", "fetch_full_text": True}
        )
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "RFC 9000"
    assert "full_text" not in data
    docling.convert.assert_not_called()


async def test_resolve_keeps_a_synced_row_synced(
    mcp: FastMCP, service: Service
) -> None:
    """Resolving a synced standard must not rewrite its row as a live one (#496).

    ``_CCFetcher`` reads the synced row back out of the cache, and the resolve
    path then cached it again with a live write's defaults, which dropped the
    row from synced search and put it under the TTL.
    """
    record: StandardRecord = {
        "identifier": "CC:2022 Part 1",
        "title": "Common Criteria Part 1",
        "body": "CC",
        "status": "published",
        "full_text_available": True,
        "full_text_url": "https://www.commoncriteriaportal.org/cc2022p1.pdf",
    }
    await service.cache.set_standard(
        "CC:2022 Part 1",
        record,
        source="CC",
        synced=True,
    )
    # Wired as domain.Service wires it: the CC fetcher reads this cache.
    fixture_standards = service.standards
    service.standards = StandardsClient(httpx.AsyncClient(), cache=service.cache)
    try:
        async with Client(mcp) as client:
            result = await client.call_tool(
                "resolve_standard_identifier", {"raw": "Common Criteria 2022 Part 1"}
            )
    finally:
        await service.standards.aclose()
        service.standards = fixture_standards
    data = json.loads(result.content[0].text)
    assert data["record"]["title"] == "Common Criteria Part 1"
    assert "CC:2022 Part 1" in await service.cache.list_synced_standard_ids("CC")


async def test_get_sync_status_description_carries_no_docstring_sections(
    mcp: FastMCP,
) -> None:
    """The advertised description is the explicit one, not the whole docstring.

    ``get_sync_status`` has no model-visible parameters, so without an
    explicit ``description=`` FastMCP ships its docstring whole, section
    headings included.
    """
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
    description = tools["get_sync_status"].description or ""
    assert "Returns:" not in description
    assert '{"runs": [...]}' in description


async def test_search_standards_advertises_every_body_it_searches(
    mcp: FastMCP,
) -> None:
    """The description and ``body`` name each body the client searches (#821).

    The expected set comes from the client's own fetcher registry, so a body
    added there without a description update fails here. ``ISO/IEC`` is left
    out on purpose: as a filter it searches every synced body, so it is not
    advertised.
    """
    client_bodies = set(StandardsClient(httpx.AsyncClient())._fetchers)
    advertised = client_bodies - {"ISO/IEC"}
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
    tool = tools["search_standards"]
    description = " ".join((tool.description or "").split())
    body_text = tool.input_schema["properties"]["body"]["description"]

    assert sorted(b for b in advertised if f"``{b}``" not in body_text) == []
    assert sorted(b for b in advertised if b not in description) == []


# ---------------------------------------------------------------------------
# #645: a synced identifier is answered from its row, before the resolver
# rewrites it. tests/conftest.py's _no_network fails any live fetch.
# ---------------------------------------------------------------------------

_IEEE_1588_2008: StandardRecord = {
    "identifier": "IEEE Std 1588-2008",
    "title": "IEEE Standard for a Precision Clock Synchronization Protocol",
    "body": "IEEE",
    "status": "superseded",
    "superseded_by": ["IEC 61588-2009"],
    "full_text_available": False,
}


async def test_get_standard_answers_a_synced_ieee_identifier_as_given(
    mcp: FastMCP, service: Service
) -> None:
    """The resolver would ask for "IEEE 1588-2008"; the synced row keeps "Std"."""
    await service.cache.set_standard(
        "IEEE Std 1588-2008", _IEEE_1588_2008, source="IEEE", synced=True
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "IEEE Std 1588-2008"}
        )
    data = json.loads(result.content[0].text)
    assert data["identifier"] == "IEEE Std 1588-2008"
    assert data["superseded_by"] == ["IEC 61588-2009"]


async def test_resolve_answers_a_synced_joint_identifier_as_given(
    mcp: FastMCP, service: Service
) -> None:
    """The resolver would turn ":2011" into "-2011"; the synced row keeps it."""
    record: StandardRecord = {
        "identifier": "ISO/IEC/IEEE 60559:2011",
        "title": "Floating-point arithmetic",
        "body": "ISO",
        "full_text_available": False,
    }
    await service.cache.set_standard(
        "ISO/IEC/IEEE 60559:2011", record, source="ISO", synced=True
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "resolve_standard_identifier", {"raw": "ISO/IEC/IEEE 60559:2011"}
        )
    data = json.loads(result.content[0].text)
    assert data["canonical"] == "ISO/IEC/IEEE 60559:2011"
    assert data["record"]["title"] == "Floating-point arithmetic"


async def test_get_standard_alias_still_wins_over_the_text_as_given(
    mcp: FastMCP, service: Service
) -> None:
    """An alias names the canonical record even when a row sits under the text."""
    await service.cache.set_standard_alias("IEEE Std 1588-2008", "IEEE Std 1588-2019")
    await service.cache.set_standard("IEEE Std 1588-2008", _IEEE_1588_2008)
    newer: Any = {
        **_IEEE_1588_2008,
        "identifier": "IEEE Std 1588-2019",
        "superseded_by": [],
    }
    await service.cache.set_standard("IEEE Std 1588-2019", newer)
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "IEEE Std 1588-2008"}
        )
    assert json.loads(result.content[0].text)["identifier"] == "IEEE Std 1588-2019"


# ---------------------------------------------------------------------------
# find (#859)
# ---------------------------------------------------------------------------


def _rfc9000_record() -> StandardRecord:
    return {
        "identifier": "RFC 9000",
        "title": "QUIC",
        "body": "IETF",
        "full_text_available": True,
        "full_text_url": "https://www.rfc-editor.org/rfc/rfc9000.html",
        "url": "https://www.rfc-editor.org/info/rfc9000",
    }


async def test_get_standard_cached_full_text_finds_a_string(
    mcp: FastMCP, service: Service
) -> None:
    await service.cache.set_standard("RFC 9000", _rfc9000_record())
    await service.cache.set_standard_full_text(
        "https://www.rfc-editor.org/rfc/rfc9000.html",
        "# QUIC\n\nA UDP-based  multiplexed\ntransport.",
    )
    service.docling = MagicMock(spec=DoclingClient)

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard",
            {
                "identifier": "RFC 9000",
                "fetch_full_text": True,
                "find": "udp-based multiplexed transport",
            },
        )
    data = json.loads(result.content[0].text)
    assert data["find_total"] == 1
    match = data["find_matches"][0]
    assert (match["field"], match["offset"], match["end"]) == ("full_text", 10, 42)
    assert match["exact"] is False


async def test_get_standard_upstream_record_finds_a_string(
    mcp: FastMCP, service: Service
) -> None:
    """The path that fetches the record upstream pages and searches too."""
    await service.cache.set_standard_full_text(
        "https://www.rfc-editor.org/rfc/rfc9000.html", "# QUIC\n\nStreams."
    )
    service.docling = MagicMock(spec=DoclingClient)

    with patch.object(
        service.standards,
        "get_with_failures",
        return_value=(_rfc9000_record(), []),
    ):
        async with Client(mcp) as client:
            result = await client.call_tool(
                "get_standard",
                {
                    "identifier": "RFC 9000",
                    "fetch_full_text": True,
                    "find": "datagrams",
                },
            )
    data = json.loads(result.content[0].text)
    assert data["find_total"] == 0
    assert data["full_text"] == "# QUIC\n\nStreams."


async def test_get_standard_without_full_text_has_no_find_fields(
    mcp: FastMCP, service: Service
) -> None:
    await service.cache.set_standard("RFC 9000", _rfc9000_record())

    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard", {"identifier": "RFC 9000", "find": "QUIC"}
        )
    data = json.loads(result.content[0].text)
    assert "find_total" not in data


async def test_get_standard_refuses_an_empty_find(mcp: FastMCP) -> None:
    async with Client(mcp) as client:
        result = await client.call_tool(
            "get_standard",
            {"identifier": "RFC 9000", "find": "\n"},
            raise_on_error=False,
        )
    assert result.is_error
    assert "holds no text to search for" in result.content[0].text
    assert "Call get_standard again" in result.content[0].text
