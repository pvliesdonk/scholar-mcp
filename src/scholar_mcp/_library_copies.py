"""The operator's library copy of a paper, book or standard, as one call sees it.

A tool call that may serve a document from the personal library, or report
that the library holds one, takes one :class:`LibraryCopies`: one snapshot of
the library, so every lookup in the call agrees, and each matched document
checked on disk once. The snapshot records whether a document existed and was
a PDF when the ``.bib`` was read; the document may have changed since, so
whether it is served or reported is decided by checking it again. The design
record is ``docs/design/personal-library.md``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from ._library import arxiv_id_from_doi, is_pdf_head, read_document_head
from ._standards_client import resolve_identifier_local

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from ._library import LibraryEntry, LibraryIndex, PersonalLibrary

logger = logging.getLogger(__name__)

#: Which identifiers a record is matched by: a paper's DOI and arXiv
#: identifier, or a book's ISBN.
RecordKind = Literal["paper", "book"]

_UNSAFE_IN_NAME = re.compile(r"[^A-Za-z0-9_-]")
_WHITESPACE = re.compile(r"\s+")

# The keyword that marks an entry as holding a preview of its standard, not
# the standard's text (#785).
_PREVIEW_KEYWORD = "preview"

# What document_problem's answer means for a reported document: whether it
# exists and whether it is a PDF. An unreachable document counts as absent,
# as it does at load.
_STATE_BY_PROBLEM: dict[str | None, tuple[bool, bool]] = {
    None: (True, True),
    "not_pdf": (True, False),
    "missing": (False, False),
    "unreadable": (False, False),
}


@dataclass(frozen=True)
class LibraryCopy:
    """A library entry whose document was found to be a usable PDF.

    Attributes:
        entry: The library entry.
        path: Its document, the operator's file, served in place.
    """

    entry: LibraryEntry
    path: Path


def document_problem(path: Path) -> str | None:
    """Say why a library document cannot be served now, if it cannot.

    The one call-time check of a library document: every tool that reports
    or serves one shares this probe, and it is built from the loader's own
    (:func:`read_document_head`, :func:`is_pdf_head`). It reads up to a KiB,
    so async callers run it through :func:`asyncio.to_thread`.

    Args:
        path: The document's resolved path.

    Returns:
        ``"missing"``, ``"not_pdf"`` or ``"unreadable"``; ``None`` when the
        document is a readable PDF.
    """
    try:
        head = read_document_head(path)
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError):
        return "unreadable"
    return None if is_pdf_head(head) else "not_pdf"


async def document_state(path: Path | None) -> tuple[bool, bool]:
    """Report whether a library document exists and is a PDF now.

    Runs :func:`document_problem` off the event loop. A document the server
    cannot reach counts as absent, as it does when the ``.bib`` is loaded.

    Args:
        path: The entry's resolved document path, or ``None`` when the entry
            names no file.

    Returns:
        ``(file_exists, is_pdf)``; both false when *path* is ``None``.
    """
    if path is None:
        return False, False
    return _STATE_BY_PROBLEM[await asyncio.to_thread(document_problem, path)]


def is_preview(entry: LibraryEntry) -> bool:
    """Say whether *entry* holds only a preview of its document.

    An entry is a preview when one of its keywords is ``preview``, in any
    letter case; a keyword that merely contains the word does not count.

    Args:
        entry: The library entry.

    Returns:
        Whether the entry is marked as a preview.
    """
    return any(k.casefold() == _PREVIEW_KEYWORD for k in entry.keywords)


@dataclass(frozen=True)
class StandardHolding:
    """The library entry a standard record matched, and its document now.

    Attributes:
        entry: The matched entry.
        problem: :func:`document_problem`'s answer for its document, checked
            when the holding was made; ``"missing"`` when the entry names no
            file.
    """

    entry: LibraryEntry
    problem: str | None

    @property
    def convertible(self) -> bool:
        """Whether the document can be converted as the standard's full text.

        A preview never can. Otherwise the document must have been a PDF
        when the ``.bib`` was read and be a readable PDF now, the test the
        fetch tools apply before they serve a library copy.
        """
        return not is_preview(self.entry) and self.entry.is_pdf and not self.problem

    def marker(self) -> dict[str, Any]:
        """Return the ``library`` object a standard record carries.

        Returns:
            ``citekey`` and ``file_exists``, as paper and book records carry
            them, plus ``preview: true`` for a preview.
        """
        marker: dict[str, Any] = {
            "citekey": self.entry.citekey,
            "file_exists": _STATE_BY_PROBLEM[self.problem][0],
        }
        if is_preview(self.entry):
            marker["preview"] = True
        return marker

    def copy(self) -> LibraryCopy | None:
        """Return the copy to convert, logging a document that has gone bad.

        A non-preview entry whose document was a PDF when the ``.bib`` was
        read but is not usable now is logged as ``library_copy_unusable``,
        as the fetch tools log it; the caller carries on without it.

        Returns:
            The copy when :attr:`convertible`; ``None`` otherwise.
        """
        if self.convertible and self.entry.file_path is not None:
            return LibraryCopy(self.entry, self.entry.file_path)
        if self.problem and self.entry.is_pdf and not is_preview(self.entry):
            _log_unusable(self.entry, self.problem)
        return None


class LibraryCopies:
    """One tool call's view of the personal library's documents.

    Built with :meth:`open`; without a library every lookup finds nothing.
    """

    def __init__(self, index: LibraryIndex | None) -> None:
        """Bind the view to one snapshot.

        Args:
            index: The library snapshot, or ``None`` when there is no library.
        """
        self._index = index
        self._usable: dict[str, bool] = {}

    @classmethod
    async def open(cls, library: PersonalLibrary | None) -> LibraryCopies:
        """Take one snapshot of *library*, reading the ``.bib`` if it changed.

        Args:
            library: The service's personal library, or ``None``.

        Returns:
            The view; an empty one when *library* is ``None``.
        """
        if library is None:
            return cls(None)
        return cls(await asyncio.to_thread(library.index))

    def entry_at(self, path: Path) -> LibraryEntry | None:
        """Return the entry whose document is *path*.

        Args:
            path: A resolved, absolute path, compared with each entry's
                resolved ``file_path``.

        Returns:
            The first entry in file order naming that document; ``None``
            when no entry does or there is no library.
        """
        if self._index is None:
            return None
        return next((e for e in self._index if e.file_path == path), None)

    async def find(self, identifiers: Iterable[str]) -> LibraryCopy | None:
        """Return the first entry matching *identifiers* whose PDF is usable now.

        Each identifier is looked up as a DOI and as an arXiv identifier, in
        any form the library's lookups normalise (``DOI:`` or ``doi:``
        prefix, ``https://doi.org/`` URL, ``ARXIV:`` prefix, a bare arXiv
        identifier with or without its version). A DataCite arXiv DOI
        (``10.48550/arXiv.<id>``) also matches an entry known only by its
        ``eprint``.

        Args:
            identifiers: Candidate identifiers, most specific first.

        Returns:
            The first usable copy; ``None`` when no matched entry's document
            can be served.
        """
        for entry in self._matches(identifiers):
            if entry.file_path is not None and await self._is_usable(entry):
                return LibraryCopy(entry, entry.file_path)
        return None

    def paper_entry(self, record: Mapping[str, Any]) -> LibraryEntry | None:
        """Return the entry a paper record names by its DOI or arXiv identifier.

        Only the record's own identifiers count, ``externalIds.DOI`` then
        ``externalIds.ArXiv``, so a record fetched without ``externalIds``
        matches nothing.

        Args:
            record: A Semantic Scholar paper record, or one mapped onto its
                shape.

        Returns:
            The first matching entry; ``None`` when none matches or there is
            no library.
        """
        ids = record.get("externalIds")
        if not isinstance(ids, dict):
            return None
        keys = [ids.get("DOI"), ids.get("ArXiv")]
        return next(self._matches(k for k in keys if isinstance(k, str) and k), None)

    def book_entry(self, record: Mapping[str, Any]) -> LibraryEntry | None:
        """Return the entry a book record names by its ISBN.

        ``isbn_13`` is tried, then ``isbn_10``; the library's lookup
        normalises both, so an entry's ISBN-10 matches the record's ISBN-13.

        Args:
            record: A book record.

        Returns:
            The first matching entry; ``None`` when none matches or there is
            no library.
        """
        if self._index is None:
            return None
        for key in ("isbn_13", "isbn_10"):
            isbn = record.get(key)
            if isinstance(isbn, str) and (entry := self._index.find_by_isbn(isbn)):
                return entry
        return None

    def entry_for(
        self, kind: RecordKind, record: Mapping[str, Any]
    ) -> LibraryEntry | None:
        """Return the entry a paper or book record names.

        Args:
            kind: ``"paper"`` for :meth:`paper_entry`, ``"book"`` for
                :meth:`book_entry`.
            record: The record.

        Returns:
            The matching entry, or ``None``.
        """
        return self.paper_entry(record) if kind == "paper" else self.book_entry(record)

    def standard_entry(self, identifier: str) -> LibraryEntry | None:
        """Return the entry whose ``number`` names the standard *identifier*.

        Both the record's identifier and each entry's ``number`` go through
        the standards client's identifier normalisation, and an entry whose
        ``number`` it does not recognise as a standard (an issue number, a
        report number) never matches. The normalisation drops what follows
        an edition, such as an amendment, a corrigendum or a version, so a
        side that loses such a tail matches only an identifier written the
        same way, up to spaces and letter case: a base edition's copy never
        stands in for its amendment, nor the other way round.

        Of several matching entries, the first non-preview entry in file
        order wins, then the first preview.

        Args:
            identifier: The standard record's identifier.

        Returns:
            The entry, or ``None`` when none matches, the identifier is not
            one the normalisation recognises, or there is no library.
        """
        if self._index is None:
            return None
        resolved = resolve_identifier_local(identifier)
        if resolved is None:
            return None
        matches = [
            entry
            for entry in self._index.find_by_number(identifier)
            if entry.number and _names_standard(entry.number, identifier, resolved[0])
        ]
        # min keeps the first of equal keys, so file order breaks the tie.
        return min(matches, key=is_preview, default=None)

    async def standard_holding(
        self, record: Mapping[str, Any]
    ) -> StandardHolding | None:
        """Return the entry a standard record matches, its document checked now.

        Args:
            record: A standard record, matched by its ``identifier``.

        Returns:
            The holding, or ``None`` when no entry matches.
        """
        identifier = record.get("identifier")
        if not isinstance(identifier, str):
            return None
        entry = self.standard_entry(identifier)
        if entry is None:
            return None
        if entry.file_path is None:
            return StandardHolding(entry, "missing")
        problem = await asyncio.to_thread(document_problem, entry.file_path)
        return StandardHolding(entry, problem)

    async def holdings(
        self, entries: Iterable[LibraryEntry | None]
    ) -> list[dict[str, Any] | None]:
        """Describe the library's copy for each matched entry, as it is now.

        Each distinct entry's document is checked once, and the checks run
        concurrently, so a batch of records costs one probe per document.

        Args:
            entries: One matched entry, or ``None``, per record.

        Returns:
            Per input, ``None`` for ``None``, else the ``library`` object:
            ``citekey`` and ``file_exists``.
        """
        matched = list(entries)
        distinct = {e.citekey: e for e in matched if e is not None}
        states = await asyncio.gather(
            *(document_state(e.file_path) for e in distinct.values())
        )
        # The marker reports existence only, as #355's decisions settle.
        by_citekey = {
            citekey: exists
            for citekey, (exists, _) in zip(distinct, states, strict=True)
        }
        return [
            None
            if entry is None
            else {"citekey": entry.citekey, "file_exists": by_citekey[entry.citekey]}
            for entry in matched
        ]

    def _matches(self, identifiers: Iterable[str]) -> Iterator[LibraryEntry]:
        """Yield the entries *identifiers* name, in order."""
        if self._index is None:
            return
        for identifier in identifiers:
            arxiv_id = arxiv_id_from_doi(identifier) or identifier
            for entry in (
                self._index.find_by_doi(identifier),
                self._index.find_by_arxiv(arxiv_id),
            ):
                if entry is not None:
                    yield entry

    async def _is_usable(self, entry: LibraryEntry) -> bool:
        """Check *entry*'s document once per call, logging one that has gone.

        The document is judged as it is now, so one added, or replaced with a
        PDF, since the ``.bib`` was read is served. An entry whose document
        was absent or not a PDF when the ``.bib`` was read was reported then,
        so if it is still unusable it is passed over quietly.
        """
        if entry.citekey not in self._usable:
            self._usable[entry.citekey] = await self._check(entry)
        return self._usable[entry.citekey]

    @staticmethod
    async def _check(entry: LibraryEntry) -> bool:
        """Check *entry*'s document on disk now."""
        if entry.file_path is None:
            return False
        problem = await asyncio.to_thread(document_problem, entry.file_path)
        if problem is None:
            return True
        if not entry.is_pdf:
            # The load reported this document already; it is still unusable.
            return False
        _log_unusable(entry, problem)
        return False


