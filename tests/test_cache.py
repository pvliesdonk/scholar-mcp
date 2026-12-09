import time
from collections.abc import AsyncIterator
from pathlib import Path

import aiosqlite
import pytest

from scholar_mcp._cache import _REPAIRS, ScholarCache
from scholar_mcp._record_types import PaperRecord, PatentRecord, StandardRecord


@pytest.fixture
async def cache(tmp_path: Path) -> AsyncIterator[ScholarCache]:
    c = ScholarCache(tmp_path / "test.db")
    await c.open()
    yield c
    await c.close()


def _conn(cache: ScholarCache) -> aiosqlite.Connection:
    """Return the connection of a cache the fixture has opened."""
    assert cache._db is not None
    return cache._db


async def test_paper_roundtrip(cache: ScholarCache) -> None:
    data: PaperRecord = {"paperId": "abc123", "title": "Test Paper", "year": 2024}
    await cache.set_paper("abc123", data)
    result = await cache.get_paper("abc123")
    assert result == data


async def test_paper_miss(cache: ScholarCache) -> None:
    assert await cache.get_paper("nonexistent") is None


async def test_paper_ttl_expired(cache: ScholarCache) -> None:
    data: PaperRecord = {"paperId": "xyz", "title": "Old"}
    await cache.set_paper("xyz", data)
    import aiosqlite

    async with aiosqlite.connect(cache._db_path) as db:
        await db.execute(
            "UPDATE papers SET cached_at = ? WHERE paper_id = ?",
            (time.time() - 31 * 86400, "xyz"),
        )
        await db.commit()
    assert await cache.get_paper("xyz") is None


async def test_citations_roundtrip(cache: ScholarCache) -> None:
    ids = ["p1", "p2", "p3"]
    await cache.set_citations("paper1", ids)
    assert await cache.get_citations("paper1") == ids


async def test_references_roundtrip(cache: ScholarCache) -> None:
    ids = ["r1", "r2"]
    await cache.set_references("paper1", ids)
    assert await cache.get_references("paper1") == ids


async def test_author_roundtrip(cache: ScholarCache) -> None:
    data = {"authorId": "auth1", "name": "Ada Lovelace"}
    await cache.set_author("auth1", data)
    assert await cache.get_author("auth1") == data


async def test_openalex_roundtrip(cache: ScholarCache) -> None:
    data = {"doi": "10.1/test", "affiliations": []}
    await cache.set_openalex("10.1/test", data)
    assert await cache.get_openalex("10.1/test") == data


async def test_alias_roundtrip(cache: ScholarCache) -> None:
    await cache.set_alias("DOI:10.1/test", "s2id123")
    assert await cache.get_alias("DOI:10.1/test") == "s2id123"


async def test_alias_no_ttl(cache: ScholarCache) -> None:
    """Aliases never expire."""
    await cache.set_alias("ARXIV:2401.0001", "s2abc")
    import aiosqlite

    async with (
        aiosqlite.connect(cache._db_path) as db,
        db.execute(
            "SELECT s2_paper_id FROM id_aliases WHERE raw_id = ?", ("ARXIV:2401.0001",)
        ) as cur,
    ):
        row = await cur.fetchone()
    assert row is not None
    assert row[0] == "s2abc"


async def test_stats(cache: ScholarCache) -> None:
    await cache.set_paper("p1", {"paperId": "p1"})
    await cache.set_author("a1", {"authorId": "a1"})
    stats = await cache.stats()
    assert stats["papers"] == 1
    assert stats["authors"] == 1
    assert stats["citations"] == 0
    assert stats["refs"] == 0
    assert stats["openalex"] == 0
    assert "db_size_bytes" in stats
    assert isinstance(stats["db_size_bytes"], int)


async def test_clear_all(cache: ScholarCache) -> None:
    await cache.set_paper("p1", {"paperId": "p1"})
    await cache.set_alias("DOI:10.1/keep", "s2preserved")
    await cache.clear()
    assert await cache.get_paper("p1") is None
    # id_aliases must survive a full clear
    assert await cache.get_alias("DOI:10.1/keep") == "s2preserved"


async def test_clear_older_than(cache: ScholarCache) -> None:
    await cache.set_paper("old", {"paperId": "old"})
    await cache.set_paper("new", {"paperId": "new"})
    import aiosqlite

    async with aiosqlite.connect(cache._db_path) as db:
        await db.execute(
            "UPDATE papers SET cached_at = ? WHERE paper_id = ?",
            (time.time() - 10 * 86400, "old"),
        )
        await db.commit()
    await cache.clear(older_than_days=7)
    assert await cache.get_paper("old") is None
    assert await cache.get_paper("new") is not None


