"""The paper fetch tools serve the operator's library copy of a paper (#783).

``fetch_paper_pdf`` and ``fetch_and_convert`` look the personal library up
by the caller's identifier before Semantic Scholar is asked, and again by the
resolved record's DOI and arXiv identifier. Every test here runs inline
(``slow_jobs``) against the synthetic library in ``tests/fixtures/library``,
with Semantic Scholar mocked through respx and no PDF route mocked at all:
a download attempt fails the test, because respx refuses unmocked requests.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from fastmcp import FastMCP
from fastmcp.client import Client
from fastmcp_pvl_core import Jobs

from scholar_mcp import _library_copies
from scholar_mcp._docling_client import DoclingClient
from scholar_mcp._library import PersonalLibrary
from scholar_mcp._library_copies import LibraryCopies
from scholar_mcp.domain import Service
from tests.conftest import PlainClient
from tests.fixtures.library import BIB_TEXT, PDF_BYTES, write_library
from tests.test_tools_pdf import DOCLING_BASE, S2_BASE, _poll_job, pdf_app

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

# Two entries the shared fixture lacks: an arXiv preprint whose PDF is present,
# and a DOI entry whose file is not a PDF. Spliced in ahead of the fixture's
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


async def _call(app: FastMCP, tool: str, identifier: str) -> dict[str, Any]:
    """Call *tool* and decode its inline result."""
    async with Client(app) as client:
        result = await client.call_tool(tool, {"identifier": identifier})
    data: dict[str, Any] = json.loads(result.content[0].text)
    assert "job_id" not in data, f"expected an inline result, got {data}"
    return data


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
    assert [(r.levelno, r.args[-1]) for r in logged] == [(logging.INFO, "not_found")]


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
    ],
    ids=["throttled", "upstream-error", "unreachable"],
)
async def test_library_copy_answers_when_s2_cannot_be_reached(
    s2_response: httpx.Response | Exception,
    reason: str,
    library_service: Service,
    slow_jobs: Jobs,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A throttle, an upstream error or no connection still gets the copy.

    The 429 case answers inline: Semantic Scholar is asked once and the 429
    is not retried, as it is for a lookup without a library copy.
    """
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
    logged = [r for r in caplog.records if r.msg.startswith("pdf_from_library_without")]
    assert [(r.levelno, r.args[-1]) for r in logged] == [(logging.WARNING, reason)]


async def test_library_copy_waits_out_a_cooldown_already_running(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """A throttle already in force is waited out, not skipped.

    Asking once means a 429 is not retried, but the one request still waits
    for the shared limiter. Another caller's cooldown makes the call report
    throttling, so a client that does not speak tasks gets a job handle,
    and the library answer arrives through get_job_result.
    """
    library_service.s2.limiter.cooldown(0.3)
    with respx.mock() as router:
        route = router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        async with PlainClient(pdf_app(library_service, slow_jobs)) as client:
            result = await client.call_tool(
                "fetch_paper_pdf", {"identifier": _SMITH_DOI}
            )
            handle = json.loads(result.content[0].text)
            assert handle["status"] == "working"
            assert "deferred" in handle["message"]
            settled = await _poll_job(client, handle["job_id"])

    assert settled["status"] == "completed"
    assert settled["result"]["source"] == "library"
    assert settled["result"]["citekey"] == "Smith2020"
    assert route.call_count == 1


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
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_paper_pdf", _SMITH_DOI
        )

    assert data == {"error": "not_found", "identifier": _SMITH_DOI}
    assert any(
        r.msg.startswith("library_copy_unusable") and r.args[-1] == "not_pdf"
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

    def refuse(path: Path) -> bool:  # noqa: ARG001
        raise PermissionError

    monkeypatch.setattr(_library_copies, "has_pdf_marker", refuse)
    library = PersonalLibrary(library_base / "bib" / "library.bib", root=library_base)
    copies = await LibraryCopies.open(library)
    caplog.set_level(logging.WARNING, logger="scholar_mcp._library_copies")

    assert await copies.find([_SMITH_DOI]) is None
    assert caplog.records[-1].args[-1] == "unreadable"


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
) -> None:
    """The library file is converted in place; Markdown takes its stem."""
    convert = AsyncMock(return_value="# Secure Widgets")
    docling_service.docling.convert = convert  # type: ignore[union-attr]
    before = sorted(p.relative_to(library_base) for p in library_base.rglob("*"))

    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(docling_service, slow_jobs), "fetch_and_convert", _SMITH_DOI
        )

    document = (library_base / "docs" / "smith2020.pdf").resolve()
    md_path = docling_service.config.cache_dir / "md" / "smith2020.md"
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
    docling_service: Service, slow_jobs: Jobs
) -> None:
    """With a record, ``metadata`` stays and only the citekey is added."""
    docling_service.docling.convert = AsyncMock(  # type: ignore[union-attr]
        return_value="# Text"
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
    docling_service: Service, slow_jobs: Jobs
) -> None:
    """A failed conversion still names the library copy it tried."""
    docling_service.docling.convert = AsyncMock(  # type: ignore[union-attr]
        side_effect=RuntimeError("docling down")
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
    assert not (md_dir / "smith2020.md").exists()


async def test_fetch_and_convert_not_found_without_library_copy(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """An identifier the library does not hold keeps the old not_found."""
    with respx.mock() as router:
        router.get(**_PAPER_ROUTE).mock(return_value=httpx.Response(404))
        data = await _call(
            pdf_app(library_service, slow_jobs), "fetch_and_convert", "10.9999/absent"
        )

    assert data == {"error": "not_found", "identifier": "10.9999/absent"}
