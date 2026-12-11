"""Tests for the PDF tools, which run on the pvl-core jobs framework.

Every tool here is registered through the jobs layer, so the
same call answers two ways depending on how long the work takes.  Tests pick
the branch they mean with a fixture rather than by sleeping:

- ``slow_jobs`` (30s deadline) — mocked work finishes well inside the window,
  so the tool returns its own result inline. Most tests want this.
- ``jobs`` (0.05s deadline) — work that awaits anything at all misses the
  window and is promoted, so the caller gets a ``JobHandle`` and polls
  ``get_job_result``. The promotion tests at the end want this.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs, register_job_tools
from mcp.types import TextContent

from scholar_mcp import _url_guard
from scholar_mcp._docling_client import Conversion, DoclingClient
from scholar_mcp._tools_pdf import (
    _cached_pdf_is_valid,
    _write_pdf_cache,
    register_pdf_tools,
)
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.conversions import converted
from tests.fixtures.jobs import config_of
from tests.fixtures.routes import s2_first

# ---------------------------------------------------------------------------
# DoclingClient.vlm_skip_reason unit tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "use_vlm, api_url, api_key, expected",
    [
        (False, None, None, None),
        (True, None, None, "vlm_api_url_not_configured"),
        (True, "https://api.openai.com/v1", None, "vlm_api_key_not_configured"),
        (True, "https://api.openai.com/v1", "sk-test", None),
    ],
    ids=["not_requested", "url_missing", "key_missing", "fully_configured"],
)
def test_vlm_skip_reason(
    use_vlm: bool,
    api_url: str | None,
    api_key: str | None,
    expected: str | None,
) -> None:
    """vlm_skip_reason returns the correct reason or None."""
    client = DoclingClient(
        http_client=httpx.AsyncClient(),
        vlm_api_url=api_url,
        vlm_api_key=api_key,
        vlm_model="gpt-4o",
    )
    assert client.vlm_skip_reason(use_vlm) == expected


S2_BASE = "https://api.semanticscholar.org/graph/v1"
DOCLING_BASE = "http://docling:5001"


def pdf_app(service: Service, jobs: Jobs) -> FastMCP:
    """Build a FastMCP app exposing the PDF tools and the job poller.

    ``register_job_tools`` is registered alongside because a promoted handle
    is only resolvable through it.

    Args:
        service: Domain service yielded from the app's lifespan.
        jobs: Jobs mechanics the PDF tools register against.

    Returns:
        The configured :class:`FastMCP` instance.
    """

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_pdf_tools(app, jobs, config_of(jobs))
    register_job_tools(app, jobs)
    return app


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve every host to a public address for the URL guard (#514).

    The autouse network guard refuses real lookups, and respx mocks the
    transport, so the guard's resolver is the one lookup left to fake.
    """

    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        return ["93.184.216.34"]

    monkeypatch.setattr(_url_guard, "_resolve", resolve)


@pytest.fixture
def service_with_docling(service: Service, tmp_path: Path) -> Service:  # noqa: ARG001
    docling_http = httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0)
    docling = DoclingClient(
        http_client=docling_http,
        vlm_api_url=None,
        vlm_api_key=None,
        vlm_model="gpt-4o",
    )
    service.docling = docling
    return service


@pytest.fixture
def mcp_no_docling(service: Service, slow_jobs: Jobs) -> FastMCP:
    return pdf_app(service, slow_jobs)


@pytest.fixture
def mcp_with_docling(service_with_docling: Service, slow_jobs: Jobs) -> FastMCP:
    return pdf_app(service_with_docling, slow_jobs)


async def _poll_job(
    client: Client[Any], job_id: str, max_attempts: int = 40
) -> dict[str, Any]:
    """Poll ``get_job_result`` until the job reaches a terminal status.

    Args:
        client: Connected FastMCP client.
        job_id: Identifier from the tool's job handle.
        max_attempts: Polls before giving up.

    Returns:
        The terminal polling payload.

    Raises:
        TimeoutError: If the job never settles.
    """
    for _ in range(max_attempts):
        result = await client.call_tool("get_job_result", {"job_id": job_id})
        block = result.content[0]
        assert isinstance(block, TextContent)
        data: dict[str, Any] = json.loads(block.text)
        if data["status"] in ("completed", "failed"):
            return data
        await asyncio.sleep(0.05)
    raise TimeoutError(f"job {job_id} did not complete")


def _assert_inline(data: dict[str, Any]) -> None:
    """Assert a payload is a real result, not a job handle.

    Args:
        data: The decoded tool response.
    """
    assert "job_id" not in data, f"expected an inline result, got a handle: {data}"


# ---------------------------------------------------------------------------
# fetch_paper_pdf
# ---------------------------------------------------------------------------


