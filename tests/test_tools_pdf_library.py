"""The paper fetch tools serve the operator's library copy of a paper (#783).

``fetch_paper_pdf`` and ``fetch_and_convert`` look the personal library up
by the caller's identifier before Semantic Scholar is asked, and again by the
resolved record's DOI and arXiv identifier. Every test here runs inline
(``slow_jobs``) against the synthetic library in ``tests/fixtures/library``,
with Semantic Scholar mocked through respx and no PDF route mocked at all:
a download attempt fails the test, because respx refuses unmocked requests.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs, register_job_tools

from scholar_mcp import _library_copies, _tools_pdf
from scholar_mcp._docling_client import Conversion, DoclingClient
from scholar_mcp._library import PersonalLibrary, is_pdf_head, read_document_head
from scholar_mcp._library_copies import LibraryCopies, markdown_stem
from scholar_mcp._rate_limiter import S2_RETRY_CONTEXT
from scholar_mcp._tools_pdf import register_pdf_tools
from scholar_mcp.domain import Service
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.conversions import converted
from tests.fixtures.jobs import config_of
from tests.fixtures.library import BIB_TEXT, PDF_BYTES, write_library
from tests.fixtures.routes import s2_first
from tests.test_tools_pdf import DOCLING_BASE, S2_BASE, pdf_app

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

# Three entries the shared fixture lacks: an arXiv preprint whose PDF is
# present, a paper whose PDF has the same file name as Smith2020's but other
# content, and a DOI entry whose file is not a PDF. Spliced in ahead of the fixture's
# deliberately unclosed last entry, which would swallow anything after it.
_EXTRA_ENTRIES = r"""
@misc{preprint2024,
  author = {Vale, Ada},
  title = {Gadget Preprint},
  year = {2024},
  archivePrefix = {arXiv},
  eprint = {2401.00002v1},
  file = {docs/preprint2024.pdf}
}

@misc{other2020,
  title = {Another Paper in a File of the Same Name},
  year = {2020},
  doi = {10.1234/synth.other},
  file = {other/smith2020.pdf}
}

@misc{notpdf2024,
  title = {Plain Text Report},
  year = {2024},
  doi = {10.1234/synth.notpdf},
  file = {docs/handbook.pdf}
}

"""

_SMITH_DOI = "10.1234/synth.2020.001"
_PAPER_ROUTE = {"url__startswith": f"{S2_BASE}/paper/"}


@pytest.fixture
def library_base(tmp_path: Path) -> Path:
    """Lay the synthetic library out apart from the server's cache folder."""
    base = tmp_path / "library"
    bib = write_library(base)
    bib.write_text(
        BIB_TEXT.replace("@misc{broken", _EXTRA_ENTRIES + "@misc{broken"),
        encoding="utf-8",
    )
    (base / "docs" / "preprint2024.pdf").write_bytes(PDF_BYTES)
    (base / "other").mkdir()
    (base / "other" / "smith2020.pdf").write_bytes(PDF_BYTES + b"%other\n")
    return base


@pytest.fixture
def library_service(service: Service, library_base: Path) -> Service:
    """The test service with the synthetic library bound."""
    service.library = PersonalLibrary(
        library_base / "bib" / "library.bib", root=library_base
    )
    return service


@pytest.fixture
async def docling_service(library_service: Service) -> AsyncIterator[Service]:
    """The library service with a docling client whose ``convert`` tests mock."""
    http = httpx.AsyncClient(base_url=DOCLING_BASE)
    library_service.docling = DoclingClient(
        http_client=http, vlm_api_url=None, vlm_api_key=None, vlm_model="gpt-4o"
    )
    yield library_service
    await http.aclose()


def _inline_app(service: Service, jobs: Jobs) -> FastMCP:
    """The PDF tools with a soft deadline no test here reaches.

    ``pdf_app`` registers the S2-backed tools with a 0.05 s deadline, so a
    test that waits on purpose would see a promotion by elapsed time and not
    the outcome it is about.
    """

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_pdf_tools(app, jobs, config_of(jobs))
    register_job_tools(app, jobs)
    return app


async def _call(app: FastMCP, tool: str, identifier: str) -> dict[str, Any]:
    """Call *tool* and decode its inline result."""
    async with Client(app) as client:
        result = await client.call_tool(tool, {"identifier": identifier})
    data: dict[str, Any] = json.loads(result.content[0].text)
    assert "job_id" not in data, f"expected an inline result, got {data}"
    return data


