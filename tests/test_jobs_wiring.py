"""Guards for the pvl-core jobs wiring in `register_tools` / `make_server`.

`SCHOLAR_MCP_JOBS_*` is documented automatically -- the config-surface
generator reads `JobsConfig` from pvl-core whether or not anything wires it.
Documentation without wiring is how a feature ships inert, so these tests
assert the wiring itself: that a `Jobs` reaches the long-running tools, that
the single polling tool is registered, and -- the part a construction-only
check would miss -- that the config it is built from is the *environment's*
rather than a default-constructed stand-in.

The soft deadline is the observable that proves it. Nothing but an
env-derived `JobsConfig` shortens it, so a `register_tools` that stopped
reading the environment leaves the 25s default here and the promotion
assertion fails.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import (
    JobNotFoundError,
    JobsConfig,
    ServerConfig,
    build_jobs,
)
from fastmcp_pvl_core._errors import ConfigurationError

from scholar_mcp._docling_client import Conversion, DoclingClient
from scholar_mcp._server_deps import bind_config
from scholar_mcp._tools_pdf import register_pdf_tools
from scholar_mcp.config import ProjectConfig
from scholar_mcp.domain import Service
from scholar_mcp.tools import register_tools
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.conversions import converted

# Unhides every job-backed tool, applied to the `server` fixture by indirect
# parametrisation.  The fixture builds the server synchronously and points
# `cache_dir` at scratch state itself, so an async test never calls
# `make_server()` inside the running loop (#338).
_EVERYTHING_VISIBLE = {
    "SCHOLAR_MCP_READ_ONLY": "false",
    "SCHOLAR_MCP_EPO_CONSUMER_KEY": "k",
    "SCHOLAR_MCP_EPO_CONSUMER_SECRET": "s",
}


def _slow_docling_service(service: Service) -> Service:
    """Attach a docling client whose conversion outlives any short deadline.

    Args:
        service: The service to attach to.

    Returns:
        The same service, with a deliberately slow `docling`.
    """
    docling = DoclingClient(
        http_client=httpx.AsyncClient(base_url="http://docling:5001"),
        vlm_api_url=None,
        vlm_api_key=None,
        vlm_model="gpt-4o",
    )

    async def slow_convert(*args: object, **kwargs: object) -> Conversion:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return converted("# Slow")

    docling.convert_outcome = slow_convert  # type: ignore[method-assign]
    service.docling = docling
    return service


def _app(service: Service) -> FastMCP:
    """Build a server whose tools are wired from the ambient environment.

    The environment is loaded once and bound, the way ``make_server`` does,
    because ``register_tools`` reads the bound config, not the environment.

    Args:
        service: Domain service yielded from the app's lifespan.

    Returns:
        A :class:`FastMCP` with every domain tool registered.
    """

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    bind_config(app, ProjectConfig.from_env())
    register_tools(app)
    return app


async def test_register_tools_registers_the_single_polling_tool(
    service: Service,
) -> None:
    """`get_job_result` is registered exactly once, under pvl-core's name.

    One polling contract per server is the point of the migration: a handle
    minted by any long-running tool must resolve through this one tool.
    """
    async with Client(_app(service)) as client:
        names = [t.name for t in await client.list_tools()]
    assert names.count("get_job_result") == 1


async def test_soft_deadline_from_the_environment_reaches_jobs(
    service: Service, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An env-set soft deadline actually governs promotion.

    This is the whole wiring assertion. With the 25s default the conversion
    below would answer inline; it only returns a handle because
    `register_tools` read `SCHOLAR_MCP_JOBS_SOFT_DEADLINE_S` and passed the
    result through to `build_jobs`.
    """
    monkeypatch.setenv("SCHOLAR_MCP_JOBS_SOFT_DEADLINE_S", "0.05")
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")

    async with PlainClient(_app(_slow_docling_service(service))) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )
    handle = json.loads(result.content[0].text)
    assert handle["status"] == "working"
    assert handle["poll_with"] == "get_job_result"


async def test_default_deadline_answers_inline(
    service: Service, tmp_path: Path
) -> None:
    """The counterpart: with the default deadline the same call is inline.

    Without this, the test above would pass just as well against a wiring
    that promoted everything unconditionally.
    """
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")

    async with Client(_app(_slow_docling_service(service))) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )
    data = json.loads(result.content[0].text)
    assert "job_id" not in data
    assert "# Slow" in data["markdown"]