def _log_unusable(entry: LibraryEntry, problem: str) -> None:
    """Log a library document that was a PDF at load and is not usable now."""
    logger.warning(
        "library_copy_unusable citekey=%s path=%s reason=%s",
        entry.citekey,
        entry.file_path,
        problem,
    )


def _compact(text: str) -> str:
    """Return *text* without whitespace, case-folded, for comparison."""
    return _WHITESPACE.sub("", text).casefold()


def _drops_a_tail(raw: str, canonical: str) -> bool:
    """Say whether normalising *raw* to *canonical* dropped text after it.

    The normalisation finds the identifier anywhere in the text and keeps
    nothing after its edition, so ``IEC 1:2006/AMD1:2015`` becomes
    ``IEC 1:2006``. Text before it (a national prefix) and spellings the
    normalisation rewrites (``IEEE Std``) are not a dropped tail.
    """
    whole, kept = _compact(raw), _compact(canonical)
    at = whole.find(kept)
    return at >= 0 and at + len(kept) < len(whole)


def _names_standard(number: str, identifier: str, canonical: str) -> bool:
    """Say whether an entry's ``number`` names the standard *identifier*.

    Args:
        number: The entry's ``number`` field, already found under the same
            normalised key as *identifier*.
        identifier: The standard record's identifier.
        canonical: *identifier*'s normalised form.

    Returns:
        Whether the entry attaches to the record.
    """
    resolved = resolve_identifier_local(number)
    if resolved is None:
        return False
    if _compact(number) == _compact(identifier):
        return True
    return not (
        _drops_a_tail(number, resolved[0]) or _drops_a_tail(identifier, canonical)
    )


