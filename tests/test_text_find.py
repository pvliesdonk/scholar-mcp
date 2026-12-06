"""Tests for finding a string in converted document text (#859)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scholar_mcp._text_find import (
    FindMatch,
    find_in_text,
    normalise,
    normalise_needle,
)

# Built with chr() so no editor or quoting layer can swap them for ASCII.
SOFT_HYPHEN = chr(0x00AD)
NBSP = chr(0x00A0)
LEFT_QUOTE = chr(0x201C)
RIGHT_QUOTE = chr(0x201D)
RIGHT_SINGLE = chr(0x2019)
EN_DASH = chr(0x2013)
EM_DASH = chr(0x2014)
SHARP_S = chr(0x00DF)
FI_LIGATURE = chr(0xFB01)

_DOCLING = Path(__file__).parent / "fixtures" / "docling"


def _spans(text: str, find: str, start: int = 0) -> list[tuple[str, bool]]:
    """Return each match's original text and whether it was exact."""
    return [
        (text[match.offset : match.end], match.exact)
        for match in find_in_text(text, find, start=start)
    ]


def test_exact_match_reports_original_offsets() -> None:
    text = "alpha beta gamma beta"

    assert find_in_text(text, "beta") == [
        FindMatch(6, 10, exact=True),
        FindMatch(17, 21, exact=True),
    ]


def test_case_differences_match_but_are_not_exact() -> None:
    text = "Zero Trust and zero trust"

    assert _spans(text, "zero trust") == [
        ("Zero Trust", False),
        ("zero trust", True),
    ]


def test_soft_hyphen_is_ignored_and_the_span_covers_it() -> None:
    text = f"the infor{SOFT_HYPHEN}mation model"

    assert _spans(text, "information") == [(f"infor{SOFT_HYPHEN}mation", False)]


def test_line_break_hyphenation_is_joined() -> None:
    text = "a hyphen-\nated word"

    assert _spans(text, "hyphenated word") == [("hyphen-\nated word", False)]


def test_hyphen_between_letters_joins_whatever_the_case() -> None:
    text = "the Smith-\nJones chronicle"

    assert _spans(text, "smithjones") == [("Smith-\nJones", False)]
    assert _spans(text, "Smith-Jones") == [("Smith-\nJones", False)]


def test_hyphen_left_with_a_space_matches_the_compound() -> None:
    """Docling leaves ``risk- based`` where a line broke at the hyphen (#868)."""
    text = "a risk- based approach and a risk-based one"

    assert _spans(text, "risk-based approach") == [("risk- based approach", False)]
    assert _spans(text, "risk-based") == [
        ("risk- based", False),
        ("risk-based", True),
    ]


def test_word_broken_with_a_hyphen_and_a_space_matches_the_word() -> None:
    assert _spans("good communi- cation", "communication") == [
        ("communi- cation", False)
    ]


def test_soft_hyphen_followed_by_a_space_is_removed_with_it() -> None:
    text = f"the infor{SOFT_HYPHEN} mation model"

    assert _spans(text, "information model") == [
        (f"infor{SOFT_HYPHEN} mation model", False)
    ]


def test_a_sign_never_disappears() -> None:
    text = "a drop of 5 degrees, x5 and x 5"

    assert _spans(text, "-5") == []
    assert _spans(text, "of -5 degrees") == []
    assert _spans(text, "x-5") == []
    assert _spans(text, "x - 5") == []


def test_signs_and_spaced_dashes_before_a_digit_are_unchanged() -> None:
    assert normalise("-5").text == "-5"
    assert normalise("of -5").text == "of -5"
    assert normalise("x - 5").text == "x - 5"
    assert _spans("only 5 and x5 here", "x - 5") == []


def test_dash_keeps_no_space_before_a_digit() -> None:
    """Docling leaves ``27001- 2022`` where a line broke after the dash."""
    text = "ISO/IEC 27001- 2022 and 2010- 2020"

    assert _spans(text, "27001-2022") == [("27001- 2022", False)]
    assert _spans(text, "2010-2020") == [("2010- 2020", False)]
    assert _spans(text, "270012022") == []
    assert list(normalise("M- 19").starts) == [0, 1, 3, 4]


def test_dash_keeps_no_space_before_a_letter_after_a_digit() -> None:
    text = "a 3- year plan"

    assert _spans(text, "3-year") == [("3- year", False)]
    assert _spans(text, "3year") == []


def test_a_range_matches_across_dash_style() -> None:
    text = f"from 2010{EN_DASH}2020"

    assert _spans(text, "2010-2020") == [(f"2010{EN_DASH}2020", False)]
    assert _spans(text, "20102020") == []


def test_whitespace_runs_and_no_break_spaces_collapse() -> None:
    text = f"risk{NBSP}management\n\n  framework"

    assert _spans(text, "risk management framework") == [
        (f"risk{NBSP}management\n\n  framework", False)
    ]


