"""A standard record uses the operator's library copy of its text (#785).

An entry names its standard in ``number``, matched through the standards
client's identifier normalisation; ``keywords = {preview}`` marks a preview.
``get_standard`` marks a matched record with ``library`` at read time, and
``fetch_full_text=True`` converts the library copy instead of downloading
``full_text_url``. Every entry, identifier and path here is synthetic.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Unpack
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastmcp.client import Client
from fastmcp_pvl_core import register_job_tools

from scholar_mcp._docling_client import Conversion, DoclingClient
from scholar_mcp._library import LibraryEntry, LibraryIndex, PersonalLibrary
from scholar_mcp._library_copies import (
    LibraryCopies,
    StandardHolding,
    _names_standard,
    is_preview,
    markdown_stem,
)
from scholar_mcp._record_types import StandardRecord
from scholar_mcp._tools_pdf import _local_markdown_stem, convert_pdf_to_markdown
from scholar_mcp._tools_standards import register_standards_tools
from tests.conftest import PlainClient, tasks_server
from tests.fixtures.conversions import converted
from tests.fixtures.library import PDF_BYTES

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from fastmcp import FastMCP
    from fastmcp_pvl_core import Jobs

    from scholar_mcp.domain import Service

BIB_TEXT = r"""
@techreport{widgetPreview,
  title = {Widget Safety, preview pages},
  number = {IEC 99001-2:2019},
  keywords = {preview},
  file = {docs/widget-preview.pdf}
}

@techreport{widgetFull,
  title = {Widget Safety, Part 2},
  number = {iec 99001-2:2019},
  keywords = {standards; security},
  file = {docs/widget-full.pdf}
}

@techreport{widgetAdoption,
  title = {Widget Safety, Part 2 (national adoption)},
  number = {IEC 99001-2:2019},
  note = {National adoption, identical text.},
  file = {docs/widget-adoption.pdf}
}

@techreport{gadgetPreview,
  title = {Gadget Interfaces},
  number = {IEC 99002:2020},
  keywords = {Preview},
  file = {docs/gadget.pdf}
}

@article{journal2020,
  title = {An Article in Issue Four},
  journal = {Journal of Synthetic Results},
  number = {4},
  file = {docs/journal.pdf}
}

@techreport{undated,
  title = {An Undated Standard},
  number = {ISO 99003},
  file = {docs/undated.pdf}
}

@techreport{baseEdition,
  title = {Sprocket Software, base edition},
  number = {IEC 99004:2006},
  file = {docs/sprocket-2006.pdf}
}

@techreport{consolidated,
  title = {Sprocket Software, consolidated},
  number = {IEC 99004:2006+AMD1:2015},
  file = {docs/sprocket-consolidated.pdf}
}

@techreport{gone,
  title = {A Standard Whose File Went},
  number = {RFC 99005},
  file = {docs/gone.pdf}
}

@techreport{notPdf,
  title = {A Standard Kept as Text},
  number = {RFC 99006},
  file = {docs/not-pdf.pdf}
}

@techreport{noFile,
  title = {A Standard With No File},
  number = {RFC 99007}
}

@techreport{previewsWord,
  title = {Not a preview},
  number = {RFC 99008},
  keywords = {previews of things},
  file = {docs/rfc99008.pdf}
}

@techreport{ieeeStd,
  title = {Clock Sync},
  number = {IEEE 99009-2008},
  file = {docs/ieee.pdf}
}

@techreport{versioned,
  title = {Consumer IoT, one version},
  number = {ETSI EN 399 010 V2.1.1},
  file = {docs/etsi.pdf}
}

@techreport{ieeeCorrigendum,
  title = {Clock Sync, corrigendum},
  number = {IEEE Std 99011-2008/Cor 1-2010}
}

@techreport{ieeeBase,
  title = {Clock Sync, base},
  number = {IEEE Std 99014-2008}
}

@techreport{jointAmendment,
  title = {Floating Widgets, amendment},
  number = {ISO/IEC/IEEE 99012:2011/Amd 1:2020}
}

@techreport{jointBase,
  title = {Floating Widgets, base},
  number = {ISO/IEC/IEEE 99015:2011}
}

@techreport{iecAmendment,
  title = {Sprocket Hardware, amendment},
  number = {IEC 99017:2006/AMD1:2015}
}

@techreport{seeAlso,
  title = {A Number With Words Around It},
  number = {see RFC 99013}
}

