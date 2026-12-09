"""Tests for the service lifespan and the domain ``Service``."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from scholar_mcp._cache import ScholarCache
from scholar_mcp._enrichment import EnrichmentPipeline
from scholar_mcp._s2_client import S2_KEY_STATUS, S2Client
from scholar_mcp._server_deps import bind_config, server_lifespan
from scholar_mcp.config import ProjectConfig
from scholar_mcp.domain import (
    Service,
    _build_docling,
    _build_enrichment_pipeline,
    _start_s2_keepalive,
)
from tests.conftest import tasks_server


def _restore_key_status_after(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have *monkeypatch* put the process-wide key status back at teardown.

    The service binds ``S2_KEY_STATUS`` when it builds its client, so a
    lifespan test would otherwise leave its verdict to whichever test runs
    next.
    """
    for field in ("configured", "verdict", "last_accepted", "last_rejected"):
        monkeypatch.setattr(S2_KEY_STATUS, field, getattr(S2_KEY_STATUS, field))


def _runs_keepalive(task: asyncio.Task[Any]) -> bool:
    """Whether *task* is running the S2 keepalive coroutine."""
    return getattr(task.get_coro(), "__qualname__", None) == "run_keepalive"


def test_build_enrichment_pipeline() -> None:
    """Pipeline builder returns an EnrichmentPipeline with registered enrichers."""
    pipeline = _build_enrichment_pipeline()
    assert isinstance(pipeline, EnrichmentPipeline)
    # Should have enrichers in at least two phases (0 and 1)
    assert len(pipeline._phases) >= 2


async def test_start_s2_keepalive_returns_none_without_key() -> None:
    """No keepalive task is created when no S2 API key is configured."""
    client = S2Client(api_key=None, delay=0.0)
    task = _start_s2_keepalive(client, api_key=None)
    assert task is None


async def test_start_s2_keepalive_creates_task_with_key() -> None:
    """A keepalive task is created and cancellable when an S2 API key is configured."""
    client = S2Client(api_key="fake-key", delay=0.0)
    task = _start_s2_keepalive(client, api_key="fake-key")
    assert task is not None
    assert isinstance(task, asyncio.Task)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_lifespan_starts_and_cancels_keepalive_with_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Entering/exiting the real lifespan starts and cleanly cancels the
    keepalive task end-to-end when an S2 API key is configured."""
    monkeypatch.setenv("SCHOLAR_MCP_S2_API_KEY", "fake-key")
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path))
    _restore_key_status_after(monkeypatch)
    app = tasks_server(name="test")
    bind_config(app, ProjectConfig.from_env())

    with caplog.at_level("INFO", logger="scholar_mcp.domain"):
        async with server_lifespan(app) as ctx:
            assert ctx["service"].s2 is not None
            # The service's client feeds the status get_server_info reads.
            s2 = S2_KEY_STATUS.as_dict()
            assert s2["key_configured"] is True
            assert s2["key_status"] == "unknown"
            tasks_while_open = {t for t in asyncio.all_tasks() if _runs_keepalive(t)}
            assert len(tasks_while_open) == 1

    assert "s2_keepalive_started interval_days=7" in caplog.text
    tasks_after_close = {t for t in asyncio.all_tasks() if _runs_keepalive(t)}
    assert not tasks_after_close


async def test_lifespan_does_not_start_keepalive_without_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Entering the real lifespan with no S2 API key configured starts no
    keepalive task."""
    monkeypatch.delenv("SCHOLAR_MCP_S2_API_KEY", raising=False)
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path))
    _restore_key_status_after(monkeypatch)
    S2_KEY_STATUS.bind(configured=True)  # a previous keyed service's record
    app = tasks_server(name="test")
    bind_config(app, ProjectConfig.from_env())

    with caplog.at_level("INFO", logger="scholar_mcp.domain"):
        async with server_lifespan(app) as ctx:
            assert ctx["service"].s2 is not None
            assert S2_KEY_STATUS.as_dict()["key_status"] == "not_configured"
            tasks_while_open = {t for t in asyncio.all_tasks() if _runs_keepalive(t)}
            assert not tasks_while_open

    assert "s2_keepalive_not_started reason=no_api_key" in caplog.text


