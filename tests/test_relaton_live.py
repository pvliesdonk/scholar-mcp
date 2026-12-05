"""Tests for _relaton_live: slug helper + single-file live fetcher."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
import respx

ISO_9001_YAML = """
docidentifier:
  - content: "ISO 9001:2015"
    type: "ISO"
    primary: true
title:
  - content: "Quality management systems — Requirements"
    language: "en"
    format: "text/plain"
    type: "main"
status:
  stage:
    content: "60"
  substage:
    content: "60"
source:
  - type: "src"
    content: "https://www.iso.org/standard/62085.html"
"""

IEC_62443_YAML = """
docidentifier:
  - content: "IEC 62443-3-3:2020"
    type: "IEC"
    primary: true
title:
  - content: "Industrial communication networks — IT security"
    language: "en"
    format: "text/plain"
    type: "main"
status:
  stage:
    content: "60"
  substage:
    content: "60"
source:
  - type: "src"
    content: "https://webstore.iec.ch/publication/1234"
"""


def test_identifier_to_slug_iso() -> None:
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert _identifier_to_relaton_slug("ISO 9001:2015") == "iso-9001-2015"


def test_identifier_to_slug_iso_iec_joint() -> None:
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert _identifier_to_relaton_slug("ISO/IEC 27001:2022") == "iso-iec-27001-2022"


def test_identifier_to_slug_iec() -> None:
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert _identifier_to_relaton_slug("IEC 62443-3-3:2020") == "iec-62443-3-3-2020"


def test_identifier_to_slug_with_amendment() -> None:
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert (
        _identifier_to_relaton_slug("ISO 9001:2015/Amd 1:2020")
        == "iso-9001-2015-amd-1-2020"
    )


def test_identifier_to_slug_returns_none_for_non_iso_iec() -> None:
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert _identifier_to_relaton_slug("RFC 9000") is None


def test_identifier_to_slug_rejects_compact_no_separator() -> None:
    """Compact form 'ISO9001' without a separator is rejected."""
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert _identifier_to_relaton_slug("ISO9001") is None
    assert _identifier_to_relaton_slug("IEC62443") is None


def _answer(
    calls: list[str], name: str, status: int, **kwargs: Any
) -> Callable[[httpx.Request], httpx.Response]:
    """Return a respx side effect that records *name*, then answers *status*."""

    def side_effect(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        calls.append(name)
        return httpx.Response(status, **kwargs)

    return side_effect


@pytest.mark.asyncio
async def test_live_fetch_iso_hit() -> None:
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    with respx.mock(assert_all_called=False) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iso-9001-2015.yaml"
        ).mock(return_value=httpx.Response(200, text=ISO_9001_YAML))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("ISO 9001:2015")

    assert record is not None
    assert record["identifier"] == "ISO 9001:2015"
    assert record["body"] == "ISO"


@pytest.mark.asyncio
async def test_live_fetch_falls_back_to_iec_when_iso_404() -> None:
    """For an ISO-prefixed identifier, ISO repo is tried first.

    When ISO returns 404, the fetcher falls back to the IEC repo.
    """
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    call_order: list[str] = []

    with respx.mock(assert_all_called=True) as router:
        # ISO repo is called first and returns 404
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iso-9001-2015.yaml"
        ).mock(side_effect=_answer(call_order, "iso", 404))
        # IEC repo is called as fallback and succeeds
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iso-9001-2015.yaml"
        ).mock(side_effect=_answer(call_order, "iec", 200, text=ISO_9001_YAML))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("ISO 9001:2015")

    assert record is not None
    assert record["identifier"] == "ISO 9001:2015"
    # ISO repo was attempted first, then IEC as fallback
    assert call_order == ["iso", "iec"], f"Expected ISO then IEC, got: {call_order}"


@pytest.mark.asyncio
async def test_live_fetch_falls_back_to_iso_when_iec_404() -> None:
    """For an IEC-prefixed identifier, IEC repo is tried first.

    When IEC returns 404, the fetcher falls back to the ISO repo.
    """
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    call_order: list[str] = []

    with respx.mock(assert_all_called=True) as router:
        # IEC repo is called first and returns 404
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iec-62443-3-3-2020.yaml"
        ).mock(side_effect=_answer(call_order, "iec", 404))
        # ISO repo is called as fallback and succeeds
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iec-62443-3-3-2020.yaml"
        ).mock(side_effect=_answer(call_order, "iso", 200, text=IEC_62443_YAML))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("IEC 62443-3-3:2020")

    assert record is not None
    assert record["body"] == "IEC"
    # IEC repo was attempted first, then ISO as fallback
    assert call_order == ["iec", "iso"], f"Expected IEC then ISO, got: {call_order}"


@pytest.mark.asyncio
async def test_live_fetch_returns_stub_when_both_404() -> None:
    """Neither repo has the slug → stub record with full_text_available=False."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    with respx.mock(assert_all_called=False) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iso-99999-2099.yaml"
        ).mock(return_value=httpx.Response(404))
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iso-99999-2099.yaml"
        ).mock(return_value=httpx.Response(404))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("ISO 99999:2099")

    assert record is not None
    assert record["identifier"] == "ISO 99999:2099"
    assert record["full_text_available"] is False
    assert record["title"] == ""
    assert record["status"] == "unknown"