class TestPatentCache:
    async def test_patent_roundtrip(self, cache: ScholarCache) -> None:
        data: PatentRecord = {
            "title": "Test Patent",
            "publication_number": "EP.1234567.A1",
        }
        await cache.set_patent("EP.1234567.A1", data)
        result = await cache.get_patent("EP.1234567.A1")
        assert result == data

    async def test_patent_not_found(self, cache: ScholarCache) -> None:
        assert await cache.get_patent("EP.9999999.A1") is None

    async def test_patent_search_roundtrip(self, cache: ScholarCache) -> None:
        data = {"total_count": 5, "references": [{"country": "EP"}]}
        await cache.set_patent_search("ta=solar", data)
        result = await cache.get_patent_search("ta=solar")
        assert result == data

    async def test_patent_claims_roundtrip(self, cache: ScholarCache) -> None:
        await cache.set_patent_claims("EP.1234567.A1", "Claim 1: A method...")
        result = await cache.get_patent_claims("EP.1234567.A1")
        assert result == "Claim 1: A method..."

    async def test_patent_description_roundtrip(self, cache: ScholarCache) -> None:
        await cache.set_patent_description("EP.1234567.A1", "Description text")
        result = await cache.get_patent_description("EP.1234567.A1")
        assert result == "Description text"

    async def test_patent_family_roundtrip(self, cache: ScholarCache) -> None:
        data = [{"country": "US", "number": "11234567"}]
        await cache.set_patent_family("EP.1234567.A1", data)
        result = await cache.get_patent_family("EP.1234567.A1")
        assert result == data

    async def test_patent_legal_roundtrip(self, cache: ScholarCache) -> None:
        data = [{"event": "grant", "date": "2020-01-15"}]
        await cache.set_patent_legal("EP.1234567.A1", data)
        result = await cache.get_patent_legal("EP.1234567.A1")
        assert result == data

    async def test_patent_stats(self, cache: ScholarCache) -> None:
        await cache.set_patent("EP.1234567.A1", {"title": "Test"})
        stats = await cache.stats()
        assert stats["patents"] >= 1


class TestCrossRefCache:
    async def test_crossref_roundtrip(self, cache: ScholarCache) -> None:
        data = {"DOI": "10.1234/test", "title": ["Test Paper"]}
        await cache.set_crossref("10.1234/test", data)
        result = await cache.get_crossref("10.1234/test")
        assert result == data

    async def test_crossref_not_found(self, cache: ScholarCache) -> None:
        assert await cache.get_crossref("10.0/missing") is None

    async def test_crossref_ttl_expired(self, cache: ScholarCache) -> None:
        import aiosqlite

        data = {"DOI": "10.1234/old", "title": ["Old"]}
        await cache.set_crossref("10.1234/old", data)
        async with aiosqlite.connect(cache._db_path) as db:
            await db.execute(
                "UPDATE crossref SET cached_at = ? WHERE doi = ?",
                (time.time() - 31 * 86400, "10.1234/old"),
            )
            await db.commit()
        assert await cache.get_crossref("10.1234/old") is None


# ---------------------------------------------------------------------
# One-shot row repairs (#440)
# ---------------------------------------------------------------------

_TEST_REPAIR = "DELETE FROM patents WHERE json_extract(data, '$.abstract') = ''"


async def test_repair_deletes_only_matching_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registered repair runs at open() and spares rows it does not match."""
    db_path = tmp_path / "repair.db"
    seed = ScholarCache(db_path)
    await seed.open()
    await seed.set_patent("EP1.A1", {"title": "broken", "abstract": ""})
    await seed.set_patent("EP2.A1", {"title": "fine", "abstract": "real text"})
    await seed.close()

    monkeypatch.setitem(_REPAIRS, "test_empty_abstract", _TEST_REPAIR)
    cache = ScholarCache(db_path)
    await cache.open()
    try:
        assert await cache.get_patent("EP1.A1") is None
        assert await cache.get_patent("EP2.A1") is not None
    finally:
        await cache.close()


async def test_repair_runs_once_and_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repair is one-shot: rows cached after it ran are left alone."""
    import aiosqlite

    db_path = tmp_path / "once.db"
    monkeypatch.setitem(_REPAIRS, "test_empty_abstract", _TEST_REPAIR)

    first = ScholarCache(db_path)
    await first.open()
    await first.close()

    second = ScholarCache(db_path)
    await second.open()
    await second.set_patent("EP3.A1", {"title": "new", "abstract": ""})
    await second.close()

    third = ScholarCache(db_path)
    await third.open()
    try:
        # The repair already ran, so it must not act as a standing filter.
        assert await third.get_patent("EP3.A1") is not None
    finally:
        await third.close()

    async with (
        aiosqlite.connect(db_path) as db,
        db.execute(
            "SELECT count(*) FROM repairs WHERE name = ?", ("test_empty_abstract",)
        ) as cur,
    ):
        row = await cur.fetchone()
    assert row is not None
    assert row[0] == 1


