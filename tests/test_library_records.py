"""Paper and book records say when the personal library holds a copy (#355).

``get_paper``, ``batch_resolve`` and ``get_book`` add a ``library`` object to
a record that matches an entry of the synthetic library in
``tests/fixtures/library``: papers by the DOI or arXiv identifier in their
``externalIds``, books by ISBN. The annotation is made at read time, so the
cached record never carries it, and a record that matches nothing comes back
exactly as it would without a library.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from fastmcp.client import Client

from scholar_mcp import _library_copies
from scholar_mcp._library import PersonalLibrary
from scholar_mcp._library_copies import LibraryCopies
from scholar_mcp._record_types import BookRecord, PaperRecord
from scholar_mcp._tools_books import register_book_tools
from scholar_mcp._tools_search import register_search_tools
from scholar_mcp._tools_utility import register_utility_tools
from tests.conftest import tasks_server
from tests.fixtures.library import write_library
from tests.fixtures.routes import s2_first

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastmcp import FastMCP
    from fastmcp_pvl_core import Jobs

    from scholar_mcp.domain import Service

S2_BASE = "https://api.semanticscholar.org/graph/v1"

_SMITH: PaperRecord = {
    "paperId": "smith1",
    "title": "Secure Widgets: A Field Study",
    "externalIds": {"DOI": "10.1234/SYNTH.2020.001"},
}
_DOE: PaperRecord = {
    "paperId": "doe1",
    "title": "Preprint on Gadgets",
    "externalIds": {"ArXiv": "2101.00001"},
}
_OTHER: PaperRecord = {
    "paperId": "other1",
    "title": "Unrelated Paper",
    "externalIds": {"DOI": "10.9999/unrelated"},
}
# The ISBN-13 of the library's ISBN-10 entry, 0-306-40615-2.
_HANDBOOK_ISBN = "9780306406157"
_HANDBOOK: BookRecord = {"title": "The Widget Handbook", "isbn_13": _HANDBOOK_ISBN}
_SMITH_HOLDING = {"citekey": "Smith2020", "file_exists": True}


@pytest.fixture
def library_base(tmp_path: Path) -> Path:
    """Lay the synthetic library out apart from the server's cache folder."""
    base = tmp_path / "library"
    write_library(base)
    return base


@pytest.fixture
def library_service(
    service: Service, library_base: Path, monkeypatch: pytest.MonkeyPatch
) -> Service:
    """The test service with the synthetic library bound.

    Enrichment is stubbed: it would reach OpenAlex and CrossRef for a DOI,
    and these tests are about what is added after it.
    """
    service.library = PersonalLibrary(
        library_base / "bib" / "library.bib", root=library_base
    )
    monkeypatch.setattr(service.enrichment, "enrich", AsyncMock())
    return service


def _app(service: Service, jobs: Jobs) -> FastMCP:
    """A server holding the paper, batch and book tools, over *service*."""

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_search_tools(app, jobs)
    register_utility_tools(app, jobs)
    register_book_tools(app, jobs)
    return app


async def _call_text(
    service: Service, jobs: Jobs, tool: str, arguments: dict[str, Any]
) -> str:
    """Call *tool* through a client and return its text exactly as sent."""
    async with Client(_app(service, jobs)) as client:
        result = await client.call_tool(tool, arguments)
    text: str = result.content[0].text
    assert "job_id" not in text, f"expected an inline result, got {text}"
    return text


