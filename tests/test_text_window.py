"""Tests for bounded document text responses."""

import logging

import pytest
from fastmcp.exceptions import ToolError

from scholar_mcp._text_window import (
    DEFAULT_MAX_TEXT_CHARS,
    MAX_FIND_MATCHES,
    find_in_whole_field,
    page_text,
    require_find,
)


def test_page_text_bounds_default_response_and_points_to_next_page() -> None:
    text = "x" * (DEFAULT_MAX_TEXT_CHARS + 17)

    result = page_text(
        {"markdown": text},
        "markdown",
        text_offset=0,
        max_chars=DEFAULT_MAX_TEXT_CHARS + 1_000,
    )

    assert len(result["markdown"]) == DEFAULT_MAX_TEXT_CHARS
    assert result["text_offset"] == 0
    assert result["text_returned_chars"] == DEFAULT_MAX_TEXT_CHARS
    assert result["text_total_chars"] == len(text)
    assert result["text_truncated"] is True
    assert result["next_offset"] == DEFAULT_MAX_TEXT_CHARS


def test_page_text_returns_final_page_without_next_offset() -> None:
    text = "abcdefgh"

    result = page_text({"full_text": text}, "full_text", text_offset=3, max_chars=100)

    assert result["full_text"] == "defgh"
    assert result["text_offset"] == 3
    assert result["text_returned_chars"] == 5
    assert result["text_total_chars"] == 8
    assert result["text_truncated"] is True
    assert "next_offset" not in result


def test_page_text_null_limit_preserves_complete_response() -> None:
    result = page_text(
        {"markdown": "complete"}, "markdown", text_offset=-10, max_chars=None
    )

    assert result["markdown"] == "complete"
    assert result["text_offset"] == 0
    assert result["text_truncated"] is False
    assert "next_offset" not in result


def test_page_text_leaves_results_without_text_unchanged() -> None:
    result = {"error": "conversion_failed"}

    assert page_text(result, "markdown", text_offset=0, max_chars=10) is result


def test_page_text_with_find_starts_the_page_before_the_first_match() -> None:
    text = "a" * 1_000 + "needle" + "b" * 1_000

    result = page_text(
        {"markdown": text}, "markdown", text_offset=0, max_chars=500, find="NEEDLE"
    )

    assert result["text_offset"] == 800
    assert result["markdown"].startswith("a" * 200 + "needle")
    assert result["find_total"] == 1
    assert result["find_matches"] == [
        {
            "field": "markdown",
            "offset": 1_000,
            "end": 1_006,
            "exact": False,
            "context": "a" * 100 + "needle" + "b" * 100,
        }
    ]


def test_page_text_lead_in_never_pushes_the_match_off_a_small_page() -> None:
    text = "a" * 1_000 + "needle"

    result = page_text(
        {"markdown": text}, "markdown", text_offset=0, max_chars=20, find="needle"
    )

    assert result["text_offset"] == 990
    assert result["markdown"] == "a" * 10 + "needle"


def test_page_text_with_find_never_starts_before_text_offset() -> None:
    text = "needle " * 3

    result = page_text(
        {"markdown": text}, "markdown", text_offset=1, max_chars=None, find="needle"
    )

    assert result["text_offset"] == 1
    assert [m["offset"] for m in result["find_matches"]] == [7, 14]


def test_page_text_lists_twenty_matches_and_counts_them_all() -> None:
    text = "hit " * 25

    first = page_text(
        {"markdown": text}, "markdown", text_offset=0, max_chars=None, find="hit"
    )
    rest = page_text(
        {"markdown": text},
        "markdown",
        text_offset=first["find_matches"][-1]["end"],
        max_chars=None,
        find="hit",
    )

    assert first["find_total"] == 25
    assert len(first["find_matches"]) == MAX_FIND_MATCHES
    assert rest["find_total"] == 5
    assert rest["find_matches"][0]["offset"] == 80


def test_page_text_without_a_match_returns_the_normal_page() -> None:
    result = page_text(
        {"full_text": "abcdefgh"},
        "full_text",
        text_offset=3,
        max_chars=100,
        find="zzz",
    )

    assert result["full_text"] == "defgh"
    assert result["text_offset"] == 3
    assert result["find_total"] == 0
    assert result["find_matches"] == []


def test_page_text_without_the_field_adds_no_find_fields() -> None:
    result = {"error": "conversion_failed"}

    assert (
        page_text(result, "markdown", text_offset=0, max_chars=10, find="x") is result
    )


def test_find_in_whole_field_appends_after_paged_matches_and_caps() -> None:
    paged = page_text(
        {"description": "hit " * 15, "claims": "1. A hit. 2. Another hit." * 4},
        "description",
        text_offset=0,
        max_chars=None,
        find="hit",
    )

    result = find_in_whole_field(paged, "claims", "hit")

    assert result["find_total"] == 15 + 8
    assert len(result["find_matches"]) == MAX_FIND_MATCHES
    assert [m["field"] for m in result["find_matches"]][14:16] == [
        "description",
        "claims",
    ]
    assert result["find_matches"][15]["offset"] == 5


def test_find_in_whole_field_alone_when_the_paged_field_is_absent() -> None:
    result = find_in_whole_field({"claims": "1. A widget."}, "claims", "WIDGET")

    assert result["find_total"] == 1
    assert result["find_matches"][0]["field"] == "claims"
    assert "text_offset" not in result


def test_find_in_whole_field_without_find_or_field_is_unchanged() -> None:
    result = {"claims": "1. A widget."}

    assert find_in_whole_field(result, "claims", None) is result
    assert find_in_whole_field(result, "description", "widget") is result


@pytest.mark.parametrize("find", ["", " \n ", chr(0x00AD)])
def test_require_find_refuses_an_empty_find(find: str) -> None:
    with pytest.raises(ToolError, match="holds no text to search for") as raised:
        require_find(find, "get_standard")

    assert raised.value.log_level == logging.INFO
    assert "Call get_standard again with find set to" in str(raised.value)


def test_require_find_accepts_none_and_text() -> None:
    require_find(None, "get_standard")
    require_find("quotation", "get_standard")
