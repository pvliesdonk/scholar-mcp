"""SQLite-backed cache for Scholar MCP Server."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiosqlite

# The record types stay runtime imports: get_type_hints() reads them. Ruff no
# longer flags them (TC001) since the block also imports a function.
from ._record_types import (
    BookRecord,
    PaperRecord,
    PatentRecord,
    StandardRecord,
    standard_in_current_shape,
)
from ._standards_ranking import rank_standards

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

logger = logging.getLogger(__name__)


def isbn10_to_isbn13(isbn10: str) -> str:
    """Convert an ISBN-10 to ISBN-13.

    ISBN-10 always maps to the 978 EAN prefix. The 979 prefix only
    exists as native ISBN-13 (no ISBN-10 equivalent).

    Args:
        isbn10: 10-digit ISBN string (digits only, no hyphens).

    Returns:
        13-digit ISBN string.
    """
    stem = "978" + isbn10[:9]
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(stem))
    check = (10 - total % 10) % 10
    return stem + str(check)


def checked_isbn13(raw: str) -> str | None:
    """Return *raw* as an ISBN-13 when its check digit is valid.

    Unlike :func:`normalize_isbn`, a string of the right length is not enough:
    the check digit must match, so a 10- or 13-digit number that merely
    follows the word "ISBN" in free text is rejected.

    Args:
        raw: ISBN-10 or ISBN-13, optionally with hyphens or spaces.

    Returns:
        The ISBN-13 digits, or ``None`` when *raw* is not a valid ISBN.
    """
    cleaned = raw.replace("-", "").replace(" ", "").upper()
    if len(cleaned) == 13 and cleaned.isdigit():
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(cleaned))
        return cleaned if total % 10 == 0 else None
    if len(cleaned) == 10 and cleaned[:9].isdigit() and cleaned[9] in "0123456789X":
        digits = [10 if c == "X" else int(c) for c in cleaned]
        total = sum(d * (10 - i) for i, d in enumerate(digits))
        return isbn10_to_isbn13(cleaned) if total % 11 == 0 else None
    return None


def normalize_isbn(isbn: str) -> str:
    """Normalize ISBN to 13-digit form with no hyphens.

    Args:
        isbn: ISBN-10 or ISBN-13, optionally with hyphens.

    Returns:
        ISBN-13 string, or original string if not a valid ISBN.
    """
    cleaned = isbn.replace("-", "").replace(" ", "")
    if len(cleaned) == 13 and cleaned.isdigit():
        return cleaned
    if (
        len(cleaned) == 10
        and cleaned[:9].isdigit()
        and (cleaned[9].isdigit() or cleaned[9].upper() == "X")
    ):
        return isbn10_to_isbn13(cleaned)
    return isbn


# TTLs in seconds
# How long a write waits for another process's write (a running
# sync-standards) before it fails (#692). A sync commits in batches well under
# this.
_BUSY_TIMEOUT_S = 30.0
_PAPER_TTL = 30 * 86400  # 30 days
_CITATION_TTL = 7 * 86400  # 7 days
_REFERENCE_TTL = 7 * 86400  # 7 days
_AUTHOR_TTL = 30 * 86400  # 30 days
_OPENALEX_TTL = 30 * 86400  # 30 days
_S2_AUGMENT_TTL = 30 * 86400  # 30 days, as for the S2 record it stands in for
_S2_AUGMENT_ABSENT_TTL = 7 * 86400  # 7 days: S2 may index the paper soon
_PATENT_TTL = 90 * 86400  # 90 days
_PATENT_CLAIMS_TTL = 180 * 86400  # 180 days
_PATENT_DESC_TTL = 180 * 86400  # 180 days
_PATENT_FAMILY_TTL = 90 * 86400  # 90 days
_PATENT_LEGAL_TTL = 7 * 86400  # 7 days
_PATENT_CITATIONS_TTL = 90 * 86400  # 90 days
_PATENT_SEARCH_TTL = 7 * 86400  # 7 days
_BOOK_ISBN_TTL = 30 * 86400  # 30 days
_BOOK_WORK_TTL = 30 * 86400  # 30 days
_BOOK_SEARCH_TTL = 7 * 86400  # 7 days
_BOOK_SUBJECT_TTL = 7 * 86400  # 7 days

_CROSSREF_TTL = 30 * 86400  # 30 days
_GOOGLE_BOOKS_TTL = 30 * 86400  # 30 days

_STANDARD_TTL = 90 * 86400  # 90 days — standards rarely change
_STANDARD_ALIAS_TTL = 90 * 86400  # 90 days
_STANDARD_SEARCH_TTL = 30 * 86400  # 30 days — standards are effectively append-only
# Synced matches read per search before ranking (#487). A short query matches
# tens of thousands of synced rows; SQL orders them by the coarse ranking keys
# so the candidates kept are the ones the exact ranking would put first.
_SYNCED_SEARCH_CANDIDATES = 500
# A synced row's identifier and title with en and em dashes read as "-", so a
# word copied from one title matches a sibling written with the other (#820).
_FOLDED_IDENTIFIER = "replace(replace(identifier, '\u2013', '-'), '\u2014', '-')"
_FOLDED_TITLE = (
    "replace(replace(json_extract(data, '$.title'), '\u2013', '-'), '\u2014', '-')"
)
# Every query word must occur in the identifier or the title, in any order.
_SYNCED_SEARCH_WORD = (
    f"({_FOLDED_IDENTIFIER} LIKE ? ESCAPE '\\' OR {_FOLDED_TITLE} LIKE ? ESCAPE '\\')"
)
_SYNCED_SEARCH_SQL = (
    "SELECT data FROM standards WHERE synced_at IS NOT NULL"
    " AND (? IS NULL OR source = ?)"
    " AND {words}"
    " ORDER BY identifier = ? COLLATE NOCASE DESC,"
    f" {_FOLDED_IDENTIFIER} LIKE ? ESCAPE '\\' DESC,"
    " CASE json_extract(data, '$.status')"
    " WHEN 'published' THEN 0 WHEN 'superseded' THEN 2"
    " WHEN 'withdrawn' THEN 3 ELSE 1 END,"
    " json_extract(data, '$.published_date') DESC"
    " LIMIT ?"
)
_DASHES = str.maketrans({"\u2013": "-", "\u2014": "-"})


def _like_pattern(text: str) -> str:
    """Return a LIKE pattern matching *text* anywhere, wildcards escaped.

    Args:
        text: The literal text.

    Returns:
        ``%text%`` with ``\\``, ``%`` and ``_`` escaped.
    """
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _synced_search_words(query: str) -> list[str]:
    """Split a standards query into the words a synced row must contain.

    Words are separated by whitespace; en and em dashes read as ``-``, and
    a word with no letter or digit (a lone dash) is dropped.

    Args:
        query: The caller's query.

    Returns:
        The words, in query order; empty when the query has none.
    """
    words = query.translate(_DASHES).split()
    return [word for word in words if any(ch.isalnum() for ch in word)]


# Emptying the standards search cache: a repair registers it whenever cached
# results no longer match what a fresh search would return.
_CLEAR_STANDARDS_SEARCH = "DELETE FROM standards_search"
_STANDARD_INDEX_TTL = 30 * 86400  # 30 days — re-scrape monthly

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO schema_version VALUES (2);

CREATE TABLE IF NOT EXISTS repairs (
    name       TEXT PRIMARY KEY,
    applied_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS papers (
    paper_id  TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_papers_cached_at ON papers (cached_at);

CREATE TABLE IF NOT EXISTS citations (
    paper_id   TEXT PRIMARY KEY,
    citing_ids TEXT NOT NULL,
    cached_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_citations_cached_at ON citations (cached_at);

CREATE TABLE IF NOT EXISTS refs (
    paper_id       TEXT PRIMARY KEY,
    referenced_ids TEXT NOT NULL,
    cached_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_refs_cached_at ON refs (cached_at);

CREATE TABLE IF NOT EXISTS authors (
    author_id TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_authors_cached_at ON authors (cached_at);

CREATE TABLE IF NOT EXISTS openalex (
    doi       TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_openalex_cached_at ON openalex (cached_at);

CREATE TABLE IF NOT EXISTS s2_augment (
    doi       TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_s2_augment_cached_at ON s2_augment (cached_at);

CREATE TABLE IF NOT EXISTS id_aliases (
    raw_id      TEXT PRIMARY KEY,
    s2_paper_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patents (
    patent_id TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patents_cached ON patents(cached_at);

CREATE TABLE IF NOT EXISTS patent_claims (
    patent_id TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patent_claims_cached ON patent_claims(cached_at);

CREATE TABLE IF NOT EXISTS patent_descriptions (
    patent_id TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patent_desc_cached ON patent_descriptions(cached_at);

CREATE TABLE IF NOT EXISTS patent_families (
    patent_id TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patent_families_cached ON patent_families(cached_at);

CREATE TABLE IF NOT EXISTS patent_legal (
    patent_id TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patent_legal_cached ON patent_legal(cached_at);

CREATE TABLE IF NOT EXISTS patent_citations (
    patent_id TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patent_citations_cached ON patent_citations(cached_at);

CREATE TABLE IF NOT EXISTS patent_search (
    query_hash TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    cached_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_patent_search_cached ON patent_search(cached_at);

CREATE TABLE IF NOT EXISTS books_isbn (
    isbn      TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_books_isbn_cached ON books_isbn(cached_at);

CREATE TABLE IF NOT EXISTS books_openlibrary (
    work_id   TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_books_ol_cached ON books_openlibrary(cached_at);

CREATE TABLE IF NOT EXISTS books_search (
    query_hash TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    cached_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_books_search_cached ON books_search(cached_at);

CREATE TABLE IF NOT EXISTS books_subject (
    query_hash TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    cached_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_books_subject_cached ON books_subject(cached_at);

CREATE TABLE IF NOT EXISTS crossref (
    doi       TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_crossref_cached ON crossref(cached_at);

CREATE TABLE IF NOT EXISTS google_books (
    isbn      TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_google_books_cached ON google_books(cached_at);

CREATE TABLE IF NOT EXISTS standards (
    identifier TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    cached_at  REAL NOT NULL,
    source     TEXT,
    synced_at  REAL
);
CREATE INDEX IF NOT EXISTS idx_standards_cached ON standards(cached_at);
-- idx_standards_source is created by _apply_migrations so v1 DBs (which
-- lack the source column until ALTER TABLE runs) don't break on open.

-- Converted full text, keyed by the URL it was converted from. Kept out of
-- the standards row so a metadata read never carries a document (#479), and
-- keyed by URL because CC records share one PDF across several identifiers.
CREATE TABLE IF NOT EXISTS standard_full_text (
    url        TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    cached_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_standard_full_text_cached ON standard_full_text(cached_at);

CREATE TABLE IF NOT EXISTS standards_aliases (
    raw_id     TEXT PRIMARY KEY,
    canonical  TEXT NOT NULL,
    cached_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_standards_aliases_cached ON standards_aliases(cached_at);
-- delete_synced_standards drops the aliases naming each deleted row (#641).
CREATE INDEX IF NOT EXISTS idx_standards_aliases_canonical ON standards_aliases(canonical);

CREATE TABLE IF NOT EXISTS standards_search (
    query_hash TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    cached_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_standards_search_cached ON standards_search(cached_at);

CREATE TABLE IF NOT EXISTS standards_index (
    body      TEXT PRIMARY KEY,
    data      TEXT NOT NULL,
    cached_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_standards_index_cached ON standards_index(cached_at);

CREATE TABLE IF NOT EXISTS standards_sync_runs (
    body          TEXT PRIMARY KEY,
    upstream_ref  TEXT,
    added         INTEGER NOT NULL,
    updated       INTEGER NOT NULL,
    unchanged     INTEGER NOT NULL,
    withdrawn     INTEGER NOT NULL,
    removed       INTEGER NOT NULL DEFAULT 0,
    errors        TEXT NOT NULL,
    started_at    REAL NOT NULL,
    finished_at   REAL NOT NULL
);
"""