async def test_registered_repairs_drop_what_their_bugs_cached(tmp_path: Path) -> None:
    """The #399 and #405 predicates fire on a database written before the fix.

    A fresh database records both repairs on its first open with nothing to
    delete, so the upgrade path is what needs asserting: clear the ledger to
    stand in for a cache written by an older build, then reopen.
    """
    import aiosqlite

    db_path = tmp_path / "upgrade.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_patent("EP1.A1", {"title": "broken", "abstract": ""})
    await old.set_patent("EP2.A1", {"title": "fine", "abstract": "real text"})
    await old.set_patent_legal(
        "EP1.A1", [{"date": "2021-07-30", "code": "PG25", "description": "LAPSED"}]
    )
    # #403: an empty author list is what a failed enrichment cached.
    await old.set_book_by_isbn("9780201633610", {"title": "DP", "authors": []})
    await old.set_book_by_isbn(
        "9780262046305", {"title": "CLRS", "authors": ["Cormen"]}
    )
    await old.set_book_by_work("OL6030812W", {"title": "DP", "authors": []})
    await old.set_book_by_work("OL1W", {"title": "CLRS", "authors": ["Cormen"]})
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        # #727's repair drops every biblio row, which would hide what the
        # predicates under test keep; it has a test of its own.
        await db.execute(
            "DELETE FROM repairs WHERE name != ?",
            ("727_patent_parties_spelled_twice",),
        )
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_patent("EP1.A1") is None
        assert await upgraded.get_patent("EP2.A1") is not None
        assert await upgraded.get_patent_legal("EP1.A1") is None
        # #403: empty-author rows go from both book tables; populated ones stay.
        assert await upgraded.get_book_by_isbn("9780201633610") is None
        assert await upgraded.get_book_by_isbn("9780262046305") is not None
        assert await upgraded.get_book_by_work("OL6030812W") is None
        assert await upgraded.get_book_by_work("OL1W") is not None
    finally:
        await upgraded.close()


async def test_repair_drops_nist_standards_cached_under_a_foreign_identity(
    tmp_path: Path,
) -> None:
    """#400: a NIST row whose stored record is a different publication goes.

    The substring matcher returned whichever catalogue entry shared a prefix
    with the request, so a row keyed "NIST SP 800-92" holds a record that calls
    itself something else. Rows that agree with their key stay. The predicate is
    scoped to NIST because other bodies legitimately store a record whose
    identifier is spelled unlike the canonical key it was cached under.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_standard(
        "NIST SP 800-92",
        {"identifier": "NIST SP ", "body": "NIST", "title": "SATE IV"},
    )
    await old.set_standard(
        "NISTIR 8259",
        {"identifier": "NISTIR 8259PT", "body": "NIST", "title": "IoT baseline"},
    )
    await old.set_standard(
        "NIST SP 800-53 Rev. 5",
        {"identifier": "NIST SP 800-53 Rev. 5", "body": "NIST", "title": "Controls"},
    )
    await old.set_standard(
        "ISO/IEC 27001",
        {"identifier": "ISO/IEC 27001:2022", "body": "ISO/IEC", "title": "ISMS"},
    )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '400_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standard("NIST SP 800-92") is None
        assert await upgraded.get_standard("NISTIR 8259") is None
        assert await upgraded.get_standard("NIST SP 800-53 Rev. 5") is not None
        # A non-NIST body is out of scope even though key and identity differ.
        assert await upgraded.get_standard("ISO/IEC 27001") is not None
    finally:
        await upgraded.close()


async def test_repair_drops_every_patent_section_with_a_lowercase_kind(
    tmp_path: Path,
) -> None:
    """#444: all section caches discard keys the normaliser no longer emits."""
    import aiosqlite

    db_path = tmp_path / "lowercase-kind.db"
    canonical = "EP.3491801.B1"
    duplicate = "EP.3491801.b1"
    old = ScholarCache(db_path)
    await old.open()
    for patent_id in (canonical, duplicate):
        await old.set_patent(
            patent_id, {"title": "Patent", "abstract": "Patent abstract"}
        )
        await old.set_patent_claims(patent_id, "Claim 1")
        await old.set_patent_description(patent_id, "Description")
        await old.set_patent_family(patent_id, [{"docdb": patent_id}])
        await old.set_patent_legal(patent_id, [{"code": "EVENT"}])
        await old.set_patent_citations(patent_id, {"patent_refs": [], "npl_refs": []})
    await old.close()

    repair_names = [name for name in _REPAIRS if name.startswith("444_patent_")]
    async with aiosqlite.connect(db_path) as db:
        await db.executemany(
            "DELETE FROM repairs WHERE name = ?",
            [(name,) for name in repair_names],
        )
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        getters = (
            upgraded.get_patent,
            upgraded.get_patent_claims,
            upgraded.get_patent_description,
            upgraded.get_patent_family,
            upgraded.get_patent_legal,
            upgraded.get_patent_citations,
        )
        for getter in getters:
            assert await getter(duplicate) is None
            assert await getter(canonical) is not None
    finally:
        await upgraded.close()


async def test_repair_drops_patent_text_the_broken_parser_cached(
    tmp_path: Path,
) -> None:
    """#701: empty claims and descriptions are dropped; real text is kept."""
    import aiosqlite

    db_path = tmp_path / "empty-fulltext.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_patent_claims("EP.3491801.B1", "")
    await old.set_patent_description("EP.3491801.B1", "")
    await old.set_patent_claims("EP.1000000.B1", "1. A method.")
    await old.set_patent_description("EP.1000000.B1", "TECHNICAL FIELD")
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '701_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_patent_claims("EP.3491801.B1") is None
        assert await upgraded.get_patent_description("EP.3491801.B1") is None
        assert await upgraded.get_patent_claims("EP.1000000.B1") == "1. A method."
        assert (
            await upgraded.get_patent_description("EP.1000000.B1") == "TECHNICAL FIELD"
        )
    finally:
        await upgraded.close()


