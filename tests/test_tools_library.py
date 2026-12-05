"""``search_library`` finds personal-library entries by citekey or words (#784).

Every test runs against the synthetic library in ``tests/fixtures/library``.
Results are read through a client, so they are what a caller receives; the
refusals are checked on the ``ToolError`` itself as well, for the log level
the request-logging middleware records them at.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp.exceptions import ToolError

from scholar_mcp import _tools_library
from scholar_mcp._library import PersonalLibrary
from scholar_mcp._tools_library import register_library_tools, search_library
from tests.conftest import tasks_server
from tests.fixtures.library import PDF_BYTES, write_library

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from scholar_mcp.domain import Service


@pytest.fixture
def library_base(tmp_path: Path) -> Path:
    """Lay the synthetic library out apart from the server's cache folder."""
    base = tmp_path / "library"
    write_library(base)
    return base


@pytest.fixture
def library_service(service: Service, library_base: Path) -> Service:
    """The test service with the synthetic library bound."""
    service.library = PersonalLibrary(
        library_base / "bib" / "library.bib", root=library_base
    )
    return service


def _app(service: Service) -> FastMCP:
    """A server holding only the library tool, over *service*."""

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_library_tools(app)
    return app


async def _search(service: Service, **arguments: Any) -> dict[str, Any]:
    """Call ``search_library`` through a client and decode the result."""
    async with Client(_app(service)) as client:
        result = await client.call_tool("search_library", arguments)
    data: dict[str, Any] = json.loads(result.content[0].text)
    return data


async def test_citekey_names_one_entry_in_any_case(library_service: Service) -> None:
    data = await _search(library_service, query="smith2020")
    assert data["matched_by"] == "citekey"
    assert data["total"] == 1
    (entry,) = data["entries"]
    assert entry["citekey"] == "Smith2020"
    assert entry["entry_type"] == "article"
    assert entry["title"] == "Secure Widgets: A Field Study"
    assert entry["authors"] == [
        "Smith, Jane",
        "Müller, André",
        "Widget and Gadget Consortium",
    ]
    assert entry["year"] == "2020"
    assert entry["doi"] == "10.1234/synth.2020.001"
    assert entry["keywords"] == ["widgets", "field study", "security"]
    assert entry["file_exists"] is True
    assert entry["is_pdf"] is True
    library = library_service.library
    assert library is not None
    assert entry["file_path"] == str(library.root / "docs" / "smith2020.pdf")


async def test_words_match_title_authors_and_year_in_file_order(
    library_service: Service,
) -> None:
    data = await _search(library_service, query="WIDGET")
    assert data["matched_by"] == "terms"
    assert [e["citekey"] for e in data["entries"]] == [
        "Smith2020",
        "handbook2019",
        "std2018",
    ]
    assert data["total"] == 3


@pytest.mark.parametrize(
    ("query", "citekeys"),
    [
        ("widget 2019", ["handbook2019"]),
        ("muller", ["Smith2020"]),
        ("MÜLLER field", ["Smith2020"]),
        ("gadget consortium", ["Smith2020"]),
        ("poe", ["late2023"]),
    ],
    ids=["every-word", "accent-free", "accented", "corporate-author", "author"],
)
async def test_every_word_must_appear(
    library_service: Service, query: str, citekeys: list[str]
) -> None:
    data = await _search(library_service, query=query)
    assert [e["citekey"] for e in data["entries"]] == citekeys


async def test_limit_caps_entries_but_total_counts_every_match(
    library_service: Service,
) -> None:
    data = await _search(library_service, query="widget", limit=1)
    assert [e["citekey"] for e in data["entries"]] == ["Smith2020"]
    assert data["total"] == 3


@pytest.mark.parametrize(
    ("limit", "shown"), [(0, 1), (-3, 1), (500, 2)], ids=["zero", "negative", "above"]
)
async def test_limit_is_clamped(
    library_service: Service,
    monkeypatch: pytest.MonkeyPatch,
    limit: int,
    shown: int,
) -> None:
    """The cap is lowered to 2 so three matches can show it biting."""
    monkeypatch.setattr(_tools_library, "_MAX_LIMIT", 2)
    data = await _search(library_service, query="widget", limit=limit)
    assert len(data["entries"]) == shown
    assert data["total"] == 3


async def test_no_match_is_an_empty_result(library_service: Service) -> None:
    data = await _search(library_service, query="nonexistentword")
    assert data == {"matched_by": "terms", "total": 0, "entries": []}


async def test_each_result_reports_its_document(library_service: Service) -> None:
    library = library_service.library
    assert library is not None
    found = {
        e["citekey"]: e
        for q in ("doe2021", "handbook2019", "nofile2022")
        for e in (await _search(library_service, query=q))["entries"]
    }
    assert found["doe2021"]["file_path"] == str(library.root / "docs" / "missing.pdf")
    assert (found["doe2021"]["file_exists"], found["doe2021"]["is_pdf"]) == (
        False,
        False,
    )
    assert (found["handbook2019"]["file_exists"], found["handbook2019"]["is_pdf"]) == (
        True,
        False,
    )
    assert found["nofile2022"]["file_path"] is None
    assert (found["nofile2022"]["file_exists"], found["nofile2022"]["is_pdf"]) == (
        False,
        False,
    )