def _args(record: logging.LogRecord) -> tuple[object, ...]:
    """Narrow a log record's arguments to the positional tuple %-style uses."""
    assert isinstance(record.args, tuple)
    return record.args


def _record(paper_id: str, **external: str) -> dict[str, Any]:
    """A Semantic Scholar record with no open-access PDF."""
    return {
        "paperId": paper_id,
        "title": "Resolved Title",
        "openAccessPdf": None,
        "externalIds": external,
    }


# ---------------------------------------------------------------------------
# Lookup by the caller's identifier, before Semantic Scholar
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("identifier", "citekey"),
    [
        ("DOI:10.1234/SYNTH.2020.001", "Smith2020"),
        ("doi:10.1234/synth.2020.001", "Smith2020"),
        (_SMITH_DOI, "Smith2020"),
        (f"https://doi.org/{_SMITH_DOI}", "Smith2020"),
        ("ARXIV:2401.00002", "preprint2024"),
        ("arXiv:2401.00002v1", "preprint2024"),
        ("2401.00002", "preprint2024"),
        ("https://arxiv.org/abs/2401.00002v3", "preprint2024"),
        ("10.48550/arXiv.2401.00002", "preprint2024"),
        ("DOI:10.48550/ARXIV.2401.00002", "preprint2024"),
    ],
    ids=[
        "doi-prefix",
        "doi-lower-prefix",
        "bare-doi",
        "doi-url",
        "arxiv-prefix",
        "arxiv-version",
        "bare-arxiv",
        "arxiv-url",
        "arxiv-datacite-doi",
        "arxiv-datacite-doi-prefixed",
    ],
)
async def test_fetch_paper_pdf_serves_library_copy_s2_does_not_know(
    identifier: str,
    citekey: str,
    library_service: Service,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every identifier form the tool accepts finds the entry, despite a 404.

    Each entry's document is named for its citekey, in lower case.
    """
    caplog.set_level(logging.INFO, logger="scholar_mcp._tools_pdf")
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", identifier
        )

    assert library_service.library is not None
    document = library_service.library.root / "docs" / f"{citekey.lower()}.pdf"
    assert data["path"] == str(document)
    assert data["source"] == "library"
    assert data["citekey"] == citekey
    assert data["library_entry"]["citekey"] == citekey
    assert "metadata" not in data
    logged = [r for r in caplog.records if r.msg.startswith("pdf_from_library_without")]
    assert [(r.levelno, _args(r)[-1]) for r in logged] == [(logging.INFO, "not_found")]


async def test_library_entry_carries_the_entrys_own_fields(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """Without a record, the result describes the paper from the entry."""
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", _SMITH_DOI
        )

    entry = data["library_entry"]
    assert entry["title"] == "Secure Widgets: A Field Study"
    assert entry["authors"] == [
        "Smith, Jane",
        "Müller, André",
        "Widget and Gadget Consortium",
    ]
    assert entry["year"] == "2020"
    assert entry["doi"] == _SMITH_DOI
    assert entry["entry_type"] == "article"
    # Empty fields are left out rather than sent as nulls.
    assert "isbn" not in entry
    assert "arxiv_id" not in entry


@pytest.mark.parametrize(
    ("s2_response", "reason"),
    [
        (httpx.Response(429), "throttled"),
        (httpx.Response(500), "http_500"),
        (httpx.ConnectError("unreachable"), "ConnectError"),
        (httpx.Response(200, text="<html>proxy page</html>"), "JSONDecodeError"),
    ],
    ids=["throttled", "upstream-error", "unreachable", "not-json"],
)
async def test_library_copy_answers_when_s2_cannot_be_reached(
    s2_response: httpx.Response | Exception,
    reason: str,
    library_service: Service,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A throttle, an upstream error, no connection or a non-JSON body still
    gets the copy.

    The 429 case answers inline: Semantic Scholar is asked once and the 429
    is not retried, as it is for a lookup without a library copy.
    """
    caplog.set_level(logging.INFO, logger="scholar_mcp._tools_pdf")
    with respx.mock() as router:
        route = router.get(**_PAPER_ROUTE)
        if isinstance(s2_response, Exception):
            route.mock(side_effect=s2_response)
        else:
            route.mock(return_value=s2_response)
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", _SMITH_DOI
        )

    assert data["source"] == "library"
    assert data["citekey"] == "Smith2020"
    assert data["library_entry"]["title"] == "Secure Widgets: A Field Study"
    assert route.call_count == 1
    assert _lookup_logs(caplog) == [
        ("library_record_lookup_failed", logging.WARNING, reason),
        ("pdf_from_library_without_record", logging.INFO, reason),
    ]


