"""Shared test fixtures for Scholar MCP Server tests."""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastmcp import Client, FastMCP
from fastmcp_pvl_core import (
    Jobs,
    JobsConfig,
    ServerConfig,
    build_jobs,
    configure_task_backend,
)

from scholar_mcp import _epo_client, _rate_limiter
from scholar_mcp._cache import ScholarCache
from scholar_mcp._crossref_client import CrossRefClient
from scholar_mcp._enrichment import EnrichmentPipeline
from scholar_mcp._google_books_client import GoogleBooksClient
from scholar_mcp._openalex_client import OpenAlexClient
from scholar_mcp._openlibrary_client import OpenLibraryClient
from scholar_mcp._rate_limiter import RateLimiter
from scholar_mcp._s2_client import S2Client
from scholar_mcp._standards_client import StandardsClient
from scholar_mcp.config import _ENV_PREFIX, ProjectConfig
from scholar_mcp.domain import Service
from scholar_mcp.server import make_server
from tests.fixtures.phase_timeout import (
    PHASE_TIMEOUT_S,
    TERMINAL_STDERR,
    keep_terminal_stderr,
    phase_timeout,
    release_terminal_stderr,
    timeout_applies,
)

_JOBS_TEST_DEADLINE_S = 0.05
"""Soft deadline for tests: short enough that a slow tool promotes at once.

Tests shrink the deadline rather than sleeping for real, so both branches of
``run_with_deadline`` -- inline result and promoted handle -- are reachable in
milliseconds.
"""


def pytest_configure(config: pytest.Config) -> None:
    """Keep the terminal's stderr for the phase-timeout backstop (#512)."""
    keep_terminal_stderr(config)


def pytest_unconfigure(config: pytest.Config) -> None:
    """Close the stderr copy :func:`pytest_configure` kept."""
    release_terminal_stderr(config)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item) -> Iterator[None]:
    """Bound the setup phase; see :mod:`tests.fixtures.phase_timeout` (#512)."""
    return (yield from _timed(item))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Iterator[None]:
    """Bound the call phase; see :mod:`tests.fixtures.phase_timeout` (#512)."""
    return (yield from _timed(item))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item) -> Iterator[None]:
    """Bound the teardown phase; see :mod:`tests.fixtures.phase_timeout` (#512)."""
    return (yield from _timed(item))