# One-shot repairs of rows a fix invalidates, keyed by a stable name.
#
# A bug that cached wrong data is only half fixed by correcting the code: the
# rows already written keep being served until their TTL expires, and
# ``scholar-mcp cache clear`` has no per-table selectivity, so the alternative
# is telling an operator to discard the whole cache. A fix that leaves such
# rows behind registers a DELETE here; it runs once per database and is then
# recorded, so a row cached afterwards is never touched again.
#
# Empty is a valid state. A repair belongs in the same release as the fix
# whose output it corrects — dropping rows while the old code still runs
# just re-caches the same wrong data.
_REPAIRS: dict[str, str] = {
    # #399: the biblio parser read `abstract` from the wrong element, so every
    # patent cached before that fix holds `abstract: ""`. Rows that legitimately
    # have no abstract (a B1 publication carries none) are re-fetched and
    # re-cached identically, so dropping them costs one request and no accuracy.
    # `json_extract` needs SQLite's JSON1, built in since 3.38.
    "399_empty_patent_abstract": (
        "DELETE FROM patents WHERE json_extract(data, '$.abstract') = ''"
    ),
    # #483: applicants and inventors were cached as one flat list holding
    # every OPS name format, so each party appeared twice. The new shape is
    # an object per group; every row still holding a list predates the fix.
    "483_patent_parties_as_flat_lists": (
        "DELETE FROM patents "
        "WHERE json_type(data, '$.applicants') = 'array' "
        "OR json_type(data, '$.inventors') = 'array'"
    ),
    # #405: legal events were cached without the state each one concerns. No
    # predicate narrows this -- every cached row predates the new field.
    "405_legal_events_without_country": "DELETE FROM patent_legal",
    # #403: a failed author lookup was cached as "no authors" and served for the
    # 30-day TTL. Records that genuinely have no authors match too and are
    # re-fetched once, which is the same trade as the empty-abstract repair.
    "403_book_isbn_empty_authors": (
        "DELETE FROM books_isbn "
        "WHERE json_array_length(json_extract(data, '$.authors')) = 0"
    ),
    "403_book_work_empty_authors": (
        "DELETE FROM books_openlibrary "
        "WHERE json_array_length(json_extract(data, '$.authors')) = 0"
    ),
    # #400: the NIST fetcher matched on substrings, so a request was answered
    # with whichever catalogue entry happened to share a prefix with it and
    # that wrong record was cached under the identifier asked for. Such a row
    # gives itself away: the record names a different publication than the key
    # it sits under. Scoped to NIST bodies deliberately -- other fetchers
    # legitimately return a record whose identifier is spelled unlike the
    # canonical key (an ISO record answers "ISO/IEC 27001" as
    # "ISO/IEC 27001:2022"), and those rows are correct.
    "400_nist_standard_under_foreign_identity": (
        "DELETE FROM standards "
        "WHERE json_extract(data, '$.body') = 'NIST' "
        "AND json_extract(data, '$.identifier') != identifier"
    ),
    # #444: patent-number normalisation preserved a lowercase kind code. Every
    # section cache therefore could hold the same publication under both
    # ``EP.3491801.B1`` and ``EP.3491801.b1``. The corrected normaliser only
    # reads the uppercase key, so discard lowercase-kind rows for one refetch.
    "444_patent_biblio_lowercase_kind": (
        "DELETE FROM patents WHERE patent_id GLOB '*.[a-z]*'"
    ),
    "444_patent_claims_lowercase_kind": (
        "DELETE FROM patent_claims WHERE patent_id GLOB '*.[a-z]*'"
    ),
    "444_patent_descriptions_lowercase_kind": (
        "DELETE FROM patent_descriptions WHERE patent_id GLOB '*.[a-z]*'"
    ),
    "444_patent_families_lowercase_kind": (
        "DELETE FROM patent_families WHERE patent_id GLOB '*.[a-z]*'"
    ),
    "444_patent_legal_lowercase_kind": (
        "DELETE FROM patent_legal WHERE patent_id GLOB '*.[a-z]*'"
    ),
    "444_patent_citations_lowercase_kind": (
        "DELETE FROM patent_citations WHERE patent_id GLOB '*.[a-z]*'"
    ),
    # #479: converted text was written back into the standards row, where
    # every metadata read then returned it. The three steps run in this order
    # on one open. First the text moves to its own table, so no conversion is
    # thrown away.
    "479_move_standard_full_text": (
        "INSERT OR IGNORE INTO standard_full_text (url, data, cached_at) "
        "SELECT json_extract(data, '$.full_text_url'), "
        "json_extract(data, '$.full_text'), cached_at FROM standards "
        "WHERE json_extract(data, '$.full_text') IS NOT NULL "
        "AND json_extract(data, '$.full_text_url') IS NOT NULL"
    ),
    # The write-back also used set_standard's defaults, which unsynced the
    # row. Only sync ever writes a CC record (_CCFetcher reads the cache), so
    # a CC row without synced_at can only be one that write-back unsynced.
    "479_resync_cc_rows": (
        "UPDATE standards SET source = 'CC', synced_at = cached_at "
        "WHERE synced_at IS NULL AND json_extract(data, '$.body') = 'CC'"
    ),
    "479_strip_standard_full_text": (
        "UPDATE standards SET data = json_remove(data, '$.full_text') "
        "WHERE json_extract(data, '$.full_text') IS NOT NULL"
    ),
    # #480: Relaton records took their title from the first entry of the
    # title list, the series-wide title-intro, so ISO/IEC 27001 and 27002
    # shared one title. Synced rows are rewritten by the next sync-standards
    # run; clearing the stored commit makes that run reparse even when the
    # upstream repository has not moved since.
    "480_resync_relaton_bodies": (
        "UPDATE standards_sync_runs SET upstream_ref = NULL "
        "WHERE body IN ('ISO', 'IEC', 'IEEE')"
    ),
    # Live-fetched Relaton rows carry the same short title and no sync
    # rewrites them, so they go for one refetch each. Synced rows stay until
    # the resync replaces them.
    "480_live_relaton_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') IN "
        "('ISO', 'IEC', 'IEEE', 'ISO/IEC', 'IEC/IEEE', 'ISO/IEC/IEEE')"
    ),
    # Cached search results hold the short titles too, and nothing in a
    # cached list says which body each record came from.
    "480_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #496: resolve_standard_identifier rewrote a synced row as a live one.
    # The same statement as 479_resync_cc_rows, registered again because a
    # database that already ran that repair can have been unsynced since.
    # Relaton rows need nothing here: the next sync rewrites them as synced,
    # while CC's Protection Profile phase skips an unchanged upstream file.
    "496_resync_cc_rows": (
        "UPDATE standards SET source = 'CC', synced_at = cached_at "
        "WHERE synced_at IS NULL AND json_extract(data, '$.body') = 'CC'"
    ),
    # #641: Relaton records came from each repository's main branch, which
    # stopped receiving data. Synced rows stay until the next sync-standards
    # run rewrites them from v2 and deletes the identifiers v2 no longer
    # lists, so search keeps working meanwhile. Live-fetched rows carry the
    # main data and no sync touches them, so they go for one refetch each.
    "641_live_relaton_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') IN "
        "('ISO', 'IEC', 'IEEE', 'ISO/IEC', 'IEC/IEEE', 'ISO/IEC/IEEE')"
    ),
    "641_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #639: NIST records were built from MODS alone, so every one read
    # "published" with no replacement, and a live row keeps that for 90 days.
    # NIST is never synced; every NIST row is live.
    "639_live_nist_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') = 'NIST'"
    ),
    "639_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #655: #637, #638 and #640 changed what the IETF, W3C and ETSI fetchers
    # store (status and superseded_by), and a live row keeps the old reading
    # for 90 days. None of the three is synced, so every such row is live.
    # Cached search results need no second pass: 639_standards_search_results
    # empties them on every database that predates these fixes.
    "655_live_ietf_w3c_etsi_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') IN ('IETF', 'W3C', 'ETSI')"
    ),
    # #644: the IEC sync now lists the editions that replaced a revised or
    # replaced edition. Clearing the stored commit makes the next
    # sync-standards run reparse the dump even when upstream has not moved.
    # A live IEC row reads one record and cannot follow the chain, so it has
    # nothing to gain from a refetch and stays.
    "644_resync_iec": (
        "UPDATE standards_sync_runs SET upstream_ref = NULL WHERE body = 'IEC'"
    ),
    # #487: search results are ranked now, current edition first. A cached
    # list keeps the old storage order, and can lack the current edition
    # altogether, for the 30 days it lives.
    "487_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #598: NIST SP records spell out a part, volume, version or edition now
    # ("NIST SP 800-57 Part 1 Rev. 5", formerly "NIST SP 800-57pt1 Rev. 5"),
    # so a live row or a cached search result can name a record that no
    # longer exists. The resolver also stopped cutting an edition off the
    # number ("800-63-3" became "800-63"), so an alias written by the old
    # resolver can point at a different publication.
    "598_live_nist_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') = 'NIST'"
    ),
    "598_nist_sp_aliases": (
        "DELETE FROM standards_aliases WHERE canonical LIKE 'NIST SP %'"
    ),
    "598_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #653, #671: the NIST catalogue gained the publications only CSRC lists
    # and five FIPS it skipped. A cached search lacks them. A lookup that
    # found nothing was never cached, so no standards row needs dropping.
    "653_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #674: another document whose identifier contains the query (ISO 29001
    # for "9001", a "-HBK" handbook) no longer outranks the standard's own
    # editions. A cached list keeps the old order for the 30 days it lives.
    "674_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #675: dump files holding C1 control characters failed to parse, so
    # their records were left out (22 ISO files at 9b9469f) and 11 IEC
    # project files gave no successor links. The run still stored the
    # commit, so an unchanged dump would be skipped; clearing it makes the
    # next sync-standards run reparse both.
    "675_resync_iso_iec": (
        "UPDATE standards_sync_runs SET upstream_ref = NULL "
        "WHERE body IN ('ISO', 'IEC')"
    ),
    # #701: the claims and description parsers looked for an element OPS never
    # sends, so every row cached before the fix holds "". A publication OPS
    # has no full text for answers 404 and is never cached, so an empty row
    # is always the bug's.
    "701_empty_patent_claims": "DELETE FROM patent_claims WHERE data = ''",
    "701_empty_patent_descriptions": "DELETE FROM patent_descriptions WHERE data = ''",
    # #44: claims and descriptions are cached as Markdown now. A release with
    # only the #701 fix cached them as plain text, which no predicate tells
    # apart from Markdown, so every row is fetched once more.
    "44_patent_claims_as_markdown": "DELETE FROM patent_claims",
    "44_patent_descriptions_as_markdown": "DELETE FROM patent_descriptions",
    # #727: a party OPS repeats in another spelling was kept twice. A list with
    # a repeat cannot be told from one without in SQL, so every biblio row is
    # fetched once more, as #405 did for legal events.
    "727_patent_parties_spelled_twice": "DELETE FROM patents",
    # #649: W3C records list the specifications they replaced now. W3C is
    # never synced, so every W3C row is live and goes for one refetch; a
    # cached search holds the same records with supersedes empty.
    "649_live_w3c_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') = 'W3C'"
    ),
    "649_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # #643: a joint publication reports its joint body (ISO/IEC 27001:2022 is
    # "ISO/IEC", not "ISO" or "IEC"). Clearing the stored commits makes the
    # next sync-standards run rewrite every record even when upstream has
    # not moved; that run also empties the cached searches. Live-fetched
    # rows carry the single body and no sync rewrites them, so they go for
    # one refetch each.
    "643_resync_relaton_bodies": (
        "UPDATE standards_sync_runs SET upstream_ref = NULL "
        "WHERE body IN ('ISO', 'IEC', 'IEEE')"
    ),
    "643_live_relaton_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') IN "
        "('ISO', 'IEC', 'IEEE', 'ISO/IEC', 'IEC/IEEE', 'ISO/IEC/IEEE', "
        "'ISO/IEEE')"
    ),
    # #651: an ETSI edition still on approval reported "published", and
    # get() could pick it over the published edition. ETSI is never synced,
    # so every ETSI row is live and goes for one refetch.
    "651_live_etsi_rows": (
        "DELETE FROM standards WHERE synced_at IS NULL "
        "AND json_extract(data, '$.body') = 'ETSI'"
    ),
    "651_standards_search_results": _CLEAR_STANDARDS_SEARCH,
    # A multi-word query matched the synced bodies as one substring; it now
    # matches each word, so a cached search returns fewer rows than a new one.
    "820_standards_search_results": _CLEAR_STANDARDS_SEARCH,
}