async def mark_record(
    library: PersonalLibrary | None, record: dict[str, Any], kind: RecordKind
) -> dict[str, Any]:
    """Return *record* with a ``library`` object when the library holds it.

    A read-time annotation: *record* is never changed, so a cached record
    stays as it was.

    Args:
        library: The service's personal library, or ``None``.
        record: A paper or book record, as a tool returns it.
        kind: ``"paper"`` to match by DOI and arXiv identifier, ``"book"``
            to match by ISBN.

    Returns:
        *record* itself when no entry matches; otherwise a copy carrying
        ``library``.
    """
    copies = await LibraryCopies.open(library)
    (holding,) = await copies.holdings([copies.entry_for(kind, record)])
    return record if holding is None else {**record, "library": holding}


def entry_fields(entry: LibraryEntry) -> dict[str, Any]:
    """Return an entry's bibliographic fields for a tool result.

    Args:
        entry: The library entry.

    Returns:
        The citekey and entry type, with the title, authors, year, DOI,
        arXiv id, ISBN, number and URL where the entry has them; empty
        fields are left out, and keywords are never included.
    """
    fields: dict[str, Any] = {
        "citekey": entry.citekey,
        "entry_type": entry.entry_type,
        "title": entry.title,
        "authors": list(entry.authors),
        "year": entry.year,
        "doi": entry.doi,
        "arxiv_id": entry.arxiv_id,
        "isbn": entry.isbn,
        "number": entry.number,
        "url": entry.url,
    }
    return {key: value for key, value in fields.items() if value}