async def test_lifespan_builds_and_closes_docling_when_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A configured docling URL reaches the service and its HTTP client is
    closed on teardown."""
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SCHOLAR_MCP_DOCLING_URL", "http://docling.invalid")
    monkeypatch.setenv("SCHOLAR_MCP_VLM_API_URL", "http://vlm.invalid/v1")
    monkeypatch.setenv("SCHOLAR_MCP_VLM_API_KEY", "fake-key")
    monkeypatch.setenv("SCHOLAR_MCP_VLM_MODEL", "gpt-4o")
    app = tasks_server(name="test")
    bind_config(app, ProjectConfig.from_env())

    with caplog.at_level("INFO", logger="scholar_mcp.domain"):
        async with server_lifespan(app) as ctx:
            docling = ctx["service"].docling
            assert docling is not None
            assert docling.vlm_available is True
            http = docling.http_client

    assert "docling_configured url=http://docling.invalid" in caplog.text
    assert "vlm_available=True" in caplog.text
    assert http.is_closed


async def test_build_docling_returns_none_pair_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """No docling URL yields no client pair and says so in the log."""
    monkeypatch.delenv("SCHOLAR_MCP_DOCLING_URL", raising=False)

    with caplog.at_level("INFO", logger="scholar_mcp.domain"):
        http, docling = _build_docling(ProjectConfig.from_env())

    assert (http, docling) == (None, None)
    assert "docling_not_configured pdf_tools=disabled" in caplog.text


async def test_start_failure_closes_what_was_already_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure part-way through startup unwinds the clients built before it.

    The cache opens after every HTTP client exists, so failing it proves the
    exit stack closes earlier resources instead of stranding them (#230).
    """
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path))
    service = Service(ProjectConfig.from_env())

    async def boom(self: object) -> None:  # noqa: ARG001
        raise RuntimeError("cache unavailable")

    monkeypatch.setattr("scholar_mcp.domain.ScholarCache.open", boom)

    with pytest.raises(RuntimeError, match="cache unavailable"):
        await service.start()

    assert service.openalex._client.is_closed
    assert service.crossref._client.is_closed


async def test_stop_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second ``stop`` after a clean shutdown is a no-op."""
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path))
    service = Service(ProjectConfig.from_env())
    await service.start()
    await service.stop()
    await service.stop()


async def test_start_failure_closes_a_partially_opened_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cache that fails after connecting is closed rather than stranded.

    ``ScholarCache.open`` assigns a live aiosqlite connection before applying
    the schema and the migrations, so the cleanup has to be registered before
    the await, not after it.
    """
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path))
    opened: list[ScholarCache] = []

    class RecordingCache(ScholarCache):
        def __init__(self, db_path: Path) -> None:
            super().__init__(db_path)
            opened.append(self)

    async def failing_migrations(_db: object) -> None:
        raise RuntimeError("migration failed")

    monkeypatch.setattr("scholar_mcp.domain.ScholarCache", RecordingCache)
    monkeypatch.setattr("scholar_mcp._cache._apply_migrations", failing_migrations)

    service = Service(ProjectConfig.from_env())
    with pytest.raises(RuntimeError, match="migration failed"):
        await service.start()

    assert opened, "the service never constructed a cache"
    assert opened[0]._db is None, "the partially opened cache was not closed"


async def test_build_docling_passes_vlm_params(monkeypatch: pytest.MonkeyPatch) -> None:
    """SCHOLAR_MCP_VLM_PARAMS reaches the docling client parsed (#606)."""
    monkeypatch.setenv("SCHOLAR_MCP_DOCLING_URL", "http://docling.invalid")
    monkeypatch.setenv("SCHOLAR_MCP_VLM_PARAMS", '{"temperature": 1}')

    http, docling = _build_docling(ProjectConfig.from_env())

    assert docling is not None
    assert docling.vlm_params == {"temperature": 1}
    assert http is not None
    await http.aclose()


async def test_build_docling_passes_the_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SCHOLAR_MCP_DOCLING_TIMEOUT_S reaches the docling client (#810)."""
    monkeypatch.setenv("SCHOLAR_MCP_DOCLING_URL", "http://docling.invalid")
    monkeypatch.setenv("SCHOLAR_MCP_DOCLING_TIMEOUT_S", "1800")

    http, docling = _build_docling(ProjectConfig.from_env())

    assert docling is not None
    assert docling.timeout_s == 1800.0
    assert http is not None
    await http.aclose()


async def test_build_docling_sends_api_key_header(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """SCHOLAR_MCP_DOCLING_API_KEY rides every docling request, unlogged (#809)."""
    monkeypatch.setenv("SCHOLAR_MCP_DOCLING_URL", "http://docling.invalid")
    monkeypatch.setenv("SCHOLAR_MCP_DOCLING_API_KEY", "docling-secret")

    with caplog.at_level("INFO", logger="scholar_mcp.domain"):
        http, _ = _build_docling(ProjectConfig.from_env())

    assert http is not None
    assert http.headers["X-Api-Key"] == "docling-secret"
    assert "api_key=set" in caplog.text
    assert "docling-secret" not in caplog.text
    await http.aclose()


async def test_build_docling_sends_no_api_key_header_when_unset(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Without a key the docling client sends no X-Api-Key header (#809)."""
    monkeypatch.setenv("SCHOLAR_MCP_DOCLING_URL", "http://docling.invalid")
    monkeypatch.delenv("SCHOLAR_MCP_DOCLING_API_KEY", raising=False)

    with caplog.at_level("INFO", logger="scholar_mcp.domain"):
        http, _ = _build_docling(ProjectConfig.from_env())

    assert http is not None
    assert "X-Api-Key" not in http.headers
    assert "api_key=unset" in caplog.text
    await http.aclose()