async def _apply_repairs(db: aiosqlite.Connection) -> None:
    """Run each registered repair this database has not seen yet.

    Args:
        db: Open connection, with the schema already applied.
    """
    async with db.execute("SELECT name FROM repairs") as cur:
        applied = {row[0] for row in await cur.fetchall()}
    for name, statement in _REPAIRS.items():
        if name in applied:
            continue
        cursor = await db.execute(statement)
        await db.execute(
            # OR IGNORE for the same reason as the schema_version line above:
            # two processes may open the cache at once (a server starting while
            # `scholar-mcp cache clear` runs), and a duplicate ledger row must
            # not raise out of open().
            "INSERT OR IGNORE INTO repairs (name, applied_at) VALUES (?, ?)",
            (name, time.time()),
        )
        logger.info("cache_repair_applied name=%s rows=%s", name, cursor.rowcount)


async def _apply_migrations(db: aiosqlite.Connection) -> None:
    """Bring an open database up to date: column migrations, then row repairs.

    Idempotent — safe to run on a fresh, an already-migrated or an
    already-repaired database, which is what makes it the hook ``open()``
    can call unconditionally.
    """
    async with db.execute("PRAGMA table_info(standards)") as cur:
        cols = {row[1] for row in await cur.fetchall()}
    if "source" not in cols:
        await db.execute("ALTER TABLE standards ADD COLUMN source TEXT")
    if "synced_at" not in cols:
        await db.execute("ALTER TABLE standards ADD COLUMN synced_at REAL")
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_standards_source ON standards(source)"
    )
    async with db.execute("PRAGMA table_info(standards_sync_runs)") as cur:
        run_cols = {row[1] for row in await cur.fetchall()}
    if "removed" not in run_cols:
        # The rows a sync deleted (#646); a run recorded before is read as 0.
        await db.execute(
            "ALTER TABLE standards_sync_runs "
            "ADD COLUMN removed INTEGER NOT NULL DEFAULT 0"
        )
    await db.execute("INSERT OR IGNORE INTO schema_version VALUES (2)")
    await _apply_repairs(db)
    await db.commit()


