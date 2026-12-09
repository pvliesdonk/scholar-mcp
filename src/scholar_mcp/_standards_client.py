"""Standards lookup client: identifier resolver, source fetchers, StandardsClient."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import time
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable
from xml.etree import ElementTree as ET

import httpx

from ._protocols import CacheProtocol
from ._rate_limiter import RateLimiter
from ._record_types import StandardRecord, standard_in_current_shape
from ._standards_ranking import rank_standards

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Compiled regex patterns for local identifier resolution
# ---------------------------------------------------------------------------

# A datatracker document name for an RFC: "rfc9000".
_RFC_NAME_RE = re.compile(r"(?i)^rfc\d+$")
# IETF RFC: "RFC 9000", "rfc9000", "rfc-9000", "RFC9000"
_IETF_RFC_RE = re.compile(r"(?i)\brfc[-\s]?(\d+)\b")
# IETF BCP: "BCP 47", "BCP47"
_IETF_BCP_RE = re.compile(r"(?i)\bbcp[-\s]?(\d+)\b")
# IETF STD: "STD 66", "STD66"
_IETF_STD_RE = re.compile(r"(?i)\bstd[-\s]?(\d+)\b")

# NIST SP, every spelling in one pattern (#598): "NIST SP 800-53 Rev. 5",
# "SP800-53r5", "nist 800-53 rev 5", and NIST's DOI form "NIST.SP.800-53r5".
# An edition dash belongs to the number ("800-63-3", "800-63B-4"). A part,
# volume, version or edition comes before the revision, spelled out or in
# the DOI's compact form: "800-57 Part 1 Rev. 5" or "800-57pt1r5",
# "800-160 Vol. 2" or "800-160v2", "800-40 Version 2", "800-21 E2". The
# compact "pt", "p" and "v" must follow the number directly, so a page
# reference ("800-53 p 12") is not read as a part.
# _nist_sp_identifier writes the catalogue's spelling of each.
_NIST_SP_RE = re.compile(
    r"(?i)\b(?:nist[\s.]+sp[\s.]*|sp[\s.]*|nist\s+)"
    r"(?P<number>\d{3,4}(?:-\d+)?(?:[a-z](?!\d))?(?:-\d+)?)"
    r"(?:(?:\s*part\s*|pt|p)(?P<part>\d+)"
    r"|(?:\s*vol(?:ume)?\.?\s*|v)(?P<vol>\d+)"
    r"|\s*(?:version|ver\.?)\s*(?P<version>\d+)"
    r"|\s*e(?P<edition>\d)(?!\d))?"
    r"(?:\s*r(?:ev(?:ision)?\.?)?\s*(?P<rev>\d+))?\b"
)
# The catalogue's spelling of each _NIST_SP_RE suffix group, in order.
_NIST_SP = "NIST SP"
_PART, _VOL, _VERSION, _EDITION = " Part ", " Vol. ", " Version ", " E"
_NIST_SP_SUFFIXES = (
    ("part", _PART),
    ("vol", _VOL),
    ("version", _VERSION),
    ("edition", _EDITION),
)
# NIST FIPS: "FIPS 140-3", "FIPS140-3", "FIPS PUB 140-3"
_NIST_FIPS_RE = re.compile(r"(?i)\bfips(?:\s+pub)?\s*(\d{1,3}(?:-\d+)?)\b")
# NIST IR: "NISTIR 8259A", "NISTIR8259A", "NIST IR 8259", "NIST.IR.8259"
_NIST_IR_RE = re.compile(r"(?i)\bnist[\s.]*ir[\s.]*(\d{4}[A-Z]?)\b")
# NIST Cybersecurity White Paper: "NIST CSWP 29", "CSWP 11A", "NIST.CSWP.39upd1"
_NIST_CSWP_RE = re.compile(
    r"(?i)\b(?:nist[\s.]*)?cswp[\s.]*(\d{1,3})([a-z])?(?:upd(\d+))?\b"
)

# W3C: "WCAG 2.1", "WCAG2.1", "W3C WCAG 2.1", "WebAuthn Level 2"
_W3C_WCAG_RE = re.compile(r"(?i)\bwcag\s*(\d+\.\d+)\b")
_W3C_WEBAUTHN_RE = re.compile(r"(?i)\bwebauthn\s+level\s+(\d+)\b")

# ETSI: "ETSI EN 303 645", "etsi en 303645", "ETSI TS 102 165"
# Require explicit "etsi" prefix to avoid false positives with other European bodies (CEN, CENELEC)
_ETSI_RE = re.compile(
    r"(?i)\betsi\s+(EN|TS|TR|ES|EG)\s*(\d{3})\s*(?:-\s*)?(\d{3}(?:-\d+)?)\b"
)

# CEN/CENELEC: European Norm identifiers.
# Checked AFTER ETSI (which requires explicit "ETSI" prefix) to avoid
# "ETSI EN 303 645" matching the generic EN pattern.
# Order: EN ISO/IEC > EN ISO > EN IEC > plain EN (most-specific first).
_EN_ISO_IEC_RE = re.compile(
    r"(?i)\bEN\s+ISO/IEC\s+(\d{1,5}(?:-\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b"
)
_EN_ISO_RE = re.compile(
    r"(?i)\bEN\s+ISO\s+(\d{1,5}(?:-\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b"
)
_EN_IEC_RE = re.compile(
    r"(?i)\bEN\s+IEC\s+(\d{1,5}(?:-\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b"
)
_EN_RE = re.compile(
    r"(?i)\bEN\s+"
    r"("
    r"\d{3}\s+\d{3}(?:-\d+)?"  # ETSI 3-part: 300 328, 301 489-17
    r"|\d{1,5}(?:-\d+)*(?:\.\d+)*"  # plain: 55032, 61000-3-2
    r")"
    r"(?:\s+V[\d.]+)?"  # optional version: V2.2.2
    r"(?:\s*[:-]\s*|\s+)(\d{4})\b"
)

# IEEE triple-joint with ISO and IEC (must precede other IEEE and joint patterns):
#   "ISO/IEC/IEEE 42010-2011", "ISO/IEC/IEEE 42010:2011"
_ISO_IEC_IEEE_JOINT_RE = re.compile(
    r"(?i)\biso[/\s]*iec[/\s]*ieee\s*"
    r"(\d{1,5}(?:-\d+)*(?:\.\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b"
)
# IEEE joint with IEC (must precede plain IEEE and the ISO/IEC joint):
#   "IEC/IEEE 61588-2021", "IEEE/IEC 61588-2021"
_IEC_IEEE_JOINT_RE = re.compile(
    r"(?i)\b(?:iec[/\s]*ieee|ieee[/\s]*iec)\s*"
    r"(\d{1,5}(?:-\d+)*(?:\.\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b"
)
# ISO joint with IEC (must precede plain ISO and plain IEC):
#   "ISO/IEC 27001:2022", "ISO IEC 27001:2022", "IEC/ISO 27001:2022"
_ISO_IEC_JOINT_RE = re.compile(
    r"(?i)\b(?:iso[/\s]*iec|iec[/\s]*iso)\s*"
    r"(\d{1,5}(?:-\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b"
)
# ISO alone: "ISO 9001:2015", "ISO9001:2015", "iso 15189-2:2022"
_ISO_RE = re.compile(r"(?i)\biso\s*(\d{1,5}(?:-\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b")
# IEC alone: "IEC 62443-3-3:2020"
_IEC_RE = re.compile(r"(?i)\biec\s*(\d{1,5}(?:-\d+)*)(?:\s*[:-]\s*|\s+)(\d{4})\b")
# IEEE alone (with optional 'Std' token):
#   "IEEE 802.11-2020", "IEEE Std 1588-2019", "IEEE 1003.1-2024"
_IEEE_RE = re.compile(
    r"(?i)\bieee(?:\s+std)?\s+"
    r"(\d{1,5}(?:-\d+)*(?:\.\d+)*)(?:\s*-\s*|\s+)(\d{4})\b"
)

# CC version: "CC:2022", "CC 2022", "Common Criteria 2022"
_CC_VERSION_RE = re.compile(
    r"(?i)\b(?:cc|common\s+criteria)[:\s]\s*(\d{4})\b(?!\s+part)"
)
# CC with part: "CC:2022 Part 1", "Common Criteria 2022 Part 1"
_CC_PART_RE = re.compile(
    r"(?i)\b(?:cc|common\s+criteria)[:\s]\s*(\d{4})\s+part\s+(\d)\b"
)
# CC 3.1 Revision: "CC 3.1 R5", "CC 3.1 Revision 5", "Common Criteria 3.1 R5"
_CC_REV_RE = re.compile(
    r"(?i)\b(?:cc|common\s+criteria)\s+3\.1\s+r(?:ev(?:ision)?\.?)?\s*(\d)\b"
)
# CEM: "CEM:2022", "Common Evaluation Methodology 2022"
_CEM_RE = re.compile(
    r"(?i)\b(?:cem|common\s+evaluation\s+methodology)[:\s]\s*(\d{4})\b"
)
# CC Protection Profile schemes (BSI, KECS, ANSSI, NIAP, CCN)
_CC_PP_RE = re.compile(
    r"\b("
    r"BSI-CC-PP-\d+(?:-V\d+)?-\d{4}"
    r"|KECS-PP-\d+-\d{4}"
    r"|ANSSI-CC-PP-\d{4}/\d+"
    r"|CCN-PP-\d+-\d{4}"
    r"|NIAP-PP-[A-Za-z0-9_-]+"
    r"|PP_[A-Za-z0-9_]+_v\d+(?:\.\d+)*"
    r")\b"
)

# A deliverable other than an International Standard, or a publication joint
# with a body that no Tier 1 rule covers, as the ISO and IEC catalogues name
# it: technical reports and specifications, PAS, International Standardized
# Profiles, guides, IEC Systems Reference Deliverables, ISO Technology Trends
# Assessments and the older ISO Recommendations, and joint publications with
# SAE, ASTM, ASME or CIE (and ISO/IEEE, which Tier 1 leaves out):
#   "ISO/IEC TR 27016:2014", "IEC TS 62443-1-1:2009", "ISO/TS 11633-1:2019",
#   "ISO/IEC ISP 10607-1:1990", "ISO Guide 73:2009", "IEC SRD 62559-4:2020",
#   "ISO/R 1001:1969", "ISO/SAE 21434:2021", "IEC/ASTM 62885-6:2018".
# Drafts (DIS, FDIS, PRF, CDV) are not among the types, so they never match.
# The catalogue also writes "IEC/TR" and "ISO TS"; both spellings resolve to
# the one form. Only whole-identifier matching uses it (#812): the Tier 1
# rules that route get_standard leave these to the catalogue, as before.
_DELIVERABLE_RE = re.compile(
    r"(?i)\b(?P<lead>iso|iec)"
    r"(?:\s*/\s*(?P<joint>iec|sae|astm|asme|ieee|cie))?"
    r"(?:\s*/\s*|\s+)"
    r"(?:(?P<kind>tr|ts|pas|isp|guide|srd|tta|r)\s*)?"
    r"(?P<number>\d{1,5}(?:-\d+)*)(?:\s*[:-]\s*|\s+)(?P<year>\d{4})\b"
)
# Second bodies of a joint publication that no Tier 1 rule covers. IEC/IEEE is
# a Tier 1 rule, so with IEC leading only the others count.
_SECOND_BODIES = frozenset({"SAE", "ASTM", "ASME", "IEEE", "CIE"})


def _nist_cswp_identifier(match: re.Match[str]) -> str:
    """Spell a :data:`_NIST_CSWP_RE` match the way CSRC does.

    Args:
        match: A match of :data:`_NIST_CSWP_RE`.

    Returns:
        The identifier, e.g. ``"NIST CSWP 11A"`` or ``"NIST CSWP 39upd1"``.
    """
    number, letter, update = match.groups()
    identifier = f"NIST CSWP {int(number)}{(letter or '').upper()}"
    return f"{identifier}upd{int(update)}" if update else identifier


def _nist_sp_identifier(match: re.Match[str]) -> str:
    """Spell a :data:`_NIST_SP_RE` match the way the NIST catalogue does.

    Args:
        match: A match of :data:`_NIST_SP_RE`.

    Returns:
        The identifier, e.g. ``"NIST SP 800-57 Part 1 Rev. 5"`` for
        ``"NIST.SP.800-57pt1r5"``.
    """
    identifier = f"NIST SP {match['number']}"
    for group, label in _NIST_SP_SUFFIXES:
        if match[group]:
            identifier += f"{label}{int(match[group])}"
    if match["rev"]:
        identifier += f" Rev. {int(match['rev'])}"
    return identifier


# Tier 1 identifier patterns, in priority order: the first that matches wins.
# Each rule is (pattern, canonical identifier from the match, body).
_LOCAL_RULES: tuple[
    tuple[re.Pattern[str], Callable[[re.Match[str]], str], str], ...
] = (
    # CC Protection Profile (very specific scheme prefix — check first)
    (_CC_PP_RE, lambda m: m.group(1), "CC"),
    # CC with part: "CC:2022 Part 1" / "Common Criteria 2022 Part 1"
    (_CC_PART_RE, lambda m: f"CC:{m.group(1)} Part {m.group(2)}", "CC"),
    # CC 3.1 Revision: "CC 3.1 R5" / "CC 3.1 Revision 5"
    (_CC_REV_RE, lambda _m: "CC:2017 Part 1", "CC"),
    # CEM: "CEM:2022" / "Common Evaluation Methodology 2022"
    (_CEM_RE, lambda m: f"CEM:{m.group(1)}", "CC"),
    # CC version only: "CC:2022" / "Common Criteria 2022"
    (_CC_VERSION_RE, lambda m: f"CC:{m.group(1)}", "CC"),
    # IEEE patterns (check before IETF STD to prevent "IEEE Std X" from matching _IETF_STD_RE)
    # ISO/IEC/IEEE triple-joint (must precede other IEEE joints and plain IEEE)
    (
        _ISO_IEC_IEEE_JOINT_RE,
        lambda m: f"ISO/IEC/IEEE {m.group(1)}-{m.group(2)}",
        "IEEE",
    ),
    # IEC/IEEE joint (precedes plain IEEE and the plain ISO/IEC joint)
    (_IEC_IEEE_JOINT_RE, lambda m: f"IEC/IEEE {m.group(1)}-{m.group(2)}", "IEEE"),
    # IEEE alone (must come before IETF STD check to prevent "IEEE Std X" from matching STD)
    (_IEEE_RE, lambda m: f"IEEE {m.group(1)}-{m.group(2)}", "IEEE"),
    # IETF RFC (check before NIST to avoid "RFC" matching NIST patterns)
    (_IETF_RFC_RE, lambda m: f"RFC {int(m.group(1))}", "IETF"),
    # IETF BCP
    (_IETF_BCP_RE, lambda m: f"BCP {int(m.group(1))}", "IETF"),
    # IETF STD
    (_IETF_STD_RE, lambda m: f"STD {int(m.group(1))}", "IETF"),
    # NIST FIPS
    (_NIST_FIPS_RE, lambda m: f"FIPS {m.group(1)}", "NIST"),
    # NIST IR
    (_NIST_IR_RE, lambda m: f"NISTIR {m.group(1).upper()}", "NIST"),
    # NIST Cybersecurity White Paper (#672)
    (_NIST_CSWP_RE, _nist_cswp_identifier, "NIST"),
    # NIST SP, including the "nist 800-53" shorthand
    (_NIST_SP_RE, lambda m: _nist_sp_identifier(m), "NIST"),
    # W3C WCAG
    (_W3C_WCAG_RE, lambda m: f"WCAG {m.group(1)}", "W3C"),
    # W3C WebAuthn
    (_W3C_WEBAUTHN_RE, lambda m: f"WebAuthn Level {m.group(1)}", "W3C"),
    # ETSI
    (
        _ETSI_RE,
        lambda m: f"ETSI {m.group(1).upper()} {m.group(2)} {m.group(3)}",
        "ETSI",
    ),
    # CEN/CENELEC EN (must come after ETSI to avoid "ETSI EN" collision)
    (_EN_ISO_IEC_RE, lambda m: f"EN ISO/IEC {m.group(1)}:{m.group(2)}", "CEN"),
    (_EN_ISO_RE, lambda m: f"EN ISO {m.group(1)}:{m.group(2)}", "CEN"),
    (_EN_IEC_RE, lambda m: f"EN IEC {m.group(1)}:{m.group(2)}", "CEN"),
    (_EN_RE, lambda m: f"EN {m.group(1)}:{m.group(2)}", "CEN"),
    # ISO/IEC joint (check before plain ISO and plain IEC)
    (_ISO_IEC_JOINT_RE, lambda m: f"ISO/IEC {m.group(1)}:{m.group(2)}", "ISO/IEC"),
    # ISO
    (_ISO_RE, lambda m: f"ISO {m.group(1)}:{m.group(2)}", "ISO"),
    # IEC
    (_IEC_RE, lambda m: f"IEC {m.group(1)}:{m.group(2)}", "IEC"),
)


def resolve_identifier_local(raw: str) -> tuple[str, str] | None:
    """Attempt to resolve *raw* to (canonical_identifier, body) using only regex.

    Returns ``None`` when no Tier 1 pattern matches. The patterns are tried
    in :data:`_LOCAL_RULES` order, so a more specific one shadows a broader
    one.

    Args:
        raw: Raw citation string from a paper reference.

    Returns:
        Tuple of (canonical_identifier, body) or None.
    """
    found = _first_local_match(raw.strip())
    if found is None:
        return None
    m, identifier, body = found
    return identifier(m), body


def resolve_whole_identifier(raw: str) -> tuple[str, str] | None:
    """Resolve *raw* to (canonical_identifier, body) if it is all identifier.

    :func:`resolve_identifier_local` finds an identifier anywhere in the
    text and keeps nothing around it, so ``IEC 62304:2006/AMD1:2015`` (an
    amendment) and ``see RFC 9000`` resolve too. Here the match must span
    the whole text: only whitespace and punctuation may lie before or after
    it. Spellings the match itself rewrites (``rfc9000``, ``IEEE Std``)
    still resolve. Beyond the Tier 1 patterns this also knows the ISO and
    IEC deliverable types and joint bodies (``ISO/IEC TR 27016:2014``,
    ``ISO/SAE 21434:2021``), in either of the catalogue's spellings.

    Args:
        raw: Text that should name exactly one standard.

    Returns:
        Tuple of (canonical_identifier, body), or None when no pattern
        matches or the match leaves letters or digits outside it.
    """
    s = raw.strip()
    for start, end, canonical, body in _identifier_matches(s):
        outside = s[:start] + s[end:]
        if not any(char.isalnum() for char in outside):
            return canonical, body
    return None


def resolve_identifier_in_text(raw: str) -> tuple[str, str] | None:
    """Resolve the first identifier in *raw*, deliverable types included.

    As :func:`resolve_identifier_local`, which finds an identifier anywhere
    in the text, but also recognising the forms
    :func:`resolve_whole_identifier` adds (``ISO/IEC TR 27016:2014``), so
    an identifier with an amendment after it keys to its base identifier.

    Args:
        raw: Text that may contain a standard identifier.

    Returns:
        Tuple of (canonical_identifier, body) of the first match, or None.
    """
    for _start, _end, canonical, body in _identifier_matches(raw.strip()):
        return canonical, body
    return None


def _identifier_matches(s: str) -> Iterator[tuple[int, int, str, str]]:
    """Yield the Tier 1 match in *s*, then the first deliverable-form match.

    Args:
        s: The stripped text.

    Yields:
        Each match's start, end, canonical identifier and body.
    """
    found = _first_local_match(s)
    if found is not None:
        m, identifier, body = found
        yield m.start(), m.end(), identifier(m), body
    for m in _DELIVERABLE_RE.finditer(s):
        resolved = _deliverable_identifier(m)
        if resolved is not None:
            yield m.start(), m.end(), *resolved
            return


def _deliverable_identifier(m: re.Match[str]) -> tuple[str, str] | None:
    """Spell a :data:`_DELIVERABLE_RE` match the way the catalogue does.

    ``ISO`` alone takes its type after a slash (``ISO/TS``, ``ISO/R``);
    every other designation takes it after a space (``IEC TR``,
    ``ISO/IEC ISP``, ``IEC SRD``, ``ISO Guide``).

    Args:
        m: A match of :data:`_DELIVERABLE_RE`.

    Returns:
        (canonical_identifier, body), or None when the match is a plain
        International Standard, ISO/IEC or IEC/IEEE, which Tier 1 covers.
    """
    lead = m["lead"].upper()
    joint = (m["joint"] or "").upper()
    kind = m["kind"]
    if lead == "IEC" and joint in ("IEC", "IEEE"):
        return None
    if kind is None and joint not in _SECOND_BODIES:
        return None
    designation = f"{lead}/{joint}" if joint else lead
    if kind is not None:
        kind = "Guide" if kind.lower() == "guide" else kind.upper()
        separator = "/" if designation == "ISO" and kind != "Guide" else " "
        designation = f"{designation}{separator}{kind}"
    body = "ISO/IEC" if joint == "IEC" else lead
    return f"{designation} {m['number']}:{m['year']}", body


def _first_local_match(
    s: str,
) -> tuple[re.Match[str], Callable[[re.Match[str]], str], str] | None:
    """Return the first :data:`_LOCAL_RULES` match in *s*, with its rule.

    Args:
        s: The stripped text.

    Returns:
        The match, the rule's identifier builder and its body; None when no
        rule matches.
    """
    for pattern, identifier, body in _LOCAL_RULES:
        m = pattern.search(s)
        if m:
            return m, identifier, body
    return None


# ---------------------------------------------------------------------------
# Structural protocol shared by all registered fetchers
# ---------------------------------------------------------------------------


class StandardsUpstreamError(Exception):
    """Raised when a standards source never gave a usable answer.

    ``None`` from ``get`` and ``[]`` from ``search`` mean the source answered
    and holds no such standard. A request that was refused, never arrived, or
    came back in a shape this client cannot read means the opposite, and
    collapsing the two leaves a caller unable to tell "no such standard" from
    "ask again later" (#401).

    Attributes:
        body: The source body that failed, e.g. ``"ETSI"``.
        status: The upstream HTTP status, or ``None`` when the request never
            produced a response.
        detail: What was wrong, phrased for the caller-facing payload. A 200
            carrying HTML needs this: the status alone reads as success.
    """

    def __init__(
        self, body: str, *, status: int | None = None, detail: str = ""
    ) -> None:
        self.body = body
        self.status = status
        self.detail = detail
        super().__init__(f"{body} upstream error: {detail or status}")


async def _upstream_get(
    http: httpx.AsyncClient,
    limiter: RateLimiter,
    body: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    """GET *url* after *limiter*, raising when no response came back.

    Args:
        http: The client to send the request with.
        limiter: The source's rate limiter.
        body: The source body, for the error and the log.
        url: The URL to fetch.
        **kwargs: Passed to :meth:`httpx.AsyncClient.get`.

    Returns:
        The response, whatever its status.

    Raises:
        StandardsUpstreamError: The request never completed.
    """
    await limiter.acquire()
    try:
        return await http.get(url, **kwargs)
    except httpx.HTTPError as exc:
        logger.warning(
            "standards_request_failed body=%s url=%s error=%s", body, url, exc
        )
        raise StandardsUpstreamError(
            body, detail=f"request never reached {body}: {exc}"
        ) from exc


def _refused(body: str, resp: httpx.Response) -> StandardsUpstreamError:
    """Log a non-200 answer from *body* and return the error to raise.

    Args:
        body: The source body.
        resp: The response that was not a 200.

    Returns:
        The error naming the status.
    """
    logger.warning(
        "standards_api_error body=%s status=%d url=%s",
        body,
        resp.status_code,
        str(resp.url),
    )
    return StandardsUpstreamError(
        body, status=resp.status_code, detail=f"{body} refused the request"
    )


def _json_answer(body: str, resp: httpx.Response) -> Any:
    """Decode *resp*'s JSON body, raising when it is not JSON.

    Args:
        body: The source body.
        resp: A 200 response.

    Returns:
        The decoded body.

    Raises:
        StandardsUpstreamError: The body is not JSON.
    """
    try:
        return resp.json()
    except ValueError as exc:
        content_type = resp.headers.get("content-type", "unknown")
        logger.warning(
            "standards_api_unreadable body=%s url=%s content_type=%s",
            body,
            str(resp.url),
            content_type,
        )
        raise StandardsUpstreamError(
            body,
            status=resp.status_code,
            detail=f"answered with a non-JSON body, content-type: {content_type}",
        ) from exc


@runtime_checkable
class _StandardsFetcher(Protocol):
    """Structural type shared by all body fetchers in StandardsClient.

    Every fetcher registered in ``_fetchers`` must expose both ``.get()``
    and ``.search()``. The Protocol is ``runtime_checkable`` so tests can
    use ``isinstance`` to verify conformance.

    ``None`` from ``get`` and ``[]`` from ``search`` mean the source answered
    and holds no such standard. A fetcher *may* instead raise
    :class:`StandardsUpstreamError` when it never got a usable answer, and
    :class:`StandardsClient` handles both: a failing source is reported
    alongside whatever the others returned, never as an absence. The network
    fetchers (IETF, NIST, W3C, ETSI) raise; the Relaton, CC and CEN fetchers
    read the local synced cache, where an empty answer is a fact about the
    sync (#453).
    """

    async def get(self, identifier: str) -> StandardRecord | None: ...

    async def search(self, query: str, *, limit: int = 10) -> list[StandardRecord]: ...


# ---------------------------------------------------------------------------
# IETF source fetcher
# ---------------------------------------------------------------------------

_IETF_DATATRACKER = "https://datatracker.ietf.org"
_RFC_EDITOR_BASE = "https://www.rfc-editor.org"
# datatracker's page-size cap; one page covers a search's worth of RFCs.
_IETF_RELATIONS_LIMIT = 1000


class _IETFFetcher:
    """Fetches RFC metadata from the IETF Datatracker REST API.

    Args:
        http: Shared httpx async client.
        limiter: Rate limiter enforcing ~0.5s between requests.
    """

    def __init__(self, http: httpx.AsyncClient, limiter: RateLimiter) -> None:
        self._http = http
        self._limiter = limiter

    async def get(self, identifier: str) -> StandardRecord | None:
        """Fetch a single IETF document by identifier (RFC, BCP, STD, FYI).

        Args:
            identifier: Canonical IETF identifier (e.g. "RFC 9000", "BCP 47").

        Returns:
            Populated StandardRecord or None if not found.

        Raises:
            StandardsUpstreamError: datatracker never gave a usable answer to
                the lookup, or to which RFCs obsolete the one found.
        """
        m = re.match(r"(?i)(rfc|bcp|std|fyi)\s*(\d+)", identifier)
        if not m:
            return None
        doc_type = m.group(1).lower()
        n = int(m.group(2))
        # Datatracker names documents without zero padding: rfc793, bcp47 (#633)
        name = f"{doc_type}{n}"
        resp = await _upstream_get(
            self._http,
            self._limiter,
            "IETF",
            f"{_IETF_DATATRACKER}/api/v1/doc/document/",
            params={"name": name, "format": "json"},
        )
        if resp.status_code != 200:
            raise _refused("IETF", resp)
        objects = _json_answer("IETF", resp).get("objects") or []
        if not objects:
            return None
        name = objects[0].get("name", "")
        dates = await self._publication_dates(objects[:1])
        obsoleted_by = await self._obsoleting_rfcs(objects[:1])
        return _normalize_ietf(objects[0], dates.get(name), obsoleted_by.get(name))

    async def search(self, query: str, *, limit: int = 10) -> list[StandardRecord]:
        """Search RFCs by title keyword.

        Args:
            query: Search string.
            limit: Maximum results.

        Returns:
            List of matching StandardRecord dicts.

        Raises:
            StandardsUpstreamError: datatracker never gave a usable answer to
                the search, or to which RFCs obsolete the ones found.
        """
        resp = await _upstream_get(
            self._http,
            self._limiter,
            "IETF",
            f"{_IETF_DATATRACKER}/api/v1/doc/document/",
            params={
                "type": "rfc",
                "title__icontains": query,
                "format": "json",
                "limit": limit,
            },
        )
        if resp.status_code != 200:
            raise _refused("IETF", resp)
        objects = (_json_answer("IETF", resp).get("objects") or [])[:limit]
        dates = await self._publication_dates(objects)
        obsoleted_by = await self._obsoleting_rfcs(objects)
        return [
            _normalize_ietf(
                obj,
                dates.get(obj.get("name", "")),
                obsoleted_by.get(obj.get("name", "")),
            )
            for obj in objects
        ]

    async def _publication_dates(self, objects: list[dict]) -> dict[str, str]:  # type: ignore[type-arg]
        """Look up when each RFC in ``objects`` was published, in one request.

        The document object carries no publication date; datatracker records it
        as the document's ``published_rfc`` event (#631). A failed lookup costs
        only the dates, so it is logged and an empty mapping returned.

        Args:
            objects: Datatracker document objects.

        Returns:
            ``{name: "YYYY-MM"}`` for each RFC that has the event.
        """
        names = [
            o.get("name", "") for o in objects if _RFC_NAME_RE.match(o.get("name", ""))
        ]
        if not names:
            return {}
        await self._limiter.acquire()
        try:
            resp = await self._http.get(
                f"{_IETF_DATATRACKER}/api/v1/doc/docevent/",
                params={
                    "doc__name__in": ",".join(names),
                    "type": "published_rfc",
                    "format": "json",
                    "limit": len(names),
                },
            )
        except httpx.HTTPError as exc:
            logger.warning("ietf_pub_date_request_failed error=%s", exc)
            return {}
        if resp.status_code != 200:
            logger.warning(
                "ietf_pub_date_error status=%d url=%s", resp.status_code, str(resp.url)
            )
            return {}
        dates: dict[str, str] = {}
        for event in resp.json().get("objects") or []:
            # "doc" is a resource URI: /api/v1/doc/document/rfc9110/
            name = (event.get("doc") or "").rstrip("/").rsplit("/", 1)[-1]
            when = event.get("time") or ""
            if name and len(when) >= 7:
                dates[name] = when[:7]
        return dates

    async def _obsoleting_rfcs(self, objects: list[dict]) -> dict[str, list[str]]:  # type: ignore[type-arg]
        """Look up which RFCs obsolete each RFC in ``objects``, in one request.

        datatracker records "RFC X obsoletes RFC Y" as a ``relateddocument``
        with relationship ``obs``, source X and target Y (#637). Unlike a
        missing date, a missing answer here would read as a confident
        ``published`` and be cached as one, so a failed lookup raises.

        Args:
            objects: Datatracker document objects.

        Returns:
            ``{name: ["RFC 7230", ...]}`` for each RFC something obsoletes,
            the obsoleting RFCs in ascending number.

        Raises:
            StandardsUpstreamError: The lookup never got a usable answer.
        """
        names = [o.get("name", "") for o in objects]
        names = [n for n in names if _RFC_NAME_RE.match(n)]
        if not names:
            return {}
        await self._limiter.acquire()
        try:
            resp = await self._http.get(
                f"{_IETF_DATATRACKER}/api/v1/doc/relateddocument/",
                params={
                    "target__name__in": ",".join(names),
                    "relationship": "obs",
                    "format": "json",
                    "limit": _IETF_RELATIONS_LIMIT,
                },
            )
        except httpx.HTTPError as exc:
            logger.warning("ietf_obsoleted_by_request_failed error=%s", exc)
            raise StandardsUpstreamError(
                "IETF", detail=f"obsoleting-RFC lookup never reached datatracker: {exc}"
            ) from exc
        if resp.status_code != 200:
            logger.warning(
                "ietf_obsoleted_by_error status=%d url=%s",
                resp.status_code,
                str(resp.url),
            )
            raise StandardsUpstreamError(
                "IETF",
                status=resp.status_code,
                detail="datatracker refused the obsoleting-RFC lookup",
            )
        payload = resp.json()
        if (payload.get("meta") or {}).get("next"):
            logger.warning("ietf_obsoleted_by_truncated names=%s", ",".join(names))
        return _group_obsoleting_rfcs(payload.get("objects") or [])


def _group_obsoleting_rfcs(relations: list[dict]) -> dict[str, list[str]]:  # type: ignore[type-arg]
    """Group datatracker ``obs`` relations by the RFC they obsolete.

    Only published RFCs count as replacements, so a relation whose source is
    not an ``rfcN`` document is skipped.

    Args:
        relations: ``relateddocument`` objects, each with ``source`` and
            ``target`` resource URIs such as ``/api/v1/doc/document/rfc7230/``.

    Returns:
        ``{target name: ["RFC N", ...]}``, each list in ascending number.
    """
    grouped: dict[str, list[int]] = {}
    for rel in relations:
        source = (rel.get("source") or "").rstrip("/").rsplit("/", 1)[-1]
        target = (rel.get("target") or "").rstrip("/").rsplit("/", 1)[-1]
        m = re.match(r"(?i)^rfc(\d+)$", source)
        if m and target:
            grouped.setdefault(target, []).append(int(m.group(1)))
    return {t: [f"RFC {n}" for n in sorted(set(ns))] for t, ns in grouped.items()}


def _normalize_ietf(
    obj: dict,  # type: ignore[type-arg]
    published_date: str | None = None,
    obsoleted_by: list[str] | None = None,
) -> StandardRecord:
    """Normalise a Datatracker document object to a StandardRecord.

    An RFC that later RFCs obsolete is ``superseded``, whatever its standard
    level: a Historic RFC that something replaced points the caller at the
    replacement rather than reporting only that it was withdrawn (#637).

    Args:
        obj: Raw Datatracker ``/api/v1/doc/document/`` object.
        published_date: ``YYYY-MM`` from the document's ``published_rfc``
            event; the document object itself carries no date.
        obsoleted_by: Identifiers of the RFCs that obsolete this one, from
            datatracker's ``obs`` relations.

    Returns:
        Populated StandardRecord.
    """
    name = obj.get("name", "")  # e.g. "rfc9000"
    n = re.sub(r"[^\d]", "", name)
    is_rfc = bool(_RFC_NAME_RE.match(name))
    if is_rfc:
        identifier = f"RFC {int(n)}" if n else name.upper()
    elif n:
        # BCP/STD/FYI: produce "PREFIX NUMBER" to match resolve_identifier_local
        prefix = re.sub(r"\d.*", "", name).upper()
        identifier = f"{prefix} {int(n)}"
    else:
        identifier = name.upper()

    if n:
        # Use the original `name` in the URL so BCP/STD get correct RFC Editor pages
        url = f"{_RFC_EDITOR_BASE}/info/{name}"
        # Only RFCs have a plain-text HTML page; BCP/STD are index pages
        full_text_url: str | None = (
            f"{_RFC_EDITOR_BASE}/rfc/{name}.html" if is_rfc else None
        )
        full_text_available = is_rfc
        number = str(int(n)) if is_rfc else name
    else:
        url = ""
        full_text_url = None
        full_text_available = False
        number = ""

    # Build alias list, excluding the canonical identifier itself
    _raw_aliases = [name, name.upper().replace("RFC", "RFC ")]
    return StandardRecord(
        identifier=identifier,
        aliases=[a for a in _raw_aliases if a != identifier],
        title=obj.get("title", ""),
        body="IETF",
        number=number,
        revision=None,
        status=(
            "superseded" if obsoleted_by else _map_ietf_status(obj.get("std_level"))
        ),
        published_date=published_date,
        withdrawn_date=None,
        superseded_by=list(obsoleted_by or []),
        supersedes=[],
        scope=obj.get("abstract"),
        committee=None,
        url=url,
        full_text_url=full_text_url,
        full_text_available=full_text_available,
        price=None,
        related=[],
    )


def _map_ietf_status(std_level: str | None) -> str:
    """Map a Datatracker ``std_level`` to a record status.

    Datatracker sends the level as a resource URI whose last segment is a
    slug, e.g. ``/api/v1/name/stdlevelname/hist/`` (#631). The slugs are
    listed at ``/api/v1/name/stdlevelname/``.

    Args:
        std_level: The ``std_level`` URI or bare slug; None when the API sends
            null (an Internet-Draft or a sub-series such as BCP 47).

    Returns:
        ``"withdrawn"`` for Historic, ``"draft"`` for Unknown, else
        ``"published"``.
    """
    slug = (std_level or "").rstrip("/").rsplit("/", 1)[-1].lower()
    mapping = {
        "ps": "published",
        "ds": "published",
        "std": "published",
        "inf": "published",
        "exp": "published",
        "bcp": "published",
        "hist": "withdrawn",
        "unkn": "draft",
    }
    return mapping.get(slug, "published")


# ---------------------------------------------------------------------------
# NIST source fetcher
# ---------------------------------------------------------------------------

_NIST_GITHUB_API = "https://api.github.com"
_NIST_MODS_RELEASE_URL = (
    f"{_NIST_GITHUB_API}/repos/usnistgov/NIST-Tech-Pubs/releases/latest"
)
_NIST_MODS_ASSET_NAME = "allrecords-MODS.xml"
_NIST_MODS_NS = "http://www.loc.gov/mods/v3"
_NIST_CACHE_MAX_AGE_DAYS = 90
# The catalogue file name changes whenever what it holds changes, so a file a
# previous version wrote is never served for up to 90 days. "_csrc" marked
# the catalogue that carries CSRC's withdrawal data (#639); "_parts" the one
# that spells out SP parts, volumes, versions and editions (#598); "_full"
# the one that adds the publications only CSRC lists (#653); "_cswp" the one
# that adds CSRC's Cybersecurity White Papers (#672).
_NIST_CACHE_FILE = "nist_catalogue_cswp.json"
_NIST_LEGACY_CACHE_FILES = (
    "nist_catalogue.json",
    "nist_catalogue_csrc.json",
    "nist_catalogue_parts.json",
    "nist_catalogue_full.json",
)
# CSRC's publications export: the only NIST source that records which
# publications are withdrawn and what replaced them. See
# docs/design/reference/standards-supersession-sources.md, NIST section.
_CSRC_PUBS_EXPORT_URL = (
    "https://csrc.nist.gov/CSRC/media/feeds/metanorma/pubs-export.zip"
)
_CSRC_PUBS_EXPORT_MEMBER = "pubs-export.json"
# The export writes "SP 800-53 Rev. 4", "IR 7298" and "CSWP 29"; the MODS
# catalogue, and resolve_identifier_local, write "NIST SP 800-53 Rev. 4" and
# "NISTIR 7298", and resolve_identifier_local "NIST CSWP 29".
_CSRC_PREFIX_TO_CATALOGUE = {"SP": _NIST_SP, "IR": "NISTIR", "CSWP": "NIST CSWP"}
# The export's series the catalogue carries, so the ones a record is built
# for when MODS lacks the publication (#653). MODS has no white papers, so
# every CSWP record comes from the export (#672).
_CSRC_RECORD_SERIES = ("SP", "IR", "FIPS", "CSWP")
# MODS writes an SP's part, volume, version or single-digit edition into the
# series number ("800-57pt1", "800-57p2", "800-160v2", "800-28ver2",
# "800-21e2"). CSRC, NIST's citations and resolve_identifier_local spell it
# out (#598). A four-digit "e" is a year ("260e1969") and stays as written.
_MODS_SP_SUFFIX_RE = re.compile(r"^(\d{3,4}(?:-\d+)?)(?:(pt|p|ver|v)(\d+)|e(\d))$")
_MODS_SP_SUFFIX_LABELS = {
    "pt": _PART,
    "p": _PART,
    "v": _VOL,
    "ver": _VERSION,
    "e": _EDITION,
}


class _NISTFetcher:
    """Fetches NIST publication metadata from NIST-Tech-Pubs MODS XML releases.

    Downloads the MODS XML catalogue from the latest GitHub release of
    https://github.com/usnistgov/NIST-Tech-Pubs on first use, parses it,
    and caches parsed records to disk as JSON. Subsequent calls within 90 days
    load from disk without network I/O.

    MODS barely records withdrawal, so the catalogue is built together with
    CSRC's publications export, which marks the CSRC publications NIST
    withdrew and names what replaced them (#639). Publications outside CSRC
    keep the MODS reading; a CSRC publication MODS lacks gets a record built
    from the export (#653). What each source holds and how their identifiers
    line up: ``docs/design/reference/standards-supersession-sources.md``.

    Args:
        http: Shared httpx async client.
        limiter: Rate limiter.
        cache_dir: Directory for persistent JSON cache. If None, no disk
            caching is used (data is re-downloaded every process restart).
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        limiter: RateLimiter,
        *,
        cache_dir: Path | None = None,
    ) -> None:
        self._http = http
        self._limiter = limiter
        self._cache_dir = cache_dir
        self._catalogue: list[Any] | None = None
        self._lock = asyncio.Lock()

    def _cache_path(self) -> Path | None:
        if self._cache_dir is None:
            return None
        return self._cache_dir / _NIST_CACHE_FILE

    def _load_from_disk(self) -> list[Any] | None:
        """Load cached catalogue from disk if it exists and is fresh."""
        path = self._cache_path()
        if path is None or not path.exists():
            return None
        age_days = (time.time() - path.stat().st_mtime) / 86400
        if age_days > _NIST_CACHE_MAX_AGE_DAYS:
            logger.info(
                "nist_catalogue_stale age_days=%.0f threshold_days=%d action=redownload",
                age_days,
                _NIST_CACHE_MAX_AGE_DAYS,
            )
            return None
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("nist_catalogue_disk_load_failed err=%s", exc)
            return None
        if not isinstance(stored, list):
            logger.warning(
                "nist_catalogue_disk_not_a_list type=%s", type(stored).__name__
            )
            return None
        return [standard_in_current_shape(r) for r in stored if isinstance(r, dict)]

    def _save_to_disk(self, records: list[Any]) -> None:
        path = self._cache_path()
        if path is None:
            return
        try:
            path.write_text(json.dumps(records), encoding="utf-8")
            logger.info("nist_catalogue_cached path=%s count=%d", path, len(records))
            for legacy in _NIST_LEGACY_CACHE_FILES:
                path.with_name(legacy).unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("nist_catalogue_disk_save_failed err=%s", exc)

    async def _fetch_csrc_export(self) -> list[Any]:
        """Download CSRC's publications export.

        Returns:
            The export's top-level list of entries.

        Raises:
            StandardsUpstreamError: CSRC refused the request, never answered,
                or sent something other than the export. The catalogue is
                then neither served nor cached, because without the export
                every withdrawn publication would read as published (#639).
        """
        await self._limiter.acquire()
        try:
            resp = await self._http.get(_CSRC_PUBS_EXPORT_URL, follow_redirects=True)
        except httpx.HTTPError as exc:
            logger.warning("csrc_export_request_failed error=%s", exc)
            raise StandardsUpstreamError(
                "NIST", detail=f"publications export never reached CSRC: {exc}"
            ) from exc
        if resp.status_code != 200:
            logger.warning("csrc_export_error status=%d", resp.status_code)
            raise StandardsUpstreamError(
                "NIST",
                status=resp.status_code,
                detail="CSRC refused the publications export",
            )
        try:
            with zipfile.ZipFile(io.BytesIO(resp.content)) as archive:
                entries = json.loads(archive.read(_CSRC_PUBS_EXPORT_MEMBER))
        except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
            logger.warning("csrc_export_unreadable err=%s", exc)
            raise StandardsUpstreamError(
                "NIST", status=200, detail="CSRC's publications export is unreadable"
            ) from exc
        if not isinstance(entries, list):
            logger.warning("csrc_export_not_a_list type=%s", type(entries).__name__)
            raise StandardsUpstreamError(
                "NIST", status=200, detail="CSRC's publications export is unreadable"
            )
        return entries

    async def _fetch_mods_url(self) -> str:
        """Get the download URL for the latest MODS XML asset from GitHub releases.

        Returns:
            The asset's download URL.

        Raises:
            StandardsUpstreamError: The release lookup never got a usable
                answer, or the release carries no MODS asset.
        """
        resp = await _upstream_get(
            self._http,
            self._limiter,
            "NIST",
            _NIST_MODS_RELEASE_URL,
            headers={"Accept": "application/vnd.github+json"},
        )
        if resp.status_code != 200:
            raise _refused("NIST", resp)
        data = _json_answer("NIST", resp)
        for asset in data.get("assets", []):
            if asset.get("name") == _NIST_MODS_ASSET_NAME:
                # Prefer the GitHub API asset URL (api.github.com) so we can
                # request it with Accept: application/octet-stream and follow
                # the redirect; fall back to browser_download_url.
                return str(asset.get("url") or asset["browser_download_url"])
        logger.warning("nist_mods_asset_not_found release=%s", data.get("tag_name"))
        raise StandardsUpstreamError(
            "NIST", status=200, detail="the latest MODS release carries no MODS file"
        )

    async def _fetch_all(self) -> list[Any]:
        """Return parsed NIST catalogue, using disk cache when available.

        Raises:
            StandardsUpstreamError: CSRC's publications export or the MODS
                catalogue could not be read; nothing is cached, so the next
                call tries again.
        """
        if self._catalogue is not None:
            return self._catalogue
        async with self._lock:
            if self._catalogue is not None:
                return self._catalogue
            cached = self._load_from_disk()
            if cached is not None:
                self._catalogue = cached
                logger.debug("nist_catalogue_loaded_from_disk count=%d", len(cached))
                return self._catalogue

            # The export first: it is 120 KB against MODS's 84 MB, and without
            # it nothing is cached, so a CSRC outage should cost no download.
            export = await self._fetch_csrc_export()
            mods_url = await self._fetch_mods_url()
            resp = await _upstream_get(
                self._http,
                self._limiter,
                "NIST",
                mods_url,
                headers={"Accept": "application/octet-stream"},
                follow_redirects=True,
            )
            if resp.status_code != 200:
                raise _refused("NIST", resp)
            records = _parse_nist_mods(resp.content)
            if not records:
                logger.warning("nist_mods_empty_after_parse url=%s", mods_url)
                raise StandardsUpstreamError(
                    "NIST", status=200, detail="the MODS file held no records"
                )
            applied = _apply_csrc_statuses(records, _csrc_statuses(export))
            added = _csrc_only_records(export, records)
            records.extend(added)
            logger.info(
                "nist_catalogue_parsed count=%d csrc_statuses_applied=%d "
                "csrc_records_added=%d",
                len(records),
                applied,
                len(added),
            )
            self._save_to_disk(records)
            self._catalogue = records
        return self._catalogue

    async def search(self, query: str, *, limit: int = 10) -> list[StandardRecord]:
        """Search NIST publications by keyword in identifier or title.

        Args:
            query: Search string (e.g. "800-53", "FIPS 140").
            limit: Maximum results.

        Returns:
            List of matching StandardRecord dicts.

        Raises:
            StandardsUpstreamError: CSRC's publications export, which the
                catalogue is built with, could not be read.
        """
        all_pubs = await self._fetch_all()
        q = query.lower()
        matches = [
            p
            for p in all_pubs
            if q in (p.get("identifier") or "").lower()
            or q in (p.get("title") or "").lower()
            or q in (p.get("number") or "").lower()
        ]
        return rank_standards(matches, query)[:limit]

    async def get(self, identifier: str) -> StandardRecord | None:
        """Fetch a single NIST publication by canonical identifier.

        The match is exact, case-insensitively. It used to also accept either
        string containing the other, which made the catalogue's malformed
        entries contagious: a record whose series partNumber is empty
        normalises to "NIST SP ", a prefix of every other SP identifier, so it
        answered for thousands of unrelated requests (#400). Containment also
        widened a request to a different document -- "NISTIR 8259" to
        "NISTIR 8259PT" -- picking by document order rather than by relevance.

        Callers reach this with an already-canonical identifier from
        ``resolve_identifier_local``, which emits exactly the spelling this
        catalogue uses, so tolerant matching bought nothing. ``search`` is
        where substring matching belongs and still does it.

        Args:
            identifier: Canonical NIST identifier (e.g. "NIST SP 800-53 Rev. 5").

        Returns:
            Populated StandardRecord or None if not found.

        Raises:
            StandardsUpstreamError: CSRC's publications export, which the
                catalogue is built with, could not be read.
        """
        all_pubs = await self._fetch_all()
        id_lower = identifier.lower()
        for pub in all_pubs:
            if (pub.get("identifier") or "").lower() == id_lower:
                return pub  # type: ignore[no-any-return]
        return None


def _csrc_catalogue_identifier(docidentifier: str) -> str:
    """Spell a CSRC export identifier the way the MODS catalogue does.

    Args:
        docidentifier: The export's ``docidentifier``, e.g. ``"SP 800-53 Rev. 4"``.

    Returns:
        The catalogue spelling, e.g. ``"NIST SP 800-53 Rev. 4"`` or ``"NIST
        CSWP 29"``; ``"FIPS 186-4"`` and any series without a catalogue prefix
        come back as given.
    """
    prefix, _, rest = docidentifier.partition(" ")
    mapped = _CSRC_PREFIX_TO_CATALOGUE.get(prefix)
    return f"{mapped} {rest}" if mapped and rest else docidentifier


def _csrc_replacements(entries: list[dict[str, Any]], identifier: str) -> list[str]:
    """List the other publications a publication's export entries name.

    Args:
        entries: The export's final entries for one ``docidentifier``.
        identifier: That ``docidentifier``; an update naming it is skipped.

    Returns:
        Each replacement once, in the catalogue's spelling, in entry order.
    """
    named = [
        successor.get("docidentifier")
        for entry in entries
        for successor in entry.get("superseded-by") or []
        if isinstance(successor, dict)
    ]
    spelled = [
        _csrc_catalogue_identifier(name)
        for name in named
        if name and name != identifier
    ]
    return list(dict.fromkeys(spelled))


def _csrc_status(entries: list[dict[str, Any]], identifier: str) -> dict[str, Any]:
    """Read one publication's status from its export entries.

    The export lists one entry per update, and each update "supersedes" the
    one before it under the same identifier (``SP 800-53 Rev. 4`` has four).
    Only a ``superseded-by`` naming a different publication is a replacement,
    and the newest entry, by publication date, says whether the publication
    itself is still active. A replacement outranks that, as for every body
    (#637): FIPS 140-2's newest entry is ``active`` but names FIPS 140-3.

    Args:
        entries: The export's final entries for one ``docidentifier``.
        identifier: That ``docidentifier``.

    Returns:
        ``status``, ``superseded_by`` and ``withdrawn_date`` for the record.
    """
    replacements = _csrc_replacements(entries, identifier)
    newest = max(entries, key=lambda e: e.get("published-date") or "")
    withdrawn = newest.get("substage") == "withdrawn"
    if replacements:
        status = "superseded"
    elif withdrawn:
        status = "withdrawn"
    else:
        status = "published"
    return {
        "status": status,
        "superseded_by": replacements,
        "withdrawn_date": newest.get("obsoleted-date") if withdrawn else None,
    }


def _csrc_final_publications(entries: list[Any]) -> dict[str, list[dict[str, Any]]]:
    """Group CSRC's export entries by publication, final entries only.

    Drafts are left out: their withdrawal says a comment period closed, not
    that a final publication was withdrawn.

    Args:
        entries: The export's top-level list.

    Returns:
        Each ``docidentifier`` to its final entries, one per update.
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("status") != "final":
            continue
        identifier = entry.get("docidentifier")
        if isinstance(identifier, str) and identifier:
            grouped.setdefault(identifier, []).append(entry)
    return grouped


def _csrc_statuses(entries: list[Any]) -> dict[str, dict[str, Any]]:
    """Read each publication's status from CSRC's export.

    Args:
        entries: The export's top-level list.

    Returns:
        Lower-cased catalogue identifier to what :func:`_csrc_status` returns.
    """
    return {
        _csrc_catalogue_identifier(identifier).lower(): _csrc_status(group, identifier)
        for identifier, group in _csrc_final_publications(entries).items()
    }


def _csrc_only_records(
    entries: list[Any], catalogue: list[StandardRecord]
) -> list[StandardRecord]:
    """Build a record for each publication CSRC lists that MODS lacks (#653).

    MODS has no record of 44 withdrawn or replaced publications CSRC lists,
    among them the 2005 SP 800-53 and FIPS 186-3, nor of 27 current ones.
    Without one, ``get_standard`` reports them not found and a
    ``superseded_by`` naming them leads nowhere. The export holds what a
    record needs, except an abstract. Only the series the catalogue carries
    are built, CSRC's Cybersecurity White Papers among them (#672).

    Args:
        entries: The export's top-level list.
        catalogue: The records parsed from MODS.

    Returns:
        The new records, in the export's order.
    """
    known = {(r.get("identifier") or "").lower() for r in catalogue}
    added: list[StandardRecord] = []
    for identifier, group in _csrc_final_publications(entries).items():
        if identifier.partition(" ")[0] not in _CSRC_RECORD_SERIES:
            continue
        spelled = _csrc_catalogue_identifier(identifier)
        if spelled.lower() in known:
            continue
        known.add(spelled.lower())
        added.append(_csrc_record(spelled, group, identifier))
    return added


def _csrc_record(
    spelled: str, entries: list[dict[str, Any]], identifier: str
) -> StandardRecord:
    """Build one catalogue record from a publication's export entries.

    Args:
        spelled: The identifier in the catalogue's spelling.
        entries: The publication's final entries, one per update.
        identifier: Its ``docidentifier``.

    Returns:
        The record, with the status :func:`_csrc_status` reads.
    """
    first = min(entries, key=lambda e: e.get("published-date") or "")
    newest = max(entries, key=lambda e: e.get("published-date") or "")
    title = newest.get("title-main") or ""
    if newest.get("title-sub"):
        title = f"{title}: {newest['title-sub']}"
    # Like MODS, link the DOI when the publication has one.
    doi = next((e["doi"] for e in (newest, *entries) if e.get("doi")), None)
    number, _, revision = identifier.partition(" ")[2].partition(" Rev. ")
    status = _csrc_status(entries, identifier)
    return StandardRecord(
        identifier=spelled,
        aliases=[],
        title=title,
        body="NIST",
        number=number,
        revision=f"Rev. {revision}" if revision else None,
        published_date=first.get("published-date"),
        scope=None,
        committee=None,
        url=f"https://doi.org/{doi}" if doi else first.get("uri") or "",
        full_text_url=None,
        full_text_available=False,
        price=None,
        related=[],
        supersedes=[],
        status=status["status"],
        superseded_by=status["superseded_by"],
        withdrawn_date=status["withdrawn_date"],
    )


def _apply_csrc_statuses(
    records: list[StandardRecord], statuses: dict[str, dict[str, Any]]
) -> int:
    """Write CSRC's withdrawal data onto the catalogue records it names.

    A record CSRC does not list keeps the MODS reading, ``published``: the
    export covers CSRC's publications only, about 550 of the catalogue's
    11,000.

    Args:
        records: Records parsed from the MODS catalogue, updated in place.
        statuses: What :func:`_csrc_statuses` returns.

    Returns:
        How many records CSRC's data was applied to.
    """
    applied = 0
    for record in records:
        status = statuses.get((record.get("identifier") or "").lower())
        if status is not None:
            record.update(status)  # type: ignore[typeddict-item]
            applied += 1
    return applied


def _parse_nist_mods(xml_bytes: bytes) -> list[StandardRecord]:
    """Parse a NIST-Tech-Pubs MODS XML file into a list of StandardRecords.

    Only records belonging to recognised NIST series (SP, FIPS, NISTIR) are
    returned. Other series (internal reports, white papers without a series
    label) are skipped.

    Args:
        xml_bytes: Raw bytes of allrecords-MODS.xml.

    Returns:
        List of populated StandardRecord dicts.
    """
    ns = f"{{{_NIST_MODS_NS}}}"
    records: list[StandardRecord] = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        logger.warning("nist_mods_parse_error err=%s", exc)
        return []

    for mods in root.findall(f"{ns}mods"):
        record = _normalize_nist_mods(mods, ns)
        if record is not None:
            records.append(record)
    return records


def _spell_mods_sp_number(number: str) -> str:
    """Spell out the part, volume, version or edition in a MODS SP number.

    Args:
        number: The series number without its revision, e.g. ``"800-57pt1"``.

    Returns:
        The number as CSRC writes it, e.g. ``"800-57 Part 1"``; any other
        number comes back as given.
    """
    match = _MODS_SP_SUFFIX_RE.match(number)
    if match is None:
        return number
    base, kind, count, edition = match.groups()
    if edition is not None:
        kind, count = "e", edition
    return f"{base}{_MODS_SP_SUFFIX_LABELS[kind]}{int(count)}"


def _mods_series(mods: ET.Element, ns: str) -> tuple[str, str] | None:
    """Return a MODS record's NIST series prefix and series part number.

    Args:
        mods: A ``<mods>`` XML element.
        ns: Namespace prefix string.

    Returns:
        ``(prefix, part_number)`` with prefix ``NIST SP``, ``NISTIR`` or
        ``FIPS``, or ``None`` when the record is in no recognised series.
    """
    series_el = None
    for ri in mods.findall(f"{ns}relatedItem"):
        if ri.get("type") == "series":
            series_el = ri
            break
    if series_el is None:
        return None
    series_title_el = series_el.find(f"{ns}titleInfo/{ns}title")
    part_el = series_el.find(f"{ns}titleInfo/{ns}partNumber")
    series_title = (
        (series_title_el.text or "").lower() if series_title_el is not None else ""
    )
    part_number = part_el.text.strip() if part_el is not None and part_el.text else ""
    prefix = _nist_series_prefix(series_title)
    return (prefix, part_number) if prefix is not None else None


def _nist_series_prefix(series_title: str) -> str | None:
    """Map a lower-cased MODS series title to its NIST identifier prefix.

    Args:
        series_title: The series title, lower-cased.

    Returns:
        ``NIST SP``, ``NISTIR`` or ``FIPS``, or ``None`` for another series.
    """
    if "special publication" in series_title or "nist sp" in series_title:
        return _NIST_SP
    if any(k in series_title for k in ("nistir", "interagency", "internal report")):
        return "NISTIR"
    if "fips" in series_title or "federal information processing" in series_title:
        # FIPS 203, 204 and 205 carry the long title alone (#671).
        return "FIPS"
    return None


def _nist_canonical(prefix: str, part_number: str) -> tuple[str, str, str | None]:
    """Build the canonical identifier from a series prefix and part number.

    The part number carries an optional revision ("800-53r5" is 800-53,
    revision 5); the "r" of a version ("800-28ver2") is not a revision.

    Args:
        prefix: ``NIST SP``, ``NISTIR`` or ``FIPS``.
        part_number: The series part number.

    Returns:
        ``(canonical, number, revision)``; *revision* is ``None`` when absent.
    """
    m = re.match(r"^(.*?)(?<!ve)r(\d+)$", part_number)
    number, revision = (m.group(1), m.group(2)) if m else (part_number, None)
    if prefix == _NIST_SP:
        number = _spell_mods_sp_number(number)
        canonical = f"NIST SP {number}"
        if revision:
            canonical += f" Rev. {revision}"
        return canonical, number, revision
    if prefix == "NISTIR":
        return f"NISTIR {number.upper()}", number, revision
    return f"FIPS {number}", number, revision


def _mods_title(mods: ET.Element, ns: str) -> str:
    """Return a MODS record's title, with its subtitle after a colon.

    Args:
        mods: A ``<mods>`` XML element.
        ns: Namespace prefix string.

    Returns:
        The title, or an empty string.
    """
    title_el = mods.find(f"{ns}titleInfo/{ns}title")
    subtitle_el = mods.find(f"{ns}titleInfo/{ns}subTitle")
    title = (title_el.text or "").strip() if title_el is not None else ""
    if subtitle_el is not None and subtitle_el.text:
        title = f"{title}: {subtitle_el.text.strip()}"
    return title


def _mods_url(mods: ET.Element, ns: str) -> str:
    """Return a MODS record's primary display URL, else its first URL.

    Args:
        mods: A ``<mods>`` XML element.
        ns: Namespace prefix string.

    Returns:
        The URL, or an empty string.
    """
    for url_el in mods.findall(f"{ns}location/{ns}url"):
        if url_el.get("usage") == "primary display":
            return (url_el.text or "").strip()
    fallback = mods.find(f"{ns}location/{ns}url")
    return (fallback.text or "").strip() if fallback is not None else ""


def _mods_date(mods: ET.Element, ns: str) -> str | None:
    """Return a MODS record's first issue date, trailing dot stripped.

    Args:
        mods: A ``<mods>`` XML element.
        ns: Namespace prefix string.

    Returns:
        The date text, or ``None``.
    """
    for date_el in mods.iter(f"{ns}dateIssued"):
        if date_el.text:
            return date_el.text.strip().rstrip(".")
    return None


def _normalize_nist_mods(mods: ET.Element, ns: str) -> StandardRecord | None:
    """Normalise a single <mods> element to a StandardRecord.

    Args:
        mods: A ``<mods>`` XML element.
        ns: Namespace prefix string, e.g. ``"{http://www.loc.gov/mods/v3}"``.

    Returns:
        Populated StandardRecord or None if the record is not a recognised
        NIST series publication.
    """
    series = _mods_series(mods, ns)
    if series is None:
        return None  # skip unrecognised series
    canonical, number, revision = _nist_canonical(*series)
    title = _mods_title(mods, ns)
    abstract_el = mods.find(f"{ns}abstract")
    scope = (
        abstract_el.text.strip()
        if abstract_el is not None and abstract_el.text
        else None
    )
    url = _mods_url(mods, ns)
    pub_date = _mods_date(mods, ns)

    return StandardRecord(
        identifier=canonical,
        aliases=[],
        title=title,
        body="NIST",
        number=number,
        revision=f"Rev. {revision}" if revision else None,
        status="published",
        published_date=pub_date,
        withdrawn_date=None,
        superseded_by=[],
        supersedes=[],
        scope=scope,
        committee=None,
        url=url,
        full_text_url=None,  # MODS URL is a catalogue/DOI page, not a direct PDF link
        full_text_available=False,
        price=None,
        related=[],
    )


# ---------------------------------------------------------------------------
# W3C source fetcher
# ---------------------------------------------------------------------------

_W3C_API = "https://api.w3.org"
_W3C_TR = "https://www.w3.org/TR"

# Map common W3C spec names to their shortname for the API
_W3C_SHORTNAME_MAP: dict[str, str] = {
    "WCAG 2.1": "WCAG21",
    "WCAG 2.2": "WCAG22",
    "WCAG 2.0": "WCAG20",
    "WCAG 3.0": "wcag-3.0",
    "WebAuthn Level 1": "webauthn-1",
    "WebAuthn Level 2": "webauthn-2",
    "HTML5": "html5",
    "HTML Living Standard": "html",
}
_W3C_NAME_BY_SHORTNAME = {v: k for k, v in _W3C_SHORTNAME_MAP.items()}
# One page of a specification's superseded-by or supersedes collection; the
# most seen is 6.
_W3C_COLLECTION_ITEMS = 100
# The key under ``_links`` that lists a collection's specifications, by the
# link relation that names the collection.
_W3C_COLLECTION_KEYS = {"superseded-by": "superseded", "supersedes": "supersedes"}


def _w3c_identifiers(links: list[dict]) -> list[str]:  # type: ignore[type-arg]
    """Map W3C API specification links to the identifiers ``get`` accepts.

    Args:
        links: ``{href, title}`` links, ``href`` ending in the shortname.

    Returns:
        The mapped name (``HTML5``) or the shortname, once each, in order.
    """
    found: list[str] = []
    for link in links:
        if not isinstance(link, dict):
            continue
        shortname = str(link.get("href", "")).rstrip("/").rsplit("/", 1)[-1]
        ident = _W3C_NAME_BY_SHORTNAME.get(shortname, shortname)
        if ident and ident not in found:
            found.append(ident)
    return found


class _W3CFetcher:
    """Fetches W3C specification metadata from the W3C API.

    On first search, downloads all specification stubs (paginated, ~1682 total)
    and caches them in memory as ``{shortname, title}`` pairs. Subsequent
    searches filter in-memory without network I/O.  Individual spec fetches
    via ``get()`` always hit the API directly.

    Args:
        http: Shared httpx async client.
        limiter: Rate limiter enforcing ~0.5s between requests.
    """

    def __init__(self, http: httpx.AsyncClient, limiter: RateLimiter) -> None:
        self._http = http
        self._limiter = limiter
        self._stubs: list[dict[str, str]] | None = None  # [{shortname, title}]
        self._lock = asyncio.Lock()

    def _to_shortname(self, identifier: str) -> str:
        """Convert a human-readable W3C identifier to an API shortname.

        Args:
            identifier: Human-readable identifier like "WCAG 2.1".

        Returns:
            API shortname like "WCAG21".
        """
        if identifier in _W3C_SHORTNAME_MAP:
            return _W3C_SHORTNAME_MAP[identifier]
        return re.sub(r"[\s.]", "", identifier)

    async def _ensure_stubs(self) -> list[dict[str, str]]:
        """Download all spec stubs (paginated) and cache in memory.

        Returns:
            List of ``{shortname, title}`` dicts.

        Raises:
            StandardsUpstreamError: A page never got a usable answer; nothing
                is cached, so the next call tries again.
        """
        if self._stubs is not None:
            return self._stubs
        async with self._lock:
            if self._stubs is not None:
                return self._stubs
            stubs: list[dict[str, str]] = []
            page = 1
            while True:
                # A failed page raises before anything is kept, so a partial
                # list is never cached as the whole catalogue (#453).
                resp = await _upstream_get(
                    self._http,
                    self._limiter,
                    "W3C",
                    f"{_W3C_API}/specifications",
                    params={"page": page, "limit": 100},
                )
                if resp.status_code != 200:
                    raise _refused("W3C", resp)
                data = _json_answer("W3C", resp)
                page_specs = data.get("_links", {}).get("specifications") or []
                for spec in page_specs:
                    href = spec.get("href", "")
                    shortname = href.rstrip("/").rsplit("/", 1)[-1]
                    title = spec.get("title", "")
                    if shortname:
                        stubs.append({"shortname": shortname, "title": title})
                pages = data.get("pages", 1)
                if page >= pages:
                    break
                page += 1
            self._stubs = stubs
            logger.info("w3c_stubs_cached count=%d", len(stubs))
        return self._stubs

    async def get(self, identifier: str) -> StandardRecord | None:
        """Fetch a single W3C specification by identifier.

        Args:
            identifier: Human-readable identifier (e.g. "WCAG 2.1").

        Returns:
            Populated StandardRecord or None if not found.

        Raises:
            StandardsUpstreamError: W3C never gave a usable answer to the
                lookup, or to the lookup of the specifications it links as
                replacing it or replaced by it.
        """
        shortname = self._to_shortname(identifier)
        resp = await _upstream_get(
            self._http, self._limiter, "W3C", f"{_W3C_API}/specifications/{shortname}"
        )
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise _refused("W3C", resp)
        spec = _json_answer("W3C", resp)
        return await self._record(spec)

    async def _linked_specs(self, spec: dict, rel: str) -> list[str]:  # type: ignore[type-arg]
        """Return the identifiers of the specifications ``spec`` links as *rel*.

        A specification links the ones that replace it as a collection,
        ``_links.superseded-by`` (#638), and the ones it replaced as
        ``_links.supersedes`` (#649). Each takes one more request; most
        specifications have neither link and cost none. As for an obsoleted
        RFC, a missing answer would read as no link at all and be cached, so
        a failed lookup raises.

        Args:
            spec: W3C API specification object.
            rel: ``"superseded-by"`` or ``"supersedes"``.

        Returns:
            Identifiers in the form ``get`` accepts; empty when ``spec`` has
            no such link.

        Raises:
            StandardsUpstreamError: The lookup never got a usable answer.
        """
        link = ((spec.get("_links") or {}).get(rel) or {}).get("href")
        if not link:
            return []
        await self._limiter.acquire()
        try:
            resp = await self._http.get(link, params={"items": _W3C_COLLECTION_ITEMS})
        except httpx.HTTPError as exc:
            logger.warning("w3c_link_request_failed rel=%s error=%s", rel, exc)
            raise StandardsUpstreamError(
                "W3C", detail=f"{rel} lookup never reached the W3C API: {exc}"
            ) from exc
        if resp.status_code != 200:
            logger.warning(
                "w3c_link_error rel=%s status=%d url=%s",
                rel,
                resp.status_code,
                str(resp.url),
            )
            raise StandardsUpstreamError(
                "W3C",
                status=resp.status_code,
                detail=f"the W3C API refused the {rel} lookup",
            )
        payload = resp.json()
        if (payload.get("pages") or 1) > 1:
            logger.warning("w3c_link_truncated rel=%s url=%s", rel, link)
        items = (payload.get("_links") or {}).get(_W3C_COLLECTION_KEYS[rel]) or []
        return _w3c_identifiers(items)

    async def _record(self, spec: dict) -> StandardRecord:  # type: ignore[type-arg]
        """Build the record for ``spec`` with both supersession links read.

        Args:
            spec: W3C API specification object.

        Returns:
            Populated StandardRecord.

        Raises:
            StandardsUpstreamError: Either link's lookup never got a usable
                answer.
        """
        return _normalize_w3c(
            spec,
            superseded_by=await self._linked_specs(spec, "superseded-by"),
            supersedes=await self._linked_specs(spec, "supersedes"),
        )

    async def search(self, query: str, *, limit: int = 10) -> list[StandardRecord]:
        """Search W3C specifications by keyword against cached stubs.

        Downloads all stubs on first call (paginated). Filters by title
        client-side, then fetches full spec objects for the top matches.

        Args:
            query: Search string.
            limit: Maximum results.

        Returns:
            List of matching StandardRecord dicts.

        Raises:
            StandardsUpstreamError: W3C never gave a usable answer to the
                catalogue, a matching specification or the specifications
                it links as replacing it or replaced by it.
        """
        stubs = await self._ensure_stubs()
        if not stubs:
            return []
        q = query.lower()
        matches = [
            s for s in stubs if q in s["title"].lower() or q in s["shortname"].lower()
        ][:limit]

        results: list[StandardRecord] = []
        for stub in matches:
            resp = await _upstream_get(
                self._http,
                self._limiter,
                "W3C",
                f"{_W3C_API}/specifications/{stub['shortname']}",
            )
            if resp.status_code == 404:
                # Listed but gone: W3C answered that it does not hold it.
                logger.debug("w3c_spec_not_found shortname=%s", stub["shortname"])
                continue
            if resp.status_code != 200:
                raise _refused("W3C", resp)
            spec = _json_answer("W3C", resp)
            results.append(await self._record(spec))
        return results


def _normalize_w3c(
    spec: dict,  # type: ignore[type-arg]
    superseded_by: list[str] | None = None,
    supersedes: list[str] | None = None,
) -> StandardRecord:
    """Normalise a W3C API specification object to a StandardRecord.

    The specification object carries the document URL as ``shortlink`` and the
    latest version as ``_links.latest-version``, whose ``title`` is that
    version's status and whose ``href`` ends in its date. It has no top-level
    status or date (#630).

    A replaced specification keeps the status of its last version (Web Forms
    2.0's is ``Working Draft``), so a replacement outranks it (#638).

    Args:
        spec: Raw W3C API specification object.
        superseded_by: Identifiers of the specifications that replace it.
        supersedes: Identifiers of the specifications it replaced.

    Returns:
        Populated StandardRecord.
    """
    title = spec.get("title", "")
    shortname = spec.get("shortname", "")
    tr_url = spec.get("shortlink") or f"{_W3C_TR}/{shortname}/"
    latest = (spec.get("_links") or {}).get("latest-version") or {}
    status = (
        "superseded" if superseded_by else _map_w3c_status(latest.get("title") or "")
    )
    date_m = re.search(r"/(\d{4})(\d{2})(\d{2})$", latest.get("href") or "")
    published = "-".join(date_m.groups()) if date_m else None
    # get() accepts what it is given back: a mapped name or the shortname.
    identifier = _W3C_NAME_BY_SHORTNAME.get(shortname, shortname) or title

    return StandardRecord(
        identifier=identifier,
        aliases=[a for a in (shortname, title) if a and a != identifier],
        title=title,
        body="W3C",
        number=shortname,
        revision=None,
        status=status,
        published_date=published,
        withdrawn_date=None,
        superseded_by=list(superseded_by or []),
        supersedes=list(supersedes or []),
        scope=spec.get("description"),
        committee=None,
        url=tr_url,
        full_text_url=tr_url,
        full_text_available=True,
        price=None,
        related=[],
    )


def _map_w3c_status(status_title: str) -> str:
    """Map a W3C version status (e.g. ``"Retired"``) to a record status.

    Args:
        status_title: The ``title`` of the specification's latest version link.

    Returns:
        ``"superseded"``, ``"draft"`` or ``"published"``.
    """
    status_raw = status_title.lower()
    if "retired" in status_raw or "superseded" in status_raw:
        return "superseded"
    if "recommendation" in status_raw:
        return "published"
    if "draft" in status_raw or "working" in status_raw:
        return "draft"
    return "published"


# ---------------------------------------------------------------------------
# ETSI source fetcher (standards search data endpoint)
# ---------------------------------------------------------------------------

_ETSI_BASE = "https://www.etsi.org"
_ETSI_DATA_PATH = "/custom/standardssearch/data.php"
# One page of data.php holds 50 rows; get() reads one page and picks the
# newest edition of the exact identifier from it.
_ETSI_SEARCH_PARAMS: dict[str, str | int] = {
    "version": "0",
    "published": "1",
    "onApproval": "1",
    "withdrawn": "0",
    "historical": "0",
    "isCurrent": "1",
    "superseded": "0",
    "startDate": "1988-01-15",
    "sort": "1",
    "title": "1",
    "etsiNumber": "1",
    # content=1 also matches document text, so an identifier ETSI does not
    # publish still returns thousands of unrelated rows (#624).
    "content": "0",
    # Without it every row's Scope is null.
    "includeScope": "1",
}
# get() also asks for withdrawn, historical and replaced editions: without
# them a deliverable whose newest edition is one of those is "not found"
# (#640). search() keeps them out, or keyword results fill with old editions.
_ETSI_LOOKUP_PARAMS: dict[str, str | int] = {
    **_ETSI_SEARCH_PARAMS,
    "withdrawn": "1",
    "historical": "1",
    "superseded": "1",
}
_ETSI_SUPERSEDED_PATH = "/custom/standardssearch/superseded.php"
_ETSI_EDITION_RE = re.compile(r"V(\d+(?:\.\d+)*)\s+\((\d{4}-\d{2})\)")


class _ETSIFetcher:
    """Fetches ETSI standard metadata from the ETSI standards search data endpoint.

    Calls ``https://www.etsi.org/custom/standardssearch/data.php``, the JSON
    endpoint ETSI's own standards search page reads. It replaced the Joomla
    route ``/?option=com_standardssearch&view=data&format=json``, which now
    answers ``200`` with an HTML page (#624). A web application firewall in
    front of it refuses curl's default ``User-Agent`` with ``403``; httpx's
    default passes.

    The endpoint answers ``[]`` both for a search with no hits and for a
    malformed request, so the parameters here must stay well formed. See
    ``docs/design/reference/etsi-standards-search.md`` (#454) before changing
    this class.

    Args:
        http: Shared httpx async client.
        limiter: Rate limiter enforcing ~1s between requests.
    """

    def __init__(self, http: httpx.AsyncClient, limiter: RateLimiter) -> None:
        self._http = http
        self._limiter = limiter

    async def search(self, query: str, *, limit: int = 10) -> list[StandardRecord]:
        """Search ETSI standards by keyword.

        An empty list means ETSI answered and publishes no such standard. Every
        other outcome raises, because a caller that cannot tell those apart
        reports an outage as an absence (#401).

        Args:
            query: Search string (e.g. "303 645", "IoT security").
            limit: Maximum results.

        Returns:
            List of matching StandardRecord dicts.

        Raises:
            StandardsUpstreamError: ETSI refused the request, never received
                it, or answered in a shape this client cannot read.
        """
        items = await self._rows(query, _ETSI_SEARCH_PARAMS)
        # One response holds every match, so all of them are ranked (#487).
        return rank_standards(map(_normalize_etsi, items), query)[:limit]

    async def _rows(self, query: str, flags: dict[str, str | int]) -> list[dict]:  # type: ignore[type-arg]
        """Return the raw ``data.php`` rows for ``query`` under ``flags``.

        Args:
            query: Search string.
            flags: The form fields to send beside ``search`` and ``page``.

        Returns:
            One page of rows, in ETSI's order.

        Raises:
            StandardsUpstreamError: ETSI refused the request, never received
                it, or answered in a shape this client cannot read.
        """
        await self._limiter.acquire()
        params = {**flags, "search": query, "page": 1}
        # Each failure keeps logging where the detail is in hand, then raises,
        # so operators see what they saw before and callers get a decision.
        try:
            resp = await self._http.get(f"{_ETSI_BASE}{_ETSI_DATA_PATH}", params=params)
        except httpx.HTTPError as exc:
            logger.warning("etsi_api_request_failed error=%s", exc)
            raise StandardsUpstreamError(
                "ETSI", detail=f"request never reached ETSI: {exc}"
            ) from exc
        if resp.status_code != 200:
            logger.warning(
                "etsi_api_error status=%d url=%s", resp.status_code, str(resp.url)
            )
            raise StandardsUpstreamError(
                "ETSI", status=resp.status_code, detail="ETSI refused the request"
            )
        try:
            items: list[dict] = resp.json()  # type: ignore[type-arg]
        except json.JSONDecodeError as exc:
            logger.warning(
                "etsi_api_json_decode_error url=%s err=%s", str(resp.url), exc
            )
            # A retired route answers 200 with an HTML page (#624), so the
            # status says "success" and only the content type explains itself.
            raise StandardsUpstreamError(
                "ETSI",
                status=resp.status_code,
                detail=(
                    "answered with a non-JSON body, content-type: "
                    f"{resp.headers.get('content-type', 'unknown')}"
                ),
            ) from exc
        if not isinstance(items, list):
            logger.warning("etsi_api_unexpected_response type=%s", type(items).__name__)
            raise StandardsUpstreamError(
                "ETSI",
                status=resp.status_code,
                detail=f"expected a JSON array, got {type(items).__name__}",
            )
        return items

    async def get(self, identifier: str) -> StandardRecord | None:
        """Fetch a single ETSI standard by canonical identifier.

        ``None`` means ETSI answered and holds no such standard. A failure
        propagates rather than collapsing into ``None``, which would tell the
        caller to stop asking about a standard that may well exist (#401).

        The search matches titles and numbers, so its rows can include other
        deliverables that mention the number (``ETSI EN 303 645`` also returns
        ``ETSI TS 103 929``). Only rows whose identifier equals the requested
        one count, and of those the newest edition is returned. The lookup
        includes withdrawn, historical and replaced editions, so a deliverable
        whose newest edition is one of them reports that status (#640). An
        edition still on approval counts only when the deliverable has no
        other: until then the published edition is the standard (#651).

        Args:
            identifier: Canonical identifier (e.g. "ETSI EN 303 645").

        Returns:
            Populated StandardRecord, or None when ETSI reports no match.

        Raises:
            StandardsUpstreamError: ETSI never gave a usable answer to the
                search or to the replacement lookup.
        """
        wanted = _etsi_key(identifier)
        rows = await self._rows(identifier, _ETSI_LOOKUP_PARAMS)
        total = str(
            (rows[0] if rows and isinstance(rows[0], dict) else {}).get(
                "total_count", ""
            )
        )
        if total.isdigit() and int(total) > len(rows):
            # Only page 1 is read, and ETSI's order is not by date.
            logger.warning(
                "etsi_lookup_truncated identifier=%s total=%s read=%s",
                identifier,
                total,
                len(rows),
            )
        mine = [
            r
            for r in rows
            if isinstance(r, dict) and _etsi_key(_etsi_canonical(r)) == wanted
        ]
        if not mine:
            return None
        newest = max(mine, key=_etsi_lookup_order)
        replaced_by: list[str] = []
        if newest.get("superseded") == "1":
            replaced_by = await self._replacing_deliverables(newest, wanted)
        return _normalize_etsi(newest, replaced_by)

    async def _replacing_deliverables(self, row: dict, wanted: str) -> list[str]:  # type: ignore[type-arg]
        """Return the deliverables ``superseded.php`` names as replacing ``row``.

        ETSI answers ``200`` with an ``{"error": ...}`` object when it names
        no replacement. The edition stays ``superseded`` on its own flag, so
        that answer yields an empty list; a refused or unreadable request
        raises, as the search does.

        Args:
            row: The ``data.php`` row of an edition flagged ``superseded``.
            wanted: The requested identifier in :func:`_etsi_key` form, left
                out of the result.

        Returns:
            Identifiers of the replacing deliverables, once each, in ETSI's
            order.

        Raises:
            StandardsUpstreamError: The lookup never got a usable answer.
        """
        await self._limiter.acquire()
        url = f"{_ETSI_BASE}{_ETSI_SUPERSEDED_PATH}"
        try:
            resp = await self._http.get(url, params={"wki_id": row.get("wki_id", "")})
        except httpx.HTTPError as exc:
            logger.warning("etsi_superseded_request_failed error=%s", exc)
            raise StandardsUpstreamError(
                "ETSI", detail=f"replacement lookup never reached ETSI: {exc}"
            ) from exc
        if resp.status_code != 200:
            logger.warning(
                "etsi_superseded_error status=%d url=%s",
                resp.status_code,
                str(resp.url),
            )
            raise StandardsUpstreamError(
                "ETSI",
                status=resp.status_code,
                detail="ETSI refused the replacement lookup",
            )
        try:
            payload = resp.json()
        except json.JSONDecodeError as exc:
            logger.warning("etsi_superseded_json_decode_error url=%s", str(resp.url))
            raise StandardsUpstreamError(
                "ETSI", status=200, detail="replacement lookup answered non-JSON"
            ) from exc
        if not isinstance(payload, list):
            logger.info("etsi_superseded_none_named wki_id=%s", row.get("wki_id", ""))
            return []
        found: list[str] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            ident = _etsi_canonical(item)
            if ident and _etsi_key(ident) != wanted and ident not in found:
                found.append(ident)
        return found


def _etsi_canonical(row: dict) -> str:  # type: ignore[type-arg]
    """Return a row's identifier without its version and date.

    ``"ETSI EN 303 645 V3.1.3 (2024-09)"`` gives ``"ETSI EN 303 645"``.
    """
    return str(row.get("ETSI_DELIVERABLE") or "").split(" V")[0].strip()


def _etsi_edition_order(row: dict) -> tuple[str, tuple[int, ...]]:  # type: ignore[type-arg]
    """Sort key putting a deliverable's newest edition last: date, then version."""
    m = _ETSI_EDITION_RE.search(str(row.get("ETSI_DELIVERABLE") or ""))
    if not m:
        return ("", ())
    return (m.group(2), tuple(int(n) for n in m.group(1).split(".")))


def _etsi_on_approval(row: dict) -> bool:  # type: ignore[type-arg]
    """Say whether an ETSI row is an edition still on approval (#651).

    relaton-etsi reads a ``STATUS_CODE`` below 12 as on approval. Every row
    a search restricted to on-approval editions returned carries 9 or 10;
    published ones carry 12, historical ones 13.

    Args:
        row: A single dict from the ``data.php`` response array.

    Returns:
        True for a numeric ``STATUS_CODE`` below 12.
    """
    code = str(row.get("STATUS_CODE") or "")
    return code.isdigit() and int(code) < 12


def _etsi_lookup_order(row: dict) -> tuple[bool, str, tuple[int, ...]]:  # type: ignore[type-arg]
    """Sort key for ``get()``: an edition on approval ranks below any other.

    A deliverable with a published edition and a revision still on approval
    is the published one until the revision is approved; a deliverable whose
    only editions are on approval reports its newest draft.

    Args:
        row: A single dict from the ``data.php`` response array.

    Returns:
        ``(not on approval, date, version)``, newest last.
    """
    return (not _etsi_on_approval(row), *_etsi_edition_order(row))


def _etsi_key(identifier: str) -> str:
    """Return an ETSI identifier in the form used to compare two of them.

    Args:
        identifier: An ETSI identifier, e.g. ``"ETSI EN 303 645"``.

    Returns:
        The identifier upper-cased with whitespace collapsed.
    """
    return " ".join(identifier.upper().split())


def _etsi_status(item: dict, superseded_by: list[str] | None) -> str:  # type: ignore[type-arg]
    """Return the status of an ETSI search data row.

    Args:
        item: A single dict from the ``data.php`` response array.
        superseded_by: Identifiers of the deliverables that replace it.

    Returns:
        ``superseded``, ``withdrawn``, ``draft`` or ``published``, read as
        :func:`_normalize_etsi` describes.
    """
    if superseded_by or item.get("superseded") == "1":
        return "superseded"
    action_type = (item.get("ACTION_TYPE") or "").upper()
    if action_type == "WD" or item.get("STATUS_CODE") == "13":
        return "withdrawn"
    if _etsi_on_approval(item):
        return "draft"
    return "published"


def _normalize_etsi(
    item: dict,  # type: ignore[type-arg]
    superseded_by: list[str] | None = None,
) -> StandardRecord:
    """Normalise a single ETSI search data row to a StandardRecord.

    An edition ETSI flags ``superseded`` reports ``superseded``; one that is
    withdrawn (``ACTION_TYPE`` ``WD``) or historical (``STATUS_CODE`` 13)
    reports ``withdrawn``, and one still on approval (``STATUS_CODE`` below
    12) reports ``draft``: the reading relaton-etsi uses. See
    ``docs/design/reference/etsi-standards-search.md``.

    Args:
        item: A single dict from the ``data.php`` response array.
        superseded_by: Identifiers of the deliverables that replace it.

    Returns:
        Populated StandardRecord.
    """
    deliverable = item.get("ETSI_DELIVERABLE", "")
    title = item.get("TITLE", "")
    pathname = item.get("EDSpathname", "")
    pdffile = item.get("EDSPDFfilename", "")
    scope = item.get("Scope") or None
    tb = item.get("TB") or None

    # Canonical identifier: strip trailing version string, e.g.
    # "ETSI EN 303 645 V3.1.3 (2024-09)" → "ETSI EN 303 645"
    # "ETSI TS 102 690-1 V2.0.16 (2013-09)" → "ETSI TS 102 690-1"
    canonical = deliverable.split(" V")[0].strip()

    # Version from deliverable string
    vm = re.search(r"V([\d.]+)\s+\((\d{4}-\d{2})\)", deliverable)
    version = vm.group(1) if vm else None
    pub_date = vm.group(2) if vm else None

    status = _etsi_status(item, superseded_by)

    pdf_url: str | None = None
    if pathname and pdffile:
        pdf_url = f"{_ETSI_BASE}/deliver/{pathname}{pdffile}"

    return StandardRecord(
        identifier=canonical,
        aliases=[deliverable] if deliverable != canonical else [],
        title=title,
        body="ETSI",
        number=re.sub(r"^ETSI\s+\w+\s+", "", canonical),
        revision=version,
        status=status,
        published_date=pub_date,
        withdrawn_date=None,
        superseded_by=list(superseded_by or []),
        supersedes=[],
        scope=scope,
        committee=tb,
        url=pdf_url or f"{_ETSI_BASE}/standards",
        full_text_url=pdf_url,
        full_text_available=pdf_url is not None,
        price=None,
        related=[],
    )


class _CCFetcher:
    """Cache-only fetcher for Common Criteria standards.

    CC has no live API — all records are populated by ``CCLoader`` via
    ``sync-standards --body CC``. This fetcher delegates ``get`` and
    ``search`` to the cache and emits a WARNING on cache miss with the
    sync-command hint so operators see the gap.

    Conforms to the ``_StandardsFetcher`` Protocol.
    """

    def __init__(self, *, cache: CacheProtocol | None = None) -> None:
        """Initialise the fetcher.

        Args:
            cache: Optional cache. When ``None``, ``get`` always returns
                ``None`` and ``search`` returns ``[]``.
        """
        self._cache = cache

    async def get(self, identifier: str) -> StandardRecord | None:
        """Return cached CC record, or ``None`` (with WARNING log)."""
        if self._cache is None:
            logger.warning(
                "cc_cache_miss identifier=%s reason=no_cache_configured",
                identifier,
            )
            return None
        record = await self._cache.get_standard(identifier)
        if record is None:
            logger.warning(
                "cc_cache_miss identifier=%s hint=%s",
                identifier,
                "run sync-standards --body CC",
            )
        return record

    async def search(self, query: str, *, limit: int = 10) -> list[StandardRecord]:
        """Search synced CC records via the cache."""
        if self._cache is None:
            return []
        return await self._cache.search_synced_standards(
            query, source="CC", limit=limit
        )


class _CENFetcher:
    """Cache-only fetcher for CEN/CENELEC harmonised standards.

    CEN has no live API — all records are populated by ``CENLoader`` via
    ``sync-standards --body CEN``. This fetcher delegates ``get`` and
    ``search`` to the cache and emits a WARNING on cache miss.

    Conforms to the ``_StandardsFetcher`` Protocol.
    """

    def __init__(self, *, cache: CacheProtocol | None = None) -> None:
        """Initialise the fetcher.

        Args:
            cache: Optional cache. When ``None``, ``get`` always returns
                ``None`` and ``search`` returns ``[]``.
        """
        self._cache = cache

    async def get(self, identifier: str) -> StandardRecord | None:
        """Return cached CEN record, or ``None`` (with WARNING log)."""
        if self._cache is None:
            logger.warning(
                "cen_cache_miss identifier=%s reason=no_cache_configured",
                identifier,
            )
            return None
        record = await self._cache.get_standard(identifier)
        if record is None:
            logger.warning(
                "cen_cache_miss identifier=%s hint=%s",
                identifier,
                "run sync-standards --body CEN",
            )
        return record

    async def search(self, query: str, *, limit: int = 10) -> list[StandardRecord]:
        """Search synced CEN records via the cache."""
        if self._cache is None:
            return []
        return await self._cache.search_synced_standards(
            query, source="CEN", limit=limit
        )


# ---------------------------------------------------------------------------
# StandardsClient — public orchestrator
# ---------------------------------------------------------------------------


def _collect_search(
    outcomes: list[Any],
    query: str,
    limit: int,
) -> tuple[list[StandardRecord], list[StandardsUpstreamError]]:
    """Split gathered search outcomes into records and reportable failures.

    Merging only the lists is what let an all-bodies search read as complete
    while one body was down (#401), so a source that failed is named here
    rather than dropped.

    Anything that is not a :class:`StandardsUpstreamError` is logged and
    skipped, which is what this loop did silently with every exception before.

    Args:
        outcomes: Results of ``asyncio.gather(..., return_exceptions=True)``.
        query: The query searched for, which ranks the merged records.
        limit: Maximum records to return.

    Returns:
        The merged records, ranked across bodies (#487) and capped at
        ``limit``, and the failures to report.
    """
    merged: list[StandardRecord] = []
    failures: list[StandardsUpstreamError] = []
    for outcome in outcomes:
        if isinstance(outcome, StandardsUpstreamError):
            failures.append(outcome)
        elif isinstance(outcome, BaseException):
            logger.warning(
                "standards_search_fetcher_crashed err=%r", outcome, exc_info=outcome
            )
        elif isinstance(outcome, list):
            # The list check is the one this loop already had. The Protocol
            # and mypy make anything else unreachable, but extending on a
            # non-list would splice a string apart rather than skip it.
            merged.extend(outcome)
    return rank_standards(merged, query)[:limit], failures


class StandardsClient:
    """Unified client for every standards body the server covers.

    Routes search and lookup requests to the appropriate source fetcher
    (IETF, NIST, W3C, ETSI asked live; ISO, IEC, IEEE, CC, CEN from the synced
    catalogue) based on the body parameter or identifier prefix.

    The fetchers share a single ``httpx.AsyncClient``. ETSI maintains an
    in-memory catalogue index to avoid per-query scraping.

    Args:
        http: Shared httpx async client. Closed by ``aclose()``.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        cache_dir: Path | None = None,
        cache: CacheProtocol | None = None,
    ) -> None:
        from ._relaton_live import RelatonLiveFetcher

        self._http = http
        # Four RelatonLiveFetcher instances (ISO, IEC, IEEE, ISO/IEC) so each
        # body key can carry its own source filter when search() delegates to
        # the cache. The ISO/IEC variant uses source=None to cover
        # joint-committee records and must be listed last so it wins the type
        # dedup in _one_fetcher_per_type() for all-bodies searches.
        self._fetchers: dict[str, _StandardsFetcher] = {
            "IETF": _IETFFetcher(http, RateLimiter(delay=0.5)),
            "NIST": _NISTFetcher(http, RateLimiter(delay=1.0), cache_dir=cache_dir),
            "W3C": _W3CFetcher(http, RateLimiter(delay=0.5)),
            "ETSI": _ETSIFetcher(http, RateLimiter(delay=1.0)),
            "ISO": RelatonLiveFetcher(http=http, cache=cache, source="ISO"),
            "IEC": RelatonLiveFetcher(http=http, cache=cache, source="IEC"),
            "IEEE": RelatonLiveFetcher(http=http, cache=cache, source="IEEE"),
            "ISO/IEC": RelatonLiveFetcher(http=http, cache=cache, source=None),
            "CC": _CCFetcher(cache=cache),
            "CEN": _CENFetcher(cache=cache),
        }

    async def search(
        self,
        query: str,
        *,
        body: str | None = None,
        limit: int = 10,
    ) -> list[StandardRecord]:
        """Search standards by query string, optionally filtered to one body.

        Args:
            query: Identifier, title, or free text.
            body: Optional body filter: "IETF", "NIST", "W3C", "ETSI",
                "ISO", "IEC", "ISO/IEC", "IEEE", "CC", or "CEN". ISO / IEC /
                ISO/IEC / IEEE / CC / CEN results come from the locally synced
                cache; run ``sync-standards`` first for non-empty results.
            limit: Maximum results.

        Returns:
            List of StandardRecord dicts.
        """
        records, _ = await self.search_with_failures(query, body=body, limit=limit)
        return records

    async def search_with_failures(
        self,
        query: str,
        *,
        body: str | None = None,
        limit: int = 10,
    ) -> tuple[list[StandardRecord], list[StandardsUpstreamError]]:
        """Search standards, naming any source that never answered.

        :meth:`search` drops the failures for callers that cannot act on
        them. Callers that report to a user take them, because an empty
        result and a source that was down are different answers (#401).

        Args:
            query: Identifier, title, or free text.
            body: Optional body filter, as for :meth:`search`.
            limit: Maximum results.

        Returns:
            The matching records, and the failures gathered while finding
            them. A failing body never removes another body's results.
        """
        if body is not None:
            fetcher = self._fetchers.get(body.upper())
            if fetcher is None:
                return [], []
            try:
                found = await fetcher.search(query, limit=limit)
            except StandardsUpstreamError as exc:
                return [], [exc]
            return rank_standards(found, query)[:limit], []

        # Search all sources concurrently, one call per fetcher type. For
        # RelatonLiveFetcher specifically, the ISO/IEC variant (source=None)
        # returns unfiltered Relaton records and subsumes the ISO/IEC-scoped
        # instances — last-wins overwrite keeps it (dict insertion order:
        # ISO → IEC → ISO/IEC). This is a deliberate, type-based dedup; if
        # a second instance of any non-Relaton type is ever registered, the
        # earlier one will be silently skipped.
        one_per_type = self._one_fetcher_per_type()
        outcomes = await asyncio.gather(
            *(f.search(query, limit=limit) for f in one_per_type),
            return_exceptions=True,
        )
        return _collect_search(list(outcomes), query, limit)

    async def get(self, identifier: str) -> StandardRecord | None:
        """Resolve and fetch a single standard by identifier.

        Attempts local regex resolution first; if unambiguous, routes to the
        matching source fetcher. Falls back to searching all fetchers.

        Args:
            identifier: Canonical or fuzzy identifier.

        Returns:
            Populated StandardRecord or None.
        """
        record, _ = await self.get_with_failures(identifier)
        return record

    async def get_with_failures(
        self, identifier: str
    ) -> tuple[StandardRecord | None, list[StandardsUpstreamError]]:
        """Fetch one standard, naming any source that never answered.

        ``(None, [])`` means the sources answered and hold no such standard.
        ``(None, [failure])`` means nobody could say, which a caller must not
        report as an absence (#401).

        Args:
            identifier: Canonical or fuzzy identifier.

        Returns:
            The record if one was found, and the failures gathered on the way.
        """
        failures: list[StandardsUpstreamError] = []
        resolved = resolve_identifier_local(identifier)
        if resolved is not None:
            canonical, body = resolved
            fetcher = self._fetchers.get(body)
            if fetcher is not None:
                try:
                    return await fetcher.get(canonical), failures
                except StandardsUpstreamError as exc:
                    return None, [exc]

        # No local resolution — try one fetcher per type. See
        # :meth:`_one_fetcher_per_type` for the dedup contract. A source that
        # fails is recorded and the walk continues: ETSI sits fourth, so
        # stopping here would leave Relaton, CC and CEN never tried.
        for fetcher in self._one_fetcher_per_type():
            try:
                result = await fetcher.get(identifier)
            except StandardsUpstreamError as exc:
                failures.append(exc)
                continue
            if result is not None:
                return result, failures
        return None, failures

    def _one_fetcher_per_type(self) -> list[_StandardsFetcher]:
        """Return one fetcher per concrete fetcher class.

        Used by the all-bodies paths of :meth:`search` and :meth:`get` so that
        fetchers registered under multiple body keys are only invoked once.

        For :class:`RelatonLiveFetcher` (registered under ``ISO``, ``IEC``,
        ``IEEE``, ``ISO/IEC``), the last-wins overwrite keeps the ``ISO/IEC``
        variant whose ``source=None`` returns all synced Relaton records — the
        ISO-, IEC-, and IEEE-scoped instances would be subsumed by it.
        Insertion order of ``self._fetchers`` (``ISO`` → ``IEC`` → ``IEEE`` →
        ``ISO/IEC``) is load-bearing.

        Non-Relaton fetchers appear exactly once today; if a second instance
        of any of those types is ever added, it will replace the earlier one
        — register distinct wrapper types if that matters.
        """
        by_type: dict[type[object], _StandardsFetcher] = {}
        for f in self._fetchers.values():
            by_type[type(f)] = f
        return list(by_type.values())

    async def resolve(self, raw: str) -> list[StandardRecord]:
        """Resolve a raw citation string to one or more StandardRecords.

        Returns a single-item list when unambiguous, multiple items when
        the raw string matches multiple standards, a stub record (title="")
        when locally resolved but the source fetch failed, or an empty list
        when completely unresolvable.

        Args:
            raw: Raw citation string.

        Returns:
            List of matching StandardRecord dicts.
        """
        resolved = resolve_identifier_local(raw)
        if resolved is not None:
            canonical, body = resolved
            fetcher = self._fetchers.get(body)
            if fetcher:
                try:
                    record = await fetcher.get(canonical)
                except StandardsUpstreamError:
                    # Falls through to the stub below, which is what a failed
                    # fetch already produced here. Reporting this failure to
                    # the caller is resolve()'s own change to make, not this
                    # one's; the stub's shortcomings are pre-existing.
                    record = None
                if record is not None:
                    return [record]
            # Identifier resolved locally but source fetch failed — return minimal stub
            # so callers can still surface the canonical form rather than "not found"
            logger.warning(
                "standards_fetch_failed canonical=%s body=%s", canonical, body
            )
            return [
                StandardRecord(
                    identifier=canonical, body=body, title="", full_text_available=False
                )
            ]

        # No local resolution — fall back to API search across all bodies
        results = await self.search(raw, limit=5)
        return results

    async def download(self, url: str) -> bytes:
        """Download a URL and return the raw content bytes.

        Encapsulates the HTTP client so callers do not access ``_http`` directly.

        Args:
            url: URL to fetch (follows redirects).

        Returns:
            Raw response body bytes.

        Raises:
            httpx.HTTPStatusError: If the response status indicates an error.
        """
        resp = await self._http.get(url, follow_redirects=True)
        resp.raise_for_status()
        return resp.content

    async def aclose(self) -> None:
        """Close the underlying HTTP client."""
        await self._http.aclose()