async def test_repair_drops_plain_text_claims_and_descriptions(tmp_path: Path) -> None:
    """#44: rows cached as plain text are all fetched again as Markdown."""
    import aiosqlite

    db_path = tmp_path / "plain-fulltext.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_patent_claims("EP.3491801.B1", "1. A method.\n\nencrypting")
    await old.set_patent_description("EP.3491801.B1", "TECHNICAL FIELD")
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "DELETE FROM repairs WHERE name IN (?, ?)",
            ("44_patent_claims_as_markdown", "44_patent_descriptions_as_markdown"),
        )
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_patent_claims("EP.3491801.B1") is None
        assert await upgraded.get_patent_description("EP.3491801.B1") is None
    finally:
        await upgraded.close()


async def test_repair_drops_biblio_cached_with_repeated_parties(tmp_path: Path) -> None:
    """#727: every cached biblio row is fetched once more."""
    import aiosqlite

    db_path = tmp_path / "repeated-parties.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_patent(
        "US.11234567.B2",
        {
            "title": "Tool",
            "inventors": {"original": ["THORNE, J.", "Thorne, J."], "standardised": []},
        },
    )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "DELETE FROM repairs WHERE name = ?", ("727_patent_parties_spelled_twice",)
        )
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_patent("US.11234567.B2") is None
    finally:
        await upgraded.close()


async def test_repair_moves_embedded_standard_text_out_of_the_record(
    tmp_path: Path,
) -> None:
    """#479: text written into a standards row moves to its own table.

    The conversion is kept, so nobody pays for docling twice. The row is left
    as the metadata record it should always have been, and a CC row the old
    write-back had unsynced is synced again.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    rfc_url = "https://www.rfc-editor.org/rfc/rfc9000.html"
    cc_url = "https://www.commoncriteriaportal.org/cc2022p1.pdf"
    # What the old _handle_full_text wrote: default flags, text in the row.
    await old.set_standard(
        "RFC 9000",
        {
            "identifier": "RFC 9000",
            "body": "IETF",
            "full_text_url": rfc_url,
            "full_text": "# RFC 9000",
        },  # type: ignore[typeddict-unknown-key]
    )
    await old.set_standard(
        "CC:2022 Part 1",
        {
            "identifier": "CC:2022 Part 1",
            "body": "CC",
            "full_text_url": cc_url,
            "full_text": "# CC Part 1",
        },  # type: ignore[typeddict-unknown-key]
    )
    await old.set_standard(
        "CC:2022 Part 2",
        {"identifier": "CC:2022 Part 2", "body": "CC", "full_text_url": cc_url},
        source="CC",
        synced=True,
    )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '479_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        for identifier in ("RFC 9000", "CC:2022 Part 1", "CC:2022 Part 2"):
            row = await upgraded.get_standard(identifier)
            assert row is not None
            assert "full_text" not in row
        assert await upgraded.get_standard_full_text(rfc_url) == "# RFC 9000"
        assert await upgraded.get_standard_full_text(cc_url) == "# CC Part 1"
        assert await upgraded.list_synced_standard_ids("CC") == {
            "CC:2022 Part 1",
            "CC:2022 Part 2",
        }
        # A live row of another body is not mistaken for an unsynced CC one.
        assert await upgraded.list_synced_standard_ids("IETF") == set()
    finally:
        await upgraded.close()


async def test_repair_forces_a_relaton_resync_and_drops_short_titles(
    tmp_path: Path,
) -> None:
    """#480: every Relaton title cached before the fix is replaced.

    Synced rows are kept for the next sync to rewrite, and that sync must
    reparse even when upstream has not moved. Live rows and cached search
    results have no such rewrite coming, so they go.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    short = "Information security, cybersecurity and privacy protection"
    for body in ("ISO", "IEEE", "CC"):
        await old.set_sync_run(
            body=body,
            upstream_ref="abc123",
            added=1,
            updated=0,
            unchanged=0,
            withdrawn=0,
            errors=[],
            started_at=1.0,
            finished_at=2.0,
        )
    await old.set_standard(
        "ISO/IEC 27002:2022",
        {"identifier": "ISO/IEC 27002:2022", "body": "ISO/IEC", "title": short},
    )
    await old.set_standard(
        "ISO/IEC 27001:2022",
        {"identifier": "ISO/IEC 27001:2022", "body": "ISO/IEC", "title": short},
        source="ISO",
        synced=True,
    )
    # A CC mirror of an ISO/IEC publication: synced by the CC loader, kept.
    await old.set_standard(
        "ISO/IEC 15408-1:2022",
        {"identifier": "ISO/IEC 15408-1:2022", "body": "ISO/IEC", "title": "CC"},
        source="CC",
        synced=True,
    )
    # A live row from another body is not Relaton's and stays.
    await old.set_standard(
        "RFC 9000", {"identifier": "RFC 9000", "body": "IETF", "title": "QUIC"}
    )
    await old.set_standards_search("27001", [{"identifier": "x", "title": short}])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '480_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        for body in ("ISO", "IEEE"):
            run = await upgraded.get_sync_run(body)
            assert run is not None
            assert run["upstream_ref"] is None
        cc_run = await upgraded.get_sync_run("CC")
        assert cc_run is not None
        assert cc_run["upstream_ref"] == "abc123"
        assert await upgraded.get_standard("ISO/IEC 27002:2022") is None
        assert await upgraded.get_standard("ISO/IEC 27001:2022") is not None
        assert await upgraded.get_standard("ISO/IEC 15408-1:2022") is not None
        assert await upgraded.get_standard("RFC 9000") is not None
        assert await upgraded.get_standards_search("27001") is None
    finally:
        await upgraded.close()