async def _call(
    service: Service, jobs: Jobs, tool: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """Call *tool* through a client and decode its result."""
    data: dict[str, Any] = json.loads(await _call_text(service, jobs, tool, arguments))
    return data


# ---------------------------------------------------------------------------
# get_paper
# ---------------------------------------------------------------------------


async def test_get_paper_marks_a_paper_held_by_doi(
    library_service: Service, slow_jobs: Jobs
) -> None:
    await library_service.cache.set_paper("smith1", _SMITH)
    data = await _call(
        library_service, slow_jobs, "get_paper", {"identifier": "smith1"}
    )
    assert data["library"] == _SMITH_HOLDING
    assert data["title"] == _SMITH["title"]
    cached = await library_service.cache.get_paper("smith1")
    assert cached is not None
    assert "library" not in cached


async def test_get_paper_marks_a_paper_held_by_arxiv_id(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """The entry's document is absent, and the marker says so."""
    await library_service.cache.set_paper("doe1", _DOE)
    data = await _call(library_service, slow_jobs, "get_paper", {"identifier": "doe1"})
    assert data["library"] == {"citekey": "doe2021", "file_exists": False}


@pytest.mark.parametrize("paper", [_OTHER, {"paperId": "bare1", "title": "No ids"}])
async def test_get_paper_without_a_match_is_unchanged(
    library_service: Service, slow_jobs: Jobs, paper: PaperRecord
) -> None:
    """The result is byte-for-byte what a server without a library sends."""
    paper_id = paper["paperId"]
    await library_service.cache.set_paper(paper_id, paper)
    with_library = await _call_text(
        library_service, slow_jobs, "get_paper", {"identifier": paper_id}
    )
    library_service.library = None
    without_library = await _call_text(
        library_service, slow_jobs, "get_paper", {"identifier": paper_id}
    )
    assert with_library == without_library
    assert "library" not in json.loads(with_library)


async def test_get_paper_without_a_library_has_no_marker(
    library_service: Service, slow_jobs: Jobs
) -> None:
    library_service.library = None
    await library_service.cache.set_paper("smith1", _SMITH)
    data = await _call(
        library_service, slow_jobs, "get_paper", {"identifier": "smith1"}
    )
    assert "library" not in data


async def test_get_paper_reports_a_document_removed_since_load(
    library_service: Service, slow_jobs: Jobs, library_base: Path
) -> None:
    """The document is checked at call time, not taken from the snapshot."""
    await library_service.cache.set_paper("smith1", _SMITH)
    first = await _call(
        library_service, slow_jobs, "get_paper", {"identifier": "smith1"}
    )
    assert first["library"]["file_exists"] is True
    (library_base / "docs" / "smith2020.pdf").unlink()
    second = await _call(
        library_service, slow_jobs, "get_paper", {"identifier": "smith1"}
    )
    assert second["library"] == {"citekey": "Smith2020", "file_exists": False}


async def test_unloadable_library_marks_nothing(
    service: Service,
    slow_jobs: Jobs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``.bib`` that cannot be read leaves records unmarked, not refused."""
    service.library = PersonalLibrary(tmp_path / "absent.bib")
    monkeypatch.setattr(service.enrichment, "enrich", AsyncMock())
    await service.cache.set_paper("smith1", _SMITH)
    data = await _call(service, slow_jobs, "get_paper", {"identifier": "smith1"})
    assert data["title"] == _SMITH["title"]
    assert "library" not in data


# ---------------------------------------------------------------------------
# get_book
# ---------------------------------------------------------------------------


async def test_get_book_marks_a_book_held_by_isbn(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """The record's ISBN-13 finds the entry written with its ISBN-10.

    The entry's document exists but is plain text.
    """
    await library_service.cache.set_book_by_isbn(_HANDBOOK_ISBN, _HANDBOOK)
    data = await _call(
        library_service, slow_jobs, "get_book", {"identifier": _HANDBOOK_ISBN}
    )
    assert data["library"] == {"citekey": "handbook2019", "file_exists": True}
    cached = await library_service.cache.get_book_by_isbn(_HANDBOOK_ISBN)
    assert cached is not None
    assert "library" not in cached


async def test_get_book_is_not_marked_by_a_chapter_of_the_book(
    library_service: Service, slow_jobs: Jobs, tmp_path: Path
) -> None:
    """A chapter's ISBN is its volume's; holding the chapter is not holding the book.

    The part comes first in the file, as it did when the first entry per ISBN
    won the index (#817).
    """
    bib = tmp_path / "parts.bib"
    bib.write_text(
        "@incollection{chapter3, title = {Widget Safety}, "
        "booktitle = {The Widget Handbook}, pages = {10--20}, "
        "isbn = {" + _HANDBOOK_ISBN + "}}\n",
        encoding="utf-8",
    )
    library_service.library = PersonalLibrary(bib, root=tmp_path)
    await library_service.cache.set_book_by_isbn(_HANDBOOK_ISBN, _HANDBOOK)
    data = await _call(
        library_service, slow_jobs, "get_book", {"identifier": _HANDBOOK_ISBN}
    )
    assert data["title"] == _HANDBOOK["title"]
    assert "library" not in data


async def test_get_book_without_a_match_is_unchanged(
    library_service: Service, slow_jobs: Jobs
) -> None:
    book: BookRecord = {"title": "Another Book", "isbn_13": "9780201633610"}
    await library_service.cache.set_book_by_isbn("9780201633610", book)
    arguments = {"identifier": "9780201633610"}
    with_library = await _call_text(library_service, slow_jobs, "get_book", arguments)
    library_service.library = None
    without_library = await _call_text(
        library_service, slow_jobs, "get_book", arguments
    )
    assert with_library == without_library
    assert "library" not in json.loads(with_library)


@pytest.mark.respx(base_url="https://openlibrary.org")
async def test_get_book_not_found_is_unchanged(
    respx_mock: respx.MockRouter, library_service: Service, slow_jobs: Jobs
) -> None:
    """A lookup that finds no record has nothing to mark, ISBN or not."""
    respx_mock.get(f"/isbn/{_HANDBOOK_ISBN}.json").mock(
        return_value=httpx.Response(404)
    )
    data = await _call(
        library_service, slow_jobs, "get_book", {"identifier": _HANDBOOK_ISBN}
    )
    assert data == {"error": "not_found", "identifier": _HANDBOOK_ISBN}


# ---------------------------------------------------------------------------
# batch_resolve
# ---------------------------------------------------------------------------


async def test_batch_resolve_marks_each_held_record_from_one_snapshot(
    library_service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One library read and one probe per document serve the whole batch."""
    library = library_service.library
    assert library is not None
    index_calls: list[None] = []
    real_index = library.index

    def counting_index() -> Any:
        index_calls.append(None)
        return real_index()

    monkeypatch.setattr(library, "index", counting_index)
    probed: list[Path] = []
    real_probe = _library_copies.document_problem

    def counting_probe(path: Path) -> str | None:
        probed.append(path)
        return real_probe(path)

    monkeypatch.setattr(_library_copies, "document_problem", counting_probe)
    await library_service.cache.set_book_by_isbn(_HANDBOOK_ISBN, _HANDBOOK)
    identifiers = ["smith1", "other1", "doe1", "smith1", f"ISBN:{_HANDBOOK_ISBN}"]
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[_SMITH, _OTHER, _DOE, _SMITH])
        )
        data = await _call(
            library_service, slow_jobs, "batch_resolve", {"identifiers": identifiers}
        )
    results = data["results"]
    assert results[0]["paper"]["library"] == _SMITH_HOLDING
    assert results[1]["paper"] == _OTHER
    assert results[2]["paper"]["library"]["citekey"] == "doe2021"
    assert results[3]["paper"]["library"] == _SMITH_HOLDING
    assert results[4]["book"]["library"]["citekey"] == "handbook2019"
    assert len(index_calls) == 1
    # Smith2020 twice and the handbook once: each document probed once. The
    # arXiv entry's document is absent and probed once too.
    assert sorted(p.name for p in probed) == [
        "handbook.pdf",
        "missing.pdf",
        "smith2020.pdf",
    ]
    cached = await library_service.cache.get_book_by_isbn(_HANDBOOK_ISBN)
    assert cached is not None
    assert "library" not in cached


async def test_batch_resolve_compact_records_carry_no_marker(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """The compact field set has no ``externalIds``, so nothing can match."""
    s2_first(library_service)
    compact = {"paperId": "smith1", "title": _SMITH["title"]}
    with respx.mock:
        respx.post(f"{S2_BASE}/paper/batch").mock(
            return_value=httpx.Response(200, json=[compact])
        )
        data = await _call(
            library_service,
            slow_jobs,
            "batch_resolve",
            {"identifiers": ["DOI:10.1234/synth.2020.001"], "fields": "compact"},
        )
    assert data["results"][0]["paper"] == compact


async def test_batch_resolve_without_a_match_is_unchanged(
    library_service: Service, slow_jobs: Jobs
) -> None:
    arguments = {"identifiers": ["other1", "missing1"]}
    texts = []
    for library in (library_service.library, None):
        library_service.library = library
        with respx.mock:
            respx.post(f"{S2_BASE}/paper/batch").mock(
                return_value=httpx.Response(200, json=[_OTHER, None])
            )
            texts.append(
                await _call_text(library_service, slow_jobs, "batch_resolve", arguments)
            )
    assert texts[0] == texts[1]


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


async def test_book_record_matches_by_isbn_10_alone(
    library_service: Service,
) -> None:
    copies = await LibraryCopies.open(library_service.library)
    entry = copies.book_entry({"title": "x", "isbn_13": None, "isbn_10": "0306406152"})
    assert entry is not None
    assert entry.citekey == "handbook2019"


@pytest.mark.parametrize(
    "record",
    [{"externalIds": None}, {"externalIds": ["10.1234/synth.2020.001"]}, {}],
    ids=["null", "not-a-mapping", "absent"],
)
async def test_paper_record_without_usable_ids_matches_nothing(
    library_service: Service, record: dict[str, Any]
) -> None:
    copies = await LibraryCopies.open(library_service.library)
    assert copies.paper_entry(record) is None


async def test_no_library_matches_nothing() -> None:
    copies = await LibraryCopies.open(None)
    assert copies.paper_entry(_SMITH) is None
    assert copies.book_entry(_HANDBOOK) is None
    assert await copies.holdings([None]) == [None]