def test_malformed_jobs_var_fails_at_config_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A typo in a `JOBS_*` var raises rather than silently taking a default.

    `JobsConfig.from_env` reads strictly. `register_tools` builds its `Jobs`
    from the config `make_server` loaded and bound, so that strictness
    surfaces at config load, before any tool is registered -- worth pinning
    so the failure point does not move silently.
    """
    monkeypatch.setenv("SCHOLAR_MCP_JOBS_SOFT_DEADLINE_S", "not-a-number")
    with pytest.raises(ConfigurationError, match="JOBS_SOFT_DEADLINE_S"):
        ProjectConfig.from_env()


def test_injected_jobs_bypasses_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit `jobs=` wins, so a bad env var is never read.

    This is the seam the tests rely on; if it regressed to reading the
    environment anyway, every test that shrinks the deadline would silently
    stop shrinking it.
    """
    monkeypatch.setenv("SCHOLAR_MCP_JOBS_SOFT_DEADLINE_S", "not-a-number")
    jobs = build_jobs(ServerConfig(kv_store_url="memory://"), JobsConfig())
    register_tools(tasks_server("test"), jobs=jobs)


async def test_make_server_exposes_the_polling_tool(client: Client[Any]) -> None:
    """The production entry point wires jobs, not just `register_tools`.

    The `client` fixture wraps the synchronous `server` fixture, so the
    construction happens outside this test's event loop (#338).
    """
    names = [t.name for t in await client.list_tools()]
    assert "get_job_result" in names


async def test_job_records_are_scoped_to_the_caller(
    service: Service, tmp_path: Path
) -> None:
    """A job id minted on one `Jobs` is unknown to another.

    Records are subject-scoped and per-store, so an id cannot be probed
    across servers. The bespoke queue this replaced had no such scoping.
    """
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF fake")
    short = JobsConfig(soft_deadline_s=0.05, result_ttl_s=60.0)
    mine = build_jobs(ServerConfig(kv_store_url="memory://"), short)
    theirs = build_jobs(ServerConfig(kv_store_url="memory://"), short)

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": _slow_docling_service(service)}

    minting = tasks_server("minting", lifespan=lifespan)
    register_pdf_tools(minting, mine)

    async with PlainClient(minting) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(pdf)}
        )
    job_id = json.loads(result.content[0].text)["job_id"]

    with pytest.raises(JobNotFoundError):
        await theirs.poll(job_id)


@pytest.mark.parametrize("server", [_EVERYTHING_VISIBLE], indirect=True, ids=["all"])
async def test_job_backed_tools_advertise_the_polling_contract(
    client: Client[Any],
) -> None:
    """Every tool that can return a handle says so in its advertised description.

    This is the surface the calling model actually reads. FastMCP publishes a
    docstring's summary and body but strips its `Args:` and `Returns:`
    sections, so guidance placed under any of them never reaches the client.
    That is exactly how three patent tools came to advertise the old, removed
    task-queue contract while their `Returns:` text was updated -- and how
    `search_books` later hid the same note behind its `Examples:` block.
    The rule the test enforces: the note goes in the body, above the first
    section header of any kind.

    Asserting on the description as the client receives it, rather than on the
    docstring source, is what makes that failure visible.
    """
    job_backed = {
        "fetch_paper_pdf",
        "convert_pdf_to_markdown",
        "fetch_and_convert",
        "fetch_pdf_by_url",
        "fetch_patent_pdf",
        "search_patents",
        "get_patent",
        "get_citing_patents",
        "search_papers",
        "search_papers_bulk",
        "get_paper",
        "get_author",
        "recommend_papers",
        "generate_citations",
        "search_books",
        "get_book",
        "get_citations",
        "get_references",
        "get_citation_graph",
        "find_bridge_papers",
        "batch_resolve",
        "enrich_paper",
        "get_standard",
        "search_standards",
        "resolve_standard_identifier",
    }

    described = {t.name: (t.description or "") for t in await client.list_tools()}

    missing = sorted(job_backed - described.keys())
    assert not missing, f"expected these tools to be registered: {missing}"

    silent = sorted(
        name
        for name in job_backed
        if "get_job_result" not in described[name]
        and "job handle" not in described[name]
    )
    assert not silent, (
        "these tools can hand back a job handle but never say so in the "
        f"description the client sees: {silent}"
    )

    stale = sorted(name for name in job_backed if "get_task_result" in described[name])
    assert not stale, (
        "these tools point the caller at the legacy queue poller, which does "
        f"not know their job ids: {stale}"
    )


