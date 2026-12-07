"""Tests for the personal library loader (#354)."""

from __future__ import annotations

import json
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


def _args(record: logging.LogRecord) -> tuple[object, ...]:
    """Narrow a log record's arguments to the positional tuple %-style uses."""
    assert isinstance(record.args, tuple)
    return record.args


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


def test_repeated_field_keeps_first_value_and_logs_once(
    library: PersonalLibrary, caplog: pytest.LogCaptureFixture
) -> None:
    """BibTeX keeps the first of a repeated field; only our line reports it."""
    with caplog.at_level(logging.DEBUG):
        entry = _entry(library, "twice2024")
    assert entry.year == "2024"
    assert [r.name for r in caplog.records if "twice2024" in r.getMessage()] == [
        "scholar_mcp._library"
    ]
    assert not [
        r for r in caplog.records if r.name.startswith("bibtexparser.middlewares")
    ]


@pytest.mark.parametrize(
    "doi", ["10.48550/arXiv.2203.00002", "10.48550/ARXIV.2203.00002v3"]
)
def test_datacite_arxiv_doi_names_the_arxiv_id(tmp_path: Path, doi: str) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text(f"@misc{{dc, title = {{T}}, doi = {{{doi}}}}}\n", encoding="utf-8")
    index = PersonalLibrary(bib).index()
    entry = index.find_by_arxiv("arXiv:2203.00002v1")
    assert entry is not None
    assert entry.citekey == "dc"
    assert entry.arxiv_id == "2203.00002"
    assert index.find_by_doi(doi) is entry