@techreport{nationalPrefix,
  title = {Widget Safety, Part 3 (national adoption)},
  number = {NEN-EN-IEC 99016:2018}
}

@techreport{nistRevision,
  title = {Widget Controls},
  number = {NIST SP 899-99r5}
}

@techreport{punctuated,
  title = {Punctuation Around a Number},
  number = {(RFC 99018).}
}

@techreport{fipsPrefixed,
  title = {Crypto Modules, with the agency's name before the number},
  number = {NIST FIPS 199-9}
}

@techreport{jointReport,
  title = {Widget Economics, a technical report},
  number = {ISO/IEC TR 99020:2014}
}

@techreport{iecReportSlashed,
  title = {Widget Patching, a technical report in the older spelling},
  number = {IEC/TR 99021:2015}
}

@techreport{isoSpecification,
  title = {Widget Maintenance, a technical specification},
  number = {ISO/TS 99022-1:2019}
}

@techreport{saeJoint,
  title = {Road Widgets, a joint standard},
  number = {ISO/SAE 99023:2021}
}

@techreport{isoGuide,
  title = {Widget Vocabulary, a guide},
  number = {ISO Guide 99024:2009}
}

@techreport{iecPas,
  title = {Widget Interfaces, a publicly available specification},
  number = {IEC PAS 99025:2004}
}

@techreport{reportAmendment,
  title = {Widget Testing, a technical report's amendment},
  number = {ISO/IEC TR 99026:2014/Amd 1:2020}
}
"""

_PDFS = (
    "widget-preview.pdf",
    "widget-full.pdf",
    "widget-adoption.pdf",
    "gadget.pdf",
    "journal.pdf",
    "undated.pdf",
    "sprocket-2006.pdf",
    "sprocket-consolidated.pdf",
    "gone.pdf",
    "rfc99008.pdf",
    "ieee.pdf",
    "etsi.pdf",
)

_WIDGET: StandardRecord = {
    "identifier": "IEC 99001-2:2019",
    "title": "Widget Safety - Part 2",
    "body": "IEC",
    "status": "published",
    "url": "https://example.org/iec/99001-2",
    "full_text_url": None,
    "full_text_available": False,
}


def _record(identifier: str, /, **fields: Unpack[StandardRecord]) -> StandardRecord:
    """A paywalled standard record under *identifier*."""
    return {**_WIDGET, "identifier": identifier, **fields}


@pytest.fixture
def library_base(tmp_path: Path) -> Path:
    """Lay the synthetic standards library out under its own folder."""
    base = tmp_path / "library"
    docs = base / "docs"
    docs.mkdir(parents=True)
    for name in _PDFS:
        (docs / name).write_bytes(PDF_BYTES)
    (docs / "not-pdf.pdf").write_text("Plain text.\n")
    (base / "library.bib").write_text(BIB_TEXT, encoding="utf-8")
    return base


@pytest.fixture
def library_service(service: Service, library_base: Path) -> Service:
    """The test service with the synthetic standards library bound.

    ``gone.pdf`` is deleted after the first load, so its entry says PDF in
    the snapshot while the file is missing on disk.
    """
    service.library = PersonalLibrary(library_base / "library.bib")
    service.library.index()
    (library_base / "docs" / "gone.pdf").unlink()
    return service


@pytest.fixture
def docling(library_service: Service) -> MagicMock:
    """A docling client whose conversion returns fixed Markdown."""
    client = MagicMock(spec=DoclingClient)
    text = "# Widget Safety\n\nShall be safe.\n"
    client.convert = AsyncMock(return_value=text)
    client.convert_outcome = AsyncMock(return_value=converted(text))
    library_service.docling = client
    return client


def _app(service: Service, jobs: Jobs) -> FastMCP:
    """A server holding the standards tools and the job poller."""

    @asynccontextmanager
    async def lifespan(app: FastMCP) -> AsyncIterator[dict[str, Any]]:  # noqa: ARG001
        yield {"service": service}

    app = tasks_server("test", lifespan=lifespan)
    register_standards_tools(app, jobs)
    register_job_tools(app, jobs)
    return app


async def _text(service: Service, jobs: Jobs, arguments: dict[str, Any]) -> str:
    """Call ``get_standard`` inline and return its text exactly as sent."""
    async with Client(_app(service, jobs)) as client:
        result = await client.call_tool("get_standard", arguments)
    text: str = result.content[0].text
    assert "job_id" not in text, f"expected an inline result, got {text}"
    return text


async def _get(service: Service, jobs: Jobs, **arguments: Any) -> dict[str, Any]:
    """Call ``get_standard`` inline and decode its result."""
    data: dict[str, Any] = json.loads(await _text(service, jobs, arguments))
    return data


def _copies(service: Service) -> LibraryCopies:
    """One snapshot of the service's library."""
    assert service.library is not None
    return LibraryCopies(service.library.index())


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("identifier", "citekey"),
    [
        ("IEC 99001-2:2019", "widgetFull"),
        ("iec 99001-2:2019", "widgetFull"),
        ("IEC 99004:2006", "baseEdition"),
        ("RFC 99008", "previewsWord"),
        ("RFC99008", "previewsWord"),
        ("IEEE Std 99009-2008", "ieeeStd"),
        ("IEEE 99014-2008", "ieeeBase"),
        ("ISO/IEC/IEEE 99015:2011", "jointBase"),
        ("NIST SP 899-99 Rev. 5", "nistRevision"),
        ("RFC 99018", "punctuated"),
        ("ISO/IEC TR 99020:2014", "jointReport"),
        ("IEC TR 99021:2015", "iecReportSlashed"),
        ("ISO/TS 99022-1:2019", "isoSpecification"),
        ("ISO TS 99022-1:2019", "isoSpecification"),
        ("ISO/SAE 99023:2021", "saeJoint"),
        ("ISO Guide 99024:2009", "isoGuide"),
        ("IEC PAS 99025:2004", "iecPas"),
    ],
    ids=[
        "canonical",
        "case",
        "base-edition",
        "rfc",
        "rfc-unspaced",
        "record-written-with-std",
        "entry-written-with-std",
        "joint-base",
        "nist-revision-spellings",
        "punctuation-around-number",
        "joint-technical-report",
        "technical-report-spellings",
        "technical-specification",
        "technical-specification-spellings",
        "joint-with-another-body",
        "guide",
        "publicly-available-specification",
    ],
)
def test_an_entry_names_its_standard_by_number(
    library_service: Service, identifier: str, citekey: str
) -> None:
    """``number`` matches through the identifier normalisation, both sides.

    The normalisation's own rewrites apply inside the identifier: spacing,
    case, ``Std``, a NIST revision suffix, punctuation around it, and the
    catalogue's two spellings of a deliverable type (``IEC/TR`` and ``IEC
    TR``, ``ISO/TS`` and ``ISO TS``) (#812).
    """
    entry = _copies(library_service).standard_entry(identifier)
    assert entry is not None
    assert entry.citekey == citekey


@pytest.mark.parametrize(
    "identifier",
    [
        "4",
        "ISO 99003",
        "ISO 99003:2021",
        "IEC 99001-2:2020",
        "IEC 99004:2015",
        "IEC 99004:2006/AMD1:2015",
        "IEC 99004:2006+AMD1:2015",
        "IEC 99017:2006",
        "IEEE Std 99011-2008",
        "IEEE Std 99014-2008/Cor 1-2010",
        "ISO/IEC/IEEE 99012:2011",
        "ISO/IEC/IEEE 99015:2011/Amd 1:2020",
        "ETSI EN 399 010",
        "RFC 99013",
        "IEC 99016:2018",
        "A Title Naming IEC 99001-2:2019 Somewhere",
        "Draft RFC 99008",
        "ISO/IEC 99020:2014",
        "ISO/IEC TS 99020:2014",
        "ISO/IEC TR 99020:2015",
        "ISO/IEC TR 99020",
        "ISO 99023:2021",
        "ISO/IEC TR 99026:2014",
        "ISO/IEC TR 99026:2014/Amd 1:2020",
    ],
    ids=[
        "issue-number",
        "undated-record",
        "undated-entry",
        "other-edition",
        "later-year",
        "iec-amendment-record",
        "iec-consolidated-record",
        "iec-amendment-entry",
        "ieee-corrigendum-entry",
        "ieee-corrigendum-record",
        "joint-amendment-entry",
        "joint-amendment-record",
        "versioned-entry",
        "words-before-entry",
        "national-prefix-entry",
        "text-around-record",
        "words-before-record",
        "report-record-without-type",
        "report-record-of-another-type",
        "report-record-of-another-edition",
        "undated-report-record",
        "joint-record-without-second-body",
        "report-amendment-entry",
        "report-amendment-record",
    ],
)
def test_no_entry_attaches_where_the_standard_differs(
    library_service: Service, identifier: str
) -> None:
    """Issue numbers, undated numbers, editions and suffixed numbers stay apart.

    An entry numbered ``4`` exists, as does one numbered ``ISO 99003``; the
    normalisation recognises neither as a standard. An identifier on either
    side with anything before or after it (an amendment, a corrigendum, a
    version, a national prefix, words) never attaches, though the
    normalisation alone would map it to the base identifier: a base
    edition's copy never stands in for an amendment, nor the reverse.
    """
    assert _copies(library_service).standard_entry(identifier) is None


def test_a_record_naming_the_base_edition_does_not_take_the_consolidated_copy(
    library_service: Service,
) -> None:
    """With only a consolidated copy held, the base record gets no copy.

    The consolidated entry's ``number`` normalises to ``IEC 99004:2006``
    but carries an amendment after it, so it is not the base edition.
    """
    assert library_service.library is not None
    consolidated = library_service.library.index().get("consolidated")
    assert consolidated is not None
    copies = LibraryCopies(LibraryIndex.build((consolidated,)))
    assert copies.standard_entry("IEC 99004:2006") is None


def test_an_adoption_naming_the_international_standard_attaches(
    library_service: Service,
) -> None:
    """An adoption whose ``number`` is the international identifier attaches."""
    assert library_service.library is not None
    adoption = library_service.library.index().get("widgetAdoption")
    assert adoption is not None
    copies = LibraryCopies(LibraryIndex.build((adoption,)))
    entry = copies.standard_entry("IEC 99001-2:2019")
    assert entry is not None
    assert entry.citekey == "widgetAdoption"


def test_a_number_that_names_no_standard_never_attaches() -> None:
    """The guard holds even for a candidate the lookup key alone would admit.

    The loader keys an unrecognised ``number`` by its case-folded text, so
    the bucket a record's key opens can hold one; its own ``number`` must
    name the same standard as a whole.
    """
    assert not _names_standard("4", "RFC 4")
    assert not _names_standard("RFC 4 errata", "RFC 4")
    assert not _names_standard("RFC 5", "RFC 4")
    assert _names_standard("rfc 4", "RFC 4")


def test_a_number_braced_by_zotero_attaches(tmp_path: Path) -> None:
    """Zotero's BibLaTeX export braces ``{IEC}``; the grouping is not content."""
    bib = tmp_path / "library.bib"
    bib.write_text(
        "@standard{braced, number = {{IEC} 99019-1:2020}}\n", encoding="utf-8"
    )
    copies = LibraryCopies(PersonalLibrary(bib).index())
    entry = copies.standard_entry("IEC 99019-1:2020")
    assert entry is not None
    assert entry.citekey == "braced"


def test_a_non_preview_entry_wins_over_an_earlier_preview(
    library_service: Service,
) -> None:
    """Preview first in file order, then the full text: the full text wins.

    Of the two full-text entries (``widgetFull`` and the adoption), the
    first in file order wins.
    """
    entry = _copies(library_service).standard_entry("IEC 99001-2:2019")
    assert entry is not None
    assert entry.citekey == "widgetFull"


def test_a_preview_alone_still_matches(library_service: Service) -> None:
    """A preview is matched and reported, never dropped."""
    entry = _copies(library_service).standard_entry("IEC 99002:2020")
    assert entry is not None
    assert is_preview(entry)


def test_preview_is_a_whole_keyword() -> None:
    """``preview`` in any case is a preview; a keyword containing it is not."""
    assert is_preview(LibraryEntry("a", "misc", keywords=("PREVIEW",)))
    assert not is_preview(LibraryEntry("b", "misc", keywords=("previews of things",)))
    assert not is_preview(LibraryEntry("c", "misc"))


def test_without_a_library_nothing_matches() -> None:
    """No library, no snapshot, no match."""
    assert LibraryCopies(None).standard_entry("IEC 99001-2:2019") is None


async def test_a_record_without_an_identifier_matches_nothing(
    library_service: Service,
) -> None:
    """A record with no string identifier has nothing to match on."""
    assert await _copies(library_service).standard_holding({"title": "x"}) is None


async def test_a_holding_reports_an_entry_with_no_file(
    library_service: Service,
) -> None:
    """An entry without a file is held, absent, and cannot be converted."""
    holding = await _copies(library_service).standard_holding(_record("RFC 99007"))
    assert holding is not None
    assert holding.marker() == {"citekey": "noFile", "file_exists": False}
    assert not holding.convertible
    assert holding.copy() is None


def test_a_preview_copy_is_never_handed_out(library_service: Service) -> None:
    """A readable preview PDF is still no copy to convert, and logs nothing."""
    assert library_service.library is not None
    entry = library_service.library.index().get("gadgetPreview")
    assert entry is not None
    holding = StandardHolding(entry, None)
    assert holding.marker() == {
        "citekey": "gadgetPreview",
        "file_exists": True,
        "preview": True,
    }
    assert holding.copy() is None


# ---------------------------------------------------------------------------
# get_standard marks the record
# ---------------------------------------------------------------------------


async def test_get_standard_marks_a_cached_record_without_caching_the_mark(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """A cache hit is marked in the answer, and the cached row stays as it was."""
    await library_service.cache.set_standard("IEC 99001-2:2019", _WIDGET)
    data = await _get(library_service, slow_jobs, identifier="IEC 99001-2:2019")
    assert data["library"] == {"citekey": "widgetFull", "file_exists": True}
    assert data["full_text_available"] is True
    cached = await library_service.cache.get_standard("IEC 99001-2:2019")
    assert cached is not None
    assert "library" not in cached
    assert cached["full_text_available"] is False


async def test_get_standard_marks_a_freshly_fetched_record(
    library_service: Service, slow_jobs: Jobs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A record fetched from its source is marked; the stored copy is not."""
    monkeypatch.setattr(
        library_service.standards,
        "get_with_failures",
        AsyncMock(return_value=(dict(_WIDGET), [])),
    )
    data = await _get(library_service, slow_jobs, identifier="iec 99001-2:2019")
    assert data["library"]["citekey"] == "widgetFull"
    cached = await library_service.cache.get_standard("IEC 99001-2:2019")
    assert cached is not None
    assert "library" not in cached


async def test_get_standard_marks_a_record_found_as_given(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """A synced row read under the text as given is marked too."""
    record = _record("IEEE Std 99009-2008", body="IEEE")
    await library_service.cache.set_standard("IEEE Std 99009-2008", record)
    data = await _get(library_service, slow_jobs, identifier="IEEE Std 99009-2008")
    assert data["library"] == {"citekey": "ieeeStd", "file_exists": True}
    cached = await library_service.cache.get_standard("IEEE Std 99009-2008")
    assert cached is not None
    assert "library" not in cached


async def test_a_preview_is_reported_and_never_made_available(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """A preview carries ``preview: true`` and leaves the record's text flag."""
    await library_service.cache.set_standard(
        "IEC 99002:2020",
        _record("IEC 99002:2020"),
    )
    data = await _get(library_service, slow_jobs, identifier="IEC 99002:2020")
    assert data["library"] == {
        "citekey": "gadgetPreview",
        "file_exists": True,
        "preview": True,
    }
    assert data["full_text_available"] is False


async def test_a_held_document_that_is_gone_is_reported_absent(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """The marker is live: a deleted document shows ``file_exists: false``."""
    await library_service.cache.set_standard("RFC 99005", _record("RFC 99005"))
    data = await _get(library_service, slow_jobs, identifier="RFC 99005")
    assert data["library"] == {"citekey": "gone", "file_exists": False}
    assert data["full_text_available"] is False


async def test_a_record_nothing_holds_is_sent_exactly_as_without_a_library(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """No match: byte-for-byte the answer a server without a library sends."""
    record = _record("IEC 99001-2:2020")
    await library_service.cache.set_standard("IEC 99001-2:2020", record)
    arguments = {"identifier": "IEC 99001-2:2020"}
    with_library = await _text(library_service, slow_jobs, arguments)
    library_service.library = None
    without_library = await _text(library_service, slow_jobs, arguments)
    assert with_library == without_library
    assert "library" not in json.loads(with_library)


@pytest.mark.parametrize(
    ("identifier", "citekey"),
    [
        ("IEC 99004:2006", "consolidated"),
        ("RFC 99013", "seeAlso"),
        ("FIPS 199-9", "fipsPrefixed"),
        ("ISO/IEC TR 99026:2014", "reportAmendment"),
    ],
    ids=["amendment-after", "words-before", "agency-before", "report-amendment"],
)
def test_a_number_holding_more_than_the_identifier_is_logged(
    library_service: Service,
    identifier: str,
    citekey: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An entry the loose normalisation files under a standard, but which never
    attaches to it, is named in the log for the operator to fix."""
    with caplog.at_level(logging.INFO, logger="scholar_mcp._library_copies"):
        _copies(library_service).standard_entry(identifier)
    logged = [r for r in caplog.records if r.msg.startswith("library_number_not_whole")]
    assert [r.args for r in logged] == [(citekey,)]
    assert logged[0].levelno == logging.INFO


def test_a_whole_number_is_not_logged(
    library_service: Service, caplog: pytest.LogCaptureFixture
) -> None:
    """Entries that do attach, and numbers that are not identifiers, log nothing."""
    with caplog.at_level(logging.INFO, logger="scholar_mcp._library_copies"):
        copies = _copies(library_service)
        copies.standard_entry("IEC 99001-2:2019")
        copies.standard_entry("4")
    assert not [r for r in caplog.records if r.msg.startswith("library_number_not")]


# ---------------------------------------------------------------------------
# get_standard converts the library copy
# ---------------------------------------------------------------------------


async def test_full_text_comes_from_the_library_copy(
    library_service: Service,
    slow_jobs: Jobs,
    docling: MagicMock,
    library_base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The library copy is converted; nothing is downloaded.

    The record offers a download too, and it is not taken: the operator's
    copy comes first. The Markdown lands under the citekey's name, the one
    ``convert_pdf_to_markdown`` uses for the same document.
    """
    url = "https://example.org/iec/99001-2.pdf"
    record = _record("IEC 99001-2:2019", full_text_available=True, full_text_url=url)
    await library_service.cache.set_standard("IEC 99001-2:2019", record)
    download = AsyncMock()
    monkeypatch.setattr(library_service.standards, "download", download)

    data = await _get(
        library_service, slow_jobs, identifier="IEC 99001-2:2019", fetch_full_text=True
    )

    assert data["full_text"].startswith("# Widget Safety")
    assert data["library"] == {"citekey": "widgetFull", "file_exists": True}
    download.assert_not_called()
    pdf = library_base / "docs" / "widget-full.pdf"
    docling.convert_outcome.assert_awaited_once()
    assert docling.convert_outcome.await_args.args[0] == PDF_BYTES
    stem = markdown_stem("widgetFull", pdf.resolve())
    assert stem == await _local_markdown_stem(library_service, pdf)
    md_path = library_service.config.cache_dir / "md" / f"{stem}.md"
    assert md_path.read_text(encoding="utf-8").startswith("# Widget Safety")
    assert await library_service.cache.get_standard_full_text(url) is None


async def test_a_second_call_reads_the_shared_markdown(
    library_service: Service, slow_jobs: Jobs, docling: MagicMock, library_base: Path
) -> None:
    """Markdown already cached for the document is served without converting."""
    md_dir = library_service.config.cache_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    pdf = (library_base / "docs" / "widget-full.pdf").resolve()
    (md_dir / f"{markdown_stem('widgetFull', pdf)}.md").write_text(
        "# Converted earlier\n", encoding="utf-8"
    )
    await library_service.cache.set_standard("IEC 99001-2:2019", _WIDGET)
    data = await _get(
        library_service, slow_jobs, identifier="IEC 99001-2:2019", fetch_full_text=True
    )
    assert data["full_text"] == "# Converted earlier\n"
    docling.convert_outcome.assert_not_called()


async def test_convert_pdf_to_markdown_and_get_standard_share_one_conversion(
    library_service: Service, slow_jobs: Jobs, docling: MagicMock, library_base: Path
) -> None:
    """An unchanged document converted by one tool is read, not converted, by the other."""
    pdf = library_base / "docs" / "widget-full.pdf"
    converted = await convert_pdf_to_markdown(str(pdf), service=library_service)
    await library_service.cache.set_standard("IEC 99001-2:2019", _WIDGET)
    data = await _get(
        library_service, slow_jobs, identifier="IEC 99001-2:2019", fetch_full_text=True
    )
    assert data["full_text"] == converted["markdown"]
    docling.convert_outcome.assert_awaited_once()


async def test_a_bought_copy_replacing_a_preview_is_converted_afresh(
    library_service: Service, slow_jobs: Jobs, docling: MagicMock, library_base: Path
) -> None:
    """The preview's cached text is never returned for the bought standard.

    The preview is converted through convert_pdf_to_markdown. The operator
    then puts the bought standard in its file and drops the ``preview``
    keyword, under the same citekey; get_standard converts the new file.
    """

    async def convert(pdf_bytes: bytes, name: str, **kwargs: Any) -> Conversion:  # noqa: ARG001
        return converted(
            "# Bought text" if b"%bought" in pdf_bytes else "# Preview text"
        )

    docling.convert_outcome = AsyncMock(side_effect=convert)
    document = library_base / "docs" / "gadget.pdf"
    preview = await convert_pdf_to_markdown(str(document), service=library_service)
    assert preview["markdown"] == "# Preview text"

    document.write_bytes(PDF_BYTES + b"%bought\n")
    bib = library_base / "library.bib"
    bib.write_text(BIB_TEXT.replace("  keywords = {Preview},\n", ""), encoding="utf-8")
    later = bib.stat().st_mtime_ns + 10**9
    os.utime(bib, ns=(later, later))
    await library_service.cache.set_standard(
        "IEC 99002:2020",
        _record("IEC 99002:2020"),
    )

    data = await _get(
        library_service, slow_jobs, identifier="IEC 99002:2020", fetch_full_text=True
    )

    assert data["library"] == {"citekey": "gadgetPreview", "file_exists": True}
    assert data["full_text"] == "# Bought text"
    assert docling.convert_outcome.await_count == 2


async def test_a_document_made_a_pdf_since_load_is_converted(
    library_service: Service, slow_jobs: Jobs, docling: MagicMock, library_base: Path
) -> None:
    """A document that was no PDF when the ``.bib`` was read and is one now counts.

    The holding is judged by the check made now, as the fetch tools and
    search_library judge it, so fixing the file needs no change to the
    ``.bib``.
    """
    (library_base / "docs" / "not-pdf.pdf").write_bytes(PDF_BYTES)
    await library_service.cache.set_standard("RFC 99006", _record("RFC 99006"))
    listed = await _get(library_service, slow_jobs, identifier="RFC 99006")
    converted = await _get(
        library_service, slow_jobs, identifier="RFC 99006", fetch_full_text=True
    )
    assert listed["full_text_available"] is True
    assert converted["full_text"].startswith("# Widget Safety")
    docling.convert_outcome.assert_awaited_once()


async def test_the_library_text_is_paged(
    library_service: Service, slow_jobs: Jobs, docling: MagicMock
) -> None:
    """The library text keeps get_standard's paging contract."""
    docling.convert_outcome = AsyncMock(return_value=converted("x" * 50))
    await library_service.cache.set_standard("IEC 99001-2:2019", _WIDGET)
    data = await _get(
        library_service,
        slow_jobs,
        identifier="IEC 99001-2:2019",
        fetch_full_text=True,
        max_chars=20,
    )
    assert data["full_text"] == "x" * 20
    assert data["next_offset"] == 20


async def test_a_preview_is_never_converted(
    library_service: Service,
    slow_jobs: Jobs,
    docling: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``fetch_full_text`` on a preview converts nothing and downloads nothing."""
    await library_service.cache.set_standard(
        "IEC 99002:2020",
        _record("IEC 99002:2020"),
    )
    download = AsyncMock()
    monkeypatch.setattr(library_service.standards, "download", download)
    data = await _get(
        library_service, slow_jobs, identifier="IEC 99002:2020", fetch_full_text=True
    )
    assert "full_text" not in data
    assert "full_text_error" not in data
    assert data["library"]["preview"] is True
    docling.convert_outcome.assert_not_called()
    docling.convert.assert_not_called()
    download.assert_not_called()


async def test_an_unusable_copy_falls_back_to_the_download(
    library_service: Service,
    slow_jobs: Jobs,
    docling: MagicMock,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A copy whose file has gone is logged and the download is used instead."""
    url = "https://example.org/rfc/rfc99005.pdf"
    record = _record("RFC 99005", full_text_available=True, full_text_url=url)
    await library_service.cache.set_standard("RFC 99005", record)
    download = AsyncMock(return_value=b"%PDF-1.7 net")
    monkeypatch.setattr(library_service.standards, "download", download)
    with caplog.at_level("WARNING"):
        data = await _get(
            library_service, slow_jobs, identifier="RFC 99005", fetch_full_text=True
        )
    download.assert_awaited_once_with(url)
    docling.convert_outcome.assert_not_called()
    assert docling.convert.await_args.args[0] == b"%PDF-1.7 net"
    assert data["full_text"].startswith("# Widget Safety")
    assert data["library"] == {"citekey": "gone", "file_exists": False}
    unusable = [r for r in caplog.records if r.msg.startswith("library_copy_unusable")]
    assert len(unusable) == 1
    assert isinstance(unusable[0].args, tuple)
    assert unusable[0].args[-1] == "missing"


async def test_a_copy_that_was_never_a_pdf_is_passed_over_quietly(
    library_service: Service,
    slow_jobs: Jobs,
    docling: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The load already reported a non-PDF document; the call does not again."""
    await library_service.cache.set_standard("RFC 99006", _record("RFC 99006"))
    with caplog.at_level("WARNING"):
        data = await _get(
            library_service, slow_jobs, identifier="RFC 99006", fetch_full_text=True
        )
    assert "full_text" not in data
    assert data["library"] == {"citekey": "notPdf", "file_exists": True}
    assert data["full_text_available"] is False
    docling.convert_outcome.assert_not_called()
    docling.convert.assert_not_called()
    assert not [r for r in caplog.records if r.msg.startswith("library_copy_unusable")]


async def test_a_failed_conversion_of_the_copy_is_reported(
    library_service: Service, slow_jobs: Jobs, docling: MagicMock
) -> None:
    """The record comes back with the reason in ``full_text_error``."""
    docling.convert_outcome = AsyncMock(side_effect=RuntimeError("docling down"))
    await library_service.cache.set_standard("IEC 99001-2:2019", _WIDGET)
    data = await _get(
        library_service, slow_jobs, identifier="IEC 99001-2:2019", fetch_full_text=True
    )
    assert data["full_text_error"] == "docling down"
    assert "full_text" not in data
    assert data["library"]["citekey"] == "widgetFull"


async def test_without_docling_the_copy_is_reported_not_converted(
    library_service: Service, slow_jobs: Jobs
) -> None:
    """No docling: the record says the text is held and carries no full text."""
    await library_service.cache.set_standard("IEC 99001-2:2019", _WIDGET)
    data = await _get(
        library_service, slow_jobs, identifier="IEC 99001-2:2019", fetch_full_text=True
    )
    assert "full_text" not in data
    assert data["full_text_available"] is True
    assert data["library"]["citekey"] == "widgetFull"


async def test_a_slow_conversion_of_the_copy_becomes_a_job(
    library_service: Service, jobs: Jobs
) -> None:
    """Under a short deadline the call is promoted; the job's result is marked."""

    async def slow_convert(*args: object, **kwargs: object) -> Conversion:  # noqa: ARG001
        await asyncio.sleep(0.2)
        return converted("# Slow")

    client = MagicMock(spec=DoclingClient)
    client.convert_outcome = slow_convert
    library_service.docling = client
    await library_service.cache.set_standard("IEC 99001-2:2019", _WIDGET)

    async with PlainClient(_app(library_service, jobs)) as mcp_client:
        result = await mcp_client.call_tool(
            "get_standard",
            {"identifier": "IEC 99001-2:2019", "fetch_full_text": True},
        )
        handle = json.loads(result.content[0].text)
        assert handle["poll_with"] == "get_job_result"
        settled: dict[str, Any] = {}
        for _ in range(40):
            polled = await mcp_client.call_tool(
                "get_job_result", {"job_id": handle["job_id"]}
            )
            settled = json.loads(polled.content[0].text)
            if settled["status"] in ("completed", "failed"):
                break
            await asyncio.sleep(0.05)

    assert settled["status"] == "completed"
    assert settled["result"]["full_text"] == "# Slow"
    assert settled["result"]["library"]["citekey"] == "widgetFull"


async def test_the_description_tells_the_caller_a_held_copy_makes_text_available(
    service: Service, slow_jobs: Jobs
) -> None:
    """The ``full_text_available`` rule reaches the model, not only ``Returns:``."""
    async with Client(_app(service, slow_jobs)) as client:
        tools = {t.name: t for t in await client.list_tools()}
    description = tools["get_standard"].description or ""
    assert "``full_text_available`` is true even if ``full_text_url`` is null" in (
        " ".join(description.split())
    )