@pytest.mark.respx(base_url=S2_BASE)
async def test_fetch_paper_pdf_no_oa(
    respx_mock: respx.MockRouter, mcp_no_docling: FastMCP
) -> None:
    """fetch_paper_pdf returns no_oa_pdf when the paper has no OA URL."""
    respx_mock.get("/paper/p1").mock(
        return_value=httpx.Response(
            200,
            json={"paperId": "p1", "openAccessPdf": None, "externalIds": {}},
        )
    )
    async with Client(mcp_no_docling) as client:
        result = await client.call_tool("fetch_paper_pdf", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "no_oa_pdf"


@pytest.mark.respx(base_url=S2_BASE)
async def test_fetch_paper_pdf_cache_hit(
    respx_mock: respx.MockRouter, mcp_no_docling: FastMCP, service: Service
) -> None:
    """fetch_paper_pdf returns the cached path when the PDF exists on disk."""
    respx_mock.get("/paper/p1").mock(
        return_value=httpx.Response(
            200,
            json={
                "paperId": "p1",
                "openAccessPdf": {"url": "https://example.com/p.pdf"},
                "title": "Test",
            },
        )
    )
    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = pdf_dir / "p1.pdf"
    pdf_path.write_bytes(b"%PDF-1.7 cached")

    async with Client(mcp_no_docling) as client:
        result = await client.call_tool("fetch_paper_pdf", {"identifier": "p1"})
    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["path"] == str(pdf_path)
    assert data["source"] == "cache"


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_download_succeeds(
    service: Service, slow_jobs: Jobs
) -> None:
    """fetch_paper_pdf downloads the PDF when it is not cached."""
    pdf_url = "https://example.com/paper.pdf"
    paper_json = {
        "paperId": "dl1",
        "openAccessPdf": {"url": pdf_url},
        "title": "Download Test",
    }

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/dl1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 fake content")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "dl1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    pdf_path = Path(data["path"])
    assert pdf_path.exists()
    assert pdf_path.read_bytes() == b"%PDF-1.4 fake content"


@pytest.mark.parametrize("tool_name", ["fetch_paper_pdf", "fetch_and_convert"])
@pytest.mark.respx(assert_all_called=False)
async def test_paper_pdf_tools_reject_non_pdf_response(
    tool_name: str,
    service_with_docling: Service,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The shared paper download path rejects HTML before caching or converting."""
    pdf_url = "https://example.com/not_a_pdf.pdf"
    paper_id = "not_pdf_1"
    paper_json = {
        "paperId": paper_id,
        "openAccessPdf": {"url": pdf_url},
        "title": "HTML response",
    }
    convert = AsyncMock(return_value=converted("# Should not run"))
    assert service_with_docling.docling is not None
    monkeypatch.setattr(service_with_docling.docling, "convert_outcome", convert)

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/{paper_id}").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(
                200,
                content=b"<!doctype html><title>Not a PDF</title>",
                headers={"Content-Type": "application/pdf"},
            )
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(tool_name, {"identifier": paper_id})

    data = json.loads(result.content[0].text)
    assert data["error"] == "not_pdf"
    assert "%PDF-" in data["detail"]
    pdf_path = service_with_docling.config.cache_dir / "pdfs" / f"{paper_id}.pdf"
    assert not pdf_path.exists()
    convert.assert_not_awaited()


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_rate_limited_then_succeeds(
    service: Service, slow_jobs: Jobs
) -> None:
    """A 429 is absorbed by the client's own backoff, not by a queue hop.

    The tool always calls with retries enabled now, so a transient 429 is
    retried inside the coroutine and the caller still gets its result.
    """
    pdf_url = "https://example.com/rl_paper.pdf"
    paper_json = {
        "paperId": "rl1",
        "openAccessPdf": {"url": pdf_url},
        "title": "Rate Limited Paper",
    }

    call_count = 0

    def s2_side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(200, json=paper_json)

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/rl1").mock(side_effect=s2_side_effect)
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 rate limited ok")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "rl1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert call_count >= 2, "expected the 429 to be retried"
    assert Path(data["path"]).read_bytes() == b"%PDF-1.7 rate limited ok"


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_arxiv_fallback(
    service: Service, slow_jobs: Jobs
) -> None:
    """fetch_paper_pdf falls back to arXiv when openAccessPdf is null."""
    arxiv_pdf_url = "https://arxiv.org/pdf/2301.12345.pdf"
    paper_json = {
        "paperId": "arx1",
        "openAccessPdf": None,
        "externalIds": {"ArXiv": "2301.12345"},
        "title": "ArXiv Fallback Test",
    }

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/arx1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(arxiv_pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 arxiv content")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "arx1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["source"] == "arxiv"
    assert Path(data["path"]).exists()


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_rate_limited_arxiv_fallback(
    service: Service, slow_jobs: Jobs
) -> None:
    """A retried metadata fetch still reaches the arXiv fallback."""
    arxiv_pdf_url = "https://arxiv.org/pdf/2301.55555.pdf"
    paper_json = {
        "paperId": "rl_arx",
        "openAccessPdf": None,
        "externalIds": {"ArXiv": "2301.55555"},
        "title": "Rate Limited ArXiv Paper",
    }

    call_count = 0

    def s2_side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429)
        return httpx.Response(200, json=paper_json)

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/rl_arx").mock(side_effect=s2_side_effect)
        router.get(arxiv_pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 arxiv rl")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "rl_arx"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["source"] == "arxiv"
    assert Path(data["path"]).exists()


@pytest.mark.respx(base_url=S2_BASE)
async def test_fetch_paper_pdf_upstream_error(
    respx_mock: respx.MockRouter, mcp_no_docling: FastMCP
) -> None:
    """A non-404 upstream failure returns the generic S2 error payload."""
    respx_mock.get("/paper/boom").mock(return_value=httpx.Response(500))
    async with Client(mcp_no_docling) as client:
        result = await client.call_tool("fetch_paper_pdf", {"identifier": "boom"})
    data = json.loads(result.content[0].text)
    assert data["error"] == "upstream_error"
    assert data["status"] == 500


@pytest.mark.respx(base_url=S2_BASE)
async def test_fetch_paper_pdf_not_found(
    respx_mock: respx.MockRouter, mcp_no_docling: FastMCP
) -> None:
    """A 404 from S2 is reported as not_found rather than an upstream error."""
    respx_mock.get("/paper/missing").mock(return_value=httpx.Response(404))
    async with Client(mcp_no_docling) as client:
        result = await client.call_tool("fetch_paper_pdf", {"identifier": "missing"})
    data = json.loads(result.content[0].text)
    assert data == {"error": "not_found", "identifier": "missing"}


# ---------------------------------------------------------------------------
# convert_pdf_to_markdown
# ---------------------------------------------------------------------------


async def test_convert_no_docling(mcp_no_docling: FastMCP, tmp_path: Path) -> None:
    """convert_pdf_to_markdown errors when docling is not configured."""
    pdf = tmp_path / "test.pdf"
    pdf.write_bytes(b"%PDF fake")
    async with Client(mcp_no_docling) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "docling_not_configured"


async def test_convert_missing_file(mcp_with_docling: FastMCP, tmp_path: Path) -> None:
    """convert_pdf_to_markdown errors when the PDF is not on disk."""
    missing = tmp_path / "absent.pdf"
    async with Client(mcp_with_docling) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(missing)}
        )
    data = json.loads(result.content[0].text)
    assert data == {"error": "file_not_found", "path": str(missing)}


async def test_convert_standard(
    service_with_docling: Service,
    tmp_path: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """convert_pdf_to_markdown converts and returns the markdown."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Paper\n\nText.")),
    )

    async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert "# Paper" in data["markdown"]
    assert data["vlm_used"] is False


async def test_convert_docling_failure(
    service_with_docling: Service,
    tmp_path: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A docling failure inside the deadline is reported as docling_error."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(side_effect=RuntimeError("converter exploded")),
    )

    async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )

    data = json.loads(result.content[0].text)
    assert data["error"] == "docling_error"
    assert "converter exploded" in data["detail"]


async def test_convert_cached_markdown(
    mcp_with_docling: FastMCP, service_with_docling: Service, tmp_path: Path
) -> None:
    """convert_pdf_to_markdown returns cached markdown without converting."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    md_dir = service_with_docling.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    (md_dir / "paper.md").write_text("# Cached\n\nCached text.", encoding="utf-8")

    async with Client(mcp_with_docling) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown",
            {"file_path": str(pdf), "text_offset": 2, "max_chars": 6},
        )
        complete = await client.call_tool(
            "convert_pdf_to_markdown",
            {"file_path": str(pdf), "max_chars": None},
        )
    data = json.loads(result.content[0].text)
    complete_data = json.loads(complete.content[0].text)
    _assert_inline(data)
    assert data["markdown"] == "Cached"
    assert data["text_offset"] == 2
    assert data["text_total_chars"] == 22
    assert data["next_offset"] == 8
    assert complete_data["markdown"] == "# Cached\n\nCached text."
    assert complete_data["text_truncated"] is False


async def test_convert_cached_markdown_vlm_not_configured(
    mcp_with_docling: FastMCP, service_with_docling: Service, tmp_path: Path
) -> None:
    """Cache hit with use_vlm=True but VLM unconfigured reports vlm_skip_reason."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    md_dir = service_with_docling.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    # Standard cache path (no _vlm suffix — VLM not available so standard is used)
    (md_dir / "paper.md").write_text("# Cached\n\nCached text.", encoding="utf-8")

    async with Client(mcp_with_docling) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf), "use_vlm": True}
        )
    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert "# Cached" in data["markdown"]
    assert data["vlm_used"] is False
    assert data["vlm_skip_reason"] == "vlm_api_url_not_configured"