@pytest.mark.asyncio
async def test_live_fetch_returns_none_for_non_slugifiable_id() -> None:
    """Identifiers the slug helper can't handle → None (not stub)."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    async with httpx.AsyncClient() as http:
        fetcher = RelatonLiveFetcher(http=http)
        result = await fetcher.get("RFC 9000")

    assert result is None


@pytest.mark.asyncio
async def test_live_fetch_returns_stub_on_server_error() -> None:
    """Non-404 server errors (5xx) are handled: stub is returned when all repos fail."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iso-9001-2015.yaml"
        ).mock(return_value=httpx.Response(500))
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iso-9001-2015.yaml"
        ).mock(return_value=httpx.Response(500))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            result = await fetcher.get("ISO 9001:2015")

    # Both repos returned 5xx → fall through to stub
    assert result is not None
    assert result["title"] == ""
    assert result["full_text_available"] is False
    assert result["identifier"] == "ISO 9001:2015"
    assert result["status"] == "unknown"


@pytest.mark.asyncio
async def test_live_fetch_returns_stub_on_yaml_parse_error() -> None:
    """Invalid YAML response is caught; stub is returned when all repos fail."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    bad_yaml = "!!bad\n  yaml: [\n  not closed"

    with respx.mock(assert_all_called=True) as router:
        # ISO repo returns malformed YAML
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iso-9001-2015.yaml"
        ).mock(return_value=httpx.Response(200, text=bad_yaml))
        # IEC repo returns 404
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iso-9001-2015.yaml"
        ).mock(return_value=httpx.Response(404))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            result = await fetcher.get("ISO 9001:2015")

    # YAMLError caught in ISO repo + 404 from IEC → stub
    assert result is not None
    assert result["title"] == ""
    assert result["full_text_available"] is False
    assert result["identifier"] == "ISO 9001:2015"
    assert result["status"] == "unknown"


@pytest.mark.asyncio
async def test_live_fetcher_search_returns_cache_results() -> None:
    """search() delegates to cache.search_synced_standards with source=None."""
    from unittest.mock import AsyncMock

    from scholar_mcp._record_types import StandardRecord
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    record: StandardRecord = {
        "identifier": "ISO 9001:2015",
        "title": "Quality management systems",
        "body": "ISO",
        "status": "published",
        "full_text_available": False,
    }
    mock_cache = AsyncMock()
    mock_cache.search_synced_standards = AsyncMock(return_value=[record])

    async with httpx.AsyncClient() as http:
        fetcher = RelatonLiveFetcher(http=http, cache=mock_cache)
        results = await fetcher.search("9001", limit=5)

    mock_cache.search_synced_standards.assert_awaited_once_with(
        "9001", source=None, limit=5
    )
    assert len(results) == 1
    assert results[0]["identifier"] == "ISO 9001:2015"


@pytest.mark.asyncio
async def test_live_fetcher_search_forwards_source_filter() -> None:
    """search() forwards the source= __init__ kwarg to the cache."""
    from unittest.mock import AsyncMock

    from scholar_mcp._relaton_live import RelatonLiveFetcher

    mock_cache = AsyncMock()
    mock_cache.search_synced_standards = AsyncMock(return_value=[])

    async with httpx.AsyncClient() as http:
        fetcher = RelatonLiveFetcher(http=http, cache=mock_cache, source="IEC")
        await fetcher.search("62443", limit=3)

    mock_cache.search_synced_standards.assert_awaited_once_with(
        "62443", source="IEC", limit=3
    )


@pytest.mark.asyncio
async def test_live_fetcher_search_returns_empty_without_cache() -> None:
    """search() returns [] when no cache is provided."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    async with httpx.AsyncClient() as http:
        fetcher = RelatonLiveFetcher(http=http)
        results = await fetcher.search("9001")

    assert results == []


