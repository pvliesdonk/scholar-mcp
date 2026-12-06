"""Find a string in converted document text, verbatim or normalised (#859).

Converted Markdown differs from the words a reader quotes in ways that do not
change the text: soft hyphens, hyphens left at a line break, runs of
whitespace, curly quotes, dash variants and case. Matching first looks for the
string verbatim, then for it after normalising both sides. Normalising keeps,
for every character it produces, the offset of the original character it came
from, so every match is reported in offsets of the original text.
"""

from __future__ import annotations

import re
from array import array
from bisect import bisect_left
from dataclasses import dataclass

# Characters replaced one for one: curly quotes and primes become straight
# quotes; Unicode hyphens, en and em dashes and the minus sign become "-".
_FOLD_TABLE = str.maketrans(
    {
        **dict.fromkeys("\u2018\u2019\u201a\u201b\u2032\u2035", "'"),
        **dict.fromkeys("\u201c\u201d\u201e\u201f\u2033\u2036", '"'),
        **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-"),
    }
)

# The hyphen and the dashes the fold table maps to "-", a letter, and a
# letter or digit.
_DASH = r"[-\u2010-\u2015\u2212]"
_LETTER = r"[^\W\d_]"
_ALNUM = r"[^\W_]"

# The stretches normalising rewrites, each named for what it becomes:
# - ``shy``: a soft hyphen with any whitespace after it, removed;
# - ``join``: a hyphen or dash between two letters, with any whitespace
#   after it, removed (``risk- based`` becomes ``riskbased``);
# - ``keep``: any other hyphen or dash with a letter or digit before it,
#   whitespace after it and a letter or digit next, kept as ``-`` without
#   the whitespace (``M- 19-03`` becomes ``m-19-03``, ``3- year``
#   becomes ``3-year``); ``join`` comes first, so letters on both sides
#   still remove the dash;
# - ``space``: a run of whitespace, one space. ``\s`` includes the
#   no-break space and line breaks.
# Any other dash is not special and stays, so a sign or a range (``-5``,
# ``x - 5``, ``2010-2020``) never disappears.
_SPECIAL_RE = re.compile(
    rf"(?P<shy>\u00ad\s*)"
    rf"|(?P<join>(?<={_LETTER}){_DASH}\s*(?={_LETTER}))"
    rf"|(?P<keep>(?<={_ALNUM}){_DASH}\s+(?={_ALNUM}))"
    rf"|(?P<space>\s+)"
)
_SPECIAL_PIECES = {"shy": "", "join": "", "keep": "-", "space": " "}


@dataclass(frozen=True)
class NormalisedText:
    """Text after normalising, with each character's original offset.

    Attributes:
        text: The normalised text.
        starts: For each character of ``text``, the offset in the original
            text of the character it came from. A collapsed whitespace run
            maps to the run's first character.
    """

    text: str
    starts: array[int]


@dataclass(frozen=True)
class FindMatch:
    """One occurrence of the searched string, in original-text offsets.

    Attributes:
        offset: Offset of the match's first character.
        end: Offset just past the match's last character.
        exact: Whether the original text holds the string verbatim there.
    """

    offset: int
    end: int
    exact: bool


def _fold_chunk(chunk: str, base: int, out: list[str], starts: array[int]) -> None:
    """Append a chunk with no special characters, folded, to *out*.

    Args:
        chunk: Original text holding nothing the special-character pattern
            matches.
        base: Offset of the chunk in the original text.
        out: Normalised pieces so far; extended in place.
        starts: Original offsets so far; extended in place.
    """
    folded = chunk.translate(_FOLD_TABLE).casefold()
    if len(folded) == len(chunk):
        out.append(folded)
        starts.extend(range(base, base + len(chunk)))
        return
    # Case folding lengthened a character (German sharp s, the fi ligature):
    # map each produced character back to the one it came from.
    for index, char in enumerate(chunk):
        piece = char.translate(_FOLD_TABLE).casefold()
        out.append(piece)
        starts.extend([base + index] * len(piece))