async def test_convert_cached_standard_no_vlm_skip_reason(
    mcp_with_docling: FastMCP, service_with_docling: Service, tmp_path: Path
) -> None:
    """Cache hit with use_vlm=False (default) omits vlm_skip_reason."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    md_dir = service_with_docling.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    (md_dir / "paper.md").write_text("# Standard\n\nText.", encoding="utf-8")

    async with Client(mcp_with_docling) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )
    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert "vlm_skip_reason" not in data


async def test_convert_standard_vlm_not_configured_includes_skip_reason(
    service_with_docling: Service,
    tmp_path: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fresh conversion with use_vlm=True but VLM unconfigured reports the reason."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    monkeypatch.setattr(
        service_with_docling.docling,
        "_convert_standard",
        AsyncMock(return_value="# Paper\n\nText."),
    )

    async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf), "use_vlm": True}
        )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["vlm_used"] is False
    assert data["vlm_skip_reason"] == "vlm_api_url_not_configured"


# ---------------------------------------------------------------------------
# fetch_and_convert
# ---------------------------------------------------------------------------


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_success(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fetch_and_convert resolves, downloads and converts in one call."""
    pdf_url = "https://example.com/fc_paper.pdf"
    paper_json = {
        "paperId": "fc1",
        "openAccessPdf": {"url": pdf_url},
        "title": "Fetch and Convert Test",
    }
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Converted\n\nMarkdown content.")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fc1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 fc content")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_and_convert",
                {"identifier": "fc1", "text_offset": 2, "max_chars": 9},
            )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["metadata"]["paperId"] == "fc1"
    assert data["markdown"] == "Converted"
    assert data["next_offset"] == 11
    assert data["pdf_path"].endswith("fc1.pdf")
    assert data["md_path"].endswith("fc1.md")
    assert data["vlm_used"] is False
    assert data["pdf_source"] == "s2_oa"


async def test_fetch_and_convert_finds_cached_pdf_without_candidates(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cached PDF serves a closed-access paper that has no download source.

    An uploaded PDF (#546) is the case this covers: the paper has no
    open-access URL and no alternative, so the cache is the only source.
    """
    paper_json: dict[str, Any] = {
        "paperId": "c1",
        "openAccessPdf": None,
        "externalIds": {},
    }
    pdf_dir = service_with_docling.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    (pdf_dir / "c1.pdf").write_bytes(b"%PDF-1.7 uploaded")
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Uploaded\n\nBody.")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/c1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "c1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["markdown"].startswith("# Uploaded")
    assert data["pdf_source"] == "cache"


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_reuses_cached_markdown(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second call reads the cached Markdown instead of converting again.

    Conversion is the expensive operation this server has, so a repeat call
    that re-ran docling paid minutes for a file already on disk, and was
    promoted to a background job for it (#318). The two sibling tools always
    reused the file; this asserts the third now does too.
    """
    pdf_url = "https://example.com/fc_cached.pdf"
    paper_json = {
        "paperId": "fcc_cache",
        "openAccessPdf": {"url": pdf_url},
        "title": "Cached Markdown Test",
    }
    convert = AsyncMock(return_value=converted("# Converted once"))
    monkeypatch.setattr(service_with_docling.docling, "convert_outcome", convert)

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fcc_cache").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 cached content")
        )
        app = pdf_app(service_with_docling, slow_jobs)
        async with Client(app) as client:
            first = await client.call_tool(
                "fetch_and_convert", {"identifier": "fcc_cache"}
            )
            second = await client.call_tool(
                "fetch_and_convert", {"identifier": "fcc_cache"}
            )

    first_data = json.loads(first.content[0].text)
    second_data = json.loads(second.content[0].text)
    _assert_inline(first_data)
    _assert_inline(second_data)
    assert convert.await_count == 1, (
        "docling ran twice for one paper; the second call should have read "
        f"{first_data['md_path']}"
    )
    assert second_data["markdown"] == first_data["markdown"]
    assert second_data["md_path"] == first_data["md_path"]
    assert second_data["vlm_used"] is False
    # The second call is served from the PDF cache and says so (#546).
    assert first_data["pdf_source"] == "s2_oa"
    assert second_data["pdf_source"] == "cache"


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_vlm_and_standard_cache_separately(
    service_with_docling: Service, slow_jobs: Jobs
) -> None:
    """Switching ``use_vlm`` converts again rather than serving the other file.

    The suffixed cache path is what keeps the two modes apart, so the reuse
    added for #318 must not make a VLM request answer from the standard file.
    """
    pdf_url = "https://example.com/fc_vlm.pdf"
    paper_json = {
        "paperId": "fcc_vlm",
        "openAccessPdf": {"url": pdf_url},
        "title": "VLM Cache Split Test",
    }
    # vlm_available is derived from the credentials, so configure them
    # rather than patching the property.
    service_with_docling.docling = DoclingClient(
        http_client=httpx.AsyncClient(base_url=DOCLING_BASE, timeout=30.0),
        vlm_api_url="https://vlm.example.com",
        vlm_api_key="k",
        vlm_model="gpt-4o",
    )
    standard = AsyncMock(return_value="# Converted")
    enriched = AsyncMock(return_value=converted("# Converted", vlm_used=True))
    service_with_docling.docling._convert_standard = standard  # type: ignore[method-assign]
    service_with_docling.docling._convert_vlm = enriched  # type: ignore[method-assign]

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fcc_vlm").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 vlm content")
        )
        app = pdf_app(service_with_docling, slow_jobs)
        async with Client(app) as client:
            plain = await client.call_tool(
                "fetch_and_convert", {"identifier": "fcc_vlm"}
            )
            vlm = await client.call_tool(
                "fetch_and_convert", {"identifier": "fcc_vlm", "use_vlm": True}
            )

    plain_data = json.loads(plain.content[0].text)
    vlm_data = json.loads(vlm.content[0].text)
    assert standard.await_count == 1
    assert enriched.await_count == 1
    assert plain_data["md_path"] != vlm_data["md_path"]
    assert vlm_data["md_path"].endswith("_vlm.md")
    assert vlm_data["vlm_used"] is True


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_arxiv_fallback(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fetch_and_convert uses the arXiv fallback and reports pdf_source."""
    arxiv_pdf_url = "https://arxiv.org/pdf/2301.99999.pdf"
    paper_json = {
        "paperId": "fca1",
        "openAccessPdf": None,
        "externalIds": {"ArXiv": "2301.99999"},
        "title": "Fetch and Convert ArXiv Test",
    }
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# ArXiv Paper\n\nContent.")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fca1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(arxiv_pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 arxiv fc")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "fca1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["pdf_source"] == "arxiv"
    assert "# ArXiv Paper" in data["markdown"]


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_no_docling(service: Service, slow_jobs: Jobs) -> None:
    """fetch_and_convert still returns metadata and the PDF without docling."""
    pdf_url = "https://example.com/nd_paper.pdf"
    paper_json = {
        "paperId": "nd1",
        "openAccessPdf": {"url": pdf_url},
        "title": "No Docling",
    }

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/nd1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 nd")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "nd1"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "docling_not_configured"
    assert data["metadata"]["paperId"] == "nd1"
    assert Path(data["pdf_path"]).exists()


# ---------------------------------------------------------------------------
# fetch_pdf_by_url
# ---------------------------------------------------------------------------


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_download_and_convert(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fetch_pdf_by_url downloads a PDF and converts it to markdown."""
    pdf_url = "https://example.com/custom/paper.pdf"
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Custom Paper\n\nFrom URL.")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 custom")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url",
                {
                    "url": pdf_url,
                    "filename": "custom_paper",
                    "text_offset": 2,
                    "max_chars": 6,
                },
            )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["pdf_path"].endswith("custom_paper.pdf")
    assert data["markdown"] == "Custom"
    assert data["next_offset"] == 8
    assert data["vlm_used"] is False


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_no_docling(service: Service, slow_jobs: Jobs) -> None:
    """fetch_pdf_by_url without docling returns just the pdf_path."""
    pdf_url = "https://example.com/nodocling.pdf"

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 no docling")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_pdf_by_url", {"url": pdf_url})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert "pdf_path" in data
    assert "markdown" not in data