@pytest.mark.parametrize(
    ("identifier", "slug"),
    [
        # The resolver strips "Std"; the v2 file keeps it (#641).
        ("IEEE 1003.1-2024", "ieee-std-1003-1-2024"),
        ("IEEE C37.60-2018", "ieee-std-c37-60-2018"),
        ("IEEE Std 1588-2019", "ieee-std-1588-2019"),
        ("IEEE P802.11ai", "ieee-p802-11ai"),
        ("IEC/IEEE 61588-2021", "iec-ieee-61588-2021"),
        ("ISO/IEC/IEEE 42010-2011", "iso-iec-ieee-42010-2011"),
        ("ISO/TR 20693:2019", "iso-tr-20693-2019"),
        # + & _ [ ] survive in v2 filenames.
        ("IEC 60601-1:2005+AMD1:2012 CSV", "iec-60601-1-2005+amd1-2012-csv"),
    ],
)
def test_identifier_to_slug_matches_v2_filenames(identifier: str, slug: str) -> None:
    """Every body names its v2 files the same lowercase-hyphen way."""
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert _identifier_to_relaton_slug(identifier) == slug


def test_identifier_to_slug_rejects_compact_ieee() -> None:
    from scholar_mcp._relaton_live import _identifier_to_relaton_slug

    assert _identifier_to_relaton_slug("IEEE1003") is None


@pytest.mark.asyncio
async def test_live_fetch_ieee_hit() -> None:
    """Mocked 200 → parses to full IEEE record."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    ieee_yaml = """
docidentifier:
  - content: "IEEE 1003.1-2024"
    type: "IEEE"
    primary: true
title:
  - content: "POSIX Base Specifications"
    format: "text/plain"
    type: "main"
status:
  stage:
    content: "60"
  substage:
    content: "60"
source:
  - type: "src"
    content: "https://ieeexplore.ieee.org/document/10555529"
"""

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-ieee/v2/data/ieee-std-1003-1-2024.yaml"
        ).mock(return_value=httpx.Response(200, text=ieee_yaml))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http, source="IEEE")
            record = await fetcher.get("IEEE 1003.1-2024")

    assert record is not None
    assert record["identifier"] == "IEEE 1003.1-2024"
    assert record["body"] == "IEEE"
    assert "POSIX" in record["title"]


@pytest.mark.asyncio
async def test_live_fetch_ieee_joint_falls_back_to_iso() -> None:
    """ISO/IEC/IEEE joint: IEEE 404 → ISO repo 200 wins."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    joint_yaml = """
docidentifier:
  - content: "ISO/IEC/IEEE 42010-2011"
    type: "IEEE"
    primary: true
  - content: "ISO/IEC/IEEE 42010:2011"
    type: "ISO"
    primary: true
  - content: "ISO/IEC/IEEE 42010:2011"
    type: "IEC"
    primary: true
title:
  - content: "Architecture description"
    format: "text/plain"
    type: "main"
status:
  stage:
    content: "60"
  substage:
    content: "60"
"""

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-ieee/v2/data/iso-iec-ieee-42010-2011.yaml"
        ).mock(return_value=httpx.Response(404))
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iso-iec-ieee-42010-2011.yaml"
        ).mock(return_value=httpx.Response(200, text=joint_yaml))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("ISO/IEC/IEEE 42010-2011")

    assert record is not None
    assert record["body"] == "ISO/IEC/IEEE"


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_fetch_ieee_1003_1_2024_real() -> None:
    """Smoke test: fetch a known IEEE standard from the real repo."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    async with httpx.AsyncClient(timeout=30.0) as http:
        fetcher = RelatonLiveFetcher(http=http)
        record = await fetcher.get("IEEE 1003.1-2024")

    assert record is not None
    assert record["identifier"] == "IEEE Std 1003.1-2024"
    assert record["body"] == "IEEE"
    assert record["title"]


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_fetch_iso_9001_2015_real() -> None:
    """Smoke test: hit the real ISO Relaton repo to catch schema drift.

    Regression guard for the docid/docidentifier schema-key bug that
    caused live-fetching real ISO standards to silently return stubs.
    Not run by default; enable with `pytest -m live`.
    """
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    async with httpx.AsyncClient(timeout=30.0) as http:
        fetcher = RelatonLiveFetcher(http=http)
        record = await fetcher.get("ISO 9001:2015")

    assert record is not None
    assert record["identifier"] == "ISO 9001:2015"
    assert record["body"] == "ISO"
    assert record["title"]
    assert "Quality management" in record["title"]


