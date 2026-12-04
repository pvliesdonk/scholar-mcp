"""Tests for the personal library loader (#354)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import pytest

from scholar_mcp import _library
from scholar_mcp._library import (
    LibraryEntry,
    LibraryIndex,
    PersonalLibrary,
    normalize_arxiv_id,
    normalize_doi,
    normalize_isbn,
    normalize_number,
)
from scholar_mcp.config import ProjectConfig
from scholar_mcp.domain import Service, _build_library
from tests.fixtures.library import PDF_BYTES, write_library


@pytest.fixture
def library(tmp_path: Path) -> PersonalLibrary:
    """The synthetic library, rooted at the folder above its ``.bib``."""
    bib = write_library(tmp_path)
    return PersonalLibrary(bib, tmp_path)


def _entry(library: PersonalLibrary, citekey: str) -> LibraryEntry:
    entry = library.index().get(citekey)
    assert entry is not None, citekey
    return entry


def _bump_mtime(path: Path) -> None:
    """Move *path*'s modification time forward, whatever the clock resolution."""
    stat = path.stat()
    later = stat.st_mtime_ns + 5_000_000_000
    os.utime(path, ns=(later, later))


# -- entries ---------------------------------------------------------------


def test_entries_keep_file_order_and_skip_rejected_blocks(
    library: PersonalLibrary,
) -> None:
    """The second ``Smith2020`` and the unclosed block are not entries; the
    entry that repeats a field is kept in its place."""
    assert [e.citekey for e in library.index().entries] == [
        "Smith2020",
        "doe2021",
        "handbook2019",
        "std2018",
        "nofile2022",
        "late2023",
        "twice2024",
    ]


def test_display_fields_are_decoded(library: PersonalLibrary) -> None:
    entry = _entry(library, "Smith2020")
    assert entry.entry_type == "article"
    assert entry.title == "Secure Widgets: A Field Study"
    assert entry.authors == (
        "Smith, Jane",
        "Müller, André",
        "Widget and Gadget Consortium",
    )
    assert entry.year == "2020"
    assert entry.keywords == ("widgets", "field study", "security")


def test_identifier_and_url_fields_are_not_latex_decoded(
    library: PersonalLibrary,
) -> None:
    """LaTeX reads ``%`` as a comment; a URL must keep everything after it."""
    entry = _entry(library, "Smith2020")
    assert entry.url == "https://example.org/smith2020?id=50%25"
    assert entry.doi == "10.1234/synth.2020.001"
    assert entry.number == "4"


def test_string_reference_resolves(library: PersonalLibrary) -> None:
    assert _entry(library, "handbook2019").authors == ("Acme Research Labs",)


def test_biblatex_date_and_eprinttype(library: PersonalLibrary) -> None:
    entry = _entry(library, "nofile2022")
    assert entry.year == "2022"
    assert entry.arxiv_id == "hep-th/9901001"