def test_curly_quotes_and_dashes_are_straightened() -> None:
    text = f"he said {LEFT_QUOTE}don{RIGHT_SINGLE}t{RIGHT_QUOTE} {EN_DASH} twice {EM_DASH} ok"

    assert _spans(text, 'said "don\'t" - twice - ok') == [
        (text[3:], False),
    ]


def test_case_folding_that_lengthens_a_character_keeps_offsets() -> None:
    text = f"Die Stra{SHARP_S}e, a {FI_LIGATURE}eld"

    assert _spans(text, "STRASSE") == [(f"Stra{SHARP_S}e", False)]
    assert _spans(text, "field") == [(f"{FI_LIGATURE}eld", False)]


def test_verbatim_match_is_not_counted_twice() -> None:
    text = "co-\noperate, and cooperate"

    # Each span is listed once: as exact where the text holds the string
    # verbatim, and as normalised only where it does not.
    assert _spans(text, "co-\noperate") == [
        ("co-\noperate", True),
        ("cooperate", False),
    ]
    assert _spans(text, "cooperate") == [
        ("co-\noperate", False),
        ("cooperate", True),
    ]


def test_matches_count_from_start_and_step_by_end() -> None:
    text = "x find y find z find"
    first = find_in_text(text, "find")

    stepped = find_in_text(text, "find", start=first[0].end)

    assert [match.offset for match in first] == [2, 9, 16]
    assert [match.offset for match in stepped] == [9, 16]


def test_no_match_is_an_empty_list() -> None:
    assert find_in_text("nothing here", "absent") == []


@pytest.mark.parametrize("find", ["", "   ", SOFT_HYPHEN, f" {NBSP}\n"])
def test_empty_find_is_refused(find: str) -> None:
    assert normalise_needle(find) == ""
    with pytest.raises(ValueError, match="empty"):
        find_in_text("some text", find)


def test_normalise_maps_every_character_to_its_origin() -> None:
    text = f"A{SOFT_HYPHEN}b  c-\nd"

    normalised = normalise(text, base=10)

    assert normalised.text == "ab cd"
    assert list(normalised.starts) == [10, 12, 13, 15, 18]


def test_real_conversion_double_spaced_justified_text() -> None:
    """Docling keeps justified text's double spaces; a quotation still matches."""
    text = (_DOCLING / "nist_sp800_207_front_matter.md").read_text(encoding="utf-8")
    quotation = "Certain commercial entities, equipment, or materials may be identified"

    matches = find_in_text(text, quotation)

    assert len(matches) == 1
    assert matches[0].exact is False
    assert text[matches[0].offset : matches[0].end] == (
        "Certain  commercial  entities,  equipment,  or  materials  may  be  identified"
    )


def test_real_conversion_exact_and_case_folded_match() -> None:
    text = (_DOCLING / "nist_sp800_207_front_matter.md").read_text(encoding="utf-8")

    exact = find_in_text(text, "Freedom of Information Act")
    folded = find_in_text(text, "freedom of information act")

    assert [(m.offset, m.end, m.exact) for m in exact] == [(1677, 1703, True)]
    assert [(m.offset, m.end, m.exact) for m in folded] == [(1677, 1703, False)]


def test_real_conversion_sentence_split_at_a_page_break() -> None:
    """A sentence docling split into two paragraphs matches across the gap."""
    text = (_DOCLING / "nist_sp800_207_components.md").read_text(encoding="utf-8")

    matches = find_in_text(text, "divided into its two logical components")

    assert len(matches) == 1
    assert text[matches[0].offset : matches[0].end] == (
        "divided into its\n\ntwo logical components"
    )


def test_real_conversion_hyphen_left_with_a_space() -> None:
    """Hyphens left with a space match, between letters and before a digit."""
    text = (_DOCLING / "nist_sp800_207_references.md").read_text(encoding="utf-8")

    letters = find_in_text(text, "https://www.whitehouse.gov/wp-content/uploads")
    digits = find_in_text(text, "OMB Memorandum M-19-03")

    assert len(letters) == 1
    assert letters[0].exact is False
    assert text[letters[0].offset : letters[0].end] == (
        "https://www.whitehouse.gov/wp- content/uploads"
    )
    assert len(digits) == 1
    assert digits[0].exact is False
    assert text[digits[0].offset : digits[0].end] == "OMB Memorandum M- 19-03"


def test_real_conversion_range_matches_across_dash_style() -> None:
    text = (_DOCLING / "nist_sp800_207_front_matter.md").read_text(encoding="utf-8")

    matches = find_in_text(text, f"NIST.SP.800{EN_DASH}207")

    assert len(matches) == 1
    assert text[matches[0].offset : matches[0].end] == "NIST.SP.800-207"
