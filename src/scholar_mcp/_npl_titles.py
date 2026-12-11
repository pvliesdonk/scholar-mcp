"""Identify the paper a patent's non-patent literature names (#59).

Two routes beyond the DOI. An arXiv identifier in the citation text is exact
and joins the DOI batch. Otherwise the title is guessed from the text and
looked up along the ``paper.search.known_item`` route (#951): Semantic
Scholar's title match where the deployment has an S2 key, then CrossRef's
``query.bibliographic``, then OpenAlex's ``search.title`` where it has an
OpenAlex key. A source that is throttled is skipped, so a throttled S2 no
longer leaves the titles unmatched. The single best hit is returned as an
unconfirmed ``candidate``: each source always answers with its closest
title, so a generic title such as "Deep learning" matches an unrelated paper
of that name. How the sources behave is in
``docs/design/reference/semantic-scholar-api.md`` and
``docs/design/reference/crossref-search-and-limits.md``; the choices are in
``docs/design/patent-npl-resolution.md``.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from ._providers import RouteResult


logger = logging.getLogger(__name__)

# A new-style arXiv identifier after a marker: "arXiv:1704.04861",
# "abs/1704.04861", or the DataCite DOI form "10.48550/arXiv.1610.02357".
_ARXIV_RE = re.compile(r"(?:arxiv[:.]\s*|abs/)(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
_ARXIV_DOI_PREFIX = "10.48550/arxiv."

# EPO appends where a citation was found: "* citation found in description *".
_EPO_NOTE_RE = re.compile(r"\*[^*]*\*\s*$")
_QUOTED_RE = re.compile(r"[\"“„]([^\"“”„]{10,300})[\"”“]")
# How far into a citation the author list may run.
_MAX_AUTHORS_CHARS = 200
# "Lee KB, Cheon S (2017) Title; Venue" (short style).
_BRACKETED_YEAR_RE = re.compile(r"\((?:19|20)\d\d\)")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "in",
        "into",
        "of",
        "on",
        "or",
        "the",
        "to",
        "via",
        "with",
        "using",
    ]
)
_WEB_MARKERS = ("wikipedia", "http://", "https://", "www.")

# A candidate must share this share of significant words with the guess, in
# both directions, so neither a longer nor a shorter title slips through.
_MIN_OVERLAP = 0.8
_MIN_TITLE_WORDS = 3
# A preprint and its publication can be a year apart.
_YEAR_TOLERANCE = 1
# Title lookups spend the rate budgets every client of this server shares.
MAX_TITLE_MATCHES = 10


def extract_arxiv_id(text: str, doi: str | None) -> str | None:
    """Return the arXiv identifier a citation names, or None.

    Args:
        text: Free-text citation.
        doi: The DOI found in it, if any; an arXiv DataCite DOI counts.

    Returns:
        The identifier, such as ``1704.04861``, without its version.
    """
    if doi and doi.lower().startswith(_ARXIV_DOI_PREFIX):
        return doi[len(_ARXIV_DOI_PREFIX) :].split("v")[0]
    match = _ARXIV_RE.search(text)
    return match.group(1) if match else None


def _clean(text: str) -> str:
    """Strip EPO's list dash and trailing location note from a citation.

    Args:
        text: Raw citation string.

    Returns:
        The citation proper.
    """
    text = _EPO_NOTE_RE.sub("", text).strip()
    return text[2:].strip() if text.startswith("- ") else text


def _first_sentence(text: str) -> str:
    """Cut a title off at the first sentence or field break.

    Args:
        text: Text that starts with the title.

    Returns:
        The text up to the first ". ", ";" or ". In:".
    """
    return re.split(r"\.(?:\s|$)|;", text, maxsplit=1)[0].strip()


def _after_authors(text: str) -> str | None:
    """Return what follows the author list in ``AUTHORS: Title. In: …``.

    The author list ends at the first ": " within its first
    :data:`_MAX_AUTHORS_CHARS` characters, except one after the word "In",
    which introduces the containing work. Plain string scanning, so the time
    stays linear in the length of the citation.

    Args:
        text: Cleaned citation string.

    Returns:
        The text after the author list, or ``None``.
    """
    start = 0
    while True:
        colon = text.find(": ", start, _MAX_AUTHORS_CHARS + 2)
        if colon < 2:
            return None
        words = text[:colon].split()
        if words and words[-1] != "In":
            return text[colon + 2 :].strip() or None
        start = colon + 2


def _after_bracketed_year(text: str) -> str | None:
    """Return what follows a bracketed year in ``AUTHORS (2017) Title;``.

    Args:
        text: Cleaned citation string.

    Returns:
        The text after the year, or ``None``.
    """
    match = _BRACKETED_YEAR_RE.search(text)
    if match is None:
        return None
    return text[match.end() :].lstrip(" ;") or None


def guess_title(raw: str) -> str | None:
    """Guess the title of the work a citation string names.

    Takes a quoted title when there is one; otherwise tries the text after
    the author list (``AUTHORS: Title.``), then the text after a bracketed
    year (``(2017) Title;``).

    Args:
        raw: Raw citation string from EPO.

    Returns:
        The guessed title, or ``None`` when no pattern fits or it is too
        short to look up.
    """
    text = _clean(raw)
    quoted = _QUOTED_RE.search(text)
    # A quoted title is the title: what follows the authors is then the
    # quoted string plus dates and publishers, not a better guess.
    candidates = [quoted.group(1)] if quoted else []
    if not quoted:
        for rest in (_after_authors(text), _after_bracketed_year(text)):
            if rest:
                candidates.append(_first_sentence(rest))
    for title in candidates:
        if len(_significant_words(title)) >= _MIN_TITLE_WORDS:
            return title
    return None


def _significant_words(text: str) -> set[str]:
    """Return the lower-case words of a title, without stop words.

    Args:
        text: A title.

    Returns:
        The set of significant words; numbers such as years do not count.
    """
    words = _WORD_RE.findall(text.lower())
    return {w for w in words if w not in _STOPWORDS and not w.isdigit()}


def _plausible(candidate: dict[str, Any], title: str, raw: str) -> bool:
    """Check a title-match hit against the citation it should match.

    Args:
        candidate: The paper a source matched.
        title: The guessed title.
        raw: The raw citation string.

    Returns:
        True when the titles share most significant words both ways and,
        if the citation names years, the paper's year is within a year of one.
    """
    guessed = _significant_words(title)
    found = _significant_words(candidate.get("title") or "")
    if not guessed or not found:
        return False
    shared = len(guessed & found)
    if shared / len(guessed) < _MIN_OVERLAP or shared / len(found) < _MIN_OVERLAP:
        return False
    years = [int(y) for y in _YEAR_RE.findall(raw)]
    year = candidate.get("year")
    if years and year is not None:
        return any(abs(year - y) <= _YEAR_TOLERANCE for y in years)
    return True


def _wants_title_match(entry: dict[str, Any]) -> bool:
    """Say whether an NPL entry should be looked up by title.

    Args:
        entry: A resolved NPL entry.

    Returns:
        True when nothing identified it and it does not look like a web page.
    """
    if any(k in entry for k in ("paper", "book", "isbn", "doi")):
        return False
    raw = entry["raw"].lower()
    return not any(marker in raw for marker in _WEB_MARKERS)


async def attach_title_candidates(
    entries: list[dict[str, Any]],
    match: Callable[[str], Awaitable[RouteResult]],
    patent_id: str,
) -> None:
    """Attach an unconfirmed title-match candidate to unidentified NPL entries.

    A plausible hit is added as ``candidate`` with ``confidence:
    "unconfirmed"`` and ``match: "title"``, never as ``paper``; its
    ``source`` names the source that matched it. Lookups run one at a time,
    at most :data:`MAX_TITLE_MATCHES` per call, and stop once no source on
    the route could answer, leaving the remaining entries as they are.

    Args:
        entries: Resolved NPL entries, changed in place.
        match: Looks a title up along the known-item route.
        patent_id: Patent the references are cited by, for the log.
    """
    pending = [e for e in entries if _wants_title_match(e)]
    looked_up = 0
    for entry in pending:
        title = guess_title(entry["raw"])
        if title is None:
            continue
        if looked_up == MAX_TITLE_MATCHES:
            logger.info("npl_title_match_capped patent=%s", patent_id)
            return
        looked_up += 1
        try:
            result = await match(title)
        except Exception:
            # Best-effort like the DOI batch: a source failing in a way its
            # provider does not read leaves the remaining references as they
            # are rather than failing the call.
            logger.warning("npl_title_match_failed patent=%s", patent_id, exc_info=True)
            return
        if result.answered is None:
            if len(result.refusals) == len(result.consulted):
                # Every source refused or was held: the next title would fare
                # no better, so the rest are left as they are.
                logger.info(
                    "npl_title_match_unavailable patent=%s error=%s",
                    patent_id,
                    result.error_payload(title).get("error"),
                )
                return
            continue
        candidate = result.answered.record
        if _plausible(candidate, title, entry["raw"]):
            entry["candidate"] = candidate
            entry["confidence"] = "unconfirmed"
            entry["match"] = "title"