@pytest.mark.parametrize("server", [_EVERYTHING_VISIBLE], indirect=True, ids=["all"])
async def test_document_tools_advertise_and_expose_text_paging(
    client: Client[Any],
) -> None:
    """Models receive paging guidance and the parameters needed to follow it."""
    document_tools = {
        "convert_pdf_to_markdown",
        "fetch_and_convert",
        "fetch_pdf_by_url",
        "fetch_patent_pdf",
        "get_standard",
    }
    tools = {tool.name: tool for tool in await client.list_tools()}

    for name in document_tools:
        tool = tools[name]
        assert "20,000 characters" in (tool.description or "")
        properties = tool.input_schema["properties"]
        assert "text_offset" in properties
        assert "max_chars" in properties

    # find (#859) rides on the same six tools, get_patent's description too;
    # its guidance is the parameter's own description, which clients receive.
    for name in {*document_tools, "get_patent"}:
        find = tools[name].input_schema["properties"]["find"]
        assert "find_total" in find["description"]
        assert "find_matches" in find["description"]


@pytest.mark.parametrize("server", [_EVERYTHING_VISIBLE], indirect=True, ids=["all"])
async def test_s2_list_tools_advertise_their_limit_cap(client: Client[Any]) -> None:
    """A model that asks past S2's maximum learns why it got fewer rows (#476).

    The tools clamp ``limit`` silently, and the ``Args:`` text naming the cap
    is stripped from the advertised description, so the cap must be stated in
    the body the client actually receives.
    """
    caps = {
        "search_papers": "capped at 100",
        "search_papers_bulk": "capped at 1000",
        "get_citations": "capped at 1000",
        "get_references": "capped at 1000",
        "recommend_papers": "capped at 500",
    }
    described = {t.name: (t.description or "") for t in await client.list_tools()}

    missing = sorted(
        name
        for name, phrase in caps.items()
        if phrase not in " ".join(described[name].split())
    )
    assert not missing, f"these tools never state their limit cap: {missing}"


def test_register_tools_builds_jobs_from_the_bound_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A config passed to make_server reaches the jobs backend, not the env.

    Both halves are pinned: the env carries one soft deadline and the passed
    config another, and the server half (which selects the KV backend the job
    records live in) must be the passed config's own object, not one rebuilt
    from the environment.
    """
    import dataclasses

    from fastmcp_pvl_core import JobsConfig
    from fastmcp_pvl_core import build_jobs as real_build_jobs

    import scholar_mcp.tools as tools_module
    from scholar_mcp.server import make_server

    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("SCHOLAR_MCP_JOBS_SOFT_DEADLINE_S", "11")
    config = dataclasses.replace(
        ProjectConfig.from_env(), jobs=JobsConfig(soft_deadline_s=7.0)
    )
    seen: list[tuple[Any, JobsConfig]] = []

    def spy(server: Any, jobs_config: JobsConfig) -> Any:
        seen.append((server, jobs_config))
        return real_build_jobs(server, jobs_config)

    monkeypatch.setattr(tools_module, "build_jobs", spy)
    make_server(config=config)

    assert len(seen) == 1
    server, jobs_config = seen[0]
    assert jobs_config.soft_deadline_s == 7.0
    assert server is config.server


@pytest.mark.parametrize("server", [_EVERYTHING_VISIBLE], indirect=True, ids=["all"])
async def test_get_standard_fuzzy_examples_resolve_to_fetchable_ids(
    client: Client[Any],
) -> None:
    """Every fuzzy example get_standard offers resolves to a fetchable form (#481).

    NIST catalogues SP and NISTIR publications per revision, so an example
    that normalises to a revisionless NIST identifier invites ``not_found``.
    """
    import re

    from scholar_mcp._standards_client import resolve_identifier_local

    tool = {t.name: t for t in await client.list_tools()}["get_standard"]
    description = tool.description or ""
    sentence = re.search(r"Resolves fuzzy inputs \((.*?)\)", description, re.S)
    assert sentence is not None
    examples = re.findall(r"``([^`]+)``", sentence.group(1))
    assert examples
    for example in examples:
        resolved = resolve_identifier_local(example)
        assert resolved is not None, example
        canonical, body = resolved
        if body == "NIST":
            assert "Rev." in canonical, (example, canonical)
    identifier = tool.input_schema["properties"]["identifier"]["description"]
    assert "per revision" in identifier