async def test_repair_drops_relaton_rows_fetched_live_from_main(tmp_path: Path) -> None:
    """#641: live Relaton rows came from the frozen main branch and go.

    Synced rows stay so search keeps answering until sync-standards rewrites
    them from v2; nothing would rewrite a live row before its TTL.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_standard(
        "IEEE 1003.1-2024",
        {"identifier": "IEEE 1003.1-2024", "body": "IEEE", "title": "POSIX"},
    )
    await old.set_standard(
        "ISO 9001:2015",
        {"identifier": "ISO 9001:2015", "body": "ISO", "title": "QMS"},
        source="ISO",
        synced=True,
    )
    await old.set_standard(
        "RFC 9000", {"identifier": "RFC 9000", "body": "IETF", "title": "QUIC"}
    )
    await old.set_standards_search("9001", [{"identifier": "x", "title": "QMS"}])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '641_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standard("IEEE 1003.1-2024") is None
        assert await upgraded.get_standard("ISO 9001:2015") is not None
        assert await upgraded.get_standard("RFC 9000") is not None
        assert await upgraded.get_standards_search("9001") is None
    finally:
        await upgraded.close()


async def test_repair_drops_nist_rows_cached_before_csrc_was_read(
    tmp_path: Path,
) -> None:
    """#639: a NIST row cached before CSRC's export was read says "published".

    FIPS 186-4 is withdrawn; the row would keep saying otherwise for 90 days.
    Other bodies' rows stay.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_standard(
        "FIPS 186-4",
        {"identifier": "FIPS 186-4", "body": "NIST", "status": "published"},
    )
    await old.set_standard(
        "RFC 9000", {"identifier": "RFC 9000", "body": "IETF", "title": "QUIC"}
    )
    await old.set_standards_search("FIPS", [{"identifier": "FIPS 186-4"}])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '639_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standard("FIPS 186-4") is None
        assert await upgraded.get_standard("RFC 9000") is not None
        assert await upgraded.get_standards_search("FIPS") is None
    finally:
        await upgraded.close()


async def test_repair_resyncs_relaton_for_joint_bodies(tmp_path: Path) -> None:
    """#643: joint publications were stored under a single body.

    The stored ISO, IEC and IEEE commits go so the next sync rewrites every
    record; live Relaton rows go for a refetch; other rows and runs stay.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    for body in ("ISO", "IEC", "IEEE", "CC"):
        await old.set_sync_run(
            body=body,
            upstream_ref="abc123",
            added=1,
            updated=0,
            unchanged=0,
            withdrawn=0,
            errors=[],
            started_at=1.0,
            finished_at=2.0,
        )
    await old.set_standard(
        "ISO/IEC 27002:2022",
        {"identifier": "ISO/IEC 27002:2022", "body": "ISO", "title": "live"},
    )
    await old.set_standard(
        "ISO/IEC 27001:2022",
        {"identifier": "ISO/IEC 27001:2022", "body": "IEC", "title": "synced"},
        source="IEC",
        synced=True,
    )
    await old.set_standard(
        "RFC 9000", {"identifier": "RFC 9000", "body": "IETF", "title": "QUIC"}
    )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '643_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        for body in ("ISO", "IEC", "IEEE"):
            run = await upgraded.get_sync_run(body)
            assert run is not None
            assert run["upstream_ref"] is None
        cc_run = await upgraded.get_sync_run("CC")
        assert cc_run is not None
        assert cc_run["upstream_ref"] == "abc123"
        assert await upgraded.get_standard("ISO/IEC 27002:2022") is None
        assert await upgraded.get_standard("ISO/IEC 27001:2022") is not None
        assert await upgraded.get_standard("RFC 9000") is not None
    finally:
        await upgraded.close()


async def test_repair_drops_etsi_rows_cached_before_on_approval(
    tmp_path: Path,
) -> None:
    """#651: an ETSI row may hold an edition on approval as "published"."""
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_standard(
        "ETSI EN 302 686",
        {"identifier": "ETSI EN 302 686", "body": "ETSI", "status": "published"},
    )
    await old.set_standard(
        "RFC 9000", {"identifier": "RFC 9000", "body": "IETF", "title": "QUIC"}
    )
    await old.set_standards_search("302 686", [{"identifier": "ETSI EN 302 686"}])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '651_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standard("ETSI EN 302 686") is None
        assert await upgraded.get_standard("RFC 9000") is not None
        assert await upgraded.get_standards_search("302 686") is None
    finally:
        await upgraded.close()


async def test_repair_drops_searches_cached_before_all_word_matching(
    tmp_path: Path,
) -> None:
    """#820: a cached multi-word search may miss rows every word now finds."""
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_standards_search("industrial security", [])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '820_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standards_search("industrial security") is None
    finally:
        await upgraded.close()


