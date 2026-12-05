"""Download links for PDFs the server holds (#356): the tool, the sink, the route.

Links are minted through a client and fetched over the server's own ASGI app,
so each test exercises what a remote caller sees. The personal library is the
synthetic one in ``tests/fixtures/library``.
"""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import math
import os
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

import httpx
import pytest
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp.exceptions import ToolError
from mcp.types import TextContent

from scholar_mcp._tools_download import DOWNLOAD_TOOL, _check_ttl, served_roots
from scholar_mcp.config import ProjectConfig
from scholar_mcp.server import make_server
from tests.fixtures.library import PDF_BYTES, write_library

_HTTP_ENV = {
    "SCHOLAR_MCP_BASE_URL": "https://mcp.test",
    "SCHOLAR_MCP_READ_ONLY": "false",
}


# ---------------------------------------------------------------------------
# Servers, built synchronously outside any event loop
# ---------------------------------------------------------------------------


def _build(
    monkeypatch: pytest.MonkeyPatch,
    cache_dir: Path,
    transport: str,
    env: dict[str, str],
) -> FastMCP:
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(cache_dir))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return make_server(transport=transport, configure_logging=False)


@pytest.fixture
def library_base(tmp_path: Path) -> Path:
    """The synthetic library, laid out apart from the cache."""
    base = tmp_path / "library"
    write_library(base)
    return base


@pytest.fixture
def library_env(library_base: Path) -> dict[str, str]:
    return {
        **_HTTP_ENV,
        "SCHOLAR_MCP_LIBRARY_BIB": str(library_base / "bib" / "library.bib"),
        "SCHOLAR_MCP_LIBRARY_ROOT": str(library_base),
    }


@pytest.fixture
def http_server(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, library_env: dict[str, str]
) -> FastMCP:
    """An HTTP server with a public URL and a personal library."""
    return _build(monkeypatch, tmp_path / "cache", "http", library_env)


@pytest.fixture
def pdf_dir(tmp_path: Path) -> Path:
    path = tmp_path / "cache" / "pdfs"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def outside_pdf(tmp_path: Path) -> Path:
    """A valid PDF outside both served folders."""
    path = tmp_path / "elsewhere" / "secret.pdf"
    path.parent.mkdir()
    path.write_bytes(PDF_BYTES)
    return path


def _registered(mcp: FastMCP) -> bool:
    return asyncio.run(mcp.get_tool(DOWNLOAD_TOOL)) is not None


# ---------------------------------------------------------------------------
# Calls and fetches
# ---------------------------------------------------------------------------


async def _call(mcp: FastMCP, args: dict[str, Any]) -> dict[str, Any]:
    async with Client(mcp) as client:
        result = await client.call_tool(DOWNLOAD_TOOL, args)
    block = result.content[0]
    assert isinstance(block, TextContent)
    return cast("dict[str, Any]", json.loads(block.text))


async def _call_error(mcp: FastMCP, args: dict[str, Any]) -> str:
    async with Client(mcp) as client:
        result = await client.call_tool(DOWNLOAD_TOOL, args, raise_on_error=False)
    assert result.is_error, result
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


async def _get(mcp: FastMCP, url: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=mcp.http_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://mcp.test") as c:
        return await c.get(urlparse(url).path)


# ---------------------------------------------------------------------------
# Wiring: the same gate as the upload tool
# ---------------------------------------------------------------------------


def test_tool_visible_on_http_with_base_url(http_server: FastMCP) -> None:
    assert _registered(http_server)


def test_tool_absent_on_stdio(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, library_env: dict[str, str]
) -> None:
    mcp = _build(monkeypatch, tmp_path / "cache", "stdio", library_env)
    assert not _registered(mcp)


def test_tool_absent_without_base_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, library_env: dict[str, str]
) -> None:
    env = {k: v for k, v in library_env.items() if k != "SCHOLAR_MCP_BASE_URL"}
    monkeypatch.delenv("SCHOLAR_MCP_BASE_URL", raising=False)
    assert not _registered(_build(monkeypatch, tmp_path / "cache", "http", env))


def test_tool_hidden_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, library_env: dict[str, str]
) -> None:
    env = {**library_env, "SCHOLAR_MCP_READ_ONLY": "true"}
    assert not _registered(_build(monkeypatch, tmp_path / "cache", "http", env))