# The columns get_sync_run and list_sync_runs read, in this order.
_SYNC_RUN_KEYS = (
    "body",
    "upstream_ref",
    "added",
    "updated",
    "unchanged",
    "withdrawn",
    "removed",
    "errors",
    "started_at",
    "finished_at",
)
_SELECT_SYNC_RUNS = (
    "SELECT body, upstream_ref, added, updated, unchanged, withdrawn, removed, "
    "errors, started_at, finished_at FROM standards_sync_runs"
)


def _sync_run_dict(row: Sequence[Any]) -> dict[str, Any]:
    """Map a ``standards_sync_runs`` row read with ``_SELECT_SYNC_RUNS``.

    Args:
        row: The row, in ``_SYNC_RUN_KEYS`` order.

    Returns:
        The sync run, keyed by column name, with ``errors`` decoded.
    """
    run = dict(zip(_SYNC_RUN_KEYS, row, strict=True))
    run["errors"] = json.loads(run["errors"])
    return run


# Upsert for a standards row. A live write (synced_at NULL) never replaces a
# synced row: sync owns it, and a live copy would drop it from synced search
# and put it under the TTL (#496). A sync write replaces anything.
_WRITE_STANDARD = (
    "INSERT INTO standards (identifier, data, cached_at, source, synced_at) "
    "VALUES (?, ?, ?, ?, ?) "
    "ON CONFLICT(identifier) DO UPDATE SET data = excluded.data, "
    "cached_at = excluded.cached_at, source = excluded.source, "
    "synced_at = excluded.synced_at "
    "WHERE excluded.synced_at IS NOT NULL OR standards.synced_at IS NULL"
)

_TTL_TABLES = (
    "papers",
    "citations",
    "refs",
    "authors",
    "openalex",
    "s2_augment",
    "patents",
    "patent_claims",
    "patent_descriptions",
    "patent_families",
    "patent_legal",
    "patent_citations",
    "patent_search",
    "books_isbn",
    "books_openlibrary",
    "books_search",
    "books_subject",
    "crossref",
    "google_books",
    "standards",
    "standard_full_text",
    "standards_aliases",
    "standards_search",
    "standards_index",
)
# clear()'s statements, built once from the constant table names above; no
# name ever comes from a caller.
if not all(name.isidentifier() for name in _TTL_TABLES):  # pragma: no cover
    raise RuntimeError("_TTL_TABLES holds a name that is not an identifier")
_CLEAR_ALL = tuple(" ".join(("DELETE FROM", name)) for name in _TTL_TABLES)
_CLEAR_OLDER = tuple(
    " ".join(("DELETE FROM", name, "WHERE cached_at < ?")) for name in _TTL_TABLES
)


def _require_open(db: aiosqlite.Connection | None) -> aiosqlite.Connection:
    """Return *db* or raise RuntimeError if not open.

    Args:
        db: Database connection or None.

    Returns:
        The open database connection.

    Raises:
        RuntimeError: If *db* is None (cache not opened yet).
    """
    if db is None:
        raise RuntimeError("Cache not open — call await cache.open() first")
    return db