def _lookup_logs(caplog: pytest.LogCaptureFixture) -> list[tuple[str, int, Any]]:
    """The record-lookup log lines: event, level and reason."""
    events = ("library_record_lookup_failed", "pdf_from_library_without_record")
    return [
        (r.msg.split()[0], r.levelno, _args(r)[-1] if r.args else None)
        for r in caplog.records
        if r.msg.split()[0] in events
    ]


async def test_running_cooldown_skips_semantic_scholar(
    library_service: Service, slow_jobs: Jobs, caplog: pytest.LogCaptureFixture
) -> None:
    """A cooldown that outlasts the bound costs the library answer nothing.

    No request is made while the shared limiter is cooling down, and the call
    answers inline: no job handle, even for a client that does not speak
    tasks.
    """
    library_service.s2.limiter.cooldown(60.0)
    caplog.set_level(logging.INFO, logger="scholar_mcp._tools_pdf")
    with respx.mock(assert_all_called=False) as router:
        route = router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        async with PlainClient(_inline_app(library_service, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_paper_pdf", {"identifier": _SMITH_DOI}
            )
    data = json.loads(result.content[0].text)

    assert "job_id" not in data
    assert data["source"] == "library"
    assert data["library_entry"]["citekey"] == "Smith2020"
    assert route.call_count == 0
    assert _lookup_logs(caplog)[-1] == (
        "pdf_from_library_without_record",
        logging.INFO,
        "throttled",
    )


async def test_slow_semantic_scholar_is_cut_off(
    library_service: Service,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A record lookup that runs past the bound answers from the library."""
    monkeypatch.setattr(_tools_pdf, "_LIBRARY_RECORD_TIMEOUT_S", 0.05)

    async def stalls(identifier: str, **kwargs: Any) -> dict[str, Any]:  # noqa: ARG001
        await asyncio.sleep(30)
        return {}

    monkeypatch.setattr(library_service.s2, "get_paper", stalls)
    caplog.set_level(logging.INFO, logger="scholar_mcp._tools_pdf")
    async with PlainClient(_inline_app(library_service, slow_jobs)) as client:
        result = await client.call_tool("fetch_paper_pdf", {"identifier": _SMITH_DOI})
    data = json.loads(result.content[0].text)

    assert "job_id" not in data
    assert data["source"] == "library"
    assert "library_entry" in data
    assert ("library_record_lookup_failed", logging.WARNING, "timeout") in (
        _lookup_logs(caplog)
    )


async def test_library_copy_with_record_reports_citekey_only(
    library_service: Service, library_base: Path, slow_jobs: Jobs
) -> None:
    """When Semantic Scholar resolves the paper, its record describes it."""
    record = {
        **_record("p1", DOI=_SMITH_DOI),
        "openAccessPdf": {"url": "https://example.com/never-fetched.pdf"},
    }
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(200, json=record))
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", _SMITH_DOI
        )

    assert data == {
        "path": str((library_base / "docs" / "smith2020.pdf").resolve()),
        "source": "library",
        "citekey": "Smith2020",
    }


async def test_cached_pdf_comes_before_the_library(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """A PDF already in the cache wins over the library copy."""
    cached = library_service.config.cache_dir / "pdfs" / "p1.pdf"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"%PDF-1.7 cached")
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(
            return_value=httpx.Response(200, json=_record("p1", DOI=_SMITH_DOI))
        )
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", _SMITH_DOI
        )

    assert data == {"path": str(cached), "source": "cache"}


# ---------------------------------------------------------------------------
# Lookup by the resolved record's identifiers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("external", "citekey"),
    [
        ({"DOI": "10.1234/SYNTH.2020.001"}, "Smith2020"),
        ({"ArXiv": "2401.00002"}, "preprint2024"),
    ],
    ids=["record-doi", "record-arxiv"],
)
async def test_record_identifiers_find_the_library_copy(
    external: dict[str, str],
    citekey: str,
    library_service: Service,
    slow_jobs: Jobs,
) -> None:
    """A Semantic Scholar id the library cannot know resolves to the entry."""
    with respx.mock() as router:
        router.get(f"{S2_BASE}/paper/s2id").mock(
            return_value=httpx.Response(200, json=_record("s2id", **external))
        )
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", "s2id"
        )

    assert data["source"] == "library"
    assert data["citekey"] == citekey
    assert "library_entry" not in data


# ---------------------------------------------------------------------------
# A document that cannot be served falls through to the network sources
# ---------------------------------------------------------------------------


async def test_document_gone_since_load_falls_through_and_logs_once(
    library_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A document deleted after the ``.bib`` was read is passed over.

    The caller's identifier and the record's DOI name the same entry, and
    its document is checked once, so the operator reads one warning.
    """
    s2_first(library_service)
    assert library_service.library is not None
    library_service.library.index()
    (library_base / "docs" / "smith2020.pdf").unlink()
    caplog.set_level(logging.INFO, logger="scholar_mcp")

    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(
            return_value=httpx.Response(200, json=_record("p1", DOI=_SMITH_DOI))
        )
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", _SMITH_DOI
        )

    assert data["error"] == "no_oa_pdf"
    unusable = [r for r in caplog.records if r.msg.startswith("library_copy_unusable")]
    assert len(unusable) == 1
    assert unusable[0].levelno == logging.WARNING
    assert unusable[0].args == (
        "Smith2020",
        (library_base / "docs" / "smith2020.pdf").resolve(),
        "missing",
    )


async def test_document_no_longer_a_pdf_falls_through(
    library_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A document overwritten with something else is not served."""
    assert library_service.library is not None
    library_service.library.index()
    (library_base / "docs" / "smith2020.pdf").write_text("<html></html>")
    caplog.set_level(logging.INFO, logger="scholar_mcp")

    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        # OpenAlex follows S2 on the paper.lookup route (#943).
        router.get(host="api.openalex.org").mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", _SMITH_DOI
        )

    assert data == {"error": "not_found", "identifier": _SMITH_DOI}
    assert any(
        r.msg.startswith("library_copy_unusable") and _args(r)[-1] == "not_pdf"
        for r in caplog.records
    )


async def test_entry_without_a_pdf_is_passed_over_quietly(
    library_service: Service,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An entry whose file was not a PDF at load was reported then."""
    caplog.set_level(logging.INFO, logger="scholar_mcp._library_copies")
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        # OpenAlex follows S2 on the paper.lookup route (#943).
        router.get(host="api.openalex.org").mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs),
            "fetch_paper_pdf",
            "10.1234/synth.notpdf",
        )

    assert data["error"] == "not_found"
    assert not [r for r in caplog.records if r.name == "scholar_mcp._library_copies"]