def test_instructions_name_both_link_tools(http_server: FastMCP) -> None:
    instructions = http_server.instructions or ""
    assert "call create_upload_link and then PUT" in instructions
    assert f"call {DOWNLOAD_TOOL} and GET" in instructions


# ---------------------------------------------------------------------------
# The served folders
# ---------------------------------------------------------------------------


def test_roots_without_library_are_the_pdf_cache(tmp_path: Path) -> None:
    config = ProjectConfig(cache_dir=tmp_path / "cache")
    assert served_roots(config) == ((tmp_path / "cache" / "pdfs").resolve(),)


def test_library_root_defaults_to_the_bib_folder(tmp_path: Path) -> None:
    config = ProjectConfig(
        cache_dir=tmp_path / "cache", library_bib=tmp_path / "lib" / "refs.bib"
    )
    assert served_roots(config)[1] == (tmp_path / "lib").resolve()


def test_configured_library_root_wins(tmp_path: Path) -> None:
    config = ProjectConfig(
        cache_dir=tmp_path / "cache",
        library_bib=tmp_path / "lib" / "bib" / "refs.bib",
        library_root=tmp_path / "lib",
    )
    assert served_roots(config)[1] == (tmp_path / "lib").resolve()


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


async def test_cache_pdf_is_served(http_server: FastMCP, pdf_dir: Path) -> None:
    (pdf_dir / "p1.pdf").write_bytes(PDF_BYTES)
    data = await _call(http_server, {"path": str(pdf_dir / "p1.pdf")})
    assert data["url"].startswith("https://mcp.test/transfer/")
    assert data["expires_in_s"] > 0
    assert data["filename"] == "p1.pdf"
    response = await _get(http_server, data["url"])
    assert response.status_code == 200
    assert response.content == PDF_BYTES
    assert response.headers["content-type"] == "application/pdf"
    assert 'filename="p1.pdf"' in response.headers["content-disposition"]


async def test_library_pdf_from_search_library_is_served(
    http_server: FastMCP, library_base: Path
) -> None:
    async with Client(http_server) as client:
        found = await client.call_tool("search_library", {"query": "late2023"})
    file_path = json.loads(found.content[0].text)["entries"][0]["file_path"]
    data = await _call(http_server, {"path": file_path})
    response = await _get(http_server, data["url"])
    assert response.status_code == 200
    assert response.content == (library_base / "docs" / "late-header.pdf").read_bytes()


async def test_symlink_inside_a_root_is_served(
    http_server: FastMCP, pdf_dir: Path, library_base: Path
) -> None:
    # A link from the cache into the library stays inside the served folders.
    (pdf_dir / "alias.pdf").symlink_to(library_base / "docs" / "smith2020.pdf")
    data = await _call(http_server, {"path": str(pdf_dir / "alias.pdf")})
    assert data["filename"] == "smith2020.pdf"
    assert (await _get(http_server, data["url"])).content == PDF_BYTES


