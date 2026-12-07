"""Tests for MCP server factory — auth wiring and read-only mode."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastmcp import Client, FastMCP
from mcp.types import TextContent

from scholar_mcp.server import make_server

# OIDC vars that select oidc-proxy mode
_OIDC_REQUIRED = {
    "SCHOLAR_MCP_BASE_URL": "https://mcp.example.com",
    "SCHOLAR_MCP_OIDC_CONFIG_URL": "https://auth.example.com/.well-known/openid-configuration",
    "SCHOLAR_MCP_OIDC_CLIENT_ID": "mcp-client",
    "SCHOLAR_MCP_OIDC_CLIENT_SECRET": "test-secret",
}

# Env applied to the `server` fixture by indirect parametrisation.  The fixture
# builds the server synchronously, so an async test never calls `make_server()`
# inside the running loop -- see the fixture's docstring and #338.
_READ_WRITE = {"SCHOLAR_MCP_READ_ONLY": "false"}
_EPO_READ_WRITE = _READ_WRITE | {
    "SCHOLAR_MCP_EPO_CONSUMER_KEY": "test-key",
    "SCHOLAR_MCP_EPO_CONSUMER_SECRET": "test-secret",
}
_NAMED = {"SCHOLAR_MCP_SERVER_NAME": "scholar-mcp-prod"}


def _configured_auth_mode(caplog: pytest.LogCaptureFixture) -> str:
    """The ``auth=`` field of the ``server_configured`` startup record."""
    (record,) = [r for r in caplog.records if r.msg.startswith("server_configured ")]
    assert isinstance(record.args, tuple)
    return str(record.args[-1])


class TestAuthModeSelection:
    """Tests for make_server() auth mode selection.

    Covers all four modes: multi (both configured), bearer-only,
    OIDC-only, and none.
    """

    def test_no_auth_when_nothing_configured(self) -> None:
        """Default: no auth when no auth env vars are set."""
        server = make_server()
        assert server.auth is None

    def test_bearer_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Bearer-only: StaticTokenVerifier when only BEARER_TOKEN is set."""
        from fastmcp.server.auth import StaticTokenVerifier

        monkeypatch.setenv("SCHOLAR_MCP_BEARER_TOKEN", "my-secret-token")
        server = make_server()
        assert isinstance(server.auth, StaticTokenVerifier)

    def test_oidc_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """OIDC-only: OIDCProxy when only OIDC vars are set."""
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_oidc = MagicMock()
        mock_cls = MagicMock(return_value=mock_oidc)
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            server = make_server(transport="http")

        assert server.auth is mock_oidc

    def test_multi_auth_when_both_configured(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Multi-auth: MultiAuth when both BEARER_TOKEN and OIDC vars are set."""
        from fastmcp.server.auth import MultiAuth

        monkeypatch.setenv("SCHOLAR_MCP_BEARER_TOKEN", "my-secret-token")
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_oidc = MagicMock()
        mock_cls = MagicMock(return_value=mock_oidc)
        with (
            patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls),
            caplog.at_level(logging.INFO),
        ):
            server = make_server(transport="http")

        assert isinstance(server.auth, MultiAuth)
        assert _configured_auth_mode(caplog) == "multi"

    def test_multi_auth_structure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """OIDCProxy must be server= (not in verifiers=) for OAuth routes to mount."""
        from fastmcp.server.auth import MultiAuth, StaticTokenVerifier

        monkeypatch.setenv("SCHOLAR_MCP_BEARER_TOKEN", "my-secret-token")
        for var, val in _OIDC_REQUIRED.items():
            monkeypatch.setenv(var, val)

        mock_oidc = MagicMock()
        mock_cls = MagicMock(return_value=mock_oidc)
        with patch("fastmcp.server.auth.oidc_proxy.OIDCProxy", mock_cls):
            server = make_server(transport="http")

        assert isinstance(server.auth, MultiAuth)
        # OIDCProxy is an OAuthProvider — must be server=, not in verifiers=,
        # so that MultiAuth.get_routes() delegates OAuth endpoints to it.
        assert server.auth.server is mock_oidc
        verifiers = server.auth.verifiers
        assert len(verifiers) == 1
        assert isinstance(verifiers[0], StaticTokenVerifier)


class TestReadOnlyMode:
    """Tests for read-only vs read-write tool visibility."""

    async def test_read_only_by_default(self, server: FastMCP) -> None:
        """Server is read-only by default — creates without error."""
        # No write-tagged tools should be present in read-only mode.
        write_tools = [
            t for t in await server.list_tools() if "write" in (t.tags or set())
        ]
        assert write_tools == []

    @pytest.mark.parametrize("server", [_READ_WRITE], indirect=True, ids=["read-write"])
    async def test_read_write_mode(self, server: FastMCP) -> None:
        """Setting READ_ONLY=false creates server in read-write mode."""
        # Server should be created successfully in read-write mode.
        assert server is not None


class TestPatentToolGating:
    """Patent tools (tagged 'patent') are hidden unless EPO OPS is configured."""

    async def test_patent_tools_hidden_without_epo(self, server: FastMCP) -> None:
        """With no EPO env vars, patent-tagged tools must be disabled.

        The autouse `_clean_env` fixture strips every `SCHOLAR_MCP_*` var, so
        the default `server` is already the unconfigured case.
        """
        patent_tools = [
            t for t in await server.list_tools() if "patent" in (t.tags or set())
        ]
        assert patent_tools == []

    @pytest.mark.parametrize("server", [_EPO_READ_WRITE], indirect=True, ids=["epo"])
    async def test_patent_tools_visible_with_epo(self, server: FastMCP) -> None:
        """With both EPO creds set, patent-tagged tools stay visible."""
        # At least one patent-tagged tool should be visible when EPO is configured.
        patent_tools = [
            t for t in await server.list_tools() if "patent" in (t.tags or set())
        ]
        assert len(patent_tools) > 0


class TestServerInfoTool:
    """make_server() registers the get_server_info tool from pvl-core."""

    async def test_get_server_info_registered(self, server: FastMCP) -> None:
        """get_server_info is registered and visible in default (read-only) mode."""
        tool_names = {t.name for t in await server.list_tools()}
        assert "get_server_info" in tool_names

    async def test_get_server_info_payload_shape(self, server: FastMCP) -> None:
        """Calling get_server_info returns scholar's identity and version keys.

        Locks in that this server wires the pvl-core helper (catches an
        accidental swap to a custom tool that names itself get_server_info
        but returns a different payload).
        """
        result = await server.call_tool("get_server_info")
        assert result.content, "get_server_info returned empty content"
        first = result.content[0]
        assert isinstance(first, TextContent)
        payload = json.loads(first.text)
        assert payload["server_name"] == "scholar-mcp"
        assert isinstance(payload["server_version"], str)
        assert payload["server_version"]
        assert "core_version" in payload

    @pytest.mark.parametrize("server", [_NAMED], indirect=True, ids=["named"])
    async def test_get_server_info_uses_configured_server_name(
        self, server: FastMCP
    ) -> None:
        """A custom SCHOLAR_MCP_SERVER_NAME flows through to get_server_info.

        Regression guard: the register_server_info_tool call must pass the
        resolved server_name variable, not a hardcoded literal — otherwise
        operators reading get_server_info see a different name than the one
        used by the FastMCP instance and operational logs.
        """
        result = await server.call_tool("get_server_info")
        assert result.content, "get_server_info returned empty content"
        first = result.content[0]
        assert isinstance(first, TextContent)
        payload = json.loads(first.text)
        assert payload["server_name"] == "scholar-mcp-prod"

    async def test_get_server_info_reports_s2_key_health(self, server: FastMCP) -> None:
        """What S2 shows about the key is readable, not only loggable (#229).

        Reported here rather than gated on in `/health/ready`: a revoked key
        breaks the Semantic Scholar tools while every other upstream keeps
        serving, and no restart revives it.
        """
        result = await server.call_tool("get_server_info")
        block = result.content[0]
        assert isinstance(block, TextContent)
        payload = json.loads(block.text)

        assert "semantic_scholar" in payload, f"no S2 block in {sorted(payload)}"
        s2 = payload["semantic_scholar"]
        # No failure streak and no throttling field: a 429 says nothing about
        # the key, and a count beside the verdict read as one (#882).
        assert set(s2) == {
            "key_configured",
            "key_status",
            "last_accepted",
            "last_rejected",
        }
        # The test server configures no key, so the absence reports itself
        # rather than looking like a key S2 has not answered for yet.
        assert s2["key_configured"] is False
        assert s2["key_status"] == "not_configured"

    async def test_get_server_info_s2_block_tracks_the_key_status(
        self, server: FastMCP, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A rejected key shows up in the payload, not just the log."""
        from scholar_mcp._s2_client import S2_KEY_STATUS

        monkeypatch.setattr(S2_KEY_STATUS, "configured", True)
        monkeypatch.setattr(S2_KEY_STATUS, "verdict", "rejected")
        monkeypatch.setattr(S2_KEY_STATUS, "last_rejected", "2026-12-07T10:00:00+00:00")

        result = await server.call_tool("get_server_info")
        block = result.content[0]
        assert isinstance(block, TextContent)
        s2 = json.loads(block.text)["semantic_scholar"]
        assert s2["key_status"] == "rejected"
        assert s2["last_rejected"] == "2026-12-07T10:00:00+00:00"


def _payload(content: Sequence[object]) -> dict[str, Any]:
    """The JSON object a get_server_info result's first content block carries."""
    first = content[0]
    assert isinstance(first, TextContent)
    payload: dict[str, Any] = json.loads(first.text)
    return payload


def _sources(
    *,
    papers: tuple[bool, bool],
    patents: tuple[bool, bool],
    standards: tuple[bool, bool],
    library: tuple[bool, int | None] = (False, None),
) -> dict[str, Any]:
    """The sources block, from ``(search, full_text)`` per kind of source."""

    def kind(flags: tuple[bool, bool]) -> dict[str, bool]:
        return {"search": flags[0], "full_text": flags[1]}

    return {
        "papers": kind(papers),
        "patents": kind(patents),
        "standards": kind(standards),
        "books": {"search": True, "full_text": False},
        "library": {"configured": library[0], "entries": library[1]},
    }


_LIBRARY = {"SCHOLAR_MCP_LIBRARY_BIB": "/srv/papers/library.bib"}


class TestServerInfoSources:
    """get_server_info's ``sources`` block follows the visible tools (#858)."""

    @pytest.mark.parametrize(
        ("server", "expected"),
        [
            (
                {},
                _sources(
                    papers=(True, False), patents=(False, False), standards=(True, True)
                ),
            ),
            (
                _EPO_READ_WRITE,
                _sources(
                    papers=(True, True), patents=(True, True), standards=(True, True)
                ),
            ),
            (
                _READ_WRITE,
                _sources(
                    papers=(True, True), patents=(False, False), standards=(True, True)
                ),
            ),
            (
                {"SCHOLAR_MCP_TOOLS_DENY": "get_standard"},
                _sources(
                    papers=(True, False),
                    patents=(False, False),
                    standards=(True, False),
                ),
            ),
            (
                _READ_WRITE | {"SCHOLAR_MCP_TOOLS_DENY": "fetch_and_convert"},
                _sources(
                    papers=(True, True), patents=(False, False), standards=(True, True)
                ),
            ),
            (
                _READ_WRITE
                | {
                    "SCHOLAR_MCP_TOOLS_DENY": "fetch_and_convert,convert_pdf_to_markdown"
                },
                _sources(
                    papers=(True, False), patents=(False, False), standards=(True, True)
                ),
            ),
            (
                _EPO_READ_WRITE
                | {"SCHOLAR_MCP_TOOLS_DENY": "search_papers,search_patents"},
                _sources(
                    papers=(False, True), patents=(False, True), standards=(True, True)
                ),
            ),
            (
                _LIBRARY,
                _sources(
                    papers=(True, False),
                    patents=(False, False),
                    standards=(True, True),
                    library=(True, None),
                ),
            ),
        ],
        indirect=["server"],
        ids=[
            "default-read-only-no-epo",
            "epo-read-write",
            "read-write-no-epo",
            "deny-get-standard",
            "deny-one-paper-reader",
            "deny-both-paper-readers",
            "deny-searches",
            "library-configured",
        ],
    )
    async def test_sources_block(
        self, server: FastMCP, expected: dict[str, Any]
    ) -> None:
        """Each kind of source reports the search and full-text tools a client sees.

        ``deployment`` (pvl-core's) and ``semantic_scholar`` sit alongside it
        unchanged; ``sources`` repeats neither read-only mode nor hidden tools.
        """
        payload = _payload((await server.call_tool("get_server_info")).content)

        assert payload["sources"] == expected
        assert "error" not in payload["deployment"]
        assert set(payload["deployment"]) == {
            "read_only",
            "hidden_tags",
            "hidden_tools",
            "operator_hidden_tools",
        }
        assert payload["semantic_scholar"]["key_status"] == "not_configured"

    @pytest.mark.parametrize("server", [_LIBRARY], indirect=True, ids=["library"])
    async def test_library_count_comes_from_the_running_service(
        self, client: Client[Any], caplog: pytest.LogCaptureFixture
    ) -> None:
        """Reporting loads nothing; once a tool has read the library, its count shows.

        Through a client, so the lifespan's Service, and its library, exist.
        The ``.bib`` path does not exist, so the first read fails and finds
        no entries.
        """
        with caplog.at_level(logging.INFO, logger="scholar_mcp._library"):
            before = _payload((await client.call_tool("get_server_info")).content)
        assert before["sources"]["library"] == {"configured": True, "entries": None}
        assert not [r for r in caplog.records if r.name == "scholar_mcp._library"]

        await client.call_tool(
            "search_library", {"query": "anything"}, raise_on_error=False
        )
        after = _payload((await client.call_tool("get_server_info")).content)
        assert after["sources"]["library"] == {"configured": True, "entries": 0}


class TestMakeServerRemoteAuth:
    """make_server() wires remote and multi auth, and propagates discovery failure."""

    def test_make_server_remote_mode(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """make_server(transport=http) uses remote auth when only BASE_URL + CONFIG_URL set."""
        from fastmcp.server.auth import RemoteAuthProvider

        monkeypatch.setenv("SCHOLAR_MCP_BASE_URL", "https://mcp.example.com")
        monkeypatch.setenv("SCHOLAR_MCP_OIDC_CONFIG_URL", "https://auth.example.com/d")
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "jwks_uri": "https://auth.example.com/jwks.json",
            "issuer": "https://auth.example.com",
        }
        with patch("httpx.get", return_value=mock_resp), caplog.at_level(logging.INFO):
            server = make_server(transport="http")
        assert isinstance(server.auth, RemoteAuthProvider)

    def test_make_server_multi_remote_bearer(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """make_server(transport=http) uses MultiAuth(remote+bearer) when both configured."""
        from fastmcp.server.auth import MultiAuth

        monkeypatch.setenv("SCHOLAR_MCP_BEARER_TOKEN", "my-token")
        monkeypatch.setenv("SCHOLAR_MCP_BASE_URL", "https://mcp.example.com")
        monkeypatch.setenv("SCHOLAR_MCP_OIDC_CONFIG_URL", "https://auth.example.com/d")
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            "jwks_uri": "https://auth.example.com/jwks.json",
            "issuer": "https://auth.example.com",
        }
        mock_resp.raise_for_status = MagicMock()
        with patch("httpx.get", return_value=mock_resp), caplog.at_level(logging.INFO):
            server = make_server(transport="http")
        assert isinstance(server.auth, MultiAuth)
        assert _configured_auth_mode(caplog) == "multi"

    def test_make_server_propagates_oidc_failure_on_stdio(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """make_server(transport=stdio) does NOT magically skip OIDC discovery.

        The auth pipeline is transport-agnostic — if the operator set OIDC
        env vars they get OIDC, and discovery failure raises
        ``ConfigurationError`` regardless of transport. This locks in that
        scholar does not silently degrade stdio servers that happen to have
        unreachable OIDC config.
        """
        import httpx
        from fastmcp_pvl_core import ConfigurationError

        monkeypatch.setenv("SCHOLAR_MCP_BASE_URL", "https://mcp.example.com")
        monkeypatch.setenv("SCHOLAR_MCP_OIDC_CONFIG_URL", "https://bad.url/oidc")
        with (
            patch("httpx.get", side_effect=httpx.ConnectError("fail")),
            pytest.raises(ConfigurationError, match="OIDC discovery failed"),
        ):
            make_server(transport="stdio")

    def test_make_server_propagates_remote_discovery_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """make_server(transport=http) propagates ConfigurationError on OIDC discovery failure.

        pvl-core raises ``ConfigurationError`` on remote/multi auth discovery
        failures rather than degrading silently — the intent is that operators
        get paged on misconfig instead of running an unauthed server thinking
        they have auth. scholar passes the exception through.
        """
        import httpx
        from fastmcp_pvl_core import ConfigurationError

        monkeypatch.setenv("SCHOLAR_MCP_BASE_URL", "https://mcp.example.com")
        monkeypatch.setenv("SCHOLAR_MCP_OIDC_CONFIG_URL", "https://bad.url/oidc")
        with (
            patch("httpx.get", side_effect=httpx.ConnectError("fail")),
            pytest.raises(ConfigurationError, match="OIDC discovery failed"),
        ):
            make_server(transport="http")


# TestMiddlewareStack was removed in the pvl-core 3.x upgrade. The middleware
# class imports (ErrorHandlingMiddleware, LoggingMiddleware, TimingMiddleware)
# moved under pvl-core 3.x and are no longer importable from their former paths.
# wire_middleware_stack() itself is still called in make_server() and is covered
# by pvl-core's own test suite.