def test_eprint_without_arxiv_prefix_is_not_an_arxiv_id(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text("@misc{a, title={T}, eprint={2101.00001}}\n", encoding="utf-8")
    entry = PersonalLibrary(bib).index().get("a")
    assert entry is not None
    assert entry.arxiv_id is None
    assert entry.isbn is None


def test_entry_with_repeated_field_is_kept_and_finished(
    library: PersonalLibrary,
) -> None:
    """The recovered entry runs the same parse stack: braces removed."""
    entry = _entry(library, "twice2024")
    assert entry.title == "Twice Dated"
    assert entry.file_exists is True


# -- files -----------------------------------------------------------------


def test_relative_file_resolves_against_root(
    library: PersonalLibrary, tmp_path: Path
) -> None:
    entry = _entry(library, "Smith2020")
    assert entry.file_path == (tmp_path / "docs" / "smith2020.pdf").resolve()
    assert entry.file_exists is True
    assert entry.is_pdf is True


def test_root_defaults_to_the_bib_folder(tmp_path: Path) -> None:
    bib = write_library(tmp_path)
    library = PersonalLibrary(bib)
    assert library.root == bib.parent.resolve()
    entry = _entry(library, "Smith2020")
    assert entry.file_path == (bib.parent / "docs" / "smith2020.pdf").resolve()
    assert entry.file_exists is False


def test_relative_root_resolves_against_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bib = write_library(tmp_path)
    monkeypatch.chdir(tmp_path)
    library = PersonalLibrary(Path("bib/library.bib"), Path())
    assert library.bib_path == bib.resolve()
    assert library.root == tmp_path.resolve()
    assert _entry(library, "Smith2020").file_exists is True


def test_missing_file(library: PersonalLibrary) -> None:
    entry = _entry(library, "doe2021")
    assert entry.file_path is not None
    assert entry.file_exists is False
    assert entry.is_pdf is False


def test_non_pdf_file_is_reported(library: PersonalLibrary) -> None:
    entry = _entry(library, "handbook2019")
    assert entry.file_exists is True
    assert entry.is_pdf is False


def test_pdf_header_after_leading_bytes_is_a_pdf(library: PersonalLibrary) -> None:
    assert _entry(library, "late2023").is_pdf is True


def test_zotero_form_first_pdf_wins(library: PersonalLibrary, tmp_path: Path) -> None:
    entry = _entry(library, "std2018")
    assert entry.file_path == (tmp_path / "docs" / "std-preview.pdf").resolve()
    assert entry.is_pdf is True


def test_entry_without_file(library: PersonalLibrary) -> None:
    entry = _entry(library, "nofile2022")
    assert entry.file_path is None
    assert entry.file_exists is False


def test_absolute_and_escaped_zotero_paths(tmp_path: Path) -> None:
    """An absolute path is kept; Zotero's ``\\:`` escape is undone."""
    folder = tmp_path / "a:b"
    folder.mkdir()
    (folder / "x.pdf").write_bytes(PDF_BYTES)
    escaped = str(folder).replace(":", "\\:")
    bib = tmp_path / "refs.bib"
    bib.write_text(
        f"@misc{{abs, file = {{{tmp_path / 'a:b' / 'x.pdf'}}}}}\n"
        f"@misc{{zot, file = {{PDF:{escaped}/x.pdf:application/pdf}}}}\n"
        "@misc{plain, file = {notes.txt;other.txt}}\n"
        "@misc{gaps, file = {;notes.txt}, isbn = {-; 0-306-40615-2}}\n",
        encoding="utf-8",
    )
    library = PersonalLibrary(bib, tmp_path / "elsewhere")
    assert _entry(library, "zot").file_path == (folder / "x.pdf").resolve()
    assert _entry(library, "zot").is_pdf is True
    assert (
        _entry(library, "plain").file_path
        == (tmp_path / "elsewhere" / "notes.txt").resolve()
    )
    gaps = _entry(library, "gaps")
    assert gaps.file_path == _entry(library, "plain").file_path
    assert gaps.isbn == "9780306406157"


def test_unreadable_document_is_not_a_pdf(
    library: PersonalLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_open = Path.open

    def refuse_binary(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        """Refuse the header read; let the ``.bib`` read through."""
        if mode == "rb":
            raise PermissionError("denied")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse_binary)
    assert _entry(library, "Smith2020").is_pdf is False


# -- lookups ---------------------------------------------------------------


def test_citekey_lookup_ignores_case(library: PersonalLibrary) -> None:
    assert _entry(library, "smith2020").title == "Secure Widgets: A Field Study"
    assert library.index().get(" SMITH2020 ") is not None
    assert library.index().get("nobody") is None


@pytest.mark.parametrize(
    "query",
    [
        "10.1234/synth.2020.001",
        "10.1234/SYNTH.2020.001",
        "doi:10.1234/synth.2020.001",
        "https://dx.doi.org/10.1234/Synth.2020.001",
    ],
)
def test_doi_lookup_normalises(library: PersonalLibrary, query: str) -> None:
    entry = library.index().find_by_doi(query)
    assert entry is not None
    assert entry.citekey == "Smith2020"


@pytest.mark.parametrize(
    "query", ["2101.00001", "2101.00001v2", "arXiv:2101.00001v7", "ARXIV:2101.00001"]
)
def test_arxiv_lookup_drops_prefix_and_version(
    library: PersonalLibrary, query: str
) -> None:
    entry = library.index().find_by_arxiv(query)
    assert entry is not None
    assert entry.citekey == "doe2021"


def test_old_style_arxiv_lookup(library: PersonalLibrary) -> None:
    entry = library.index().find_by_arxiv("https://arxiv.org/abs/hep-th/9901001")
    assert entry is not None
    assert entry.citekey == "nofile2022"


@pytest.mark.parametrize("query", ["0306406152", "0-306-40615-2", "978-0-306-40615-7"])
def test_isbn_lookup_matches_isbn10_and_isbn13(
    library: PersonalLibrary, query: str
) -> None:
    entry = library.index().find_by_isbn(query)
    assert entry is not None
    assert entry.citekey == "handbook2019"
    assert entry.isbn == "9780306406157"


def test_standard_number_lookup_uses_identifier_normalisation(
    library: PersonalLibrary,
) -> None:
    matches = library.index().find_by_number("iec 62443-4-1:2018")
    assert [e.citekey for e in matches] == ["std2018"]
    assert matches[0].keywords == ("preview",)


def test_number_lookup_returns_every_match(library: PersonalLibrary) -> None:
    """An issue number is shared; every entry carrying it is returned."""
    assert [e.citekey for e in library.index().find_by_number(" 4 ")] == [
        "Smith2020",
        "nofile2022",
    ]
    assert library.index().find_by_number("99") == ()


@pytest.mark.parametrize(
    "method", ["find_by_doi", "find_by_arxiv", "find_by_isbn", "find_by_number"]
)
def test_blank_queries_find_nothing(library: PersonalLibrary, method: str) -> None:
    assert not getattr(library.index(), method)("  ")


def test_index_snapshot_supports_iteration(library: PersonalLibrary) -> None:
    index = library.index()
    assert len(index) == 7
    assert [e.citekey for e in index] == [e.citekey for e in library.index().entries]


def test_first_entry_wins_a_shared_identifier() -> None:
    first = LibraryEntry(citekey="a", entry_type="misc", doi="10.1/x")
    second = LibraryEntry(citekey="b", entry_type="misc", doi="10.1/x")
    index = LibraryIndex.build((first, second))
    assert index.find_by_doi("10.1/X") is first


def test_normalisers() -> None:
    assert normalize_doi(" ") is None
    assert normalize_arxiv_id("") is None
    assert normalize_isbn(" - ") is None
    assert normalize_isbn("12-34") == "1234"
    assert normalize_number("\t") is None
    assert normalize_number("RFC  9110") == "rfc 9110"


# -- loading, logging and reload -------------------------------------------


def test_nothing_is_read_before_first_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(_library, "_parse", lambda *_a: calls.append("parse"))
    PersonalLibrary(write_library(tmp_path), tmp_path)
    assert calls == []


def test_load_logs_summary_and_each_missing_file(
    library: PersonalLibrary, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="scholar_mcp._library"):
        library.index()
    records = {r.msg.split()[0]: r for r in caplog.records}
    summary = records["library_loaded"]
    assert summary.levelno == logging.INFO
    assert summary.args == (library.bib_path, 7, 1, 1, 1, 1, 1, 1)
    missing = records["library_file_missing"]
    assert missing.levelno == logging.WARNING
    assert missing.args == ("doe2021", library.root / "docs" / "missing.pdf")
    # One-based, as an editor numbers lines: the fixture's text starts with a
    # newline, so the second ``Smith2020`` opens on line 58.
    assert records["library_duplicate_citekey"].args == ("Smith2020", 58)
    assert records["library_duplicate_field"].args == ("twice2024", 63)
    assert records["library_block_failed"].args[0] == 71
    assert records["library_block_failed"].levelno == logging.WARNING
    assert records["library_file_not_pdf"].levelno == logging.DEBUG
    assert all(r.levelno < logging.ERROR for r in caplog.records)


def test_unchanged_file_is_not_parsed_again(
    library: PersonalLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = library.index()
    monkeypatch.setattr(
        _library, "_parse", lambda *_a: pytest.fail("parsed an unchanged file")
    )
    assert library.index() is first
    assert library.index().get("doe2021") is not None


def test_changed_file_is_read_again(library: PersonalLibrary) -> None:
    assert library.index().get("added2025") is None
    with library.bib_path.open("a", encoding="utf-8") as fh:
        fh.write("}\n@misc{added2025, title = {Added Later}}\n")
    _bump_mtime(library.bib_path)
    entry = library.index().get("added2025")
    assert entry is not None
    assert entry.title == "Added Later"


def test_missing_bib_is_an_empty_library_until_it_appears(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bib = tmp_path / "refs.bib"
    library = PersonalLibrary(bib)
    with caplog.at_level(logging.WARNING, logger="scholar_mcp._library"):
        assert library.index().entries == ()
        assert library.index().entries == ()
    unreadable = [r for r in caplog.records if r.msg.startswith("library_unreadable")]
    assert len(unreadable) == 1, "a failed load is cached, not repeated"
    assert unreadable[0].args == (bib.resolve(),)

    bib.write_text("@misc{later, title = {Later}}\n", encoding="utf-8")
    assert library.index().get("later") is not None


def test_undecodable_bib_is_an_empty_library(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_bytes(b"@misc{a, title = {\xff\xfe}}\n")
    with caplog.at_level(logging.WARNING, logger="scholar_mcp._library"):
        assert len(PersonalLibrary(bib).index()) == 0
    (record,) = (r for r in caplog.records if r.msg.startswith("library_unreadable"))
    assert record.args == (bib.resolve(), "UnicodeDecodeError")


def test_parser_failure_is_an_empty_library_and_is_remembered(
    library: PersonalLibrary,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls: list[str] = []

    def explode(*_a: object) -> None:
        calls.append("parse")
        raise ValueError("unbalanced")

    monkeypatch.setattr(_library, "_parse", explode)
    with caplog.at_level(logging.WARNING, logger="scholar_mcp._library"):
        assert len(library.index()) == 0
        assert len(library.index()) == 0
    assert calls == ["parse"]
    (record,) = (r for r in caplog.records if r.msg.startswith("library_unparseable"))
    assert record.args == (library.bib_path, "ValueError")
    assert record.levelno == logging.WARNING


# -- configuration and service wiring --------------------------------------


def test_config_reads_library_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCHOLAR_MCP_LIBRARY_BIB", "refs/library.bib")
    monkeypatch.setenv("SCHOLAR_MCP_LIBRARY_ROOT", "/srv/library")
    config = ProjectConfig.from_env()
    assert config.library_bib == Path("refs/library.bib")
    assert config.library_root == Path("/srv/library")


def test_config_library_unset_or_empty_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCHOLAR_MCP_LIBRARY_BIB", "")
    monkeypatch.delenv("SCHOLAR_MCP_LIBRARY_ROOT", raising=False)
    config = ProjectConfig.from_env()
    assert config.library_bib is None
    assert config.library_root is None


def test_service_has_no_library_when_unconfigured(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="scholar_mcp.domain"):
        service = Service(ProjectConfig(cache_dir=tmp_path))
    assert service.library is None
    assert "library status=not_configured" in caplog.text


def test_service_binds_library_without_reading_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bib = write_library(tmp_path)
    config = ProjectConfig(cache_dir=tmp_path, library_bib=bib, library_root=tmp_path)
    with caplog.at_level(logging.DEBUG):
        service = Service(config)
    assert isinstance(service.library, PersonalLibrary)
    assert service.library.root == tmp_path.resolve()
    assert "library status=configured" in caplog.text
    assert "library_loaded" not in caplog.text


def test_root_without_bib_is_ignored_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = ProjectConfig(cache_dir=tmp_path, library_root=tmp_path)
    with caplog.at_level(logging.WARNING, logger="scholar_mcp.domain"):
        assert _build_library(config) is None
    assert "library_root_ignored reason=no_library_bib" in caplog.text