async def test_repair_drops_w3c_rows_cached_before_supersedes(
    tmp_path: Path,
) -> None:
    """#649: a W3C row cached before supersedes was read lists none.

    HTML5 would keep supersedes: [] for 90 days. Other bodies' rows stay.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_standard(
        "HTML5", {"identifier": "HTML5", "body": "W3C", "supersedes": []}
    )
    await old.set_standard(
        "RFC 9000", {"identifier": "RFC 9000", "body": "IETF", "title": "QUIC"}
    )
    await old.set_standards_search("html", [{"identifier": "HTML5"}])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '649_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standard("HTML5") is None
        assert await upgraded.get_standard("RFC 9000") is not None
        assert await upgraded.get_standards_search("html") is None
    finally:
        await upgraded.close()


async def test_repair_drops_ietf_w3c_etsi_rows_cached_before_supersession(
    tmp_path: Path,
) -> None:
    """#655: rows cached before #637, #638 and #640 lack status and successors.

    RFC 2616 would keep superseded_by: [] for 90 days. Other bodies stay.
    """
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    for identifier, body in [
        ("RFC 2616", "IETF"),
        ("web-forms-2", "W3C"),
        ("ETSI EN 300 328-1", "ETSI"),
        ("NIST SP 800-53 Rev. 5", "NIST"),
    ]:
        await old.set_standard(
            identifier,
            {"identifier": identifier, "body": body, "status": "published"},
        )
    await old.set_standard(
        "ISO 9001:2015",
        {"identifier": "ISO 9001:2015", "body": "ISO", "title": "QMS"},
        source="ISO",
        synced=True,
    )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '655_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        for identifier in ["RFC 2616", "web-forms-2", "ETSI EN 300 328-1"]:
            assert await upgraded.get_standard(identifier) is None, identifier
        assert await upgraded.get_standard("NIST SP 800-53 Rev. 5") is not None
        assert await upgraded.get_standard("ISO 9001:2015") is not None
    finally:
        await upgraded.close()


async def test_repair_forces_an_iec_resync_for_its_successors(tmp_path: Path) -> None:
    """#644: the next IEC sync reparses an unchanged dump; other bodies do not."""
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    for body in ("IEC", "ISO"):
        await old.set_sync_run(
            body=body,
            upstream_ref="abc123",
            added=1,
            updated=0,
            unchanged=0,
            withdrawn=0,
            errors=[],
            started_at=1.0,
            finished_at=2.0,
        )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '644_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        iec = await upgraded.get_sync_run("IEC")
        iso = await upgraded.get_sync_run("ISO")
        assert iec is not None
        assert iec["upstream_ref"] is None
        assert iso is not None
        assert iso["upstream_ref"] == "abc123"
    finally:
        await upgraded.close()


async def test_repair_drops_search_results_cached_before_ranking(
    tmp_path: Path,
) -> None:
    """#487: a cached search keeps storage order; the upgrade empties them."""
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_standards_search("q", [{"identifier": "ISO 1:2000"}])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '487_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standards_search("q") is None
    finally:
        await upgraded.close()


async def test_repair_drops_nist_rows_and_sp_aliases_named_the_old_way(
    tmp_path: Path,
) -> None:
    """#598: NIST SP records are spelled differently; old rows and aliases go."""
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    nist: StandardRecord = {"identifier": "NIST SP 800-57pt1 Rev. 4", "body": "NIST"}
    await old.set_standard("NIST SP 800-57pt1 Rev. 4", nist)
    await old.set_standard("RFC 9000", {"identifier": "RFC 9000", "body": "IETF"})
    await old.set_standard_alias("nist sp 800-63-3", "NIST SP 800-63")
    await old.set_standard_alias("FIPS PUB 140-3", "FIPS 140-3")
    await old.set_standards_search("q", [nist])
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '598_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_standard("NIST SP 800-57pt1 Rev. 4") is None
        assert await upgraded.get_standard_alias("nist sp 800-63-3") is None
        assert await upgraded.get_standards_search("q") is None
        # Other bodies, and NIST aliases outside the SP series, stay.
        assert await upgraded.get_standard("RFC 9000") is not None
        assert await upgraded.get_standard_alias("FIPS PUB 140-3") == "FIPS 140-3"
    finally:
        await upgraded.close()


async def test_delete_synced_standards_keeps_other_sources_and_live_rows(
    cache: ScholarCache,
) -> None:
    """Only synced rows of the named source go, with the aliases naming them."""
    record: StandardRecord = {"identifier": "X", "body": "ISO", "title": "t"}
    await cache.set_standard("ISO 1:2000", record, source="ISO", synced=True)
    await cache.set_standard("ISO 2:2000", record, source="ISO", synced=True)
    await cache.set_standard("ISO/IEC 3:2000", record, source="IEC", synced=True)
    await cache.set_standard("ISO 4:2000", record)  # live
    await cache.set_standard_alias("ISO 1:2000(E)", "ISO 1:2000")
    await cache.set_standard_alias("ISO 2:2000(E)", "ISO 2:2000")

    deleted = await cache.delete_synced_standards(
        "ISO", ["ISO 1:2000", "ISO/IEC 3:2000", "ISO 4:2000"]
    )

    assert deleted == 1
    assert await cache.get_standard("ISO 1:2000") is None
    assert await cache.get_standard_alias("ISO 1:2000(E)") is None
    assert await cache.get_standard("ISO 2:2000") is not None
    assert await cache.get_standard_alias("ISO 2:2000(E)") == "ISO 2:2000"
    assert await cache.get_standard("ISO/IEC 3:2000") is not None
    assert await cache.get_standard("ISO 4:2000") is not None
    assert await cache.delete_synced_standards("ISO", []) == 0