async def test_unreadable_document_is_reported(
    library_base: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A document the server cannot open is not served."""

    def refuse(path: Path) -> bytes:  # noqa: ARG001
        raise PermissionError

    monkeypatch.setattr(_library_copies, "read_document_head", refuse)
    library = PersonalLibrary(library_base / "bib" / "library.bib", root=library_base)
    copies = await LibraryCopies.open(library)
    caplog.set_level(logging.WARNING, logger="scholar_mcp._library_copies")

    assert await copies.find([_SMITH_DOI]) is None
    assert _args(caplog.records[-1])[-1] == "unreadable"


async def test_no_library_finds_nothing() -> None:
    """Without a library, every lookup is empty."""
    copies = await LibraryCopies.open(None)
    assert await copies.find([_SMITH_DOI]) is None


# ---------------------------------------------------------------------------
# fetch_and_convert
# ---------------------------------------------------------------------------


async def test_fetch_and_convert_converts_the_library_copy(
    docling_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The library file is converted in place; Markdown takes its stem."""
    convert = AsyncMock(return_value=converted("# Secure Widgets"))
    monkeypatch.setattr(docling_service.docling, "convert_outcome", convert)
    before = sorted(p.relative_to(library_base) for p in library_base.rglob("*"))

    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(docling_service, slow_jobs), "fetch_and_convert", _SMITH_DOI
        )

    document = (library_base / "docs" / "smith2020.pdf").resolve()
    md_path = (
        docling_service.config.cache_dir
        / "md"
        / f"{markdown_stem('Smith2020', document)}.md"
    )
    assert data["markdown"] == "# Secure Widgets"
    assert data["pdf_source"] == "library"
    assert data["pdf_path"] == str(document)
    assert data["md_path"] == str(md_path)
    assert data["citekey"] == "Smith2020"
    assert data["library_entry"]["title"] == "Secure Widgets: A Field Study"
    assert "metadata" not in data
    assert md_path.read_text(encoding="utf-8") == "# Secure Widgets"
    assert convert.await_args is not None
    assert convert.await_args.args[:2] == (PDF_BYTES, "smith2020.pdf")
    after = sorted(p.relative_to(library_base) for p in library_base.rglob("*"))
    assert after == before