def markdown_stem(citekey: str, path: Path) -> str:
    """Return the Markdown cache file stem for a library entry's document.

    The name carries the document's identity: the entry's citekey, unique
    within the library, and a digest of the citekey as written, the
    document's path and its size and modification time when the name is
    made. So two entries that share a file name, or one document listed
    under two citekeys, never share a conversion, and a document replaced or
    edited under the same citekey gets a new name and is converted again,
    while every tool that converts an unchanged document finds the same
    name. The citekey is made safe for a file name; the digest keeps two
    citekeys that differ only in unsafe characters or letter case apart, on
    case-insensitive file systems too. The ``library_`` prefix keeps the
    name apart from the paper ids downloads are named for.

    The document is statted, so async callers run this through
    :func:`asyncio.to_thread`. A document that cannot be statted gets a
    name of its own; converting it then fails as it would have anyway.

    Args:
        citekey: The entry's citekey, as written.
        path: The entry's document, its resolved ``file_path``.

    Returns:
        ``library_<safe citekey>_<digest>``.
    """
    try:
        stat = path.stat()
        version = f"{stat.st_size}:{stat.st_mtime_ns}"
    except OSError:
        version = "unavailable"
    identity = "\0".join((citekey, str(path), version))
    safe = _UNSAFE_IN_NAME.sub("_", citekey)[:64]
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return f"library_{safe}_{digest}"
