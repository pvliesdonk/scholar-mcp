"""The operator's library copy of a paper, as one tool call sees it.

A tool call that may serve a document from the personal library takes one
:class:`LibraryCopies`: one snapshot of the library, so every lookup in the
call agrees, and each matched document checked on disk once. The snapshot
records whether a document existed and was a PDF when the ``.bib`` was read;
the document may have gone since, so it is checked again before it is
served. The design record is ``docs/design/personal-library.md``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ._library import has_pdf_marker

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from pathlib import Path

    from ._library import LibraryEntry, LibraryIndex, PersonalLibrary

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LibraryCopy:
    """A library entry whose document was found to be a usable PDF.

    Attributes:
        entry: The library entry.
        path: Its document, the operator's file, served in place.
    """

    entry: LibraryEntry
    path: Path


def _document_problem(path: Path) -> str | None:
    """Say why a library document cannot be served now, if it cannot.

    Args:
        path: The document's resolved path.

    Returns:
        ``"missing"``, ``"not_pdf"`` or ``"unreadable"``; ``None`` when the
        document is a readable PDF.
    """
    try:
        if not path.is_file():
            return "missing"
        if not has_pdf_marker(path):
            return "not_pdf"
    except OSError:
        return "unreadable"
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

    async def find(self, identifiers: Iterable[str]) -> LibraryCopy | None:
        """Return the first entry matching *identifiers* whose PDF is usable now.

        Each identifier is looked up as a DOI and as an arXiv identifier, in
        any form the library's lookups normalise (``DOI:`` or ``doi:``
        prefix, ``https://doi.org/`` URL, ``ARXIV:`` prefix, a bare arXiv
        identifier with or without its version).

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

    def _matches(self, identifiers: Iterable[str]) -> Iterator[LibraryEntry]:
        """Yield the entries *identifiers* name, in order."""
        if self._index is None:
            return
        for identifier in identifiers:
            for entry in (
                self._index.find_by_doi(identifier),
                self._index.find_by_arxiv(identifier),
            ):
                if entry is not None:
                    yield entry

    async def _is_usable(self, entry: LibraryEntry) -> bool:
        """Check *entry*'s document once per call, logging one that has gone.

        An entry whose document was absent or not a PDF when the ``.bib`` was
        read was reported then, so it is passed over quietly.
        """
        if entry.citekey not in self._usable:
            self._usable[entry.citekey] = await self._check(entry)
        return self._usable[entry.citekey]

    @staticmethod
    async def _check(entry: LibraryEntry) -> bool:
        """Check *entry*'s document on disk now."""
        if entry.file_path is None or not entry.is_pdf:
            return False
        problem = await asyncio.to_thread(_document_problem, entry.file_path)
        if problem is None:
            return True
        logger.warning(
            "library_copy_unusable citekey=%s path=%s reason=%s",
            entry.citekey,
            entry.file_path,
            problem,
        )
        return False


def entry_fields(entry: LibraryEntry) -> dict[str, Any]:
    """Return an entry's bibliographic fields for a tool result.

    Args:
        entry: The library entry.

    Returns:
        The citekey, entry type and every bibliographic field the entry
        carries; empty fields are left out.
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