async def test_fetch_and_convert_library_copy_keeps_the_record(
    docling_service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a record, ``metadata`` stays and only the citekey is added."""
    monkeypatch.setattr(
        docling_service.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# Text")),
    )
    record = _record("p1", DOI=_SMITH_DOI)
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(200, json=record))
        data = await _call(
            pdf_app(docling_service, slow_jobs), "fetch_and_convert", _SMITH_DOI
        )

    assert data["metadata"]["paperId"] == "p1"
    assert data["citekey"] == "Smith2020"
    assert data["pdf_source"] == "library"
    assert "library_entry" not in data


async def test_fetch_and_convert_library_copy_without_docling(
    library_service: Service, library_base: Path, slow_jobs: Jobs
) -> None:
    """Without conversion, the library copy's path and entry still come back."""
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_and_convert", _SMITH_DOI
        )

    assert data["error"] == "docling_not_configured"
    assert data["pdf_path"] == str((library_base / "docs" / "smith2020.pdf").resolve())
    assert data["citekey"] == "Smith2020"
    assert data["library_entry"]["year"] == "2020"


async def test_fetch_and_convert_library_copy_conversion_fails(
    docling_service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed conversion still names the library copy it tried."""
    monkeypatch.setattr(
        docling_service.docling,
        "convert_outcome",
        AsyncMock(side_effect=RuntimeError("docling down")),
    )
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(docling_service, slow_jobs), "fetch_and_convert", _SMITH_DOI
        )

    assert data["error"] == "conversion_failed"
    assert data["citekey"] == "Smith2020"
    assert data["library_entry"]["citekey"] == "Smith2020"
    md_dir = docling_service.config.cache_dir / "md"
    assert not list(md_dir.glob("*.md"))


async def test_fetch_and_convert_not_found_without_library_copy(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """An identifier the library does not hold keeps the old not_found."""
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        # OpenAlex follows S2 on the paper.lookup route (#943).
        router.get(host="api.openalex.org").mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_and_convert", "10.9999/absent"
        )

    assert data == {"error": "not_found", "identifier": "10.9999/absent"}


async def test_same_file_name_keeps_separate_markdown(
    docling_service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two library documents with one file name never share a conversion.

    The Markdown cache is keyed by citekey, so the second paper is converted
    from its own bytes instead of being served the first paper's text.
    """

    async def convert(pdf_bytes: bytes, name: str, **kwargs: Any) -> Conversion:  # noqa: ARG001
        return converted("# other" if b"%other" in pdf_bytes else "# smith")

    monkeypatch.setattr(docling_service.docling, "convert_outcome", convert)
    app = pdf_app(docling_service, slow_jobs)
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        first = await _call(app, "fetch_and_convert", _SMITH_DOI)
        second = await _call(app, "fetch_and_convert", "10.1234/synth.other")

    assert first["markdown"] == "# smith"
    assert second["markdown"] == "# other"
    assert first["md_path"] != second["md_path"]
    assert second["citekey"] == "other2020"


async def test_replaced_document_is_converted_again(
    docling_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A document replaced under the same citekey yields the new document's text.

    An unchanged document is converted once and then served from the
    Markdown cache; once the file is replaced, without any change to the
    ``.bib``, the next call converts the new file instead of returning the
    old conversion.
    """

    async def convert(pdf_bytes: bytes, name: str, **kwargs: Any) -> Conversion:  # noqa: ARG001
        return converted("# replaced" if b"%replaced" in pdf_bytes else "# original")

    mock = AsyncMock(side_effect=convert)
    monkeypatch.setattr(docling_service.docling, "convert_outcome", mock)
    app = pdf_app(docling_service, slow_jobs)
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        first = await _call(app, "fetch_and_convert", _SMITH_DOI)
        again = await _call(app, "fetch_and_convert", _SMITH_DOI)
        (library_base / "docs" / "smith2020.pdf").write_bytes(
            PDF_BYTES + b"%replaced\n"
        )
        replaced = await _call(app, "fetch_and_convert", _SMITH_DOI)

    assert first["markdown"] == again["markdown"] == "# original"
    assert again["md_path"] == first["md_path"]
    assert replaced["markdown"] == "# replaced"
    assert replaced["md_path"] != first["md_path"]
    assert mock.await_count == 2


async def test_document_made_a_pdf_since_load_is_served(
    library_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A document that was not a PDF at load and is one now is served.

    The decision is the check made now, not the snapshot's ``is_pdf``, so
    fixing a document needs no change to the ``.bib``.
    """
    assert library_service.library is not None
    library_service.library.index()
    (library_base / "docs" / "handbook.pdf").write_bytes(PDF_BYTES)
    caplog.set_level(logging.INFO, logger="scholar_mcp._library_copies")

    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs),
            "fetch_paper_pdf",
            "10.1234/synth.notpdf",
        )

    assert data["source"] == "library"
    assert data["citekey"] == "notpdf2024"
    assert not [r for r in caplog.records if r.name == "scholar_mcp._library_copies"]