class ScholarCache:
    """Async SQLite cache with TTL-based expiry.

    Args:
        db_path: Path to the SQLite database file.
    """

    def __init__(
        self, db_path: Path, *, busy_timeout_s: float = _BUSY_TIMEOUT_S
    ) -> None:
        self._db_path = db_path
        self._busy_timeout_s = busy_timeout_s
        self._db: aiosqlite.Connection | None = None
        # One connection serves every coroutine, so a write unit (its
        # statements and the commit) must not interleave with another's:
        # a rollback would discard the other unit's pending writes (#692).
        self._write_lock = asyncio.Lock()

    async def open(self) -> None:
        """Open database connection and apply schema.

        The database is opened in WAL mode, so a reader never waits for a
        writer in another process, such as ``sync-standards`` running beside
        the server, and a writer waits up to ``busy_timeout_s`` for the other
        process's write to finish rather than failing at once (#692).
        """
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self._db_path, timeout=self._busy_timeout_s)
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.executescript(_SCHEMA)
        await _apply_migrations(self._db)
        await self._db.commit()
        logger.info("cache_opened path=%s", self._db_path)

    @asynccontextmanager
    async def _writing(self) -> AsyncIterator[aiosqlite.Connection]:
        """Run one write unit: commit when it succeeds, roll back when it fails.

        Without the rollback, a statement or commit that failed (``database
        is locked`` while another process writes) left its transaction open
        on this long-lived connection. That held the database's write lock
        until the process restarted, so every other writer failed (#692).

        Yields:
            The open connection.
        """
        db = _require_open(self._db)
        async with self._write_lock:
            try:
                yield db
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

    async def close(self) -> None:
        """Close database connection."""
        if self._db:
            await self._db.close()
            self._db = None

    # ------------------------------------------------------------------
    # Papers
    # ------------------------------------------------------------------

    async def get_paper(self, paper_id: str) -> PaperRecord | None:
        """Return cached paper data or None if missing/stale.

        Args:
            paper_id: S2 paper ID.

        Returns:
            Paper record or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM papers WHERE paper_id = ?", (paper_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        if time.time() - row[1] > _PAPER_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_paper(self, paper_id: str, data: PaperRecord) -> None:
        """Cache paper data.

        Args:
            paper_id: S2 paper ID.
            data: Paper metadata record.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO papers (paper_id, data, cached_at) VALUES (?, ?, ?)",
                (paper_id, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Citations (list of citing paper IDs)
    # ------------------------------------------------------------------

    async def get_citations(self, paper_id: str) -> list[str] | None:
        """Return cached list of citing paper IDs or None if missing/stale.

        Args:
            paper_id: S2 paper ID.

        Returns:
            List of citing paper IDs or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT citing_ids, cached_at FROM citations WHERE paper_id = ?",
            (paper_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _CITATION_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_citations(self, paper_id: str, ids: list[str]) -> None:
        """Cache list of citing paper IDs.

        Args:
            paper_id: S2 paper ID.
            ids: List of citing paper IDs.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO citations (paper_id, citing_ids, cached_at) VALUES (?, ?, ?)",
                (paper_id, json.dumps(ids), time.time()),
            )

    # ------------------------------------------------------------------
    # References (list of referenced paper IDs)
    # ------------------------------------------------------------------

    async def get_references(self, paper_id: str) -> list[str] | None:
        """Return cached list of referenced paper IDs or None if missing/stale.

        Args:
            paper_id: S2 paper ID.

        Returns:
            List of referenced paper IDs or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT referenced_ids, cached_at FROM refs WHERE paper_id = ?", (paper_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _REFERENCE_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_references(self, paper_id: str, ids: list[str]) -> None:
        """Cache list of referenced paper IDs.

        Args:
            paper_id: S2 paper ID.
            ids: List of referenced paper IDs.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO refs (paper_id, referenced_ids, cached_at) VALUES (?, ?, ?)",
                (paper_id, json.dumps(ids), time.time()),
            )

    # ------------------------------------------------------------------
    # Authors
    # ------------------------------------------------------------------

    async def get_author(self, author_id: str) -> dict[str, Any] | None:
        """Return cached author data or None if missing/stale.

        Args:
            author_id: S2 author ID.

        Returns:
            Author dict or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM authors WHERE author_id = ?", (author_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _AUTHOR_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_author(self, author_id: str, data: dict[str, Any]) -> None:
        """Cache author data.

        Args:
            author_id: S2 author ID.
            data: Author metadata dict.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO authors (author_id, data, cached_at) VALUES (?, ?, ?)",
                (author_id, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # OpenAlex enrichment
    # ------------------------------------------------------------------

    async def get_openalex(self, doi: str) -> dict[str, Any] | None:
        """Return cached OpenAlex data for a DOI or None if missing/stale.

        Args:
            doi: DOI string.

        Returns:
            OpenAlex work dict or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM openalex WHERE doi = ?", (doi,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _OPENALEX_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_openalex(self, doi: str, data: dict[str, Any]) -> None:
        """Cache OpenAlex enrichment data for a DOI.

        Args:
            doi: DOI string.
            data: OpenAlex work dict.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO openalex (doi, data, cached_at) VALUES (?, ?, ?)",
                (doi, json.dumps(data), time.time()),
            )

    async def get_s2_augment(self, doi: str) -> dict[str, Any] | None:
        """Return what S2 answered the augmenter for a DOI, or None if missing/stale.

        Args:
            doi: Lower-cased DOI, without the ``DOI:`` prefix.

        Returns:
            ``{"found": bool, "fields": {...}}``: whether S2 knew the DOI and
            the fields it was asked for with S2's values. None when nothing
            is cached, or the entry is past its TTL: 30 days when S2 knew
            the DOI, 7 days when it did not.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM s2_augment WHERE doi = ?", (doi,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        entry: dict[str, Any] = json.loads(row[0])
        ttl = _S2_AUGMENT_TTL if entry.get("found") else _S2_AUGMENT_ABSENT_TTL
        if time.time() - row[1] > ttl:
            return None
        return entry

    async def set_s2_augments(self, entries: Mapping[str, dict[str, Any]]) -> None:
        """Cache what S2 answered the augmenter, for many DOIs in one commit.

        Args:
            entries: Per lower-cased DOI, without the ``DOI:`` prefix, the
                entry :meth:`get_s2_augment` returns: ``found``, whether S2
                knew the DOI, and ``fields``, each field asked for with S2's
                value (None when S2 has none, or did not know the DOI).
        """
        now = time.time()
        rows = [(doi, json.dumps(entry), now) for doi, entry in entries.items()]
        async with self._writing() as db:
            await db.executemany(
                "INSERT OR REPLACE INTO s2_augment (doi, data, cached_at) "
                "VALUES (?, ?, ?)",
                rows,
            )

    # ------------------------------------------------------------------
    # Identifier aliases (no TTL)
    # ------------------------------------------------------------------

    async def get_alias(self, raw_id: str) -> str | None:
        """Return the S2 paper ID for a raw identifier, or None if unknown.

        Args:
            raw_id: Raw identifier (e.g. ``DOI:10.1/test``, ``ARXIV:2401.0001``).

        Returns:
            S2 paper ID or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT s2_paper_id FROM id_aliases WHERE raw_id = ?", (raw_id,)
        ) as cur:
            row = await cur.fetchone()
        return row[0] if row else None

    async def set_alias(self, raw_id: str, s2_paper_id: str) -> None:
        """Map a raw identifier to a canonical S2 paper ID.

        Args:
            raw_id: Raw identifier string.
            s2_paper_id: Canonical S2 paper ID.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO id_aliases (raw_id, s2_paper_id) VALUES (?, ?)",
                (raw_id, s2_paper_id),
            )

    # ------------------------------------------------------------------
    # Patents
    # ------------------------------------------------------------------

    async def get_patent(self, patent_id: str) -> PatentRecord | None:
        """Return cached patent bibliographic data or None if missing/stale.

        Args:
            patent_id: Normalised patent ID (e.g. ``EP.1234567.A1``).

        Returns:
            Patent record or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM patents WHERE patent_id = ?", (patent_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _PATENT_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_patent(self, patent_id: str, data: PatentRecord) -> None:
        """Cache patent bibliographic data.

        Args:
            patent_id: Normalised patent ID.
            data: Patent metadata record.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO patents (patent_id, data, cached_at) VALUES (?, ?, ?)",
                (patent_id, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Patent claims
    # ------------------------------------------------------------------

    async def get_patent_claims(self, patent_id: str) -> str | None:
        """Return cached patent claims text or None if missing/stale.

        Args:
            patent_id: Normalised patent ID.

        Returns:
            Claims text or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM patent_claims WHERE patent_id = ?",
            (patent_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _PATENT_CLAIMS_TTL:
            return None
        return row[0]  # type: ignore[no-any-return]

    async def set_patent_claims(self, patent_id: str, text: str) -> None:
        """Cache patent claims text.

        Args:
            patent_id: Normalised patent ID.
            text: Raw claims text.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO patent_claims (patent_id, data, cached_at) VALUES (?, ?, ?)",
                (patent_id, text, time.time()),
            )

    # ------------------------------------------------------------------
    # Patent descriptions
    # ------------------------------------------------------------------

    async def get_patent_description(self, patent_id: str) -> str | None:
        """Return cached patent description text or None if missing/stale.

        Args:
            patent_id: Normalised patent ID.

        Returns:
            Description text or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM patent_descriptions WHERE patent_id = ?",
            (patent_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _PATENT_DESC_TTL:
            return None
        return row[0]  # type: ignore[no-any-return]

    async def set_patent_description(self, patent_id: str, text: str) -> None:
        """Cache patent description text.

        Args:
            patent_id: Normalised patent ID.
            text: Raw description text.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO patent_descriptions (patent_id, data, cached_at) VALUES (?, ?, ?)",
                (patent_id, text, time.time()),
            )

    # ------------------------------------------------------------------
    # Patent families
    # ------------------------------------------------------------------

    async def get_patent_family(self, patent_id: str) -> list[dict[str, Any]] | None:
        """Return cached patent family members or None if missing/stale.

        Args:
            patent_id: Normalised patent ID.

        Returns:
            List of family member dicts or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM patent_families WHERE patent_id = ?",
            (patent_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _PATENT_FAMILY_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_patent_family(
        self, patent_id: str, data: list[dict[str, Any]]
    ) -> None:
        """Cache patent family members.

        Args:
            patent_id: Normalised patent ID.
            data: List of family member dicts.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO patent_families (patent_id, data, cached_at) VALUES (?, ?, ?)",
                (patent_id, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Patent legal status
    # ------------------------------------------------------------------

    async def get_patent_legal(self, patent_id: str) -> list[dict[str, Any]] | None:
        """Return cached patent legal status events or None if missing/stale.

        Args:
            patent_id: Normalised patent ID.

        Returns:
            List of legal status event dicts or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM patent_legal WHERE patent_id = ?",
            (patent_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _PATENT_LEGAL_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_patent_legal(
        self, patent_id: str, data: list[dict[str, Any]]
    ) -> None:
        """Cache patent legal status events.

        Args:
            patent_id: Normalised patent ID.
            data: List of legal status event dicts.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO patent_legal (patent_id, data, cached_at) VALUES (?, ?, ?)",
                (patent_id, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Patent citations (cited references)
    # ------------------------------------------------------------------

    async def get_patent_citations(self, patent_id: str) -> dict[str, Any] | None:
        """Return cached patent citations or None if missing/stale.

        Args:
            patent_id: Normalised patent ID (e.g. ``EP.1234567.A1``).

        Returns:
            Dict with ``patent_refs`` and ``npl_refs`` keys, or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM patent_citations WHERE patent_id = ?",
            (patent_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _PATENT_CITATIONS_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_patent_citations(self, patent_id: str, data: dict[str, Any]) -> None:
        """Cache patent citations (cited references).

        Args:
            patent_id: Normalised patent ID.
            data: Dict with ``patent_refs`` and ``npl_refs`` keys.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO patent_citations (patent_id, data, cached_at) VALUES (?, ?, ?)",
                (patent_id, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Patent search results
    # ------------------------------------------------------------------

    async def get_patent_search(self, query: str) -> dict[str, Any] | None:
        """Return cached patent search results or None if missing/stale.

        Args:
            query: EPO OPS query string; SHA-256 hash used as cache key.

        Returns:
            Search results dict or None.
        """
        db = _require_open(self._db)
        query_hash = hashlib.sha256(query.encode()).hexdigest()
        async with db.execute(
            "SELECT data, cached_at FROM patent_search WHERE query_hash = ?",
            (query_hash,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _PATENT_SEARCH_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_patent_search(self, query: str, data: dict[str, Any]) -> None:
        """Cache patent search results.

        Args:
            query: EPO OPS query string; SHA-256 hash used as cache key.
            data: Search results dict.
        """
        async with self._writing() as db:
            query_hash = hashlib.sha256(query.encode()).hexdigest()
            await db.execute(
                "INSERT OR REPLACE INTO patent_search (query_hash, data, cached_at) VALUES (?, ?, ?)",
                (query_hash, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Books (Open Library)
    # ------------------------------------------------------------------

    async def get_book_by_isbn(self, isbn: str) -> BookRecord | None:
        """Return cached book data by ISBN or None if missing/stale.

        Args:
            isbn: ISBN-13 string (already normalized).

        Returns:
            Book metadata dict or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM books_isbn WHERE isbn = ?", (isbn,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _BOOK_ISBN_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_book_by_isbn(self, isbn: str, data: BookRecord) -> None:
        """Cache book data by ISBN.

        Args:
            isbn: ISBN-13 string (already normalized).
            data: Book metadata dict.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO books_isbn (isbn, data, cached_at) VALUES (?, ?, ?)",
                (isbn, json.dumps(data), time.time()),
            )

    async def get_book_by_work(self, work_id: str) -> BookRecord | None:
        """Return cached book data by Open Library work ID or None.

        Args:
            work_id: Open Library work ID (e.g. ``OL1168083W``).

        Returns:
            Book metadata dict or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM books_openlibrary WHERE work_id = ?",
            (work_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _BOOK_WORK_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_book_by_work(self, work_id: str, data: BookRecord) -> None:
        """Cache book data by Open Library work ID.

        Args:
            work_id: Open Library work ID.
            data: Book metadata dict.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO books_openlibrary (work_id, data, cached_at) VALUES (?, ?, ?)",
                (work_id, json.dumps(data), time.time()),
            )

    async def set_book_by_work_if_absent(self, work_id: str, data: BookRecord) -> None:
        """Cache book data by work ID unless a fresh row already exists.

        One statement, so it cannot interleave with a concurrent write the
        way a read followed by a write can (#451): the row is written when
        none exists or the existing one is past the work TTL, and otherwise
        left alone. A stale row is replaced, as ``get_book_by_work`` treats
        it as absent.

        Args:
            work_id: Open Library work ID.
            data: Book metadata dict.
        """
        async with self._writing() as db:
            now = time.time()
            await db.execute(
                "INSERT INTO books_openlibrary (work_id, data, cached_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(work_id) DO UPDATE SET "
                "data = excluded.data, cached_at = excluded.cached_at "
                "WHERE books_openlibrary.cached_at < ?",
                (work_id, json.dumps(data), now, now - _BOOK_WORK_TTL),
            )

    async def get_book_search(self, query: str) -> list[BookRecord] | None:
        """Return cached book search results or None if missing/stale.

        Args:
            query: Search query string; SHA-256 hash used as cache key.

        Returns:
            List of book metadata dicts or None.
        """
        db = _require_open(self._db)
        query_hash = hashlib.sha256(query.encode()).hexdigest()
        async with db.execute(
            "SELECT data, cached_at FROM books_search WHERE query_hash = ?",
            (query_hash,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _BOOK_SEARCH_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_book_search(self, query: str, data: list[BookRecord]) -> None:
        """Cache book search results.

        Args:
            query: Search query string; SHA-256 hash used as cache key.
            data: List of book metadata dicts.
        """
        async with self._writing() as db:
            query_hash = hashlib.sha256(query.encode()).hexdigest()
            await db.execute(
                "INSERT OR REPLACE INTO books_search (query_hash, data, cached_at) VALUES (?, ?, ?)",
                (query_hash, json.dumps(data), time.time()),
            )

    async def get_book_subject(self, cache_key: str) -> list[BookRecord] | None:
        """Return cached book subject results or None if missing/stale.

        Args:
            cache_key: Subject slug used as the cache key.

        Returns:
            List of BookRecord dicts or None.
        """
        db = _require_open(self._db)
        query_hash = hashlib.sha256(cache_key.encode()).hexdigest()
        async with db.execute(
            "SELECT data, cached_at FROM books_subject WHERE query_hash = ?",
            (query_hash,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _BOOK_SUBJECT_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_book_subject(self, cache_key: str, data: list[BookRecord]) -> None:
        """Cache book subject results.

        Args:
            cache_key: Subject slug used as the cache key.
            data: List of BookRecord dicts.
        """
        async with self._writing() as db:
            query_hash = hashlib.sha256(cache_key.encode()).hexdigest()
            await db.execute(
                "INSERT OR REPLACE INTO books_subject (query_hash, data, cached_at) VALUES (?, ?, ?)",
                (query_hash, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # CrossRef
    # ------------------------------------------------------------------

    async def get_crossref(self, doi: str) -> dict[str, Any] | None:
        """Return cached CrossRef data for a DOI or None if missing/stale.

        Args:
            doi: DOI string.

        Returns:
            CrossRef message dict or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM crossref WHERE doi = ?", (doi,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _CROSSREF_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_crossref(self, doi: str, data: dict[str, Any]) -> None:
        """Cache CrossRef data for a DOI.

        Args:
            doi: DOI string.
            data: CrossRef message dict.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO crossref (doi, data, cached_at) VALUES (?, ?, ?)",
                (doi, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Google Books
    # ------------------------------------------------------------------

    async def get_google_books(self, isbn: str) -> dict[str, Any] | None:
        """Return cached Google Books data for an ISBN or None if missing/stale.

        Args:
            isbn: ISBN string.

        Returns:
            Google Books volume dict or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM google_books WHERE isbn = ?", (isbn,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _GOOGLE_BOOKS_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_google_books(self, isbn: str, data: dict[str, Any]) -> None:
        """Cache Google Books data for an ISBN.

        Args:
            isbn: ISBN string.
            data: Google Books volume dict.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO google_books (isbn, data, cached_at) VALUES (?, ?, ?)",
                (isbn, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Standards
    # ------------------------------------------------------------------

    async def get_standard(self, identifier: str) -> StandardRecord | None:
        """Return cached standard record or None if missing.

        Synced records (``synced_at IS NOT NULL``) bypass TTL — they're
        refreshed only by a subsequent sync. Live-fetched records expire
        after ``_STANDARD_TTL`` seconds.

        Args:
            identifier: Canonical standard identifier.

        Returns:
            StandardRecord dict or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at, synced_at FROM standards WHERE identifier = ?",
            (identifier,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        synced_at = row[2]
        if synced_at is None and time.time() - row[1] > _STANDARD_TTL:
            return None
        return standard_in_current_shape(json.loads(row[0]))

    async def set_standard(
        self,
        identifier: str,
        data: StandardRecord,
        *,
        source: str | None = None,
        synced: bool = False,
    ) -> None:
        """Cache a standard record.

        Args:
            identifier: Canonical standard identifier.
            data: StandardRecord dict.
            source: Populating body — one of "IETF", "NIST", "W3C", "ETSI",
                "ISO", "IEC", "IEEE", "CEN", "CENELEC", "CC". ``None`` for
                legacy call sites that have not been updated yet.
            synced: When True, marks ``synced_at=now``. Synced records never
                TTL-expire. Live-fetched callers must leave this False.

        A live write (``synced=False``) never replaces a synced row: sync owns
        that row, and replacing it with a live copy dropped it from synced
        search and put it under the TTL (#496). A sync write replaces anything.
        """
        async with self._writing() as db:
            now = time.time()
            synced_at = now if synced else None
            await db.execute(
                _WRITE_STANDARD,
                (identifier, json.dumps(data), now, source, synced_at),
            )

    async def list_synced_standard_ids(self, source: str) -> set[str]:
        """Return identifiers of all synced standards for a given source.

        Only rows with ``synced_at IS NOT NULL`` are returned — live-fetched
        entries are excluded. Used by the sync driver to detect records that
        disappeared from the upstream dump (withdrawal detection).

        Args:
            source: Standards body key (``"ISO"``, ``"IEC"``, ``"IEEE"``, …).

        Returns:
            Set of canonical identifiers. Empty set when nothing matches.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT identifier FROM standards "
            "WHERE source = ? AND synced_at IS NOT NULL",
            (source,),
        ) as cur:
            rows = await cur.fetchall()
        return {row[0] for row in rows}

    async def delete_synced_standards(self, source: str, identifiers: list[str]) -> int:
        """Delete synced standards of one source, and the aliases naming them.

        Only rows with ``synced_at IS NOT NULL`` and the given ``source`` go;
        a live-fetched row with the same identifier stays. Aliases are read
        before the identifier itself, so one left pointing at a deleted row
        would hide a record synced under that text.

        Args:
            source: Standards body key the rows were synced under.
            identifiers: Canonical identifiers to delete.

        Returns:
            How many standards rows were deleted.
        """
        if not identifiers:
            return 0
        async with self._writing() as db:
            # The cursor's rowcount sums the statement's rows over every set of
            # parameters; total_changes would also count another loader's writes.
            cursor = await db.executemany(
                "DELETE FROM standards "
                "WHERE identifier = ? AND source = ? AND synced_at IS NOT NULL",
                ((ident, source) for ident in identifiers),
            )
            deleted = cursor.rowcount
            await db.executemany(
                "DELETE FROM standards_aliases WHERE canonical = ? "
                "AND NOT EXISTS (SELECT 1 FROM standards WHERE identifier = ?)",
                ((ident, ident) for ident in identifiers),
            )
        return deleted

    async def search_synced_standards(
        self,
        query: str,
        *,
        source: str | None = None,
        limit: int = 10,
    ) -> list[StandardRecord]:
        """Search synced standards for every word of *query*.

        A synced row (``synced_at IS NOT NULL``) matches when each word
        (:func:`_synced_search_words`) occurs in its ``identifier`` or its
        ``title``, in any order and either field, with en and em dashes
        read as ``-`` (#820). Case-insensitive on ASCII because SQLite LIKE
        is case-insensitive for ASCII by default.

        The matches come back ranked, current edition first
        (:func:`~scholar_mcp._standards_ranking.rank_standards`). SQL orders
        them by the same keys, coarsely, and the first
        ``_SYNCED_SEARCH_CANDIDATES`` are ranked exactly.

        Args:
            query: Words to match against the identifier column and the
                title field (via json_extract). ``%`` and ``_`` in the query
                are treated as literals, not LIKE wildcards. A query with no
                word matches every synced row.
            source: Optional body filter (``"ISO"``, ``"IEC"``, …). Pass
                ``None`` to search all synced bodies.
            limit: Maximum number of results.

        Returns:
            List of matching ``StandardRecord`` dicts, ranked.
        """
        db = _require_open(self._db)
        words = _synced_search_words(query)
        whole = " ".join(words)
        # In placeholder order: the body filter, each word twice, the ordering.
        params = (
            source,
            source,
            *(pattern for word in words for pattern in (_like_pattern(word),) * 2),
            whole,
            _like_pattern(whole),
            max(limit, _SYNCED_SEARCH_CANDIDATES),
        )
        # Only constant fragments are joined; the words travel as parameters.
        sql = _SYNCED_SEARCH_SQL.format(
            words=" AND ".join([_SYNCED_SEARCH_WORD] * len(words)) or "1"
        )
        async with db.execute(sql, params) as cur:
            rows = await cur.fetchall()
        records = [standard_in_current_shape(json.loads(row[0])) for row in rows]
        return rank_standards(records, whole or query)[:limit]

    async def get_standard_full_text(self, url: str) -> str | None:
        """Return converted full text for a standard's document, or None.

        Args:
            url: The ``full_text_url`` the text was converted from.

        Returns:
            The Markdown, or None if missing or older than the standards TTL.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM standard_full_text WHERE url = ?",
            (url,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _STANDARD_TTL:
            return None
        return row[0]  # type: ignore[no-any-return]

    async def set_standard_full_text(self, url: str, text: str) -> None:
        """Cache converted full text for a standard's document.

        Args:
            url: The ``full_text_url`` the text was converted from.
            text: The converted Markdown.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO standard_full_text (url, data, cached_at) "
                "VALUES (?, ?, ?)",
                (url, text, time.time()),
            )

    async def get_standard_alias(self, raw: str) -> str | None:
        """Return canonical identifier for a raw alias string, or None.

        Args:
            raw: Raw alias string (e.g. ``"rfc9000"``).

        Returns:
            Canonical identifier string or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT canonical, cached_at FROM standards_aliases WHERE raw_id = ?",
            (raw,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _STANDARD_ALIAS_TTL:
            return None
        return row[0]  # type: ignore[no-any-return]

    async def set_standard_alias(self, raw: str, canonical: str) -> None:
        """Cache a raw-to-canonical alias mapping.

        Args:
            raw: Raw alias string.
            canonical: Canonical identifier.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO standards_aliases (raw_id, canonical, cached_at) VALUES (?, ?, ?)",
                (raw, canonical, time.time()),
            )

    async def set_standards_batch(
        self,
        records: list[tuple[str, StandardRecord]],
        *,
        source: str | None = None,
        synced: bool = False,
    ) -> None:
        """Insert or replace a batch of standard records in a single transaction.

        Dramatically faster than calling :meth:`set_standard` in a loop because
        it performs a single ``db.commit()`` for the entire batch instead of one
        commit per record.

        Args:
            records: List of ``(identifier, StandardRecord)`` pairs.
            source: Standards body key (e.g. ``"ISO"``, ``"IEC"``).
            synced: When True, marks ``synced_at=now`` on every row. A live
                batch leaves synced rows alone, as :meth:`set_standard` does.
        """
        if not records:
            return
        async with self._writing() as db:
            now = time.time()
            synced_at = now if synced else None
            await db.executemany(
                _WRITE_STANDARD,
                (
                    (ident, json.dumps(data), now, source, synced_at)
                    for ident, data in records
                ),
            )

    async def set_standard_aliases_batch(
        self,
        aliases: list[tuple[str, str]],
    ) -> None:
        """Insert or replace a batch of alias mappings in a single transaction.

        Args:
            aliases: List of ``(raw_id, canonical)`` pairs.
        """
        if not aliases:
            return
        async with self._writing() as db:
            now = time.time()
            await db.executemany(
                "INSERT OR REPLACE INTO standards_aliases "
                "(raw_id, canonical, cached_at) VALUES (?, ?, ?)",
                ((raw, canonical, now) for raw, canonical in aliases),
            )

    async def get_standards_search(self, query: str) -> list[StandardRecord] | None:
        """Return cached standards search results or None if missing/stale.

        Args:
            query: Search query string; SHA-256 hash used as cache key.

        Returns:
            List of StandardRecord dicts or None.
        """
        db = _require_open(self._db)
        query_hash = hashlib.sha256(query.encode()).hexdigest()
        async with db.execute(
            "SELECT data, cached_at FROM standards_search WHERE query_hash = ?",
            (query_hash,),
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _STANDARD_SEARCH_TTL:
            return None
        return [standard_in_current_shape(r) for r in json.loads(row[0])]

    async def set_standards_search(
        self, query: str, data: list[StandardRecord]
    ) -> None:
        """Cache standards search results.

        Args:
            query: Search query string.
            data: List of StandardRecord dicts.
        """
        async with self._writing() as db:
            query_hash = hashlib.sha256(query.encode()).hexdigest()
            await db.execute(
                "INSERT OR REPLACE INTO standards_search (query_hash, data, cached_at) VALUES (?, ?, ?)",
                (query_hash, json.dumps(data), time.time()),
            )

    async def clear_standards_search(self) -> int:
        """Drop every cached standards search result.

        A sync that changes synced records calls this, so no search keeps
        serving the copies it replaced (#658).

        Returns:
            Number of cached searches dropped.
        """
        async with self._writing() as db:
            cur = await db.execute(_CLEAR_STANDARDS_SEARCH)
            return cur.rowcount

    async def get_standards_index(self, body: str) -> list[dict[str, Any]] | None:
        """Return cached standards catalogue index for a body, or None if stale.

        Args:
            body: Standards body name (e.g. ``"ETSI"``).

        Returns:
            List of stub dicts (identifier, title, url) or None.
        """
        db = _require_open(self._db)
        async with db.execute(
            "SELECT data, cached_at FROM standards_index WHERE body = ?", (body,)
        ) as cur:
            row = await cur.fetchone()
        if row is None or time.time() - row[1] > _STANDARD_INDEX_TTL:
            return None
        return json.loads(row[0])  # type: ignore[no-any-return]

    async def set_standards_index(self, body: str, data: list[dict[str, Any]]) -> None:
        """Cache a standards catalogue index for a body.

        Args:
            body: Standards body name.
            data: List of stub dicts (identifier, title, url).
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO standards_index (body, data, cached_at) VALUES (?, ?, ?)",
                (body, json.dumps(data), time.time()),
            )

    # ------------------------------------------------------------------
    # Standards sync runs
    # ------------------------------------------------------------------

    async def set_sync_run(
        self,
        *,
        body: str,
        upstream_ref: str | None,
        added: int,
        updated: int,
        unchanged: int,
        withdrawn: int,
        errors: list[str],
        started_at: float,
        finished_at: float,
        removed: int = 0,
    ) -> None:
        """Record (or replace) the latest sync run for *body*.

        Args:
            body: Standards body key (e.g. ``"ISO"``).
            upstream_ref: Commit SHA, ``Last-Modified``, or similar marker
                indicating what upstream version was synced.
            added: Number of new records.
            updated: Number of records that changed.
            unchanged: Number of records unchanged since last sync.
            withdrawn: Number of records marked withdrawn.
            errors: Non-fatal error strings encountered this run.
            started_at: Unix timestamp (seconds) when the run started.
            finished_at: Unix timestamp (seconds) when the run finished.
            removed: Number of synced records deleted because the upstream
                dump no longer lists them.
        """
        async with self._writing() as db:
            await db.execute(
                "INSERT OR REPLACE INTO standards_sync_runs ("
                "body, upstream_ref, added, updated, unchanged, "
                "withdrawn, removed, errors, started_at, finished_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    body,
                    upstream_ref,
                    added,
                    updated,
                    unchanged,
                    withdrawn,
                    removed,
                    json.dumps(errors),
                    started_at,
                    finished_at,
                ),
            )

    async def get_sync_run(self, body: str) -> dict[str, Any] | None:
        """Return the last sync run record for *body*, or None.

        Args:
            body: Standards body key.

        Returns:
            Dict with keys ``body``, ``upstream_ref``, ``added``,
            ``updated``, ``unchanged``, ``withdrawn``, ``removed``,
            ``errors``, ``started_at``, ``finished_at``.
        """
        db = _require_open(self._db)
        async with db.execute(
            _SELECT_SYNC_RUNS + " WHERE body = ?",
            (body,),
        ) as cur:
            row = await cur.fetchone()
        return None if row is None else _sync_run_dict(row)

    async def list_sync_runs(self) -> list[dict[str, Any]]:
        """Return every recorded sync run, one per body.

        Returns:
            List of dicts with the same shape as :meth:`get_sync_run`.
        """
        db = _require_open(self._db)
        async with db.execute(_SELECT_SYNC_RUNS + " ORDER BY body") as cur:
            rows = await cur.fetchall()
        return [_sync_run_dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    async def stats(self) -> dict[str, int]:
        """Return row counts and file size for all TTL tables.

        Returns:
            One row count per TTL table, keyed by table name, plus
            ``db_size_bytes``.
        """
        db = _require_open(self._db)
        counts: dict[str, int] = {}
        for table in _TTL_TABLES:
            async with db.execute(f"SELECT COUNT(*) FROM {table}") as cur:
                row = await cur.fetchone()
                counts[table] = row[0] if row else 0
        counts["db_size_bytes"] = (
            self._db_path.stat().st_size if self._db_path.exists() else 0
        )
        return counts

    async def clear(self, older_than_days: int | None = None) -> None:
        """Clear cache entries.

        Args:
            older_than_days: If set, only evict entries older than this many
                days. If None, wipes all entries in all TTL-bearing tables.
        """
        async with self._writing() as db:
            if older_than_days is None:
                for statement in _CLEAR_ALL:
                    await db.execute(statement)
            else:
                cutoff = time.time() - older_than_days * 86400
                for statement in _CLEAR_OLDER:
                    await db.execute(statement, (cutoff,))
        logger.info("cache_cleared older_than_days=%s", older_than_days)