def test_eprint_wins_over_datacite_doi(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text(
        "@misc{both, archivePrefix = {arXiv}, eprint = {2101.00001},"
        " doi = {10.48550/arXiv.2203.00002}}\n",
        encoding="utf-8",
    )
    entry = PersonalLibrary(bib).index().get("both")
    assert entry is not None
    assert entry.arxiv_id == "2101.00001"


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


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root can search any folder",
)
def test_folder_the_server_cannot_search_costs_only_its_entries(
    library: PersonalLibrary, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A real EACCES from stat: the entry is unreachable, the rest loads."""
    private = tmp_path / "private"
    private.mkdir()
    (private / "locked.pdf").write_bytes(PDF_BYTES)
    with library.bib_path.open("a", encoding="utf-8") as fh:
        fh.write("}\n@misc{locked, title = {Locked}, file = {private/locked.pdf}}\n")
    private.chmod(0)
    try:
        with caplog.at_level(logging.DEBUG, logger="scholar_mcp._library"):
            index = library.index()
    finally:
        private.chmod(0o755)
    _assert_only_locked_is_unreachable(index, caplog)


def test_stat_failure_costs_only_its_entry(
    library: PersonalLibrary,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The same, with the stat failure injected, so it also runs as root."""
    with library.bib_path.open("a", encoding="utf-8") as fh:
        fh.write("}\n@misc{locked, title = {Locked}, file = {private/locked.pdf}}\n")
    real_stat = Path.stat

    def deny(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        if self.name == "locked.pdf":
            raise PermissionError(13, "Permission denied", str(self))
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", deny)
    with caplog.at_level(logging.DEBUG, logger="scholar_mcp._library"):
        index = library.index()
    _assert_only_locked_is_unreachable(index, caplog)


def _assert_only_locked_is_unreachable(
    index: LibraryIndex, caplog: pytest.LogCaptureFixture
) -> None:
    assert len(index) == 8
    locked = index.get("locked")
    assert locked is not None
    assert (locked.file_exists, locked.is_pdf) == (False, False)
    smith = index.get("Smith2020")
    assert smith is not None
    assert smith.is_pdf is True
    events = [r.msg.split()[0] for r in caplog.records]
    assert "library_unparseable" not in events
    (line,) = (r for r in caplog.records if r.msg.startswith("library_file_unreadable"))
    assert line.levelno == logging.WARNING
    assert _args(line)[0] == "locked"
    assert _args(line)[2] == "PermissionError"
    missing = [
        _args(r)[0] for r in caplog.records if r.msg.startswith("library_file_missing")
    ]
    assert missing == ["doe2021"]
    (summary,) = (r for r in caplog.records if r.msg.startswith("library_loaded"))
    assert _args(summary)[2] == 2, "files_missing counts unreachable documents too"


def test_unresolvable_path_is_kept_as_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text("@misc{loop, file = {docs/loop.pdf}}\n", encoding="utf-8")
    library = PersonalLibrary(bib)
    real_resolve = Path.resolve

    def loop(self: Path, *args: Any, **kwargs: Any) -> Path:
        if self.name == "loop.pdf":
            raise RuntimeError("Symlink loop")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", loop)
    entry = library.index().get("loop")
    assert entry is not None
    assert entry.file_path == library.root / "docs" / "loop.pdf"
    assert entry.file_exists is False


def test_document_that_cannot_be_opened_counts_as_unreachable(
    library: PersonalLibrary,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    real_open = Path.open

    def refuse_binary(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        """Refuse the header read; let the ``.bib`` read through."""
        if mode == "rb":
            raise PermissionError("denied")
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", refuse_binary)
    with caplog.at_level(logging.INFO, logger="scholar_mcp._library"):
        index = library.index()
    entry = index.get("Smith2020")
    assert entry is not None
    assert (entry.file_exists, entry.is_pdf) == (False, False)
    unreadable = [
        r for r in caplog.records if r.msg.startswith("library_file_unreadable")
    ]
    assert {_args(r)[0] for r in unreadable} >= {"Smith2020"}
    assert not [
        r
        for r in caplog.records
        if r.msg.startswith("library_file_missing") and _args(r)[0] == "Smith2020"
    ], "one line per file"
    (summary,) = (r for r in caplog.records if r.msg.startswith("library_loaded"))
    # Every existing document became unreachable: missing doe2021 plus the
    # five unopenable ones; handbook2019 is no longer counted as not-PDF.
    assert _args(summary)[2:4] == (6, 0)


def test_named_folder_is_not_a_document(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    bib = tmp_path / "refs.bib"
    bib.write_text("@misc{dir, file = {docs}}\n", encoding="utf-8")
    entry = PersonalLibrary(bib).index().get("dir")
    assert entry is not None
    assert (entry.file_exists, entry.is_pdf) == (False, False)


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


# -- export forms of Zotero and Better BibTeX (#797) ------------------------
#
# Each entry is shaped like an exporter's documented output; the page
# docs/design/reference/bibliography-manager-exports.md says which writes it.


def _index_of(tmp_path: Path, bib_text: str) -> LibraryIndex:
    """Load *bib_text*, with ``@ROOT@`` replaced by *tmp_path*, rooted there."""
    bib = tmp_path / "refs.bib"
    bib.write_text(bib_text.replace("@ROOT@", str(tmp_path)), encoding="utf-8")
    return PersonalLibrary(bib, tmp_path).index()


def _indexed(index: LibraryIndex, citekey: str) -> LibraryEntry:
    entry = index.get(citekey)
    assert entry is not None, citekey
    return entry


def test_zotero_dollar_escape_is_undone(tmp_path: Path) -> None:
    """Zotero writes ``$`` in a record's path as ``\\$``; the file is found."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "price$list.pdf").write_bytes(PDF_BYTES)
    index = _index_of(
        tmp_path,
        r"@misc{zot, file = {Full Text:docs/price\$list.pdf:application/pdf}}",
    )
    entry = _indexed(index, "zot")
    assert entry.file_path == (tmp_path / "docs" / "price$list.pdf").resolve()
    assert entry.file_exists is True


def test_dollar_escape_is_kept_in_a_bare_path() -> None:
    """No exporter escapes ``$`` in a bare path, so a backslash before it stays."""
    field = r"C:\Users\me\$data\a.pdf"
    assert _library._file_candidates(field) == [(field, "")]


@pytest.mark.parametrize(
    "field",
    [r"C:\docs\a.pdf", r"C:\Users\me\Smith: A study.pdf"],
    ids=["drive", "drive-and-colons-in-name"],
)
def test_windows_paths_stay_one_plain_path(tmp_path: Path, field: str) -> None:
    """A drive letter, and colons in a Better BibTeX file name, keep one path."""
    assert _library._file_candidates(field) == [(field, "")]
    entry = _indexed(_index_of(tmp_path, "@misc{w, file = {" + field + "}}"), "w")
    assert entry.file_path == (tmp_path / field).resolve()


def test_a_dotted_type_name_is_not_a_record_type() -> None:
    """The documented limit: ``custom.type`` looks like a file name's end."""
    field = "Main:papers/c.pdf:custom.type"
    assert _library._file_candidates(field) == [(field, "")]


def test_better_bibtex_escaped_bare_paths(tmp_path: Path) -> None:
    """Better BibTeX escapes ``\\``, ``{``, ``}``, ``:`` and ``;`` in a ``;`` list."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "{draft} x.pdf").write_bytes(PDF_BYTES)
    field = r"docs/\{draft\} x.pdf;docs/a\:b\;c\\d.pdf"
    assert _library._file_candidates(field) == [
        ("docs/{draft} x.pdf", ""),
        ("docs/a:b;c\\d.pdf", ""),
    ]
    entry = _indexed(_index_of(tmp_path, "@misc{b, file = {" + field + "}}"), "b")
    assert entry.file_path == (tmp_path / "docs" / "{draft} x.pdf").resolve()
    assert entry.file_exists is True


def test_an_escaped_backslash_before_a_brace_keeps_the_brace() -> None:
    """JabRef writes ``\\`` as ``\\\\`` and leaves braces raw; ``\\\\{`` is ``\\{``."""
    assert _library._file_candidates(r":docs/back\\{x.pdf:PDF") == [
        (r"docs/back\{x.pdf", "pdf")
    ]


def test_bare_path_with_colons_is_one_path(tmp_path: Path) -> None:
    """Better BibTeX writes one attachment as a bare, unescaped path."""
    folder = tmp_path / "storage" / "ABCD1234"
    folder.mkdir(parents=True)
    document = folder / "Smith: A study: part 2.pdf"
    document.write_bytes(PDF_BYTES)
    index = _index_of(
        tmp_path,
        "@misc{bbt, file = {@ROOT@/storage/ABCD1234/Smith: A study: part 2.pdf}}",
    )
    entry = _indexed(index, "bbt")
    assert entry.file_path == document.resolve()
    assert entry.file_exists is True


def test_bare_path_ending_in_a_type_like_name_reads_as_a_record(
    tmp_path: Path,
) -> None:
    """The documented limit: after the last colon, a name with no extension or
    folder looks like JabRef's type, so the middle piece is taken as the path."""
    index = _index_of(tmp_path, "@misc{e, file = {@ROOT@/Smith: notes: draft}}")
    assert _indexed(index, "e").file_path == (tmp_path / "notes").resolve()


@pytest.mark.parametrize(
    "field",
    [
        "Full Text:papers/c.pdf:application/pdf",
        "Full Text:papers/c.pdf:",
        ":papers/c.pdf:PDF",
        "Main text:papers/c.pdf:PDF",
        ":@ROOT@/papers/c.pdf:pdf",
        "Scan:papers/c.pdf:Word 2007+",
        "PDF:papers/c\\:d.pdf:application/pdf;Snapshot:papers/c.html:text/html",
        "Model:papers/c.pdf:chemical/x-pdb",
        "Desktop:papers/c.pdf:x-scheme-handler/file",
        "Desktop:papers/c.pdf:inode/x-empty",
        "Touch:papers/c.pdf:haptics/ivs",
    ],
    ids=[
        "zotero",
        "zotero-no-mime",
        "jabref",
        "jabref-described",
        "mendeley",
        "jabref-type-name",
        "zotero-escaped-colon",
        "mime-chemical",
        "mime-x-top-level",
        "mime-inode",
        "mime-haptics",
    ],
)
def test_three_part_file_forms_name_their_middle_part(
    tmp_path: Path, field: str
) -> None:
    """Zotero, JabRef, Mendeley and calibre write ``description:path:type``."""
    (tmp_path / "papers").mkdir()
    name = "c:d.pdf" if "c\\:d" in field else "c.pdf"
    (tmp_path / "papers" / name).write_bytes(PDF_BYTES)
    entry = _indexed(_index_of(tmp_path, f"@misc{{e, file = {{{field}}}}}"), "e")
    assert entry.file_path == (tmp_path / "papers" / name).resolve()
    assert entry.file_exists is True


@pytest.mark.parametrize(
    "number", [r"{ISO} 99020:2015", r"{ISO 99020:2015}", "ISO 99020:2015"]
)
def test_braces_in_number_are_grouping_only(tmp_path: Path, number: str) -> None:
    """Zotero's BibLaTeX export braces ``{ISO}``; the number still matches."""
    index = _index_of(tmp_path, "@standard{std, number = {" + number + "}}")
    entry = _indexed(index, "std")
    assert entry.number == "ISO 99020:2015"
    assert index.find_by_number("iso 99020:2015") == (entry,)


@pytest.mark.parametrize(
    "eprint",
    ["2101.00002 [cs.CR]", "2101.00002v2 [cs.CR]", "2101.00002", "2101.00002v2"],
)
def test_eprint_class_suffix_is_dropped(tmp_path: Path, eprint: str) -> None:
    """Zotero's BibLaTeX export can write the class after the identifier."""
    index = _index_of(
        tmp_path, "@online{pre, eprinttype = {arxiv}, eprint = {" + eprint + "}}"
    )
    assert _indexed(index, "pre").arxiv_id == "2101.00002"
    assert index.find_by_arxiv("arXiv:2101.00002") is _indexed(index, "pre")


@pytest.mark.parametrize(
    ("url", "arxiv_id"),
    [
        ("http://arxiv.org/abs/2101.00003", "2101.00003"),
        ("https://www.arxiv.org/abs/2101.00003v2", "2101.00003"),
        ("https://arxiv.org/abs/2101.00003v2/", "2101.00003"),
        ("http://arxiv.org/abs/hep-th/9901001v1", "hep-th/9901001"),
        ("https://arxiv.org/abs/math.GT/0309136", "math.gt/0309136"),
    ],
)
def test_arxiv_id_is_read_from_an_arxiv_url(
    tmp_path: Path, url: str, arxiv_id: str
) -> None:
    """Zotero's BibTeX export of a published preprint names arXiv only in ``url``."""
    index = _index_of(
        tmp_path,
        "@article{pub, doi = {10.1234/synth.2021.003}, url = {" + url + "}}",
    )
    entry = _indexed(index, "pub")
    assert entry.arxiv_id == arxiv_id
    assert index.find_by_arxiv(arxiv_id) is entry
    assert index.find_by_doi("10.1234/synth.2021.003") is entry


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/abs/2101.00003",
        "https://arxiv.org/list/cs.CR/recent",
        "https://arxiv.org/abs/",
        "https://arxiv.org/abs/2101.00003/extra",
    ],
)
def test_other_urls_name_no_arxiv_id(tmp_path: Path, url: str) -> None:
    index = _index_of(tmp_path, "@misc{web, url = {" + url + "}}")
    assert _indexed(index, "web").arxiv_id is None


def test_eprint_and_datacite_doi_win_over_an_arxiv_url(tmp_path: Path) -> None:
    """The URL is read only when neither ``eprint`` nor the DOI names an id."""
    index = _index_of(
        tmp_path,
        "@misc{ep, archivePrefix = {arXiv}, eprint = {2101.00001},"
        " url = {https://arxiv.org/abs/2101.00009}}\n"
        "@misc{dc, doi = {10.48550/arXiv.2101.00002},"
        " url = {https://arxiv.org/abs/2101.00009}}\n",
    )
    assert _indexed(index, "ep").arxiv_id == "2101.00001"
    assert _indexed(index, "dc").arxiv_id == "2101.00002"


@pytest.mark.parametrize(
    ("isbn", "expected"),
    [
        ("9780306406157 0306406152", "9780306406157"),
        ("9781861972712 978-0-306-40615-7", "9781861972712"),
        ("12345 9781861972712", "9781861972712"),
        ("978 0 306 40615 7", "9780306406157"),
        ("978-0-306-40615-7", "9780306406157"),
        ("0-306-40615-2; 9781861972712", "9780306406157"),
        ("1234; 9781861972712", "9781861972712"),
        ("12-34; 56", "1234"),
        ("0 306 40615 2 9781861972712", "9781861972712"),
    ],
    ids=[
        "isbn13-and-its-isbn10",
        "two-books",
        "invalid-then-valid",
        "one-isbn-spaced",
        "one-isbn-hyphenated",
        "semicolon-list",
        "invalid-item-then-valid",
        "invalid-kept",
        "spaced-isbn-then-another-book",
    ],
)
def test_isbn_field_with_several_isbns(
    tmp_path: Path, isbn: str, expected: str
) -> None:
    """A Zotero ISBN field can hold several; the first valid one is indexed."""
    index = _index_of(tmp_path, "@book{b, isbn = {" + isbn + "}}")
    entry = _indexed(index, "b")
    assert entry.isbn == expected
    assert index.find_by_isbn(expected) is entry


def test_only_the_first_of_two_books_isbns_is_indexed(tmp_path: Path) -> None:
    """One ISBN per entry: a second book's ISBN in the same field finds nothing."""
    index = _index_of(tmp_path, "@book{b, isbn = {9781861972712 9780306406157}}")
    assert index.find_by_isbn("9781861972712") is _indexed(index, "b")
    assert index.find_by_isbn("9780306406157") is None


_VOLUME_ISBN = "9780306406157"


@pytest.mark.parametrize(
    "entry",
    [
        "@incollection{part, title = {A Chapter}, booktitle = {A Handbook}",
        "@inproceedings{part, title = {A Paper}, booktitle = {Proc. Widgets}",
        "@conference{part, title = {A Paper}, booktitle = {Proc. Widgets}",
        "@inbook{part, title = {A Handbook}, chapter = {3}",
        "@inreference{part, title = {Widget}, booktitle = {The Encyclopedia}",
        "@suppbook{part, title = {Foreword}",
        "@suppcollection{part, title = {Introduction}",
        "@misc{part, title = {A Chapter}, booktitle = {A Handbook}",
        "@article{part, title = {A Paper}, booktitle = {Proc. Widgets}",
    ],
    ids=[
        "incollection",
        "inproceedings",
        "conference",
        "inbook",
        "inreference",
        "suppbook",
        "suppcollection",
        "misc-with-booktitle",
        "article-with-booktitle",
    ],
)
def test_a_part_of_a_volume_is_not_found_by_the_volumes_isbn(
    tmp_path: Path, entry: str
) -> None:
    """A part's ISBN names its volume, so it never stands for the book (#817)."""
    index = _index_of(tmp_path, entry + ", isbn = {978-0-306-40615-7}}")
    part = _indexed(index, "part")
    assert part.is_part
    assert part.isbn == _VOLUME_ISBN
    assert index.find_by_isbn(_VOLUME_ISBN) is None


@pytest.mark.parametrize(
    "entry_type", ["book", "techreport", "manual", "proceedings", "collection"]
)
def test_a_whole_volume_with_its_own_isbn_is_found(
    tmp_path: Path, entry_type: str
) -> None:
    """A book, a report with its own ISBN or a whole volume still matches."""
    index = _index_of(
        tmp_path, "@" + entry_type + "{whole, isbn = {978-0-306-40615-7}}"
    )
    assert not _indexed(index, "whole").is_part
    assert index.find_by_isbn(_VOLUME_ISBN) is _indexed(index, "whole")


def test_the_volume_wins_its_isbn_over_a_part_written_before_it(
    tmp_path: Path,
) -> None:
    """File order no longer decides between a volume and one of its parts."""
    index = _index_of(
        tmp_path,
        "@incollection{part, booktitle = {A Handbook}, isbn = {9780306406157}}\n"
        "@book{volume, title = {A Handbook}, isbn = {0-306-40615-2}}",
    )
    assert index.find_by_isbn(_VOLUME_ISBN) is _indexed(index, "volume")


def test_jabref_escaped_comma_in_keywords_is_split(tmp_path: Path) -> None:
    """JabRef may escape a separator as ``\\,``; the loader splits at it anyway."""
    index = _index_of(tmp_path, r"@misc{k, keywords = {safety\, widgets; preview}}")
    assert _indexed(index, "k").keywords == ("safety\\", "widgets", "preview")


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
    assert _args(records["library_block_failed"])[0] == 72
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

    assert library.index().load_failed

    bib.write_text("@misc{later, title = {Later}}\n", encoding="utf-8")
    assert library.index().get("later") is not None
    assert not library.index().load_failed


def test_undecodable_bib_is_an_empty_library(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_bytes(b"@misc{a, title = {\xff\xfe}}\n")
    with caplog.at_level(logging.WARNING, logger="scholar_mcp._library"):
        index = PersonalLibrary(bib).index()
    assert len(index) == 0
    assert index.load_failed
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
    assert library.index().load_failed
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


def test_wizard_mounts_the_library_folder_read_only() -> None:
    """The wizard mounts the library root read-only and never the file alone.

    A single-file bind mount keeps the file seen at start, so the BibTeX file
    is reached through the folder mount instead of a mount of its own.
    """
    spec_path = Path(__file__).resolve().parents[1] / (
        "docs/javascripts/config-wizard/wizard-spec.json"
    )
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    questions = {q["var"]: q for q in spec["questions"] if "var" in q}
    root = questions["SCHOLAR_MCP_LIBRARY_ROOT"]
    assert root["dockerVolume"] == "/data/library"
    assert root["dockerVolumeReadOnly"] is True
    assert "dockerVolume" not in questions["SCHOLAR_MCP_LIBRARY_BIB"]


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


# -- loaded_entry_count (get_server_info's sources.library, #858) -----------


def test_loaded_entry_count_is_none_before_the_first_load(
    library: PersonalLibrary, caplog: pytest.LogCaptureFixture
) -> None:
    """Reading the count loads nothing: no parse, no summary line."""
    with caplog.at_level(logging.INFO, logger="scholar_mcp._library"):
        assert library.loaded_entry_count is None
    assert not caplog.records


def test_loaded_entry_count_follows_the_last_load(library: PersonalLibrary) -> None:
    index = library.index()
    assert len(index) > 0
    assert library.loaded_entry_count == len(index)


def test_loaded_entry_count_is_zero_after_a_failed_load(tmp_path: Path) -> None:
    library = PersonalLibrary(tmp_path / "absent.bib")
    library.index()
    assert library.loaded_entry_count == 0