@pytest.fixture
def symlinked_cache_server(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[FastMCP, Path]:
    """A server whose cache folder is reached through a symlink."""
    real = tmp_path / "volume"
    (real / "pdfs").mkdir(parents=True)
    link = tmp_path / "cache-link"
    link.symlink_to(real)
    return _build(monkeypatch, link, "http", _HTTP_ENV), link


async def test_cache_reached_through_a_symlink_is_served(
    symlinked_cache_server: tuple[FastMCP, Path],
) -> None:
    mcp, cache_dir = symlinked_cache_server
    (cache_dir / "pdfs" / "p2.pdf").write_bytes(PDF_BYTES)
    data = await _call(mcp, {"path": str(cache_dir / "pdfs" / "p2.pdf")})
    assert (await _get(mcp, data["url"])).status_code == 200


# ---------------------------------------------------------------------------
# Refused when minting
# ---------------------------------------------------------------------------


async def test_path_outside_both_roots_refused(
    http_server: FastMCP, outside_pdf: Path
) -> None:
    message = await _call_error(http_server, {"path": str(outside_pdf)})
    assert str(outside_pdf) in message
    assert "personal library" in message


async def test_markdown_path_refusal_names_the_tools_that_return_pdf_paths(
    http_server: FastMCP, tmp_path: Path
) -> None:
    """A Markdown path, such as convert_pdf_to_markdown's, is refused.

    The message names, by tool, each key that does carry a PDF path, and
    every tool it names is one this server offers next to the download tool.
    """
    markdown = tmp_path / "cache" / "md" / "p1.md"
    markdown.parent.mkdir(parents=True)
    markdown.write_text("# text", encoding="utf-8")
    message = await _call_error(http_server, {"path": str(markdown)})

    named = {
        "fetch_paper_pdf",
        "fetch_and_convert",
        "fetch_pdf_by_url",
        "create_upload_link",
        "search_library",
    }
    for tool in named:
        assert tool in message
        assert await http_server.get_tool(tool) is not None, tool
    assert "path from fetch_paper_pdf" in message
    assert "file_path from search_library" in message


async def test_traversal_out_of_the_cache_refused(
    http_server: FastMCP, pdf_dir: Path, outside_pdf: Path
) -> None:
    sneaky = f"{pdf_dir}/../../elsewhere/{outside_pdf.name}"
    message = await _call_error(http_server, {"path": sneaky})
    assert "personal library" in message


async def test_symlink_escaping_the_cache_refused(
    http_server: FastMCP, pdf_dir: Path, outside_pdf: Path
) -> None:
    (pdf_dir / "escape.pdf").symlink_to(outside_pdf)
    message = await _call_error(http_server, {"path": str(pdf_dir / "escape.pdf")})
    assert "personal library" in message


async def test_unusable_path_refused(http_server: FastMCP) -> None:
    message = await _call_error(http_server, {"path": "a\x00b.pdf"})
    assert "personal library" in message


async def test_missing_file_refused(http_server: FastMCP, pdf_dir: Path) -> None:
    message = await _call_error(http_server, {"path": str(pdf_dir / "gone.pdf")})
    assert "No file" in message


async def test_folder_refused_as_missing(http_server: FastMCP, pdf_dir: Path) -> None:
    message = await _call_error(http_server, {"path": str(pdf_dir)})
    assert "No file" in message


async def test_bib_file_beside_the_documents_refused(
    http_server: FastMCP, library_base: Path
) -> None:
    # The .bib sits under the library root; only PDFs leave the server.
    bib = library_base / "bib" / "library.bib"
    message = await _call_error(http_server, {"path": str(bib)})
    assert "not a PDF" in message


@pytest.mark.parametrize("ttl_s", [0, -5], ids=["zero", "negative"])
async def test_non_positive_ttl_refused(
    http_server: FastMCP, pdf_dir: Path, ttl_s: float
) -> None:
    (pdf_dir / "p1.pdf").write_bytes(PDF_BYTES)
    message = await _call_error(
        http_server, {"path": str(pdf_dir / "p1.pdf"), "ttl_s": ttl_s}
    )
    assert "ttl_s" in message


@pytest.mark.parametrize(
    "ttl_s", [math.nan, 0.0, -5.0], ids=["nan", "zero", "negative"]
)
def test_ttl_check_refuses_nan_and_non_positive(ttl_s: float) -> None:
    # Checked directly: a client's JSON encoding may turn NaN into null
    # before it reaches the tool.
    with pytest.raises(ToolError, match="ttl_s must be greater than 0"):
        _check_ttl(ttl_s)


@pytest.mark.parametrize("ttl_s", [None, 0.5, math.inf], ids=["unset", "small", "inf"])
def test_ttl_check_lets_positive_and_unset_through(ttl_s: float | None) -> None:
    _check_ttl(ttl_s)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
async def test_unreadable_pdf_is_a_server_fault(
    http_server: FastMCP, pdf_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    locked = pdf_dir / "locked.pdf"
    locked.write_bytes(PDF_BYTES)
    locked.chmod(0)
    try:
        with caplog.at_level(logging.WARNING):
            message = await _call_error(http_server, {"path": str(locked)})
    finally:
        locked.chmod(0o600)
    assert "operator" in message
    assert "pdf_download_refused reason=unreadable" in caplog.text


# ---------------------------------------------------------------------------
# Checked again when fetched
# ---------------------------------------------------------------------------


async def _minted(mcp: FastMCP, path: Path) -> str:
    return str((await _call(mcp, {"path": str(path)}))["url"])


async def test_file_deleted_after_minting_is_gone(
    http_server: FastMCP, pdf_dir: Path
) -> None:
    target = pdf_dir / "p1.pdf"
    target.write_bytes(PDF_BYTES)
    url = await _minted(http_server, target)
    target.unlink()
    assert (await _get(http_server, url)).status_code == 410


async def test_file_swapped_for_escaping_symlink_is_forbidden(
    http_server: FastMCP, pdf_dir: Path, outside_pdf: Path
) -> None:
    target = pdf_dir / "p1.pdf"
    target.write_bytes(b"%PDF-1.7 cached")
    url = await _minted(http_server, target)
    target.unlink()
    target.symlink_to(outside_pdf)
    response = await _get(http_server, url)
    assert response.status_code == 403
    assert response.content == b""


def _fail_open_of(
    monkeypatch: pytest.MonkeyPatch, target: Path, error: OSError
) -> None:
    """Make ``os.open`` raise *error* for *target* alone, as a race would."""
    real_open = os.open
    resolved = str(target.resolve())

    def fake_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if os.fspath(path) == resolved:
            raise error
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", fake_open)


@pytest.mark.parametrize(
    "case",
    [
        (PermissionError(errno.EACCES, "denied"), "unreadable", logging.WARNING),
        (OSError(errno.ELOOP, "symlink"), "symlink", logging.INFO),
        (OSError(errno.EIO, "io"), "unreadable", logging.WARNING),
    ],
    ids=["permission", "symlink-swapped-in", "io-error"],
)
async def test_file_unopenable_at_download_is_forbidden(
    http_server: FastMCP,
    pdf_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    case: tuple[OSError, str, int],
) -> None:
    error, reason, level = case
    target = pdf_dir / "p1.pdf"
    target.write_bytes(PDF_BYTES)
    url = await _minted(http_server, target)
    _fail_open_of(monkeypatch, target, error)
    with caplog.at_level(logging.INFO, logger="scholar_mcp._tools_download"):
        response = await _get(http_server, url)
    assert response.status_code == 403
    assert response.content == b""
    refusals = [
        r for r in caplog.records if r.getMessage().startswith("pdf_download_refused")
    ]
    assert len(refusals) == 1
    assert f"reason={reason}" in refusals[0].getMessage()
    assert refusals[0].levelno == level


async def test_file_swapped_for_non_pdf_is_gone(
    http_server: FastMCP, pdf_dir: Path
) -> None:
    target = pdf_dir / "p1.pdf"
    target.write_bytes(PDF_BYTES)
    url = await _minted(http_server, target)
    target.write_text("<html>login</html>")
    assert (await _get(http_server, url)).status_code == 410


async def test_file_swapped_for_a_fifo_is_gone(
    http_server: FastMCP, pdf_dir: Path
) -> None:
    target = pdf_dir / "p1.pdf"
    target.write_bytes(PDF_BYTES)
    url = await _minted(http_server, target)
    target.unlink()
    os.mkfifo(target)
    assert (await _get(http_server, url)).status_code == 410


async def test_file_swapped_for_a_folder_is_gone(
    http_server: FastMCP, pdf_dir: Path
) -> None:
    target = pdf_dir / "p1.pdf"
    target.write_bytes(PDF_BYTES)
    url = await _minted(http_server, target)
    target.unlink()
    target.mkdir()
    assert (await _get(http_server, url)).status_code == 410


async def test_parent_swapped_for_a_file_is_gone(
    http_server: FastMCP, pdf_dir: Path
) -> None:
    folder = pdf_dir / "sub"
    folder.mkdir()
    target = folder / "p1.pdf"
    target.write_bytes(PDF_BYTES)
    url = await _minted(http_server, target)
    target.unlink()
    folder.rmdir()
    folder.write_bytes(b"not a folder")
    assert (await _get(http_server, url)).status_code == 410


async def test_sink_writes_uploads_to_the_cache(pdf_dir: Path) -> None:
    # The route's one sink serves both directions; uploads go to the cache.
    from fastmcp_pvl_core import TransferSinkError

    from scholar_mcp._tools_download import PdfTransferSink
    from scholar_mcp._tools_upload import PdfUploadSink

    sink = PdfTransferSink(PdfUploadSink(pdf_dir), (pdf_dir.resolve(),))
    result = await sink.write("up1", PDF_BYTES)
    assert Path(result["pdf_path"]).read_bytes() == PDF_BYTES
    with pytest.raises(TransferSinkError):
        await sink.write("up1", PDF_BYTES)