@pytest.mark.asyncio
async def test_live_fetch_ieee_all_repos_fail_returns_stub() -> None:
    """IEEE identifier, IEEE repo 404 → stub with body='IEEE'."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-ieee/v2/data/ieee-std-1003-1-2024.yaml"
        ).mock(return_value=httpx.Response(404))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("IEEE 1003.1-2024")

    assert record is not None
    assert record["identifier"] == "IEEE 1003.1-2024"
    assert record["body"] == "IEEE"
    assert record["title"] == ""
    assert record["full_text_available"] is False
    assert record["status"] == "unknown"


@pytest.mark.asyncio
async def test_live_fetch_iec_ieee_all_repos_fail_returns_stub() -> None:
    """IEC/IEEE identifier, all repos 404 → stub with body='IEC/IEEE'.

    Also exercises the IEC/IEEE branch of _repo_order_for (IEEE repo
    tried first, then IEC).
    """
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-ieee/v2/data/iec-ieee-61588-2021.yaml"
        ).mock(return_value=httpx.Response(404))
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iec-ieee-61588-2021.yaml"
        ).mock(return_value=httpx.Response(404))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("IEC/IEEE 61588-2021")

    assert record is not None
    assert record["identifier"] == "IEC/IEEE 61588-2021"
    assert record["body"] == "IEC/IEEE"
    assert record["title"] == ""


@pytest.mark.asyncio
async def test_live_fetch_iso_iec_ieee_all_repos_fail_returns_stub() -> None:
    """ISO/IEC/IEEE triple-joint, all three repos 404 → stub with body='ISO/IEC/IEEE'."""
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-ieee/v2/data/iso-iec-ieee-42010-2011.yaml"
        ).mock(return_value=httpx.Response(404))
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iso/v2/data/iso-iec-ieee-42010-2011.yaml"
        ).mock(return_value=httpx.Response(404))
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iso-iec-ieee-42010-2011.yaml"
        ).mock(return_value=httpx.Response(404))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("ISO/IEC/IEEE 42010-2011")

    assert record is not None
    assert record["identifier"] == "ISO/IEC/IEEE 42010-2011"
    assert record["body"] == "ISO/IEC/IEEE"


@pytest.mark.asyncio
async def test_live_fetch_iec_ieee_iec_repo_wins() -> None:
    """IEC/IEEE identifier: IEEE repo 404 → IEC repo 200 (fallback path).

    Exercises the second element of the IEC/IEEE repo-order list.
    """
    from scholar_mcp._relaton_live import RelatonLiveFetcher

    iec_ieee_yaml = """
docidentifier:
  - content: "IEC/IEEE 61588-2021"
    type: "IEEE"
    primary: true
  - content: "IEC/IEEE 61588-2021"
    type: "IEC"
    primary: true
title:
  - content: "Precision clock synchronization"
    format: "text/plain"
    type: "main"
status:
  stage:
    content: "60"
  substage:
    content: "60"
"""

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-ieee/v2/data/iec-ieee-61588-2021.yaml"
        ).mock(return_value=httpx.Response(404))
        router.get(
            "https://raw.githubusercontent.com/relaton/relaton-data-iec/v2/data/iec-ieee-61588-2021.yaml"
        ).mock(return_value=httpx.Response(200, text=iec_ieee_yaml))

        async with httpx.AsyncClient() as http:
            fetcher = RelatonLiveFetcher(http=http)
            record = await fetcher.get("IEC/IEEE 61588-2021")

    assert record is not None
    assert record["body"] == "IEC/IEEE"
    assert "Precision clock" in record["title"]