def normalise(text: str, *, base: int = 0) -> NormalisedText:
    """Normalise *text* for matching, keeping each character's origin.

    A soft hyphen is removed with any whitespace after it, and so is a
    hyphen or dash between two letters (``risk- based`` and ``risk-based``
    both become ``riskbased``). Any other dash between a letter or digit
    and whitespace, with a letter or digit next, stays and loses the
    whitespace: ``M- 19-03`` becomes ``m-19-03`` and ``3- year`` becomes
    ``3-year``.
    Whitespace runs (no-break spaces and line breaks included) become one
    space, curly quotes and primes become straight, every other dash
    becomes ``-``, and case is folded.

    Args:
        text: The text to normalise.
        base: Offset added to every reported origin, for text that is a
            slice of a longer document.

    Returns:
        The normalised text and the original offset of each character.
    """
    out: list[str] = []
    starts: array[int] = array("q")
    cursor = 0
    for match in _SPECIAL_RE.finditer(text):
        _fold_chunk(text[cursor : match.start()], base + cursor, out, starts)
        piece = _SPECIAL_PIECES[str(match.lastgroup)]
        if piece:
            out.append(piece)
            starts.append(base + match.start())
        cursor = match.end()
    _fold_chunk(text[cursor:], base + cursor, out, starts)
    return NormalisedText("".join(out), starts)


def normalise_needle(find: str) -> str:
    """Normalise a search string the way :func:`normalise` treats the text.

    Args:
        find: The string the caller asked for.

    Returns:
        The normalised string without leading or trailing spaces; empty when
        *find* holds nothing but whitespace and soft hyphens.
    """
    return normalise(find).text.strip()


def _occurrences(haystack: str, needle: str, start: int) -> list[int]:
    """Return where *needle* starts in *haystack*, without overlaps.

    Args:
        haystack: Text to search.
        needle: Non-empty string to look for.
        start: Index at which the search starts.

    Returns:
        The start index of each non-overlapping occurrence, ascending.
    """
    found: list[int] = []
    position = haystack.find(needle, start)
    while position != -1:
        found.append(position)
        position = haystack.find(needle, position + len(needle))
    return found


def _normalised_matches(text: str, needle: str, start: int) -> list[FindMatch]:
    """Return the matches of a normalised *needle* in ``text[start:]``.

    Args:
        text: The original text.
        needle: A non-empty normalised search string.
        start: Offset in *text* at which matching starts.

    Returns:
        Each match in original-text offsets, marked not exact.
    """
    normalised = normalise(text[start:], base=start)
    starts = normalised.starts
    return [
        FindMatch(starts[hit], starts[hit + len(needle) - 1] + 1, exact=False)
        for hit in _occurrences(normalised.text, needle, 0)
    ]


def _overlaps(match: FindMatch, exact: list[FindMatch], ends: list[int]) -> bool:
    """Return whether *match* overlaps any of the sorted *exact* matches.

    Args:
        match: The match to test.
        exact: Non-overlapping exact matches, sorted by offset.
        ends: The ``end`` of each of *exact*, in the same order.

    Returns:
        True when *match* shares at least one character with an exact match.
    """
    index = bisect_left(ends, match.offset + 1)
    return index < len(exact) and exact[index].offset < match.end


def find_in_text(text: str, find: str, *, start: int = 0) -> list[FindMatch]:
    """Find every occurrence of *find* in *text* from offset *start* on.

    Verbatim occurrences come back as ``exact`` matches. Occurrences found
    only after normalising both strings (see :func:`normalise`) are added
    where they do not overlap a verbatim one. Offsets are in *text*.

    Args:
        text: The original text.
        find: The string to look for.
        start: Offset at which matching starts; earlier matches are skipped.

    Returns:
        Every match, in document order.

    Raises:
        ValueError: *find* is empty after normalising.
    """
    needle = normalise_needle(find)
    if not needle:
        raise ValueError("find is empty after normalising")
    exact = [
        FindMatch(hit, hit + len(find), exact=True)
        for hit in _occurrences(text, find, start)
    ]
    ends = [match.end for match in exact]
    loose = [
        match
        for match in _normalised_matches(text, needle, start)
        if not _overlaps(match, exact, ends)
    ]
    return sorted([*exact, *loose], key=lambda match: match.offset)