async def test_documents_are_checked_when_the_call_is_made(
    library_service: Service, library_base: Path
) -> None:
    """The snapshot's flags are not trusted: the document is looked at again."""
    before = await _search(library_service, query="Smith2020")
    assert before["entries"][0]["file_exists"] is True

    (library_base / "docs" / "smith2020.pdf").unlink()
    (library_base / "docs" / "missing.pdf").write_bytes(PDF_BYTES)
    (library_base / "docs" / "handbook.pdf").write_bytes(PDF_BYTES)

    gone = (await _search(library_service, query="Smith2020"))["entries"][0]
    assert (gone["file_exists"], gone["is_pdf"]) == (False, False)
    appeared = (await _search(library_service, query="doe2021"))["entries"][0]
    assert (appeared["file_exists"], appeared["is_pdf"]) == (True, True)
    replaced = (await _search(library_service, query="handbook2019"))["entries"][0]
    assert (replaced["file_exists"], replaced["is_pdf"]) == (True, True)


async def test_unreachable_document_counts_as_absent(
    library_service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A document that cannot be opened now is reported as no file, as at load."""
    await _search(library_service, query="Smith2020")
    real_open = Path.open

    def refuse_binary(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        """Refuse the header read; let anything else through."""
        if mode == "rb":
            raise PermissionError("denied")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse_binary)
    entry = (await _search(library_service, query="Smith2020"))["entries"][0]
    assert (entry["file_exists"], entry["is_pdf"]) == (False, False)


async def test_an_empty_readable_library_finds_nothing(
    service: Service, tmp_path: Path
) -> None:
    bib = tmp_path / "empty.bib"
    bib.write_text("% no entries yet\n", encoding="utf-8")
    service.library = PersonalLibrary(bib)
    data = await _search(service, query="widget")
    assert data == {"matched_by": "terms", "total": 0, "entries": []}


async def test_no_library_is_a_request_to_change(service: Service) -> None:
    service.library = None
    with pytest.raises(ToolError) as caught:
        await search_library("widget", service=service)
    assert caught.value.log_level == logging.INFO
    message = str(caught.value)
    assert "no personal library" in message
    assert "'widget'" in message
    assert "search_papers" in message


@pytest.mark.parametrize("query", ["", "   \t"], ids=["empty", "blank"])
async def test_query_without_words_is_a_request_to_change(
    library_service: Service, query: str
) -> None:
    with pytest.raises(ToolError) as caught:
        await search_library(query, service=library_service)
    assert caught.value.log_level == logging.INFO
    assert "search_library" in str(caught.value)
    assert "citekey" in str(caught.value)


async def test_unreadable_library_is_not_an_empty_result(
    service: Service, tmp_path: Path
) -> None:
    """A library that failed to load is a fault, never an empty match list."""
    service.library = PersonalLibrary(tmp_path / "absent.bib")
    with pytest.raises(ToolError) as caught:
        await search_library("widget", service=service)
    assert caught.value.log_level == logging.ERROR
    message = str(caught.value)
    assert "cannot be read" in message
    assert "Tell the user" in message
    assert "search_papers" not in message, "an outcome 4 does not change strategy"


async def test_refusals_reach_the_client_as_tool_errors(service: Service) -> None:
    service.library = None
    async with Client(_app(service)) as client:
        result = await client.call_tool(
            "search_library", {"query": "widget"}, raise_on_error=False
        )
    assert result.is_error
    assert "no personal library" in result.content[0].text


async def test_read_only_server_offers_the_tool(
    server: FastMCP, client: Client[Any]
) -> None:
    """The tool writes nothing, so the default read-only server lists it."""
    tools = {t.name: t for t in await client.list_tools()}
    tool = tools["search_library"]
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.open_world_hint is False
    description = tool.description or ""
    assert "file_path" in description
    assert "Args:" not in description
    registered = {t.name for t in await server._list_tools()}
    hidden = registered - set(tools)
    assert hidden, "the read-only server hides the write tools"
    named = sorted(name for name in hidden if name in description)
    assert not named, f"the description names tools this server hides: {named}"


_LIBRARY_STEP = (
    "pass the file_path of a search_library entry whose is_pdf is true to "
    "convert_pdf_to_markdown"
)
_LIBRARY = {"SCHOLAR_MCP_LIBRARY_BIB": "/srv/papers/library.bib"}


@pytest.mark.parametrize(
    ("server", "expected"),
    [
        (_LIBRARY | {"SCHOLAR_MCP_READ_ONLY": "false"}, True),
        (_LIBRARY, False),
        ({"SCHOLAR_MCP_READ_ONLY": "false"}, False),
    ],
    indirect=["server"],
    ids=["library-read-write", "library-read-only", "no-library"],
)
async def test_library_workflow_is_told_only_where_its_tools_are(
    server: FastMCP, expected: bool
) -> None:
    """The convert step lives in instructions, gated on the tools it names."""
    assert (_LIBRARY_STEP in (server.instructions or "")) is expected