async def _convert(app: FastMCP, file_path: Path) -> dict[str, Any]:
    """Call ``convert_pdf_to_markdown`` on *file_path* and decode its result."""
    async with Client(app) as client:
        result = await client.call_tool(
            "convert_pdf_to_markdown", {"file_path": str(file_path)}
        )
    data: dict[str, Any] = json.loads(result.content[0].text)
    assert "job_id" not in data, f"expected an inline result, got {data}"
    return data


async def test_convert_keys_library_documents_by_citekey(
    docling_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """convert_pdf_to_markdown keeps same-named library documents apart (#789).

    A library document's Markdown takes its entry's citekey, the key
    fetch_and_convert uses, whatever form of the path the caller passes.
    """

    async def convert(pdf_bytes: bytes, name: str, **kwargs: Any) -> Conversion:  # noqa: ARG001
        return converted("# other" if b"%other" in pdf_bytes else "# smith")

    monkeypatch.setattr(docling_service.docling, "convert_outcome", convert)
    app = pdf_app(docling_service, slow_jobs)
    # An unresolved form of the path still finds the entry.
    smith = library_base / "bib" / ".." / "docs" / "smith2020.pdf"
    first = await _convert(app, smith)
    second = await _convert(app, library_base / "other" / "smith2020.pdf")

    md_dir = docling_service.config.cache_dir / "md"
    smith_stem = markdown_stem("Smith2020", smith.resolve())
    other_stem = markdown_stem(
        "other2020", (library_base / "other" / "smith2020.pdf").resolve()
    )
    assert first["markdown"] == "# smith"
    assert first["path"] == str(md_dir / f"{smith_stem}.md")
    assert second["markdown"] == "# other"
    assert second["path"] == str(md_dir / f"{other_stem}.md")


async def test_convert_replaced_library_document_is_converted_again(
    docling_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A library document replaced under its citekey yields the new text.

    The conversion fetch_and_convert cached for the old file is not served
    for the new one; the unchanged file before it is converted once across
    both tools.
    """

    async def convert(pdf_bytes: bytes, name: str, **kwargs: Any) -> Conversion:  # noqa: ARG001
        return converted("# replaced" if b"%replaced" in pdf_bytes else "# original")

    mock = AsyncMock(side_effect=convert)
    monkeypatch.setattr(docling_service.docling, "convert_outcome", mock)
    app = pdf_app(docling_service, slow_jobs)
    document = library_base / "docs" / "smith2020.pdf"
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        fetched = await _call(app, "fetch_and_convert", _SMITH_DOI)
    unchanged = await _convert(app, document)
    document.write_bytes(PDF_BYTES + b"%replaced\n")
    replaced = await _convert(app, document)

    assert unchanged["path"] == fetched["md_path"]
    assert unchanged["markdown"] == "# original"
    assert replaced["markdown"] == "# replaced"
    assert replaced["path"] != fetched["md_path"]
    assert mock.await_count == 2


async def test_convert_shares_the_library_markdown_with_fetch_and_convert(
    docling_service: Service,
    library_base: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A conversion fetch_and_convert cached is served, not converted again."""
    convert = AsyncMock(return_value=converted("# Secure Widgets"))
    monkeypatch.setattr(docling_service.docling, "convert_outcome", convert)
    app = pdf_app(docling_service, slow_jobs)
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        fetched = await _call(app, "fetch_and_convert", _SMITH_DOI)
    conversion = await _convert(app, library_base / "docs" / "smith2020.pdf")
    assert conversion["path"] == fetched["md_path"]
    assert conversion["markdown"] == "# Secure Widgets"
    assert convert.await_count == 1


async def test_convert_keeps_the_file_stem_outside_the_library(
    docling_service: Service,
    tmp_path: Path,
    slow_jobs: Jobs,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PDF no library entry names is keyed by its file stem, as before."""
    monkeypatch.setattr(
        docling_service.docling,
        "convert_outcome",
        AsyncMock(return_value=converted("# loose")),
    )
    loose = tmp_path / "elsewhere" / "smith2020.pdf"
    loose.parent.mkdir()
    loose.write_bytes(PDF_BYTES)
    data = await _convert(pdf_app(docling_service, slow_jobs), loose)
    assert data["path"] == str(docling_service.config.cache_dir / "md" / "smith2020.md")


def test_unresolvable_path_is_compared_as_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path that cannot be resolved is made absolute, as the library keeps it."""

    def refuse(self: Path, strict: bool = False) -> Path:  # noqa: ARG001
        raise OSError(40, "Too many levels of symbolic links", str(self))

    monkeypatch.setattr(Path, "resolve", refuse)
    target = tmp_path / "loop" / "x.pdf"
    assert _tools_pdf._resolved(target) == target.absolute()


def test_no_library_names_no_document(tmp_path: Path) -> None:
    assert LibraryCopies(None).entry_at(tmp_path / "x.pdf") is None


@pytest.mark.parametrize(
    ("first", "second"),
    [("Smith2020", "smith2020"), ("a:b", "a_b"), ("x/y", "x_y")],
    ids=["case", "colon", "slash"],
)
def test_markdown_stem_is_safe_and_distinct(
    first: str, second: str, tmp_path: Path
) -> None:
    """Citekeys that differ only in case or unsafe characters stay apart."""
    document = tmp_path / "doc.pdf"
    document.write_bytes(PDF_BYTES)
    one, two = markdown_stem(first, document), markdown_stem(second, document)
    assert one.casefold() != two.casefold()
    for stem in (one, two):
        assert stem.startswith("library_")
        assert "/" not in stem
        assert ":" not in stem


def test_markdown_stem_follows_the_document(tmp_path: Path) -> None:
    """The name holds while the document is unchanged and moves when it changes.

    Replacing or editing the file under the same citekey, or pointing the
    citekey at another file, gives a new name, so the old conversion is never
    served for the new document. A document that has gone still gets a name.
    """
    document = tmp_path / "doc.pdf"
    document.write_bytes(PDF_BYTES)
    first = markdown_stem("key", document)
    assert markdown_stem("key", document) == first

    document.write_bytes(PDF_BYTES + b"%replaced\n")
    replaced = markdown_stem("key", document)
    elsewhere = tmp_path / "other.pdf"
    elsewhere.write_bytes(PDF_BYTES)

    assert replaced != first
    assert markdown_stem("key", elsewhere) not in {first, replaced}
    document.unlink()
    assert markdown_stem("key", document).startswith("library_key_")


async def test_record_lookup_never_reports_throttling(
    library_service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bounded lookup runs outside the tool's S2 retry context.

    A limiter wait inside it therefore cannot signal throttling and turn the
    call into a background job; the bound alone limits the wait.
    """
    seen: list[object] = []

    async def record(identifier: str, **kwargs: Any) -> dict[str, Any]:  # noqa: ARG001
        seen.append(S2_RETRY_CONTEXT.get())
        return _record("p1", DOI=_SMITH_DOI)

    monkeypatch.setattr(library_service.s2, "get_paper", record)
    async with PlainClient(_inline_app(library_service, slow_jobs)) as client:
        result = await client.call_tool("fetch_paper_pdf", {"identifier": _SMITH_DOI})
    data = json.loads(result.content[0].text)

    assert seen == [None]
    assert data["citekey"] == "Smith2020"
    assert "library_entry" not in data


def test_document_probe_calls_non_files_missing(tmp_path: Path) -> None:
    """A folder, or a path through a file, is missing rather than unreadable."""
    plain = tmp_path / "plain.pdf"
    plain.write_bytes(PDF_BYTES)
    for path in (tmp_path, plain / "inside.pdf"):
        with pytest.raises(FileNotFoundError):
            read_document_head(path)
    assert is_pdf_head(read_document_head(plain))