async def test_delete_synced_standards_counts_only_its_own_rows(
    cache: ScholarCache,
) -> None:
    """Writes interleaved from another loader are not counted as deleted."""
    import asyncio

    record: StandardRecord = {"identifier": "X", "body": "ISO", "title": "t"}
    ids = [f"ISO {n}:2000" for n in range(50)]
    await cache.set_standards_batch(
        [(i, record) for i in ids], source="ISO", synced=True
    )
    other: list[tuple[str, StandardRecord]] = [
        (f"IEEE Std {n}-2000", record) for n in range(50)
    ]

    deleted, _ = await asyncio.gather(
        cache.delete_synced_standards("ISO", ids),
        cache.set_standards_batch(other, source="IEEE", synced=True),
    )

    assert deleted == 50


async def test_repair_forces_an_iso_and_iec_resync_for_c1_files(tmp_path: Path) -> None:
    """#675: ISO and IEC reparse an unchanged dump; IEEE does not."""
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    for body in ("ISO", "IEC", "IEEE"):
        await old.set_sync_run(
            body=body,
            upstream_ref="abc123",
            added=1,
            updated=0,
            unchanged=0,
            withdrawn=0,
            errors=[],
            started_at=1.0,
            finished_at=2.0,
        )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        await db.execute("DELETE FROM repairs WHERE name LIKE '675_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        refs = {
            body: (await upgraded.get_sync_run(body) or {}).get("upstream_ref")
            for body in ("ISO", "IEC", "IEEE")
        }
        assert refs == {"ISO": None, "IEC": None, "IEEE": "abc123"}
    finally:
        await upgraded.close()


async def test_repair_resyncs_cc_rows_a_resolve_unsynced(tmp_path: Path) -> None:
    """#496: a CC row the resolve path rewrote as live is synced again."""
    import aiosqlite

    db_path = tmp_path / "standards.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.close()
    # What the old resolve path left behind, written past the new guard.
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT INTO standards (identifier, data, cached_at, source, synced_at) "
            "VALUES (?, ?, ?, NULL, NULL)",
            (
                "BSI-CC-PP-0099-2017",
                '{"identifier": "BSI-CC-PP-0099-2017", "body": "CC"}',
                1.0,
            ),
        )
        await db.execute("DELETE FROM repairs WHERE name LIKE '496_%'")
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.list_synced_standard_ids("CC") == {"BSI-CC-PP-0099-2017"}
    finally:
        await upgraded.close()


async def test_repair_drops_patents_cached_with_flat_party_lists(
    tmp_path: Path,
) -> None:
    """#483: rows with the old flat lists go; rows in the new shape stay."""
    import aiosqlite

    db_path = tmp_path / "upgrade.db"
    old = ScholarCache(db_path)
    await old.open()
    await old.set_patent(
        "EP1.A1",
        {"title": "old", "applicants": ["A", "A [NL]"]},  # type: ignore[typeddict-item]  # pre-#483 shape
    )
    await old.set_patent(
        "EP2.A1",
        {"title": "old", "inventors": ["B", "B [NL]"]},  # type: ignore[typeddict-item]  # pre-#483 shape
    )
    await old.set_patent(
        "EP3.A1",
        {
            "title": "new",
            "applicants": {"original": ["A"], "standardised": ["A [NL]"]},
            "inventors": {"original": [], "standardised": []},
        },
    )
    await old.close()

    async with aiosqlite.connect(db_path) as db:
        # #727's repair drops every biblio row, which would hide what the
        # predicates under test keep; it has a test of its own.
        await db.execute(
            "DELETE FROM repairs WHERE name != ?",
            ("727_patent_parties_spelled_twice",),
        )
        await db.commit()

    upgraded = ScholarCache(db_path)
    await upgraded.open()
    try:
        assert await upgraded.get_patent("EP1.A1") is None
        assert await upgraded.get_patent("EP2.A1") is None
        assert await upgraded.get_patent("EP3.A1") is not None
    finally:
        await upgraded.close()