def _timed(item: pytest.Item) -> Iterator[None]:
    """Run one test phase under the per-phase timeout when it applies.

    Args:
        item: The test whose phase is running.

    Yields:
        Control to the phase itself.
    """
    if not timeout_applies(item):
        return (yield)
    backstop_fd = item.config.stash.get(TERMINAL_STDERR, None)
    with phase_timeout(PHASE_TIMEOUT_S, backstop_fd=backstop_fd):
        return (yield)


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Deselect ``live`` tests unless the ``-m`` expression names ``live``.

    Live tests hit real upstream services, so a plain ``pytest`` run -- or one
    filtered on any other marker, such as ``-m 'not browser'`` -- leaves them
    out; ``pytest -m live`` opts in.
    """
    if "live" in (config.getoption("markexpr") or ""):
        return
    live = [item for item in items if item.get_closest_marker("live")]
    if live:
        config.hook.pytest_deselected(items=live)
        items[:] = [item for item in items if not item.get_closest_marker("live")]


_LOCAL_HOSTNAMES = frozenset({"localhost", "localhost.localdomain"})
_PROXY_ENV_VARS = ("http_proxy", "https_proxy", "all_proxy")


def _host_name(host: object) -> str:
    """Return ``host`` as text; httpcore passes bytes, most callers str.

    Args:
        host: A `socket.getaddrinfo` host argument other than None.

    Returns:
        The host decoded or converted to str.
    """
    return host.decode() if isinstance(host, bytes) else str(host)


def _is_local_host(host: object) -> bool:
    """Return whether ``host`` names this machine (loopback name or address).

    Args:
        host: The ``host`` argument a caller passed to `socket.getaddrinfo`;
            bytes, str or None.

    Returns:
        True for None (the wildcard bind address), a localhost name, or a
        loopback / unspecified IP literal; False for anything else.
    """
    if host is None:
        return True
    name = _host_name(host).strip("[]").lower()
    if name in _LOCAL_HOSTNAMES or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name.split("%", 1)[0])
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


class NetworkGuard:
    """A `socket.getaddrinfo` stand-in that refuses every non-local host.

    Attributes:
        refused: Each host a lookup was refused for, in call order.
    """

    def __init__(self, real_getaddrinfo: Callable[..., Any]) -> None:
        """Wrap the resolver that local lookups still go to.

        Args:
            real_getaddrinfo: The unpatched `socket.getaddrinfo`.
        """
        self._real_getaddrinfo = real_getaddrinfo
        self.refused: list[str] = []

    def getaddrinfo(self, host: Any, *args: Any, **kwargs: Any) -> Any:
        """Resolve ``host`` if it is local; record and refuse it otherwise.

        Args:
            host: The host to resolve, as `socket.getaddrinfo` takes it.
            *args: Passed through to the real resolver.
            **kwargs: Passed through to the real resolver.

        Returns:
            The real resolver's result for a local host.

        Raises:
            socket.gaierror: For any non-local host.
        """
        if _is_local_host(host):
            return self._real_getaddrinfo(host, *args, **kwargs)
        self.refused.append(_host_name(host))
        raise socket.gaierror(
            socket.EAI_NONAME,
            f"network access blocked in tests: {host!r} "
            "(mock it with respx or a stub; mark real network tests `live`)",
        )


@pytest.fixture(autouse=True)
def _no_network(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[NetworkGuard | None]:
    """Refuse every non-local host lookup, and fail the test that tried one.

    The `service` fixture holds real upstream clients, so a test that forgets
    `respx` silently reaches the internet: slow when the upstream throttles,
    flaky when it is down (#548). Every TCP connection -- httpx sync or async,
    asyncio, `socket.create_connection` -- resolves its host through
    `socket.getaddrinfo` first, so refusing it there covers them all; respx
    intercepts at the transport and never resolves anything.

    The refusal raises `socket.gaierror`, which code under test may swallow
    (a best-effort enrichment step does). The test is therefore failed at
    teardown as well, naming each host, so the leak cannot pass silently.

    The proxy variables are cleared too: with a loopback proxy configured,
    the client resolves only the proxy and the proxy resolves the real host,
    so the lookup would never be seen here. This runs before the `service`
    fixture builds its clients, which read the proxy settings when built.

    Tests marked `live` opt out: they are deselected unless `-m live` names
    them, and reaching the network is their point.
    """
    if request.node.get_closest_marker("live"):
        yield None
        return
    for name in _PROXY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    guard = NetworkGuard(socket.getaddrinfo)
    monkeypatch.setattr(socket, "getaddrinfo", guard.getaddrinfo)
    yield guard
    if guard.refused:
        pytest.fail(
            "test tried to reach the network: " + ", ".join(sorted(set(guard.refused))),
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove all SCHOLAR_MCP_* env vars, then pin the KV backend.

    Clearing prevents env var leakage between tests that call
    :func:`make_server`.  Pinning `memory://` afterwards keeps job records out
    of the filesystem: unset, pvl-core's `build_kv_store` resolves to
    `file:///data/state` wherever that directory happens to be writable, so a
    machine with a `/data` volume would have the suite writing real job
    records.  Any test needing a different backend overrides it locally.
    """
    for key in list(os.environ):
        if key.startswith("SCHOLAR_MCP_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SCHOLAR_MCP_KV_STORE_URL", "memory://")


def tasks_server(*args: Any, **kwargs: Any) -> FastMCP:
    """A bare ``FastMCP`` carrying the SEP-2663 tasks extension.

    Every tool registered through ``register_long_running_tool`` is
    task-enabled, and from FastMCP 4 a server carrying one refuses to start
    unless the tasks extension is registered on it -- the client's connect
    fails with ``require the tasks extension``.  ``make_server`` gets that
    from ``configure_task_backend``; a test assembling its own server has to
    do the same, or it is testing a server production never builds.

    ``tasks_url`` is pinned to ``memory://`` rather than read from the
    environment, so no test can reach a real Redis even if one is configured
    on the machine running the suite.

    Args:
        *args: Positional arguments for ``FastMCP`` (typically the name).
        **kwargs: Keyword arguments for ``FastMCP`` (typically ``lifespan``).

    Returns:
        The constructed server, with the tasks extension already registered.
    """
    app = FastMCP(*args, **kwargs)
    configure_task_backend(app, _ENV_PREFIX, ServerConfig(tasks_url="memory://"))
    return app


class PlainClient(Client[Any]):
    """A ``Client`` that does not negotiate the SEP-2663 tasks extension.

    ``fastmcp.Client`` sets ``_auto_internal_extensions = True`` and folds the
    ``fastmcp-tasks`` client extension in at construction, so an ordinary
    client transparently drives a server's background tasks.  A tool
    registered by ``register_long_running_tool`` is ``TaskConfig(mode=
    "optional")``, and the server's ``intercept_tool_call`` runs an optional
    tool as a task *only when the client opted in* -- so under an ordinary
    client the native path always wins and pvl-core's soft-deadline promotion
    never happens.

    The promotion fallback is what a client that does not speak tasks gets,
    which is most MCP clients today, so it needs a client of that shape to be
    testable at all.  Overriding the class attribute is the only lever
    fastmcp offers; it is the same one ``ProxyClient`` uses, for the same
    reason -- a proxy must not advertise task support it cannot honour.
    """

    _auto_internal_extensions = False


@pytest.fixture
def config_contract_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    """Env vars every template-owned test presets before building from the env.

    Scholar's ``from_env`` requires nothing, but its cache directory defaults
    to ``/data/scholar-mcp``, which a test host cannot write; the template's
    env-scrubbing tests would otherwise fail on server construction.
    """
    return {"SCHOLAR_MCP_CACHE_DIR": str(tmp_path_factory.mktemp("contract-cache"))}


@pytest.fixture
def server(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> FastMCP:
    """Construct a fresh server *synchronously*, outside any event loop.

    ``make_server()`` must not run inside a running loop. From pvl-core 6 the
    instruction finalizer enumerates the effective tool set through
    ``effective_tool_names``, which calls ``asyncio.get_running_loop()`` and
    raises rather than move loop-affine providers onto a worker loop
    (fastmcp-pvl-core ``_visibility.py``). A synchronous fixture is set up
    before pytest-asyncio enters the loop it runs an ``async def`` test in, so
    an async test takes its server from here instead of building one in the
    body. ``tests/test_server_construction.py`` enforces that.

    Environment the server reads is supplied by indirect parametrisation::

        @pytest.mark.parametrize("server", [_EPO_ENV], indirect=True, ids=["epo"])
        async def test_patent_tools_are_visible(server: FastMCP) -> None: ...

    ``cache_dir`` always points into ``tmp_path``, so entering the lifespan
    creates its state directory under the test's scratch space rather than in
    the real cache location.
    """
    monkeypatch.setenv("SCHOLAR_MCP_CACHE_DIR", str(tmp_path / "cache"))
    for key, value in getattr(request, "param", {}).items():
        monkeypatch.setenv(key, value)
    return make_server()


@pytest.fixture
async def client(server: FastMCP) -> AsyncIterator[Client[Any]]:
    """Provide an in-memory client connected to the :func:`server` fixture.

    The client is async because connecting enters the server's lifespan; the
    server it wraps was already built synchronously.
    """
    async with Client(server) as c:
        yield c


@pytest.fixture
async def cache(tmp_path: Path) -> AsyncIterator[ScholarCache]:
    """Provide an open ScholarCache backed by a temp SQLite file."""
    c = ScholarCache(tmp_path / "test.db")
    await c.open()
    yield c
    await c.close()


@pytest.fixture
def test_config(tmp_path: Path) -> ProjectConfig:
    """Provide a ProjectConfig pointing cache_dir at a temp directory."""
    return ProjectConfig(cache_dir=tmp_path, docling_url=None)


@pytest.fixture
async def service(
    cache: ScholarCache, test_config: ProjectConfig
) -> AsyncIterator[Service]:
    """Provide a Service wired to in-memory/temp test services."""
    s2 = S2Client(api_key=None, delay=0.0)
    openalex_http = httpx.AsyncClient(base_url="https://api.openalex.org")
    openalex = OpenAlexClient(openalex_http)
    crossref_http = httpx.AsyncClient(base_url="https://api.crossref.org", timeout=10.0)
    crossref = CrossRefClient(crossref_http, RateLimiter(delay=0.0))
    google_books_http = httpx.AsyncClient(
        base_url="https://www.googleapis.com/books/v1", timeout=10.0
    )
    google_books = GoogleBooksClient(google_books_http)
    openlibrary_http = httpx.AsyncClient(
        base_url="https://openlibrary.org", timeout=10.0, follow_redirects=True
    )
    openlibrary = OpenLibraryClient(openlibrary_http, RateLimiter(delay=0.0))
    standards_http = httpx.AsyncClient(timeout=10.0)
    standards = StandardsClient(standards_http)
    # Import enrichers here to avoid circular import
    # (_enricher_openlibrary -> _book_enrichment -> domain)
    from scholar_mcp._enricher_crossref import CrossRefEnricher
    from scholar_mcp._enricher_crossref_chapter import CrossRefChapterEnricher
    from scholar_mcp._enricher_google_books import GoogleBooksEnricher
    from scholar_mcp._enricher_openalex import OpenAlexEnricher
    from scholar_mcp._enricher_openlibrary import OpenLibraryEnricher

    enrichment = EnrichmentPipeline(
        [
            OpenAlexEnricher(),
            CrossRefEnricher(),
            CrossRefChapterEnricher(),
            OpenLibraryEnricher(),
            GoogleBooksEnricher(),
        ]
    )
    service = Service(test_config)
    service.s2 = s2
    service.openalex = openalex
    service.crossref = crossref
    service.google_books = google_books
    service.docling = None
    service.epo = None
    service.openlibrary = openlibrary
    service.cache = cache
    service.standards = standards
    service.enrichment = enrichment
    yield service
    await crossref_http.aclose()
    await google_books_http.aclose()
    await openlibrary_http.aclose()
    await openalex_http.aclose()
    await s2.aclose()
    await standards.aclose()


@pytest.fixture(autouse=True)
def _fast_epo_backoff(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shrink the EPO throttle backoff so no test sleeps for real minutes.

    The production delay deliberately exceeds the 60s throttle-cache lifetime
    (see `_epo_client._THROTTLE_RETRY_DELAY_S`); waiting that out would add
    minutes per throttled case.

    A test asserting on the real constant -- the relationship between the
    delay and the cache lifetime is load-bearing -- opts out with
    `@pytest.mark.real_epo_backoff`, or it would be reading this stand-in.
    """
    if request.node.get_closest_marker("real_epo_backoff"):
        return
    monkeypatch.setattr(_epo_client, "_THROTTLE_RETRY_DELAY_S", 0.01)
    # Same reasoning for the S2 429 backoff, which the migrated tools now
    # rely on instead of a queue hop: the real 1s/2s/4s ladder would add
    # seconds to every rate-limit test.
    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 0.01)


@pytest.fixture
def jobs() -> Jobs:
    """Provide a memory-backed :class:`Jobs` with a near-zero soft deadline.

    Each test gets its own store, so job ids never leak between tests.
    """
    return build_jobs(
        ServerConfig(kv_store_url="memory://"),
        JobsConfig(soft_deadline_s=_JOBS_TEST_DEADLINE_S, result_ttl_s=60.0),
    )


@pytest.fixture
def slow_jobs() -> Jobs:
    """Provide a :class:`Jobs` whose deadline is long enough to answer inline.

    The counterpart to :func:`jobs`: work completes within the window, so the
    tool returns its own result rather than a handle.
    """
    return build_jobs(
        ServerConfig(kv_store_url="memory://"),
        JobsConfig(soft_deadline_s=30.0, result_ttl_s=60.0),
    )