async def test_fetch_pdf_by_url_cached(service: Service, slow_jobs: Jobs) -> None:
    """fetch_pdf_by_url returns the cached path without re-downloading."""
    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    cached = pdf_dir / "cached_paper.pdf"
    cached.write_bytes(b"%PDF-1.7 cached")

    async with Client(pdf_app(service, slow_jobs)) as client:
        result = await client.call_tool(
            "fetch_pdf_by_url",
            {"url": "https://example.com/cached_paper.pdf", "filename": "cached_paper"},
        )
    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["pdf_path"] == str(cached)


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_rejects_non_pdf_before_conversion(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful HTTP response without a PDF header is not sent to docling."""
    pdf_url = "https://example.com/html.pdf"
    convert = AsyncMock(return_value=converted("# Should not run"))
    assert service_with_docling.docling is not None
    monkeypatch.setattr(service_with_docling.docling, "convert_outcome", convert)

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(
            return_value=httpx.Response(
                200,
                content=b"<!doctype html><title>Sign in</title>",
                headers={"Content-Type": "application/pdf"},
            )
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url", {"url": pdf_url, "filename": "html_response"}
            )

    data = json.loads(result.content[0].text)
    assert data["error"] == "not_pdf"
    assert "%PDF-" in data["detail"]
    assert "pdf_path" not in data
    pdf_path = service_with_docling.config.cache_dir / "pdfs" / "html_response.pdf"
    assert not pdf_path.exists()
    convert.assert_not_awaited()


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_accepts_pdf_header_when_content_type_is_html(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The PDF signature is authoritative when a server labels it as HTML."""
    pdf_url = "https://example.com/mislabeled.pdf"
    convert = AsyncMock(return_value=converted("# Converted PDF"))
    assert service_with_docling.docling is not None
    monkeypatch.setattr(service_with_docling.docling, "convert_outcome", convert)

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(
            return_value=httpx.Response(
                200,
                content=b"%PDF-1.7 valid header",
                headers={"Content-Type": "text/html"},
            )
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url", {"url": pdf_url, "filename": "mislabeled"}
            )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["markdown"] == "# Converted PDF"
    convert.assert_awaited_once()


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_replaces_invalid_cached_file(
    service: Service, slow_jobs: Jobs
) -> None:
    """An old HTML cache entry triggers a fresh download instead of a cache hit."""
    pdf_url = "https://example.com/recovered.pdf"
    pdf_path = service.config.cache_dir / "pdfs" / "recovered.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(b"<!doctype html>stale cached page")

    with respx.mock(assert_all_called=False) as router:
        download = router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 recovered PDF")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url", {"url": pdf_url, "filename": "recovered"}
            )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert download.called
    assert data["pdf_path"] == str(pdf_path)
    assert pdf_path.read_bytes() == b"%PDF-1.7 recovered PDF"


def test_cached_pdf_rejects_path_replaced_during_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replaced path is not accepted based on the previously opened file."""
    cached = tmp_path / "cached.pdf"
    cached.write_bytes(b"%PDF-1.7 cached PDF")
    replacement = tmp_path / "replacement.tmp"
    original_stat = Path.stat
    replaced = False

    def replace_before_stat(path: Path, *args: Any, **kwargs: Any) -> Any:
        nonlocal replaced
        if path == cached and not replaced:
            replacement.write_bytes(b"<!doctype html>replacement")
            replacement.replace(cached)
            replaced = True
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", replace_before_stat)

    assert not _cached_pdf_is_valid(cached)
    assert cached.read_bytes() == b"<!doctype html>replacement"


def test_pdf_cache_write_keeps_old_file_until_atomic_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Readers see the old complete cache until the new file is published."""
    cached = tmp_path / "cached.pdf"
    old_content = b"%PDF-1.7 old PDF"
    new_content = b"%PDF-1.7 new PDF"
    cached.write_bytes(old_content)
    temporary_written = Event()
    allow_publish = Event()
    errors: list[Exception] = []
    original_write = Path.write_bytes

    def pause_before_publish(path: Path, content: bytes) -> int:
        written = original_write(path, content)
        temporary_written.set()
        if not allow_publish.wait(timeout=5):
            raise TimeoutError("test did not release the cache writer")
        return written

    def write_cache() -> None:
        try:
            _write_pdf_cache(cached, new_content)
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(Path, "write_bytes", pause_before_publish)
    writer = Thread(target=write_cache)
    writer.start()
    try:
        assert temporary_written.wait(timeout=5)
        assert cached.read_bytes() == old_content
    finally:
        allow_publish.set()
        writer.join(timeout=5)

    assert not writer.is_alive()
    assert errors == []
    assert cached.read_bytes() == new_content
    assert list(tmp_path.glob(".*.tmp")) == []