async def test_every_registered_repair_is_valid_sql(cache: ScholarCache) -> None:
    """A malformed statement would otherwise only surface on a user's upgrade."""
    assert set(_REPAIRS) == {
        "399_empty_patent_abstract",
        "405_legal_events_without_country",
        "403_book_isbn_empty_authors",
        "403_book_work_empty_authors",
        "400_nist_standard_under_foreign_identity",
        "444_patent_biblio_lowercase_kind",
        "444_patent_claims_lowercase_kind",
        "444_patent_descriptions_lowercase_kind",
        "444_patent_families_lowercase_kind",
        "444_patent_legal_lowercase_kind",
        "444_patent_citations_lowercase_kind",
        "479_move_standard_full_text",
        "479_resync_cc_rows",
        "479_strip_standard_full_text",
        "480_resync_relaton_bodies",
        "480_live_relaton_rows",
        "480_standards_search_results",
        "496_resync_cc_rows",
        "483_patent_parties_as_flat_lists",
        "641_live_relaton_rows",
        "641_standards_search_results",
        "639_live_nist_rows",
        "639_standards_search_results",
        "655_live_ietf_w3c_etsi_rows",
        "644_resync_iec",
        "487_standards_search_results",
        "598_live_nist_rows",
        "598_nist_sp_aliases",
        "598_standards_search_results",
        "653_standards_search_results",
        "674_standards_search_results",
        "675_resync_iso_iec",
        "701_empty_patent_claims",
        "701_empty_patent_descriptions",
        "44_patent_claims_as_markdown",
        "44_patent_descriptions_as_markdown",
        "727_patent_parties_spelled_twice",
        "649_live_w3c_rows",
        "649_standards_search_results",
        "643_resync_relaton_bodies",
        "643_live_relaton_rows",
        "651_live_etsi_rows",
        "651_standards_search_results",
        "820_standards_search_results",
    }
    for statement in _REPAIRS.values():
        await _conn(cache).execute(f"EXPLAIN {statement}")


async def test_open_provisions_the_repairs_ledger(cache: ScholarCache) -> None:
    """With no repairs registered, open() still provisions the ledger."""
    async with _conn(cache).execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='repairs'"
    ) as cur:
        assert await cur.fetchone() is not None


async def test_a_live_write_never_replaces_a_synced_standard(
    cache: ScholarCache,
) -> None:
    """#496: sync owns a synced row; a live write leaves it as it is."""
    synced: StandardRecord = {
        "identifier": "ISO 9001:2015",
        "body": "ISO",
        "title": "QMS",
    }
    await cache.set_standard("ISO 9001:2015", synced, source="ISO", synced=True)
    await cache.set_standard(
        "ISO 9001:2015", {"identifier": "ISO 9001:2015", "body": "ISO", "title": "x"}
    )
    assert await cache.list_synced_standard_ids("ISO") == {"ISO 9001:2015"}
    assert await cache.get_standard("ISO 9001:2015") == synced


async def test_live_and_sync_writes_still_replace_what_they_may(
    cache: ScholarCache,
) -> None:
    """A live row takes a newer live write, and a sync write replaces anything."""
    await cache.set_standard("RFC 9000", {"identifier": "RFC 9000", "title": "a"})
    await cache.set_standard("RFC 9000", {"identifier": "RFC 9000", "title": "b"})
    row = await cache.get_standard("RFC 9000")
    assert row is not None
    assert row["title"] == "b"

    await cache.set_standard(
        "ISO 1:2022", {"identifier": "ISO 1:2022", "title": "live"}
    )
    await cache.set_standard(
        "ISO 1:2022",
        {"identifier": "ISO 1:2022", "title": "synced"},
        source="ISO",
        synced=True,
    )
    await cache.set_standard(
        "ISO 1:2022",
        {"identifier": "ISO 1:2022", "title": "resynced"},
        source="ISO",
        synced=True,
    )
    row = await cache.get_standard("ISO 1:2022")
    assert row is not None
    assert row["title"] == "resynced"
    assert await cache.list_synced_standard_ids("ISO") == {"ISO 1:2022"}


async def test_a_live_batch_never_replaces_a_synced_standard(
    cache: ScholarCache,
) -> None:
    """The batch writer follows the same rule as set_standard."""
    synced: StandardRecord = {
        "identifier": "ISO 9001:2015",
        "body": "ISO",
        "title": "QMS",
    }
    await cache.set_standard("ISO 9001:2015", synced, source="ISO", synced=True)
    await cache.set_standards_batch(
        [("ISO 9001:2015", {"identifier": "ISO 9001:2015", "title": "x"})]
    )
    assert await cache.get_standard("ISO 9001:2015") == synced


async def test_set_book_by_work_if_absent_writes_a_missing_row(
    cache: ScholarCache,
) -> None:
    await cache.set_book_by_work_if_absent("OL1W", {"title": "A", "authors": []})
    assert await cache.get_book_by_work("OL1W") == {"title": "A", "authors": []}


async def test_set_book_by_work_if_absent_keeps_a_fresh_row(
    cache: ScholarCache,
) -> None:
    """A fresh row is left alone, whatever the incoming record holds (#451)."""
    await cache.set_book_by_work("OL1W", {"title": "A", "authors": ["Gamma"]})
    await cache.set_book_by_work_if_absent("OL1W", {"title": "A", "authors": []})
    assert await cache.get_book_by_work("OL1W") == {
        "title": "A",
        "authors": ["Gamma"],
    }


async def test_set_book_by_work_if_absent_replaces_a_stale_row(
    cache: ScholarCache,
) -> None:
    """A row past the work TTL reads as absent, so it is replaced."""
    await cache.set_book_by_work("OL1W", {"title": "old", "authors": ["Gamma"]})
    await _conn(cache).execute(
        "UPDATE books_openlibrary SET cached_at = 0 WHERE work_id = 'OL1W'"
    )
    await _conn(cache).commit()
    await cache.set_book_by_work_if_absent("OL1W", {"title": "new", "authors": []})
    assert await cache.get_book_by_work("OL1W") == {"title": "new", "authors": []}
