"""The operator's personal library: a BibTeX file describing documents on disk.

An operator who holds documents by hand (licensed standards, paywalled papers,
vendor reports) describes them in one ``.bib`` file whose entries name their
document in a ``file`` field. :class:`PersonalLibrary` reads that file on
first use, indexes the entries by citekey, DOI, arXiv identifier, ISBN and
``number``, and reads it again whenever its modification time changes. The
documents stay where the operator keeps them; nothing here copies or writes.

Every method is synchronous and may parse the file, so async code calls it
through :func:`asyncio.to_thread`. A reload is serialised by a lock, so
concurrent callers parse the file once.

Nothing in the bibliography is a server fault: an unreadable or unparseable
file leaves the library empty and logs a warning, and the server keeps
running. The design record is ``docs/design/personal-library.md``.

How Zotero, Better BibTeX, JabRef, Mendeley and other managers write the
``file``, ``number``, ``eprint``, ``url`` and ``isbn`` fields read here is
recorded, with sources, in
``docs/design/reference/bibliography-manager-exports.md``; read it before
changing how a field is parsed.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from stat import S_ISREG
from typing import TYPE_CHECKING

from bibtexparser.entrypoint import parse_string
from bibtexparser.library import Library as BibLibrary
from bibtexparser.middlewares import (
    LatexDecodingMiddleware,
    NormalizeFieldKeys,
    RemoveEnclosingMiddleware,
    ResolveStringReferencesMiddleware,
)
from bibtexparser.middlewares.names import split_multiple_persons_names
from bibtexparser.model import Block, DuplicateBlockKeyBlock, DuplicateFieldKeyBlock
from bibtexparser.model import Entry as BibEntry

from ._cache import checked_isbn13
from ._standards_client import resolve_identifier_in_text

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from bibtexparser.middlewares.middleware import Middleware

logger = logging.getLogger(__name__)

# The PDF specification lets a header follow a little leading data, and some
# producers write it there, so the marker is looked for in the first KiB rather
# than only at byte 0.
_PDF_MARKER = b"%PDF-"
_PDF_HEADER_WINDOW = 1024
_PDF_KINDS = frozenset({"application/pdf", "pdf"})

_UNESCAPED_SEMICOLON = re.compile(r"(?<!\\);")
_UNESCAPED_COLON = re.compile(r"(?<!\\):")
# The type part of a three-part ``file`` record: Zotero writes a MIME type,
# JabRef and calibre a type name such as ``PDF``. A MIME type's top level is
# one IANA registers (registry of 2025-03-18), or ``chemical``, ``inode`` or
# an ``x-`` type from desktop MIME databases. A file name's last part
# carries a ``.`` or a ``/``; a type name carries neither.
_MIME_TYPE = re.compile(
    r"(?:application|audio|example|font|haptics|image|message|model|multipart"
    r"|text|video|chemical|inode|x-[\w-]+)/[\w.+-]+",
    re.IGNORECASE,
)
_NOT_A_TYPE_NAME = re.compile(r"[./\\]")
# Better BibTeX escapes these in a ``;`` list of bare paths, and the record
# writers escape a subset of them; Zotero's records also escape ``$``.
_BARE_PATH_ESCAPE = re.compile(r"\\([:;\\{}])")
_RECORD_PATH_ESCAPE = re.compile(r"\\([:;\\{}$])")
_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_ARXIV_PREFIX = re.compile(
    r"^(?:arxiv:\s*|https?://arxiv\.org/(?:abs|pdf)/)", re.IGNORECASE
)
_ARXIV_VERSION = re.compile(r"v\d+$", re.IGNORECASE)
# Zotero's BibLaTeX export copies Extra's ``arXiv:<id> [cs.CR]`` into eprint.
_ARXIV_CLASS_SUFFIX = re.compile(r"\s*\[[^\]]*\]$")
# An arXiv abstract page, new (2101.00001) or old (hep-th/9901001,
# math.GT/0309136) scheme, with an optional version, slash, query or fragment.
_ARXIV_ABS_URL = re.compile(
    r"https?://(?:www\.)?arxiv\.org/abs/"
    r"(?P<id>\d{4}\.\d{4,5}|[a-z][a-z-]*(?:\.[a-z]{2})?/\d{7})"
    r"(?:v\d+)?/?(?:[?#].*)?",
    re.IGNORECASE,
)
# normalize_doi lower-cases, so the prefix is compared in lower case.
_ARXIV_DOI_PREFIX = "10.48550/arxiv."
_ISBN_SEPARATORS = re.compile(r"[-\s]")
# A brace not escaped with a backslash is BibTeX grouping, not content.
_GROUPING_BRACE = re.compile(r"(?<!\\)[{}]")
_LIST_SEPARATORS = re.compile(r"[,;]")
# Entry types that describe one part of a volume: a chapter, a paper in
# proceedings, an article in a reference work. Their ``isbn`` names the
# volume, so the ISBN index leaves them out (#817).
_PART_TYPES = frozenset(
    {
        "conference",
        "inbook",
        "incollection",
        "inproceedings",
        "inreference",
        "suppbook",
        "suppcollection",
    }
)


@dataclass(frozen=True)
class LibraryEntry:
    """One entry of the operator's ``.bib`` file.

    Identifier fields hold their normalised form, the same form the lookup
    methods normalise a query to: a DOI is lower-cased without a resolver
    prefix, an arXiv identifier is lower-cased without a version suffix, and
    an ISBN is the ISBN-13 digits when its check digit is valid.

    Attributes:
        citekey: The entry's BibTeX key, as written.
        entry_type: The entry type, lower-cased (``article``, ``misc``, ...).
        title: The title with LaTeX markup decoded, or ``None``.
        authors: Author names with LaTeX markup decoded, in order.
        year: The ``year`` field, or the year of a biblatex ``date``.
        doi: The normalised DOI, or ``None``.
        arxiv_id: The normalised arXiv identifier from ``eprint`` when
            ``archivePrefix`` (or biblatex ``eprinttype``) is ``arXiv``,
            else from a DataCite arXiv DOI (``10.48550/arXiv.<id>``), else
            from an ``arxiv.org/abs/<id>`` URL in ``url``.
        isbn: The normalised ISBN, or ``None``; the first one when the
            field lists several (see :func:`_first_isbn`).
        number: The ``number`` field as written, less its grouping braces
            (Zotero's BibLaTeX export writes ``{ISO} 9001:2015``): a report
            or standard number, or an issue number.
        keywords: The ``keywords`` field split on commas and semicolons.
        url: The ``url`` field, or ``None``.
        file_path: The absolute, resolved path of the entry's document, or
            ``None`` when the entry names no file.
        file_exists: Whether ``file_path`` names a regular file the server
            can stat and open; false both when it is absent and when it
            cannot be reached.
        is_pdf: Whether that file has the PDF marker ``%PDF-`` in its first
            KiB.
        is_part: Whether the entry describes one part of a volume: its type
            is a part type (``incollection``, ``inproceedings``, ...) or it
            has a ``booktitle``. Its ``isbn`` names the volume, so the entry
            is not found by ISBN.
    """

    citekey: str
    entry_type: str
    title: str | None = None
    authors: tuple[str, ...] = ()
    year: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    isbn: str | None = None
    number: str | None = None
    keywords: tuple[str, ...] = ()
    url: str | None = None
    file_path: Path | None = None
    file_exists: bool = False
    is_pdf: bool = False
    is_part: bool = False


@dataclass(frozen=True)
class LibraryIndex:
    """An immutable snapshot of the library, indexed for lookup.

    Where two entries share an identifier, the first in file order wins the
    single-valued indexes; :meth:`find_by_number` returns every match because
    a ``number`` field is often an issue number many entries share. An entry
    for part of a volume is not indexed by ISBN, since its ISBN is the
    volume's (``LibraryEntry.is_part``).

    Attributes:
        entries: Every entry, in file order.
        load_failed: Whether the ``.bib`` file could not be found, read or
            parsed, which leaves the snapshot empty; an empty but readable
            file leaves it false.
    """

    entries: tuple[LibraryEntry, ...] = ()
    load_failed: bool = False
    _by_citekey: Mapping[str, LibraryEntry] = field(default_factory=dict, repr=False)
    _by_doi: Mapping[str, LibraryEntry] = field(default_factory=dict, repr=False)
    _by_arxiv: Mapping[str, LibraryEntry] = field(default_factory=dict, repr=False)
    _by_isbn: Mapping[str, LibraryEntry] = field(default_factory=dict, repr=False)
    _by_number: Mapping[str, tuple[LibraryEntry, ...]] = field(
        default_factory=dict, repr=False
    )

    @classmethod
    def build(cls, entries: tuple[LibraryEntry, ...]) -> LibraryIndex:
        """Index *entries* by every identifier they carry.

        Args:
            entries: The entries, in file order.

        Returns:
            The indexed snapshot.
        """
        by_citekey: dict[str, LibraryEntry] = {}
        by_doi: dict[str, LibraryEntry] = {}
        by_arxiv: dict[str, LibraryEntry] = {}
        by_isbn: dict[str, LibraryEntry] = {}
        by_number: dict[str, list[LibraryEntry]] = {}
        for entry in entries:
            by_citekey.setdefault(entry.citekey.casefold(), entry)
            if entry.doi:
                by_doi.setdefault(entry.doi, entry)
            if entry.arxiv_id:
                by_arxiv.setdefault(entry.arxiv_id, entry)
            if entry.isbn and not entry.is_part:
                by_isbn.setdefault(entry.isbn, entry)
            if entry.number and (key := normalize_number(entry.number)):
                by_number.setdefault(key, []).append(entry)
        return cls(
            entries=entries,
            _by_citekey=by_citekey,
            _by_doi=by_doi,
            _by_arxiv=by_arxiv,
            _by_isbn=by_isbn,
            _by_number={k: tuple(v) for k, v in by_number.items()},
        )

    def __iter__(self) -> Iterator[LibraryEntry]:
        """Iterate over every entry in file order."""
        return iter(self.entries)

    def __len__(self) -> int:
        """Return the number of entries."""
        return len(self.entries)

    def get(self, citekey: str) -> LibraryEntry | None:
        """Return the entry with *citekey*, compared case-insensitively.

        Args:
            citekey: A BibTeX key.

        Returns:
            The entry, or ``None``.
        """
        return self._by_citekey.get(citekey.strip().casefold())

    def find_by_doi(self, doi: str) -> LibraryEntry | None:
        """Return the entry whose DOI matches *doi*.

        Args:
            doi: A DOI, bare or as a ``doi:`` or ``https://doi.org/`` form.

        Returns:
            The entry, or ``None``.
        """
        key = normalize_doi(doi)
        return self._by_doi.get(key) if key else None

    def find_by_arxiv(self, arxiv_id: str) -> LibraryEntry | None:
        """Return the entry whose arXiv identifier matches *arxiv_id*.

        Args:
            arxiv_id: An arXiv identifier, with or without an ``arXiv:``
                prefix or a version suffix.

        Returns:
            The entry, or ``None``.
        """
        key = normalize_arxiv_id(arxiv_id)
        return self._by_arxiv.get(key) if key else None

    def find_by_isbn(self, isbn: str) -> LibraryEntry | None:
        """Return the entry holding the book *isbn* names.

        An ISBN-10 and its ISBN-13 form match each other. An entry for part
        of a volume never matches: its ISBN is the volume's.

        Args:
            isbn: An ISBN-10 or ISBN-13, with or without hyphens.

        Returns:
            The entry, or ``None``.
        """
        key = normalize_isbn(isbn)
        return self._by_isbn.get(key) if key else None

    def find_by_number(self, number: str) -> tuple[LibraryEntry, ...]:
        """Return every entry whose ``number`` field matches *number*.

        Args:
            number: A standard or report number, normalised as
                :func:`normalize_number` describes.

        Returns:
            The matching entries in file order; empty when none match.
        """
        key = normalize_number(number)
        return self._by_number.get(key, ()) if key else ()


@dataclass(frozen=True)
class _LoadCounts:
    """What one load found besides its entries, for the operator's summary."""

    blocks_failed: int = 0
    duplicate_citekeys: int = 0
    duplicate_fields: int = 0


# A stat result the file cannot produce, so the first lookup always loads.
_NEVER_LOADED: object = object()


class PersonalLibrary:
    """The operator's ``.bib`` file, read on first use and on every change.

    Callers look entries up on the snapshot :meth:`index` returns. Each call
    compares the file's modification time and size with those of the last
    load (one ``stat``) and parses again only when they differ, so a caller
    whose lookups must agree takes one snapshot and queries that.
    """

    def __init__(self, bib_path: Path, root: Path | None = None) -> None:
        """Bind the library to its file; nothing is read until first use.

        Args:
            bib_path: The ``.bib`` file. A relative path resolves against the
                process working directory.
            root: The folder that relative ``file`` paths resolve against;
                ``None`` means the ``.bib`` file's own folder.
        """
        self._bib_path = bib_path.resolve()
        self._root = (root if root is not None else bib_path.parent).resolve()
        self._lock = threading.Lock()
        self._signature: object = _NEVER_LOADED
        self._index = LibraryIndex()

    @property
    def bib_path(self) -> Path:
        """The absolute path of the ``.bib`` file."""
        return self._bib_path

    @property
    def root(self) -> Path:
        """The absolute folder that relative ``file`` paths resolve against."""
        return self._root

    @property
    def loaded_entry_count(self) -> int | None:
        """The number of entries the last load found, without reading anything.

        ``None`` until the first :meth:`index` call; a load that failed found
        none. Neither stats nor parses the file, so a report can show the
        count without triggering a load.
        """
        # _signature is stored after _index (see index()), so once it is set
        # the snapshot it pairs with is already in place.
        if self._signature is _NEVER_LOADED:
            return None
        return len(self._index.entries)

    def index(self) -> LibraryIndex:
        """Return the current snapshot, reading the file again if it changed.

        Returns:
            The snapshot; empty, with ``load_failed`` set, when the file
            cannot be found, read or parsed.
        """
        signature = self._stat()
        # Lock-free fast path: a signature read here never pairs with an older
        # index, because the locked write below stores _index before _signature.
        if signature == self._signature:
            return self._index
        with self._lock:
            if signature != self._signature:
                # Order matters: _index first, then _signature (see fast path).
                self._index = self._load(signature)
                self._signature = signature
            return self._index

    def _stat(self) -> tuple[int, int] | None:
        """Return the file's modification time and size, or ``None`` if absent.

        Returns:
            ``(st_mtime_ns, st_size)``, or ``None`` when ``stat`` fails.
        """
        try:
            stat = self._bib_path.stat()
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size

    def _load(self, signature: object) -> LibraryIndex:
        """Read, parse and index the file, logging what was found.

        Args:
            signature: The stat result taken before reading; ``None`` means
                the file could not be found.

        Returns:
            The new snapshot; empty, with ``load_failed`` set, when the file
            cannot be found, read or parsed.
        """
        if signature is None:
            logger.warning("library_unreadable bib=%s reason=not_found", self._bib_path)
            return LibraryIndex(load_failed=True)
        try:
            text = self._bib_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            logger.warning(
                "library_unreadable bib=%s reason=%s",
                self._bib_path,
                type(exc).__name__,
            )
            return LibraryIndex(load_failed=True)
        # Broad on purpose: whatever the parser or a path lookup raises on an
        # odd bibliography, the library goes empty and the failure is
        # remembered like an unreadable file, instead of failing, and
        # re-parsing on, every later lookup.
        try:
            entries, counts = _parse(text, self._root)
        except Exception as exc:
            logger.warning(
                "library_unparseable bib=%s error=%s",
                self._bib_path,
                type(exc).__name__,
                exc_info=True,
            )
            return LibraryIndex(load_failed=True)
        _log_summary(self._bib_path, entries, counts)
        return LibraryIndex.build(entries)


class _DisplayTextDecoder(LatexDecodingMiddleware):
    """Decodes LaTeX markup in one display string, such as a title.

    Only display fields go through it: LaTeX reads ``%`` as a comment, so a
    URL, DOI or file path would be truncated.
    """

    def decode(self, text: str) -> str:
        """Return *text* with LaTeX markup and grouping braces decoded.

        Args:
            text: A field value.

        Returns:
            The decoded text, or *text* itself when decoding fails.
        """
        decoded, _error = self._transform_python_value_string(text)
        return " ".join(decoded.split())


_DECODER = _DisplayTextDecoder()


def _parse_stack() -> list[Middleware]:
    """Return the parse stack, fixed so a bibtexparser minor cannot change it.

    Returns:
        String references resolved, enclosing braces and quotes removed, and
        field keys lower-cased.
    """
    return [
        ResolveStringReferencesMiddleware(allow_inplace_modification=True),
        RemoveEnclosingMiddleware(allow_inplace_modification=True),
        NormalizeFieldKeys(allow_inplace_modification=True),
    ]


def _parse(text: str, root: Path) -> tuple[tuple[LibraryEntry, ...], _LoadCounts]:
    """Parse BibTeX *text* into entries, logging each block that failed.

    Args:
        text: The ``.bib`` file's contents.
        root: The folder relative ``file`` paths resolve against.

    Returns:
        The entries in file order, and the failure counts.
    """
    library = parse_string(text, parse_stack=_parse_stack())
    recovered, counts = _triage_failed_blocks(library)
    blocks = sorted(
        [*library.entries, *recovered], key=lambda block: block.start_line or 0
    )
    return tuple(_to_entry(block, root) for block in blocks), counts


def _triage_failed_blocks(library: BibLibrary) -> tuple[list[BibEntry], _LoadCounts]:
    """Log each failed block, and keep the entries that only repeat a field.

    BibTeX itself warns about a repeated field and keeps the entry, so an
    entry bibtexparser rejects only for that is kept too. A repeated citekey
    keeps its first entry (bibtexparser already has it); any other failure
    loses the block.

    Args:
        library: The parsed library; its ``@string`` definitions resolve
            references in a recovered entry.

    Returns:
        The recovered entries, and the failure counts.
    """
    recovered: list[BibEntry] = []
    citekeys = other = 0
    for block in library.failed_blocks:
        if isinstance(block, DuplicateFieldKeyBlock) and (
            entry := _finish_recovered(block, library)
        ):
            recovered.append(entry)
            logger.warning(
                "library_duplicate_field citekey=%s line=%s",
                entry.key,
                _line(block),
            )
        elif isinstance(block, DuplicateBlockKeyBlock):
            citekeys += 1
            logger.warning(
                "library_duplicate_citekey citekey=%s line=%s",
                block.key,
                _line(block),
            )
        else:
            other += 1
            logger.warning(
                "library_block_failed line=%s error=%s",
                _line(block),
                type(block.error).__name__,
            )
    return recovered, _LoadCounts(
        blocks_failed=other,
        duplicate_citekeys=citekeys,
        duplicate_fields=len(recovered),
    )


def _line(block: Block) -> int | None:
    """Return the one-based line a block starts on, as an editor counts lines.

    Args:
        block: A parsed or failed block; bibtexparser counts from zero.

    Returns:
        The line number, or ``None`` when the parser recorded none.
    """
    return None if block.start_line is None else block.start_line + 1


def _finish_recovered(
    block: DuplicateFieldKeyBlock, library: BibLibrary
) -> BibEntry | None:
    """Run the parse stack over an entry the parser set aside.

    The parser rejects a repeated field before any middleware runs, so the
    entry it keeps aside still has its enclosing braces. Its repeats are
    dropped first, keeping the first value as BibTeX does, so the key
    normalisation has none left to warn about: the operator sees our one
    ``library_duplicate_field`` line instead of a second, unstructured one.

    Args:
        block: The failed block, holding the entry.
        library: The parsed library, whose ``@string`` definitions the entry
            may reference.

    Returns:
        The finished entry, or ``None`` when the block holds no entry or the
        parse stack rejects it.
    """
    entry = block.ignore_error_block
    if not isinstance(entry, BibEntry):
        return None
    _drop_repeated_fields(entry)
    single = BibLibrary(blocks=[*library.strings, entry], fail_on_duplicate_key=False)
    for middleware in _parse_stack():
        single = middleware.transform(single)
    return single.entries[0] if single.entries else None


def _drop_repeated_fields(entry: BibEntry) -> None:
    """Keep only the first of each field an entry repeats, case-insensitively.

    Args:
        entry: The entry, changed in place.
    """
    seen: set[str] = set()
    kept = []
    for f in entry.fields:
        key = f.key.lower()
        if key not in seen:
            seen.add(key)
            kept.append(f)
    entry.fields = kept


def _log_summary(
    bib_path: Path, entries: tuple[LibraryEntry, ...], counts: _LoadCounts
) -> None:
    """Log the load summary; each unusable file was logged as it was checked.

    ``files_missing`` counts documents the server cannot find or cannot
    reach.

    Args:
        bib_path: The ``.bib`` file, for the summary.
        entries: The parsed entries.
        counts: The parse failure counts.
    """
    missing = not_pdf = without_file = 0
    for entry in entries:
        if entry.file_path is None:
            without_file += 1
        elif not entry.file_exists:
            missing += 1
        elif not entry.is_pdf:
            not_pdf += 1
    logger.info(
        "library_loaded bib=%s entries=%d files_missing=%d files_not_pdf=%d "
        "entries_without_file=%d blocks_failed=%d duplicate_citekeys=%d "
        "duplicate_fields=%d",
        bib_path,
        len(entries),
        missing,
        not_pdf,
        without_file,
        counts.blocks_failed,
        counts.duplicate_citekeys,
        counts.duplicate_fields,
    )


def _to_entry(block: BibEntry, root: Path) -> LibraryEntry:
    """Convert one parsed BibTeX entry into a :class:`LibraryEntry`.

    Args:
        block: The parsed entry, with lower-cased field keys.
        root: The folder relative ``file`` paths resolve against.

    Returns:
        The entry.
    """
    fields = {
        key: value
        for key, f in block.fields_dict.items()
        if isinstance(value := f.value, str) and value.strip()
    }
    doi = normalize_doi(fields.get("doi", ""))
    file_path = _resolve_file(fields.get("file"), root)
    file_exists, is_pdf = _file_state(block.key, file_path)
    return LibraryEntry(
        citekey=block.key,
        entry_type=block.entry_type.lower(),
        title=_DECODER.decode(fields["title"]) if "title" in fields else None,
        authors=_authors(fields.get("author")),
        year=_year(fields),
        doi=doi,
        arxiv_id=_arxiv_id(fields, doi),
        isbn=_first_isbn(fields.get("isbn")),
        number=_strip(_GROUPING_BRACE.sub("", fields.get("number", ""))),
        keywords=_split_list(fields.get("keywords")),
        url=_strip(fields.get("url")),
        file_path=file_path,
        file_exists=file_exists,
        is_pdf=is_pdf,
        is_part=block.entry_type.lower() in _PART_TYPES or "booktitle" in fields,
    )


def _file_state(citekey: str, path: Path | None) -> tuple[bool, bool]:
    """Check an entry's document, logging one line when it is not usable.

    Args:
        citekey: The entry's citekey, for the log line.
        path: The resolved document path, or ``None`` when the entry names
            none.

    Returns:
        ``(file_exists, is_pdf)``; ``file_exists`` is false for a document
        that is absent and for one the server cannot reach.
    """
    if path is None:
        return False, False
    head = _read_head(citekey, path)
    if head is None:
        return False, False
    if not is_pdf_head(head):
        logger.debug("library_file_not_pdf citekey=%s path=%s", citekey, path)
        return True, False
    return True, True


def _read_head(citekey: str, path: Path) -> bytes | None:
    """Return the first KiB of an entry's document, or log why there is none.

    Args:
        citekey: The entry's citekey, for the log line.
        path: The resolved document path.

    Returns:
        The bytes, or ``None`` when the document is absent, not a regular
        file, or cannot be reached.
    """
    try:
        return read_document_head(path)
    except FileNotFoundError:
        logger.warning("library_file_missing citekey=%s path=%s", citekey, path)
        return None
    except (OSError, ValueError) as exc:
        _log_unreadable(citekey, path, exc)
        return None


def read_document_head(path: Path) -> bytes:
    """Return the first KiB of a library document, telling absent from unreachable.

    The document is stat'ed explicitly rather than through ``Path.is_file``:
    that hides a permission error as "no file" on Python 3.14 and later
    (``os.path.isfile``) and raises it on earlier versions, and the operator
    needs "missing" told apart from "cannot reach" on every version. The
    loader uses it at load, and a tool again before it serves the document.

    Args:
        path: The resolved document path.

    Returns:
        Up to the first KiB of the document.

    Raises:
        FileNotFoundError: The document is absent, a path component is not a
            folder, or it is not a regular file.
        OSError: The document cannot be reached (``stat`` or ``open`` failed
            otherwise).
        ValueError: The path cannot be passed to the operating system.
    """
    try:
        mode = path.stat().st_mode
    except NotADirectoryError as exc:
        raise FileNotFoundError(str(path)) from exc
    if not S_ISREG(mode):
        raise FileNotFoundError(str(path))
    with path.open("rb") as fh:
        return fh.read(_PDF_HEADER_WINDOW)


def is_pdf_head(head: bytes) -> bool:
    """Return whether a document's first KiB carries the PDF marker ``%PDF-``.

    The one test of "is a PDF" the library applies, at load and again when a
    tool serves the document.

    Args:
        head: The first KiB, from :func:`read_document_head`.

    Returns:
        True when the marker is present.
    """
    return _PDF_MARKER in head


def _log_unreadable(citekey: str, path: Path, exc: OSError | ValueError) -> None:
    """Log a document the server can name but not reach.

    Args:
        citekey: The entry's citekey.
        path: The document path.
        exc: The error ``stat`` or ``open`` raised.
    """
    logger.warning(
        "library_file_unreadable citekey=%s path=%s error=%s",
        citekey,
        path,
        type(exc).__name__,
    )


def _strip(value: str | None) -> str | None:
    """Return *value* stripped, or ``None`` when it is empty.

    Args:
        value: A field value.

    Returns:
        The stripped value, or ``None``.
    """
    stripped = value.strip() if value else ""
    return stripped or None


def _authors(raw: str | None) -> tuple[str, ...]:
    """Split an ``author`` field into decoded names.

    Splitting comes first: it honours braces, so a corporate author such as
    ``{Smith and Sons}`` stays one name, and decoding then removes the braces.

    Args:
        raw: The field value.

    Returns:
        The names, in order.
    """
    if not raw:
        return ()
    names = (_DECODER.decode(name) for name in split_multiple_persons_names(raw))
    return tuple(name for name in names if name)


def _year(fields: Mapping[str, str]) -> str | None:
    """Return the ``year`` field, or the year a biblatex ``date`` starts with.

    Args:
        fields: The entry's fields.

    Returns:
        The year, or ``None``.
    """
    year = _strip(fields.get("year"))
    if year:
        return year
    date = _strip(fields.get("date"))
    return date[:4] if date and date[:4].isdigit() else None


def _arxiv_id(fields: Mapping[str, str], doi: str | None) -> str | None:
    """Return the entry's arXiv identifier.

    The sources are tried in order, most explicit first:

    1. ``eprint``, when ``archivePrefix`` (or biblatex ``eprinttype``) is
       ``arXiv``; a class suffix such as `` [cs.CR]`` is dropped.
    2. A DataCite arXiv DOI (``10.48550/arXiv.<id>``), which names the
       identifier just as exactly.
    3. An ``arxiv.org/abs/<id>`` URL in ``url``. Zotero's built-in BibTeX
       export writes no ``eprint``, so for a preprint that has since been
       published (and carries its journal's DOI) the URL is the only place
       the identifier is. It comes last because ``url`` is a link the
       operator may point anywhere, where the other two name the identifier
       by definition; a journal DOI does not stop it.

    Args:
        fields: The entry's fields.
        doi: The entry's normalised DOI.

    Returns:
        The normalised identifier, or ``None``.
    """
    archive = fields.get("archiveprefix") or fields.get("eprinttype") or ""
    if archive.strip().casefold() == "arxiv" and (
        arxiv_id := normalize_arxiv_id(fields.get("eprint", ""))
    ):
        return arxiv_id
    from_doi = arxiv_id_from_doi(doi) if doi else None
    return from_doi or _arxiv_id_from_url(fields.get("url"))


def _arxiv_id_from_url(url: str | None) -> str | None:
    """Return the arXiv identifier an ``arxiv.org/abs/`` URL names.

    Args:
        url: The entry's ``url`` field.

    Returns:
        The normalised identifier, or ``None`` for any other URL.
    """
    match = _ARXIV_ABS_URL.fullmatch(url.strip()) if url else None
    return normalize_arxiv_id(match["id"]) if match else None


def arxiv_id_from_doi(doi: str) -> str | None:
    """Return the arXiv identifier a DataCite arXiv DOI names.

    arXiv registers ``10.48550/arXiv.<id>`` for every paper, a fixed mapping
    rather than a guess, so the DOI names the identifier exactly.

    Args:
        doi: A DOI, in any form :func:`normalize_doi` accepts.

    Returns:
        The normalised identifier, or ``None`` for any other DOI.
    """
    key = normalize_doi(doi)
    if key and key.startswith(_ARXIV_DOI_PREFIX):
        return normalize_arxiv_id(key[len(_ARXIV_DOI_PREFIX) :])
    return None


def _first_isbn(raw: str | None) -> str | None:
    """Return the first valid ISBN an ``isbn`` field lists, normalised.

    Each comma- or semicolon-separated item is read by :func:`_isbn_key`.
    The first valid ISBN wins, so one ISBN is indexed per entry; when none
    is valid, the first item's key is kept, so an ISBN with a wrong check
    digit still matches the same text. "First" has one exception, from
    :func:`_isbn_key`: an ISBN written in space-separated groups and followed
    by another book's ISBN in the same item gives the second.

    Args:
        raw: The field value; several ISBNs may be comma- or
            semicolon-separated, or space-separated as Zotero keeps them.

    Returns:
        The normalised ISBN, or ``None``.
    """
    keys = [key for item in _split_list(raw) if (key := _isbn_key(item))]
    return next((key for key in keys if checked_isbn13(key)), keys[0] if keys else None)


def _isbn_key(item: str) -> str | None:
    """Return the ISBN one item of an ``isbn`` field names, normalised.

    The whole item is tried first, spaces and hyphens removed, because one
    ISBN may be written with spaces between its parts (``978 0 306 40615
    7``). Only when that is not a valid ISBN is the item read as several,
    split on whitespace (a Zotero ISBN field can hold several): the first
    valid token wins. When none is valid the whole item is kept, normalised,
    as before. A space-grouped ISBN followed by another book's ISBN
    (``0 306 40615 2 9781861972712``) is neither one valid ISBN nor made of
    valid tokens until the second, so the second book's ISBN is returned.

    Args:
        item: One item of the field.

    Returns:
        The normalised ISBN, or ``None`` when the item is empty.
    """
    whole = normalize_isbn(item)
    if whole is None or checked_isbn13(whole):
        return whole
    tokens = (checked_isbn13(token) for token in item.split())
    return next((token for token in tokens if token), whole)


def _split_list(raw: str | None) -> tuple[str, ...]:
    """Split a comma- or semicolon-separated field into stripped items.

    Args:
        raw: The field value.

    Returns:
        The non-empty items, in order.
    """
    if not raw:
        return ()
    items = (item.strip() for item in _LIST_SEPARATORS.split(raw))
    return tuple(item for item in items if item)


def _resolve_file(raw: str | None, root: Path) -> Path | None:
    """Resolve an entry's ``file`` field to an absolute path.

    Args:
        raw: The field value: a plain path, or the ``description:path:type``
            form Zotero, JabRef and Mendeley write, possibly several
            separated by semicolons.
        root: The folder a relative path resolves against.

    Returns:
        The first PDF the field names, else its first file; ``None`` when it
        names none.
    """
    candidates = _file_candidates(raw) if raw else []
    if not candidates:
        return None
    chosen = next(
        (path for path, kind in candidates if _looks_like_pdf(path, kind)),
        candidates[0][0],
    )
    path = Path(chosen)
    target = path if path.is_absolute() else root / path
    try:
        return target.resolve()
    except (OSError, RuntimeError):
        # A symlink loop (RuntimeError before Python 3.13) or a folder the
        # server may not search: keep the path as written, and let the file
        # check report the document as unreachable.
        return target.absolute()


def _file_candidates(raw: str) -> list[tuple[str, str]]:
    """Split a ``file`` field into ``(path, kind)`` pairs.

    Each ``;``-separated part is a ``description:path:type`` record (see
    :func:`_is_record`) or a plain path. A plain path may hold colons: one
    keeps a Windows drive letter (``C:\\docs\\a.pdf``) whole, and Better
    BibTeX writes a lone attachment as a bare, unescaped path, colons and
    all. Better BibTeX escapes ``\\``, ``{``, ``}``, ``:`` and ``;`` with a
    backslash when it lists several bare paths, and the exporters that write
    records escape a subset of these plus, Zotero, ``$``; see
    :func:`_unescape`.

    Args:
        raw: The field value.

    Returns:
        The pairs in field order; ``kind`` is lower-cased and empty for a
        plain path.
    """
    candidates: list[tuple[str, str]] = []
    for part in _UNESCAPED_SEMICOLON.split(raw):
        pieces = _UNESCAPED_COLON.split(part.strip())
        record = _is_record(pieces)
        if record:
            path, kind = ":".join(pieces[1:-1]), pieces[-1].strip().lower()
        else:
            path, kind = part.strip(), ""
        path = _unescape(path, record=record).strip()
        if path:
            candidates.append((path, kind))
    return candidates


def _is_record(pieces: list[str]) -> bool:
    """Say whether a ``file`` part, split at unescaped colons, is a record.

    The record forms the exporters write are told from a bare path with
    colons by their ends, since the description may be anything: Zotero
    writes ``title:path:mime`` (the MIME type possibly empty), JabRef
    ``description:path:type`` with a type name such as ``PDF``, and
    Mendeley and calibre ``:path:type`` with no description. A part is a
    record when it has at least three pieces and its description is empty,
    or its last piece is empty, a MIME type (an IANA top-level type, or
    ``chemical``, ``inode`` or ``x-...``), or a name with no ``.``, ``/`` or
    ``\\``. A bare path's last piece is the end of a file name, which
    normally carries an extension, so ``/a/Smith: A study: part 2.pdf`` is
    one path. Two limits follow, since no exporter's output tells the cases
    apart: a bare path with two or more colons whose last colon is followed
    by a name without an extension or folder (``/a/Smith: notes: draft``),
    or by a folder named like a MIME top-level type
    (``/a/Show: S1: x-files/ep.pdf``), reads as a record, naming the middle
    piece; and a described record whose type name holds a ``.``
    (``Main:a/c.pdf:custom.type``) reads as one bare path.

    Args:
        pieces: The part split at unescaped colons.

    Returns:
        True for a record, false for a plain path.
    """
    if len(pieces) < 3:
        return False
    kind = pieces[-1].strip()
    return (
        not pieces[0].strip()
        or _MIME_TYPE.fullmatch(kind) is not None
        or _NOT_A_TYPE_NAME.search(kind) is None
    )


def _unescape(path: str, *, record: bool) -> str:
    """Undo the backslash escapes the exporter that wrote *path* applies.

    A backslash before ``:``, ``;``, ``\\``, ``{`` or ``}`` is undone in
    every path: Better BibTeX escapes all five in a list of bare paths, and
    a record writer that escapes only some (JabRef: ``;``, ``:``, ``\\``)
    writes a literal backslash as ``\\\\``, so ``\\\\{`` still reads as
    ``\\{``. ``\\$`` is undone in a record only, where Zotero writes it; no
    exporter escapes ``$`` in a bare path, so there it is a backslash and a
    dollar sign. Better BibTeX writes a lone bare path unescaped, so a
    backslash in it before one of the five characters is lost; only a
    Windows path can hold one, and a Windows path is not found on a POSIX
    host anyway.

    Args:
        path: An escaped path.
        record: Whether the path came from a ``description:path:type``
            record.

    Returns:
        The path as the file system names it.
    """
    pattern = _RECORD_PATH_ESCAPE if record else _BARE_PATH_ESCAPE
    return pattern.sub(r"\1", path)


def _looks_like_pdf(path: str, kind: str) -> bool:
    """Return whether a ``file`` candidate declares or names a PDF.

    Args:
        path: The candidate's path.
        kind: Its declared type, lower-cased; empty for a plain path.

    Returns:
        True for a PDF MIME type or a ``.pdf`` extension.
    """
    return kind in _PDF_KINDS or path.lower().endswith(".pdf")


def normalize_doi(doi: str) -> str | None:
    """Normalise a DOI for lookup.

    Args:
        doi: A DOI, bare or with a ``doi:`` or ``https://doi.org/`` prefix.

    Returns:
        The DOI lower-cased without prefix, or ``None`` when empty.
    """
    stripped = _DOI_PREFIX.sub("", doi.strip()).strip()
    return stripped.lower() or None


def normalize_arxiv_id(arxiv_id: str) -> str | None:
    """Normalise an arXiv identifier for lookup.

    Both identifier schemes are accepted: ``2101.00001`` and the older
    ``hep-th/9901001``.

    Args:
        arxiv_id: An identifier, with or without an ``arXiv:`` prefix, an
            ``arxiv.org`` URL, a version suffix, or a class suffix such as
            `` [cs.CR]``.

    Returns:
        The identifier lower-cased without prefix, class or version, or
        ``None`` when empty.
    """
    stripped = _ARXIV_PREFIX.sub("", arxiv_id.strip()).strip()
    stripped = _ARXIV_CLASS_SUFFIX.sub("", stripped)
    return _ARXIV_VERSION.sub("", stripped).lower() or None


def normalize_isbn(isbn: str) -> str | None:
    """Normalise an ISBN for lookup.

    Args:
        isbn: An ISBN-10 or ISBN-13, with or without hyphens or spaces.

    Returns:
        The ISBN-13 digits when the check digit is valid, otherwise the
        ISBN with separators removed and upper-cased; ``None`` when empty.
    """
    cleaned = _ISBN_SEPARATORS.sub("", isbn).upper()
    if not cleaned:
        return None
    return checked_isbn13(cleaned) or cleaned


def normalize_number(number: str) -> str | None:
    """Normalise a ``number`` field for lookup.

    A standard identifier goes through the standards client's identifier
    resolution, so ``iec 62443-4-1:2018`` and ``IEC 62443-4-1:2018`` match,
    as do the catalogue's two spellings of a deliverable type (``IEC/TR`` and
    ``IEC TR``); any other value is matched with its whitespace collapsed and
    its case folded.

    Args:
        number: A standard, report or issue number.

    Returns:
        The lookup key, or ``None`` when empty.
    """
    collapsed = " ".join(number.split())
    if not collapsed:
        return None
    resolved = resolve_identifier_in_text(collapsed)
    return (resolved[0] if resolved else collapsed).casefold()