async def test_fetch_pdf_by_url_intercepts_epo_url(mcp_no_docling: FastMCP) -> None:
    """fetch_pdf_by_url returns a helpful error for EPO OPS URLs."""
    async with Client(mcp_no_docling) as client:
        result = await client.call_tool(
            "fetch_pdf_by_url",
            {
                "url": (
                    "https://ops.epo.org/rest-services/published-data/"
                    "publication/epodoc/EP3491801B1/fulltext/pdf"
                )
            },
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "use_fetch_patent_pdf"
    assert "fetch_patent_pdf" in data["detail"]


# ---------------------------------------------------------------------------
# Promotion: the same tools under a soft deadline they cannot meet
# ---------------------------------------------------------------------------


async def test_slow_conversion_is_promoted_and_polled(
    service_with_docling: Service,
    tmp_path: Path,
    jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Work past the deadline returns a handle whose result arrives by polling."""
    pdf = tmp_path / "slow.pdf"
    pdf.write_bytes(b"%PDF fake")

    async def slow_convert(*args: object, **kwargs: object) -> Conversion:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return converted("# Slow\n\nConverted late.")

    monkeypatch.setattr(service_with_docling.docling, "convert_outcome", slow_convert)

    async with PlainClient(pdf_app(service_with_docling, jobs)) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )
        handle = json.loads(result.content[0].text)
        assert handle["status"] == "working"
        assert handle["poll_with"] == "get_job_result"
        assert handle["retry_after_s"] > 0
        assert "convert_pdf_to_markdown" in handle["message"]

        settled = await _poll_job(client, handle["job_id"])

    assert settled["status"] == "completed"
    assert "# Slow" in settled["result"]["markdown"]


async def test_cache_hit_answers_inline_even_under_a_short_deadline(
    mcp_no_docling: FastMCP,  # noqa: ARG001
    service: Service,
    jobs: Jobs,
) -> None:
    """A cache hit mints no job: there is nothing slow to promote.

    This is the behaviour that replaces the old always-queue branching — the
    fast path is fast because it finishes, not because the tool special-cases
    it.
    """
    pdf_dir = service.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    cached = pdf_dir / "quick.pdf"
    cached.write_bytes(b"%PDF-1.7 cached")

    async with Client(pdf_app(service, jobs)) as client:
        result = await client.call_tool(
            "fetch_pdf_by_url",
            {"url": "https://example.com/quick.pdf", "filename": "quick"},
        )
    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["pdf_path"] == str(cached)


async def test_unknown_job_id_is_an_error(mcp_no_docling: FastMCP) -> None:
    """Polling an id that never existed fails rather than inventing a result."""
    async with Client(mcp_no_docling) as client:
        result = await client.call_tool(
            "get_job_result", {"job_id": "nope"}, raise_on_error=False
        )
    assert result.is_error


# ---------------------------------------------------------------------------
# Failure branches
# ---------------------------------------------------------------------------


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_download_failure(
    service: Service, slow_jobs: Jobs
) -> None:
    """A failed download is reported rather than raised."""
    pdf_url = "https://example.com/broken.pdf"
    paper_json = {
        "paperId": "brk1",
        "openAccessPdf": {"url": pdf_url},
        "title": "Broken",
    }

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/brk1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(return_value=httpx.Response(503))
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "brk1"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"
    assert data["detail"]


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_download_failure(
    service_with_docling: Service, slow_jobs: Jobs
) -> None:
    """fetch_and_convert still returns metadata when the download fails."""
    pdf_url = "https://example.com/fc_broken.pdf"
    paper_json = {
        "paperId": "fcb1",
        "openAccessPdf": {"url": pdf_url},
        "title": "FC Broken",
    }

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fcb1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(return_value=httpx.Response(503))
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "fcb1"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"
    assert data["metadata"]["paperId"] == "fcb1"
    assert data["pdf_source"] == "s2_oa"


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_conversion_failure(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A docling failure leaves the downloaded PDF reachable."""
    pdf_url = "https://example.com/fc_conv.pdf"
    paper_json = {
        "paperId": "fcc1",
        "openAccessPdf": {"url": pdf_url},
        "title": "FC Conv",
    }
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(side_effect=RuntimeError("boom")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fcc1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 conv")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "fcc1"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "conversion_failed"
    assert Path(data["pdf_path"]).exists()


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_no_oa_pdf(
    service_with_docling: Service, slow_jobs: Jobs
) -> None:
    """fetch_and_convert reports no_oa_pdf alongside the metadata it did get."""
    paper_json: dict[str, Any] = {
        "paperId": "noa1",
        "openAccessPdf": None,
        "externalIds": {},
    }

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/noa1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "noa1"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "no_oa_pdf"
    assert data["metadata"]["paperId"] == "noa1"


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_download_failure(
    service: Service, slow_jobs: Jobs
) -> None:
    """fetch_pdf_by_url reports a failed download."""
    pdf_url = "https://example.com/url_broken.pdf"

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(return_value=httpx.Response(404))
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_pdf_by_url", {"url": pdf_url})

    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_conversion_failure(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fetch_pdf_by_url reports a conversion failure but keeps the PDF path."""
    pdf_url = "https://example.com/url_conv.pdf"
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(side_effect=RuntimeError("boom")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 conv")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url", {"url": pdf_url, "filename": "url_conv"}
            )

    data = json.loads(result.content[0].text)
    assert data["error"] == "conversion_failed"
    assert Path(data["pdf_path"]).exists()


async def test_fetch_pdf_by_url_derives_stem_from_url(
    service: Service, slow_jobs: Jobs
) -> None:
    """Without an explicit filename the stem is derived and hash-suffixed."""
    pdf_url = "https://example.com/deep/path/report.pdf"

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 derived")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_pdf_by_url", {"url": pdf_url})

    data = json.loads(result.content[0].text)
    stem = Path(data["pdf_path"]).stem
    assert stem.startswith("report_")
    assert len(stem) == len("report_") + 8


# ---------------------------------------------------------------------------
# Paper-metadata cache reuse (#373)
# ---------------------------------------------------------------------------


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_reads_metadata_from_the_paper_cache(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cached paper record answers without a live S2 request (#373)."""
    pdf_url = "https://example.com/fcm_cached.pdf"
    await service_with_docling.cache.set_paper(
        "fcm1",
        {
            "paperId": "fcm1",
            "title": "Cached Metadata",
            "openAccessPdf": {"url": pdf_url},
        },
    )
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# From cache")),
    )

    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(f"{S2_BASE}/paper/fcm1").mock(return_value=httpx.Response(500))
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 cached meta")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "fcm1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["metadata"]["paperId"] == "fcm1"
    assert not s2.called


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_caches_the_resolved_paper(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resolved record is written to the cache so the next call reuses it."""
    pdf_url = "https://example.com/fcp_store.pdf"
    paper_json = {
        "paperId": "fcp1",
        "title": "Stored Metadata",
        "openAccessPdf": {"url": pdf_url},
    }
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Stored")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fcp1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 stored")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            await client.call_tool("fetch_and_convert", {"identifier": "fcp1"})

    assert await service_with_docling.cache.get_paper("fcp1") is not None


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_stores_an_alias_for_a_doi_identifier(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A DOI lookup records its alias, so a repeat call skips S2 (#373)."""
    s2_first(service_with_docling)
    pdf_url = "https://example.com/fcd_alias.pdf"
    paper_json = {
        "paperId": "fcd1",
        "title": "Aliased Paper",
        "openAccessPdf": {"url": pdf_url},
    }
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Aliased")),
    )

    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(f"{S2_BASE}/paper/DOI:10.1/xyz").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 aliased")
        )
        app = pdf_app(service_with_docling, slow_jobs)
        async with Client(app) as client:
            await client.call_tool("fetch_and_convert", {"identifier": "DOI:10.1/xyz"})
            first_calls = s2.call_count
            await client.call_tool("fetch_and_convert", {"identifier": "DOI:10.1/xyz"})

    assert await service_with_docling.cache.get_alias("DOI:10.1/xyz") == "fcd1"
    assert s2.call_count == first_calls


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_reads_metadata_from_the_paper_cache(
    service: Service, slow_jobs: Jobs
) -> None:
    """The sibling entry point reuses the same cached record (#373)."""
    pdf_url = "https://example.com/fpp_cached.pdf"
    await service.cache.set_paper(
        "fpp1",
        {
            "paperId": "fpp1",
            "title": "Cached For Pdf",
            "openAccessPdf": {"url": pdf_url},
        },
    )

    with respx.mock(assert_all_called=False) as router:
        s2 = router.get(f"{S2_BASE}/paper/fpp1").mock(return_value=httpx.Response(500))
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 sibling")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "fpp1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["path"].endswith("fpp1.pdf")
    assert not s2.called


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_does_not_cache_a_record_without_a_paper_id(
    service: Service, slow_jobs: Jobs
) -> None:
    """A record S2 returns with no paperId is used but not cached (#373).

    Caching it would key the row on the caller's identifier, so a later
    lookup by the real paper id would miss while this row lingered.
    """
    pdf_url = "https://example.com/noid.pdf"

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/noid1").mock(
            return_value=httpx.Response(
                200, json={"title": "No Id", "openAccessPdf": {"url": pdf_url}}
            )
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 noid")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "noid1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["path"].endswith("noid1.pdf")
    assert await service.cache.get_paper("noid1") is None


# ---------------------------------------------------------------------------
# access links on no-PDF outcomes
# ---------------------------------------------------------------------------

_ACCESS_LINKS = json.dumps(
    [
        {
            "label": "Library",
            "template": "https://resolver.example/link?{openurl}",
        },
        {"label": "Publisher", "template": "https://doi.org/{doi}"},
    ]
)


def _with_links(service: Service) -> Service:
    """Configure the service with two access-link templates."""
    service.config = dataclasses.replace(service.config, access_links=_ACCESS_LINKS)
    return service


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_paper_pdf_no_oa_offers_access_links(
    service: Service, slow_jobs: Jobs
) -> None:
    """no_oa_pdf carries the configured links, in order, and a note."""
    paper_json = {
        "paperId": "al1",
        "title": "Licensed paper",
        "openAccessPdf": None,
        "externalIds": {"DOI": "10.1000/al1"},
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/al1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        async with Client(pdf_app(_with_links(service), slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "al1"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "no_oa_pdf"
    assert [link["label"] for link in data["access_links"]] == ["Library", "Publisher"]
    assert data["access_links"][0]["url"].startswith(
        "https://resolver.example/link?url_ver=Z39.88-2004&"
    )
    assert data["access_links"][1]["url"] == "https://doi.org/10.1000/al1"
    assert "access_links" in data["note"]


@pytest.mark.respx(assert_all_called=False)
async def test_download_failure_offers_access_links(
    service: Service, slow_jobs: Jobs
) -> None:
    """A paywalled download (HTTP error) also carries the access links."""
    pdf_url = "https://publisher.example/paywalled.pdf"
    paper_json = {
        "paperId": "al2",
        "title": "Paywalled",
        "openAccessPdf": {"url": pdf_url},
        "externalIds": {"DOI": "10.1000/al2"},
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/al2").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(return_value=httpx.Response(403))
        async with Client(pdf_app(_with_links(service), slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "al2"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"
    assert len(data["access_links"]) == 2


@pytest.mark.respx(assert_all_called=False)
async def test_not_pdf_offers_access_links_in_fetch_and_convert(
    service_with_docling: Service, slow_jobs: Jobs
) -> None:
    """A login page served instead of a PDF carries the links through fetch_and_convert."""
    pdf_url = "https://publisher.example/login.pdf"
    paper_json = {
        "paperId": "al3",
        "title": "Login wall",
        "openAccessPdf": {"url": pdf_url},
        "externalIds": {"DOI": "10.1000/al3"},
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/al3").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"<html>Sign in</html>")
        )
        app = pdf_app(_with_links(service_with_docling), slow_jobs)
        async with Client(app) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "al3"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "not_pdf"
    assert data["metadata"]["paperId"] == "al3"
    assert len(data["access_links"]) == 2


async def _no_oa_payload(service: Service, slow_jobs: Jobs) -> dict[str, Any]:
    """Call fetch_paper_pdf for a paper with a DOI and no open-access PDF."""
    paper_json = {
        "paperId": "al4",
        "openAccessPdf": None,
        "externalIds": {"DOI": "10.1000/al4"},
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/al4").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "al4"})
    data: dict[str, Any] = json.loads(result.content[0].text)
    assert data["error"] == "no_oa_pdf"
    return data


async def test_no_oa_without_configuration_offers_the_doi_link(
    service: Service, slow_jobs: Jobs
) -> None:
    """Unconfigured, the payload offers the single doi.org link and the note."""
    data = await _no_oa_payload(service, slow_jobs)
    assert data["access_links"] == [
        {"label": "Publisher (DOI)", "url": "https://doi.org/10.1000/al4"}
    ]
    assert "note" in data


async def test_no_oa_with_empty_configuration_has_no_access_links(
    service: Service, slow_jobs: Jobs
) -> None:
    """An explicit empty list turns links off: the payload is unchanged."""
    service.config = dataclasses.replace(service.config, access_links="[]")
    data = await _no_oa_payload(service, slow_jobs)
    assert "access_links" not in data
    assert "note" not in data


@pytest.mark.respx(assert_all_called=False)
async def test_no_fillable_template_adds_no_access_links(
    service: Service, slow_jobs: Jobs
) -> None:
    """When no template can be filled for the paper, no links and no note."""
    service.config = dataclasses.replace(
        service.config,
        access_links=json.dumps(
            [{"label": "DOI", "template": "https://r.example/{doi}"}]
        ),
    )
    paper_json: dict[str, Any] = {
        "paperId": "al5",
        "openAccessPdf": None,
        "externalIds": {},
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/al5").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "al5"})

    data = json.loads(result.content[0].text)
    assert "access_links" not in data
    assert "note" not in data


# ---------------------------------------------------------------------------
# Fallback after the Semantic Scholar open-access URL fails (#568)
# ---------------------------------------------------------------------------


@pytest.mark.respx(assert_all_called=False)
async def test_landing_page_s2_url_falls_back_to_arxiv(
    service: Service, slow_jobs: Jobs
) -> None:
    """An S2 openAccessPdf URL serving HTML no longer ends the chain."""
    landing = "https://doi.org/10.1000/fb1"
    arxiv_pdf_url = "https://arxiv.org/pdf/2301.11111.pdf"
    paper_json = {
        "paperId": "fb1",
        "openAccessPdf": {"url": landing},
        "externalIds": {"ArXiv": "2301.11111", "DOI": "10.1000/fb1"},
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fb1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(landing).mock(
            return_value=httpx.Response(200, content=b"<html>landing</html>")
        )
        router.get(arxiv_pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 from arxiv")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "fb1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["source"] == "arxiv"
    assert Path(data["path"]).read_bytes() == b"%PDF-1.7 from arxiv"


@pytest.mark.respx(assert_all_called=False)
async def test_every_failed_source_is_reported(
    service: Service, slow_jobs: Jobs
) -> None:
    """When no source yields a PDF, the payload lists each attempt in order."""
    landing = "https://doi.org/10.1000/fb2"
    pmc_url = "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC77/pdf"
    paper_json = {
        "paperId": "fb2",
        "openAccessPdf": {"url": landing},
        "externalIds": {"PubMedCentral": "77", "DOI": "10.1000/fb2"},
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fb2").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(landing).mock(return_value=httpx.Response(200, content=b"<html>"))
        router.get(pmc_url).mock(return_value=httpx.Response(403))
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "fb2"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"
    assert data["pdf_source"] == "pmc"
    assert [(a["source"], a["error"]) for a in data["attempts"]] == [
        ("s2_oa", "not_pdf"),
        ("pmc", "download_failed"),
    ]
    assert data["attempts"][0]["url"] == landing
    assert "access_links" in data


@pytest.mark.respx(assert_all_called=False)
async def test_working_s2_url_makes_no_unpaywall_request(
    service: Service, slow_jobs: Jobs
) -> None:
    """Alternatives are resolved lazily: a working S2 URL costs no lookup."""
    pdf_url = "https://publisher.example/fb3.pdf"
    paper_json = {
        "paperId": "fb3",
        "openAccessPdf": {"url": pdf_url},
        "externalIds": {"DOI": "10.1000/fb3"},
    }
    service.config = dataclasses.replace(
        service.config, contact_email="test@example.com"
    )
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fb3").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 direct")
        )
        unpaywall = router.get(url__startswith="https://api.unpaywall.org/").mock(
            return_value=httpx.Response(404)
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "fb3"})

    data = json.loads(result.content[0].text)
    assert data["source"] == "s2_oa"
    assert not unpaywall.called


@pytest.mark.respx(assert_all_called=False)
async def test_unpaywall_url_equal_to_s2_url_is_not_retried(
    service: Service, slow_jobs: Jobs
) -> None:
    """A candidate URL already tried is skipped, so it appears once."""
    landing = "https://doi.org/10.1000/fb4"
    paper_json = {
        "paperId": "fb4",
        "openAccessPdf": {"url": landing},
        "externalIds": {"DOI": "10.1000/fb4"},
    }
    service.config = dataclasses.replace(
        service.config, contact_email="test@example.com"
    )
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fb4").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(landing).mock(return_value=httpx.Response(200, content=b"<html>"))
        router.get(url__startswith="https://api.unpaywall.org/").mock(
            return_value=httpx.Response(
                200, json={"best_oa_location": {"url_for_pdf": landing}}
            )
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "fb4"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "not_pdf"
    assert [a["source"] for a in data["attempts"]] == ["s2_oa"]


# ---------------------------------------------------------------------------
# fetch_pdf_by_url destination guard (#514)
# ---------------------------------------------------------------------------


async def test_fetch_pdf_by_url_refuses_private_destination(
    service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A URL resolving to a private address is refused before any request."""

    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        return ["10.0.0.7"]

    monkeypatch.setattr(_url_guard, "_resolve", resolve)
    with respx.mock(assert_all_called=False) as router:
        route = router.get("http://intranet.test/a.pdf").mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url",
                {"url": "http://intranet.test/a.pdf"},
                raise_on_error=False,
            )
    assert result.is_error
    text = result.content[0].text
    assert "'http://intranet.test/a.pdf' does not point to a public" in text
    assert "fetch_pdf_by_url" in text
    assert not route.called


async def test_fetch_pdf_by_url_names_the_refused_redirect(
    service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        return ["127.0.0.1"] if host == "internal.test" else ["93.184.216.34"]

    monkeypatch.setattr(_url_guard, "_resolve", resolve)
    with respx.mock(assert_all_called=False) as router:
        router.get("https://example.com/r.pdf").mock(
            return_value=httpx.Response(
                302, headers={"Location": "http://internal.test/x.pdf"}
            )
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url",
                {"url": "https://example.com/r.pdf"},
                raise_on_error=False,
            )
    assert result.is_error
    assert "redirects to 'http://internal.test/x.pdf'" in result.content[0].text


async def test_fetch_pdf_by_url_allow_private_skips_the_guard(
    service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the operator opt-out, private hosts and redirects are fetched."""

    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        raise AssertionError("the guard must not run when private hosts are allowed")

    monkeypatch.setattr(_url_guard, "_resolve", resolve)
    monkeypatch.setattr(
        service,
        "config",
        dataclasses.replace(service.config, pdf_fetch_allow_private=True),
    )
    with respx.mock() as router:
        router.get("http://intranet.test/r.pdf").mock(
            return_value=httpx.Response(
                302, headers={"Location": "http://intranet.test/a.pdf"}
            )
        )
        router.get("http://intranet.test/a.pdf").mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 intranet")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url", {"url": "http://intranet.test/r.pdf"}
            )
    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert "pdf_path" in data


async def test_fetch_pdf_by_url_unresolvable_host_is_download_failed(
    service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(_url_guard, "_resolve", resolve)
    async with Client(pdf_app(service, slow_jobs)) as client:
        result = await client.call_tool(
            "fetch_pdf_by_url", {"url": "https://nowhere.test/a.pdf"}
        )
    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"


# ---------------------------------------------------------------------------
# Paper download path destination guard (#573)
# ---------------------------------------------------------------------------

_PRIVATE_OA = "http://intranet.test/paper.pdf"
_ARXIV_PDF = "https://arxiv.org/pdf/2301.12345.pdf"
_GUARDED_PAPER = {
    "paperId": "grd1",
    "openAccessPdf": {"url": _PRIVATE_OA},
    "externalIds": {"ArXiv": "2301.12345"},
    "title": "Guarded",
}


async def _resolve_intranet_privately(host: str, port: int) -> list[str]:  # noqa: ARG001
    return ["10.0.0.7"] if host == "intranet.test" else ["93.184.216.34"]


async def test_fetch_paper_pdf_skips_a_private_candidate(
    service: Service,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A candidate on a non-public address is never requested; the next serves."""
    monkeypatch.setattr(_url_guard, "_resolve", _resolve_intranet_privately)
    caplog.set_level("INFO", logger="scholar_mcp._tools_pdf")
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/grd1").mock(
            return_value=httpx.Response(200, json=_GUARDED_PAPER)
        )
        private = router.get(_PRIVATE_OA).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 intranet")
        )
        router.get(_ARXIV_PDF).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 arxiv")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "grd1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["source"] == "arxiv"
    assert not private.called
    assert "pdf_candidate_blocked source=s2_oa" in caplog.text


async def test_fetch_and_convert_reports_a_refused_redirect(
    service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A public candidate redirecting to a private host fails that attempt."""
    monkeypatch.setattr(_url_guard, "_resolve", _resolve_intranet_privately)
    paper = {
        "paperId": "grd2",
        "openAccessPdf": {"url": "https://example.com/landing"},
        "title": "Redirected",
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/grd2").mock(
            return_value=httpx.Response(200, json=paper)
        )
        router.get("https://example.com/landing").mock(
            return_value=httpx.Response(302, headers={"Location": _PRIVATE_OA})
        )
        private = router.get(_PRIVATE_OA).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 intranet")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_and_convert", {"identifier": "grd2"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"
    assert data["pdf_source"] == "s2_oa"
    assert f"'{_PRIVATE_OA}' does not point to a public" in data["detail"]
    assert not private.called


async def test_fetch_paper_pdf_allow_private_fetches_a_private_candidate(
    service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator opt-out governs the paper path as well."""

    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        raise AssertionError("the guard must not run when private hosts are allowed")

    monkeypatch.setattr(_url_guard, "_resolve", resolve)
    monkeypatch.setattr(
        service,
        "config",
        dataclasses.replace(service.config, pdf_fetch_allow_private=True),
    )
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/grd1").mock(
            return_value=httpx.Response(200, json=_GUARDED_PAPER)
        )
        router.get(_PRIVATE_OA).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 intranet")
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "grd1"})

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["source"] == "s2_oa"


async def test_fetch_paper_pdf_unresolvable_candidate_is_download_failed(
    service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def resolve(host: str, port: int) -> list[str]:  # noqa: ARG001
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(_url_guard, "_resolve", resolve)
    paper = {
        "paperId": "grd3",
        "openAccessPdf": {"url": "https://nowhere.test/a.pdf"},
        "title": "Unresolvable",
    }
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/grd3").mock(
            return_value=httpx.Response(200, json=paper)
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool("fetch_paper_pdf", {"identifier": "grd3"})

    data = json.loads(result.content[0].text)
    assert data["error"] == "download_failed"
    assert data["pdf_source"] == "s2_oa"


async def test_fetch_and_convert_skips_markdown_cache_when_pdf_replaced(
    service_with_docling: Service, slow_jobs: Jobs
) -> None:
    """A PDF removed during conversion (replace=true, #546) leaves no Markdown.

    Otherwise the old document's text would be cached under the paper and
    served once the right PDF is uploaded.
    """
    pdf_dir = service_with_docling.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = pdf_dir / "r1.pdf"
    pdf_path.write_bytes(b"%PDF-1.7 wrong paper")

    async def convert_while_replaced(*_args: Any, **_kwargs: Any) -> Conversion:
        pdf_path.unlink()
        return converted("# Wrong paper")

    service_with_docling.docling.convert_outcome = convert_while_replaced  # type: ignore[union-attr,method-assign]
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/r1").mock(
            return_value=httpx.Response(
                200, json={"paperId": "r1", "openAccessPdf": None, "externalIds": {}}
            )
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            await client.call_tool("fetch_and_convert", {"identifier": "r1"})

    assert not (service_with_docling.config.cache_dir / "md" / "r1.md").exists()


async def test_convert_skips_markdown_cache_when_pdf_replaced(
    service_with_docling: Service, slow_jobs: Jobs
) -> None:
    """convert_pdf_to_markdown caches nothing for a PDF replaced mid-conversion."""
    pdf_dir = service_with_docling.config.cache_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = pdf_dir / "r2.pdf"
    pdf_path.write_bytes(b"%PDF-1.7 wrong paper")

    async def convert_while_replaced(*_args: Any, **_kwargs: Any) -> Conversion:
        pdf_path.unlink()
        return converted("# Wrong paper")

    service_with_docling.docling.convert_outcome = convert_while_replaced  # type: ignore[union-attr,method-assign]
    async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
        await client.call_tool("convert_pdf_to_markdown", {"file_path": str(pdf_path)})

    assert not (service_with_docling.config.cache_dir / "md" / "r2.md").exists()


# ---------------------------------------------------------------------------
# find (#859)
# ---------------------------------------------------------------------------


async def test_convert_cached_markdown_finds_a_string(
    mcp_with_docling: FastMCP, service_with_docling: Service, tmp_path: Path
) -> None:
    """find reaches page_text: the page opens at the match, offsets in the text."""
    pdf = tmp_path / "found.pdf"
    pdf.write_bytes(b"%PDF fake")
    md_dir = service_with_docling.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    text = "x" * 300 + "Zero  Trust" + "y" * 300
    (md_dir / "found.md").write_text(text, encoding="utf-8")

    async with Client(mcp_with_docling) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown",
            {"file_path": str(pdf), "find": "zero trust", "max_chars": 400},
        )

    data = json.loads(result.content[0].text)
    assert data["text_offset"] == 100
    assert data["find_total"] == 1
    match = data["find_matches"][0]
    assert (match["field"], match["offset"], match["end"]) == ("markdown", 300, 311)
    assert match["exact"] is False


async def test_convert_refuses_an_empty_find_before_converting(
    mcp_with_docling: FastMCP,
    service_with_docling: Service,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    convert = AsyncMock(return_value=converted("# never"))
    monkeypatch.setattr(service_with_docling.docling, "convert_outcome", convert)

    async with Client(mcp_with_docling) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown",
            {"file_path": str(pdf), "find": "  "},
            raise_on_error=False,
        )

    assert result.is_error
    assert "find '  ' holds no text to search for" in result.content[0].text
    assert "Call convert_pdf_to_markdown again" in result.content[0].text
    convert.assert_not_called()


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_and_convert_finds_a_string(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf_url = "https://example.com/find_paper.pdf"
    paper_json = {"paperId": "fd1", "openAccessPdf": {"url": pdf_url}, "title": "F"}
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(
            return_value=converted(
                f"# Converted\n\nThe {chr(0x201C)}quoted{chr(0x201D)} claim."
            )
        ),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{S2_BASE}/paper/fd1").mock(
            return_value=httpx.Response(200, json=paper_json)
        )
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.4 fd content")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_and_convert", {"identifier": "fd1", "find": '"quoted" claim'}
            )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["find_total"] == 1
    assert data["find_matches"][0]["offset"] == 17
    assert data["find_matches"][0]["field"] == "markdown"


async def test_fetch_and_convert_refuses_an_empty_find_before_resolving(
    service: Service, slow_jobs: Jobs
) -> None:
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{S2_BASE}/paper/fd2").mock(
            return_value=httpx.Response(200, json={"paperId": "fd2"})
        )
        async with Client(pdf_app(service, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_and_convert",
                {"identifier": "fd2", "find": ""},
                raise_on_error=False,
            )

    assert result.is_error
    assert "holds no text to search for" in result.content[0].text
    assert "Call fetch_and_convert again" in result.content[0].text
    assert not route.called


@pytest.mark.respx(assert_all_called=False)
async def test_fetch_pdf_by_url_finds_a_string(
    service_with_docling: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf_url = "https://example.com/custom/find.pdf"
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Custom Paper\n\nFrom URL.")),
    )

    with respx.mock(assert_all_called=False) as router:
        router.get(pdf_url).mock(
            return_value=httpx.Response(200, content=b"%PDF-1.7 custom")
        )
        async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_pdf_by_url", {"url": pdf_url, "find": "absent words"}
            )

    data = json.loads(result.content[0].text)
    _assert_inline(data)
    assert data["find_total"] == 0
    assert data["find_matches"] == []
    assert data["text_offset"] == 0
    assert data["markdown"] == "# Custom Paper\n\nFrom URL."


async def test_failed_vlm_enrichment_is_cached_as_a_standard_conversion(
    service_with_docling: Service,
    tmp_path: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A VLM conversion whose enrichment all failed is not filed as _vlm (#604)."""
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    monkeypatch.setattr(
        service_with_docling.docling,
        "convert_outcome",
        AsyncMock(
            return_value=converted("# Paper", vlm_skip_reason="vlm_enrichment_failed")
        ),
    )

    async with Client(pdf_app(service_with_docling, slow_jobs)) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf), "use_vlm": True}
        )

    data = json.loads(result.content[0].text)
    assert data["vlm_used"] is False
    assert data["vlm_skip_reason"] == "vlm_enrichment_failed"
    assert data["path"].endswith("/paper.md")
