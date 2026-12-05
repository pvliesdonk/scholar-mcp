"""EPO OPS XML response parsers.

Parses raw XML bytes from the EPO Open Patent Services (OPS) API into plain
Python dicts.  Supported endpoints:

- ``published-data/biblio`` — bibliographic details for a single patent
- ``published-data/search`` — search results with publication references
- ``published-data/claims`` — patent claims text
- ``published-data/description`` — full patent description text
- ``family`` — patent family members across jurisdictions
- ``register`` (legal) — legal status events

The parsers use ``lxml.etree`` with XPath and namespace-aware element
traversal.  All helper functions are module-private; the public
``parse_*`` functions are the module's interface.

How OPS shapes these responses is recorded with its evidence under
``docs/design/reference/`` -- see ``epo-ops-biblio.md`` for where a biblio
response puts its elements, ``epo-ops-legal-events.md`` for the legal service
and ``epo-ops-images.md`` for the image inquiry. Read the relevant
page before changing a parser here: each time a parser in this module was
written from an assumed shape it read something EPO does not send (#371, #390,
#399, #405), and the hand-written fixtures encoded the same assumption, so the
suite stayed green over the gap.

"""

from __future__ import annotations

import logging
import re
from typing import Any

from lxml import etree

from ._patent_text import claims_markdown, description_markdown
from ._record_types import PatentParties, PatentRecord

logger = logging.getLogger(__name__)

# XML namespaces used in EPO OPS responses.
_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
"""Dates the legal service already sends hyphenated, unlike the compact form."""

_NS: dict[str, str] = {
    "ops": "http://ops.epo.org",
    "exch": "http://www.epo.org/exchange",
}

# Default namespace URI (used on exchange-document and most biblio elements).
_EXCH = "http://www.epo.org/exchange"
# Claims and description responses use their own namespace (#701).
_FTXT = "http://www.epo.org/fulltext"

# A DOI in non-patent literature citation text, after the marker that
# introduces it: "doi:10.", "DOI 10.", "DOI: 10." or a doi.org resolver URL
# (#482). A bare "10.x/y" with no marker is left alone. The suffix runs to
# whitespace or a bracket, brace or quote: Crossref's recommended character
# set would truncate early Wiley DOIs, some of which contain "<" and ">".
# See docs/design/reference/doi-in-citation-text.md.
_DOI_RE = re.compile(
    r"(?:\bdoi(?:\s*:)?\s*|doi\.org/)(10\.\d{4,9}/[^\s\[\]{}\"']+)", re.IGNORECASE
)

# Closing characters that end a DOI only when the DOI never opened them.
_PAIRS = {")": "(", ">": "<"}


def extract_doi(text: str) -> str | None:
    """Return the DOI a citation string names, or None.

    Trailing sentence punctuation is dropped, and so is a closing ``)`` or
    ``>`` with no opening partner in the DOI, since both are legal inside
    one (``10.1016/S0140-6736(97)11096-0``).

    Args:
        text: Free-text citation, as in an EPO ``nplcit``.

    Returns:
        The DOI, without a ``doi:`` or resolver prefix.
    """
    match = _DOI_RE.search(text)
    if match is None:
        return None
    doi = match.group(1)
    while doi[-1] in ".,;:" or (
        doi[-1] in _PAIRS and doi.count(doi[-1]) > doi.count(_PAIRS[doi[-1]])
    ):
        doi = doi[:-1]
    return doi


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _text(el: etree._Element | None) -> str:
    """Extract stripped text content from an element.

    Args:
        el: An lxml element, or ``None``.

    Returns:
        Stripped text of the element, or an empty string when *el* is
        ``None`` or has no text content.
    """
    if el is None:
        return ""
    return (el.text or "").strip()


def _date_fmt(raw: str) -> str:
    """Convert a compact date string to ISO format.

    Args:
        raw: Date string in ``YYYYMMDD`` format.

    Returns:
        Formatted date as ``YYYY-MM-DD``, or an empty string when *raw* is
        not exactly 8 characters.
    """
    raw = raw.strip()
    if _ISO_DATE_RE.fullmatch(raw):
        # The legal service sends dates already hyphenated.
        return raw
    if len(raw) == 8:
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
    return ""


def _find_docdb_id(
    parent: etree._Element,
) -> etree._Element | None:
    """Return the first ``document-id`` child with ``document-id-type="docdb"``.

    Args:
        parent: Element that contains ``document-id`` children.

    Returns:
        Matching element, or ``None`` if not found.
    """
    for el in parent.iter(f"{{{_EXCH}}}document-id"):
        if el.get("document-id-type") == "docdb":
            return el
    return None


def _parse_classification(cls_el: etree._Element) -> str:
    """Build a CPC classification string from a ``patent-classification`` element.

    Combines the section, class, subclass, main-group and subgroup into the
    canonical form ``H04L29/06``.

    Args:
        cls_el: A ``<patent-classification>`` lxml element.

    Returns:
        CPC code string, or an empty string when required sub-elements are
        missing.
    """

    def _get(tag: str) -> str:
        return _text(cls_el.find(f"{{{_EXCH}}}{tag}"))

    section = _get("section")
    cls = _get("class")
    subclass = _get("subclass")
    main_group = _get("main-group")
    subgroup = _get("subgroup")
    if not (section and cls and subclass and main_group and subgroup):
        return ""
    return f"{section}{cls}{subclass}{main_group}/{subgroup}"


# ---------------------------------------------------------------------------
# Public parsers
# ---------------------------------------------------------------------------


_STANDARDISED_NAME_FORMATS = ("docdb", "epodoc", "docdba")
"""OPS name formats that hold a standardised spelling, most preferred first."""


def _member_name_and_format(member: etree._Element, party: str) -> tuple[str, str]:
    """Return one party element's name and the OPS name format it is in.

    The schema documents ``data-format`` on the name element; OPS responses
    also carry it on the party element, which takes precedence.

    Args:
        member: An ``applicant`` or ``inventor`` element.
        party: ``"applicant"`` or ``"inventor"``.

    Returns:
        ``(name, data_format)``; the name is ``""`` when the element has
        none, and the format is ``""`` when neither element states one.
    """
    holder = member.find(f"{{{_EXCH}}}{party}-name")
    if holder is None:
        return "", member.get("data-format", "")
    name = _text(holder.find(f"{{{_EXCH}}}name"))
    return name, member.get("data-format") or holder.get("data-format") or ""


def _name_key(name: str) -> str:
    """Fold a party name to its letters and digits, ignoring case.

    Args:
        name: A party name as OPS supplies it.

    Returns:
        The key two spellings of one name share: "SharkNinja Operating, LLC"
        and "SharkNinja Operating LLC" both give ``sharkninjaoperatingllc``.
    """
    return "".join(ch for ch in name.casefold() if ch.isalnum())


def _party_names(
    parties: etree._Element | None, group: str, party: str
) -> PatentParties:
    """Collect one party group's names, separated by OPS name format.

    OPS lists every applicant and inventor once per name format: ``original``
    (as the office supplied it) and one or more standardised spellings
    (``docdb``, ``epodoc``, ``docdba``). Entries in different formats cannot
    be paired reliably, since the OPS schema says equal ``sequence`` numbers
    across formats "cannot be guaranteed to be representations of one and the
    same", so each format keeps its own list (#483). Of the standardised
    formats only the most preferred one present is kept, so each list has
    one entry per party. Within one format OPS can repeat a party in another
    spelling (US11234567B2 lists every inventor as "THORNE, Jason B." and
    again as "Thorne, Jason B."), so a name whose letters and digits match an
    earlier one, ignoring case, is dropped (#727).

    Args:
        parties: The ``parties`` element, or ``None`` when absent.
        group: The group element name, ``"applicants"`` or ``"inventors"``.
        party: The member element name, ``"applicant"`` or ``"inventor"``.

    Returns:
        ``{"original": [...], "standardised": [...]}``; either list may be
        empty when OPS sends no name in that format.
    """
    by_format: dict[str, list[str]] = {}
    group_el = parties.find(f"{{{_EXCH}}}{group}") if parties is not None else None
    members = group_el.iter(f"{{{_EXCH}}}{party}") if group_el is not None else ()
    for member in members:
        name, fmt = _member_name_and_format(member, party)
        if not name:
            continue
        names = by_format.setdefault(fmt, [])
        if _name_key(name) not in {_name_key(n) for n in names}:
            names.append(name)
    original = by_format.pop("original", [])
    standardised = next(
        (by_format[f] for f in _STANDARDISED_NAME_FORMATS if f in by_format),
        next(iter(by_format.values()), []),
    )
    return {"original": original, "standardised": standardised}


def biblio_has_data(record: PatentRecord | dict[str, Any]) -> bool:
    """Return whether a biblio record names a title or any party.

    OPS answers some numbers with an empty ``exchange-document``; the tools
    treat a record with neither as not found.

    Args:
        record: A record from :func:`parse_biblio_xml`, or the cache.

    Returns:
        ``True`` when the record has a title or at least one party name.
    """
    if record.get("title"):
        return True
    parties = record.get("applicants") or {}
    if isinstance(parties, dict):
        return any(parties.values())
    return bool(parties)


def _first_exchange_document(root: etree._Element) -> etree._Element | None:
    """Return the first ``exchange-document`` in a biblio response.

    Args:
        root: Parsed response root.

    Returns:
        The element, or ``None``.
    """
    exchange_doc = root.find(".//exch:exchange-documents/exch:exchange-document", _NS)
    if exchange_doc is None:
        # Fall back: search without exch prefix (default namespace handling)
        exchange_doc = root.find(f".//{{{_EXCH}}}exchange-document")
    return exchange_doc


def _publication_reference(
    biblio: etree._Element, document_country: str
) -> tuple[str, str, str, str]:
    """Read the DOCDB publication reference.

    Args:
        biblio: The ``bibliographic-data`` element.
        document_country: The ``exchange-document``'s ``country``, used when
            the reference names none.

    Returns:
        ``(country, number, kind, date)``; missing parts are empty strings.
    """
    country = number = kind = date = ""
    pub_ref = biblio.find(f"{{{_EXCH}}}publication-reference")
    docdb_id = _find_docdb_id(pub_ref) if pub_ref is not None else None
    if docdb_id is not None:
        country = _text(docdb_id.find(f"{{{_EXCH}}}country"))
        number = _text(docdb_id.find(f"{{{_EXCH}}}doc-number"))
        kind = _text(docdb_id.find(f"{{{_EXCH}}}kind"))
        date = _date_fmt(_text(docdb_id.find(f"{{{_EXCH}}}date")))
    return country or document_country, number, kind, date


def _filing_date(biblio: etree._Element) -> str:
    """Read the filing date from the DOCDB application reference.

    Args:
        biblio: The ``bibliographic-data`` element.

    Returns:
        ``YYYY-MM-DD``, or an empty string.
    """
    app_ref = biblio.find(f"{{{_EXCH}}}application-reference")
    docdb_id = _find_docdb_id(app_ref) if app_ref is not None else None
    if docdb_id is None:
        return ""
    return _date_fmt(_text(docdb_id.find(f"{{{_EXCH}}}date")))


def _priority_date(biblio: etree._Element) -> str:
    """Read the earliest priority date over all DOCDB priority claims.

    Args:
        biblio: The ``bibliographic-data`` element.

    Returns:
        ``YYYY-MM-DD``, or an empty string.
    """
    priority_claims = biblio.find(f"{{{_EXCH}}}priority-claims")
    if priority_claims is None:
        return ""
    dates: list[str] = []
    for claim in priority_claims.iter(f"{{{_EXCH}}}priority-claim"):
        docdb_id = _find_docdb_id(claim)
        raw_date = (
            _text(docdb_id.find(f"{{{_EXCH}}}date")) if docdb_id is not None else ""
        )
        if raw_date:
            dates.append(raw_date)
    return _date_fmt(min(dates)) if dates else ""


def _classifications(biblio: etree._Element) -> list[str]:
    """Read the CPC classification codes.

    Args:
        biblio: The ``bibliographic-data`` element.

    Returns:
        The codes, in document order.
    """
    patent_cls = biblio.find(f"{{{_EXCH}}}patent-classifications")
    if patent_cls is None:
        return []
    codes = (
        _parse_classification(el)
        for el in patent_cls.iter(f"{{{_EXCH}}}patent-classification")
    )
    return [code for code in codes if code]


def parse_biblio_xml(xml_bytes: bytes) -> PatentRecord:
    """Parse an EPO OPS biblio endpoint XML response.

    Extracts bibliographic metadata from the first ``exchange-document``
    element found in the response.  English titles and abstracts are
    preferred; the first available language is used as a fallback.

    Args:
        xml_bytes: Raw XML bytes returned by the EPO OPS
            ``published-data/biblio`` endpoint.

    Returns:
        Dictionary with the following keys:

        - ``title`` (str): Patent title, preferring English.
        - ``abstract`` (str): Abstract text, preferring English.
        - ``applicants`` (:class:`PatentParties`): Applicant names in
          document order, one list per name format (see
          :func:`_party_names`).
        - ``inventors`` (:class:`PatentParties`): Inventor names, likewise.
        - ``publication_number`` (str): Dotted DOCDB number
          ``CC.number.kind``.
        - ``publication_date`` (str): Publication date ``YYYY-MM-DD``.
        - ``filing_date`` (str): Application filing date ``YYYY-MM-DD``.
        - ``priority_date`` (str): Earliest priority date ``YYYY-MM-DD``.
        - ``family_id`` (str): Patent family identifier.
        - ``classifications`` (list[str]): CPC classification codes.
        - ``url`` (str): Espacenet URL for the patent.
    """
    root = etree.fromstring(xml_bytes)
    exchange_doc = _first_exchange_document(root)
    if exchange_doc is None:
        logger.warning("epo_biblio_missing element=exchange-document")
        return _empty_biblio()

    family_id = exchange_doc.get("family-id", "")
    biblio = exchange_doc.find(f"{{{_EXCH}}}bibliographic-data")
    if biblio is None:
        logger.warning("epo_biblio_missing element=bibliographic-data")
        return _empty_biblio()

    pub_country, pub_number, pub_kind, pub_date = _publication_reference(
        biblio, exchange_doc.get("country", "")
    )
    parties = biblio.find(f"{{{_EXCH}}}parties")

    # --- Title (prefer English) ---
    title = _pick_lang(biblio, f"{{{_EXCH}}}invention-title", text_only=True)

    # --- Abstract (prefer English) ---
    # OPS parents `abstract` to `exchange-document`, as a sibling of
    # `bibliographic-data` rather than a child of it, and `_pick_lang` scans
    # direct children only -- so reading it from `biblio` returned "" for every
    # patent (#399). See docs/design/reference/epo-ops-biblio.md.
    abstract = _pick_lang(exchange_doc, f"{{{_EXCH}}}abstract", text_only=False)

    # --- Espacenet URL ---
    # Strip dots from publication_number for URL: EP.1234567.A1 -> EP1234567A1
    url_num = pub_country + pub_number + pub_kind
    url = f"https://worldwide.espacenet.com/patent/search/family/{family_id}/publication/{url_num}"
    applicants = _party_names(parties, "applicants", "applicant")
    inventors = _party_names(parties, "inventors", "inventor")
    publication_number = f"{pub_country}.{pub_number}.{pub_kind}"
    filing_date = _filing_date(biblio)
    priority_date = _priority_date(biblio)
    classifications = _classifications(biblio)

    return PatentRecord(
        title=title,
        abstract=abstract,
        applicants=applicants,
        inventors=inventors,
        publication_number=publication_number,
        publication_date=pub_date,
        filing_date=filing_date,
        priority_date=priority_date,
        family_id=family_id,
        classifications=classifications,
        url=url,
    )


def _fulltext_section(xml_data: bytes, tag: str) -> etree._Element | None:
    """Pick one language's section from an OPS full-text response.

    OPS answers the claims and description endpoints with
    ``ftxt:fulltext-documents`` in the fulltext namespace, one element per
    language with an upper-case ``lang`` (see
    ``docs/design/reference/epo-ops-fulltext.md``).

    Args:
        xml_data: Raw XML bytes from the claims or description endpoint.
        tag: ``"claims"`` or ``"description"``.

    Returns:
        The English element, else the first one, else ``None``.
    """
    root = etree.fromstring(xml_data)
    sections = root.findall(f".//{{{_FTXT}}}fulltext-document/{{{_FTXT}}}{tag}")
    for section in sections:
        if section.get("lang", "").lower() == "en":
            return section
    return sections[0] if sections else None


def _element_text(element: etree._Element) -> str:
    """Return an element's text content, stripped.

    Args:
        element: Any XML element.

    Returns:
        The concatenated text of the element and its descendants.
    """
    return str(etree.tostring(element, method="text", encoding="unicode")).strip()


def parse_claims_xml(xml_data: bytes) -> str:
    """Parse an EPO OPS claims response into Markdown.

    Prefers English claims. Each claim becomes one numbered block (see
    :func:`scholar_mcp._patent_text.claims_markdown`).

    Args:
        xml_data: Raw XML bytes from the published-data/claims endpoint.

    Returns:
        Claims Markdown, or an empty string if unavailable.
    """
    claims_el = _fulltext_section(xml_data, "claims")
    if claims_el is None:
        return ""
    texts = claims_el.findall(f"{{{_FTXT}}}claim/{{{_FTXT}}}claim-text")
    return claims_markdown([_element_text(t) for t in texts])


def parse_description_xml(xml_data: bytes) -> str:
    """Parse an EPO OPS description response into Markdown.

    Prefers the English description. Headings become ``##`` lines and
    paragraphs keep their numbers (see
    :func:`scholar_mcp._patent_text.description_markdown`).

    Args:
        xml_data: Raw XML bytes from the published-data/description endpoint.

    Returns:
        Description Markdown, or an empty string if unavailable.
    """
    desc_el = _fulltext_section(xml_data, "description")
    if desc_el is None:
        return ""
    paragraphs = [_element_text(p) for p in desc_el.findall(f"{{{_FTXT}}}p")]
    return description_markdown(paragraphs)


def parse_search_xml(xml_bytes: bytes) -> dict[str, Any]:
    """Parse an EPO OPS search endpoint XML response.

    Extracts the total result count and the list of publication references
    from a ``published-data/search`` response.

    Args:
        xml_bytes: Raw XML bytes returned by the EPO OPS
            ``published-data/search`` endpoint.

    Returns:
        Dictionary with the following keys:

        - ``total_count`` (int): Total number of results reported by the API.
        - ``references`` (list[dict]): Publication references found in the
          response page.  Each entry has keys ``country``, ``number``,
          ``kind`` (all strings).
    """
    root = etree.fromstring(xml_bytes)

    biblio_search = root.find("ops:biblio-search", _NS)
    if biblio_search is None:
        logger.warning("epo_search_missing element=ops:biblio-search")
        return {"total_count": 0, "references": []}

    total_count = int(biblio_search.get("total-result-count", "0"))

    references: list[dict[str, str]] = []
    search_result = biblio_search.find("ops:search-result", _NS)
    if search_result is not None:
        for pub_ref in search_result.iter(f"{{{_NS['ops']}}}publication-reference"):
            docdb_id = _find_docdb_id(pub_ref)
            if docdb_id is not None:
                country = _text(docdb_id.find(f"{{{_EXCH}}}country"))
                number = _text(docdb_id.find(f"{{{_EXCH}}}doc-number"))
                kind = _text(docdb_id.find(f"{{{_EXCH}}}kind"))
                if country and number:
                    references.append(
                        {"country": country, "number": number, "kind": kind}
                    )

    return {"total_count": total_count, "references": references}


def parse_family_xml(xml_data: bytes) -> list[dict[str, str]]:
    """Parse EPO OPS family response into a list of family members.

    Args:
        xml_data: Raw XML bytes from the family endpoint.

    Returns:
        List of dicts with ``country``, ``number``, ``kind``, ``date``
        for each family member.
    """
    root = etree.fromstring(xml_data)
    members: list[dict[str, str]] = []

    for member in root.findall(".//ops:family-member", _NS):
        pub_ref = member.find(f"{{{_EXCH}}}publication-reference")
        if pub_ref is None:
            continue
        docdb_id = _find_docdb_id(pub_ref)
        if docdb_id is None:
            continue
        members.append(
            {
                "country": _text(docdb_id.find(f"{{{_EXCH}}}country")),
                "number": _text(docdb_id.find(f"{{{_EXCH}}}doc-number")),
                "kind": _text(docdb_id.find(f"{{{_EXCH}}}kind")),
                "date": _date_fmt(_text(docdb_id.find(f"{{{_EXCH}}}date"))),
            }
        )

    return members


def parse_legal_xml(xml_data: bytes) -> list[dict[str, str]]:
    """Parse EPO OPS legal status response into event list.

    An event is an ``ops:legal`` element whose ``code`` and ``desc``
    attributes carry its meaning; the ``L###EP`` children are the fields
    within it, each naming itself in its own ``desc``. The date comes from
    ``L007EP`` ("Gazette DATE") rather than ``L018EP`` or ``L019EP``, which
    are also present and differ -- see
    ``docs/design/reference/epo-ops-legal-events.md``.

    Args:
        xml_data: Raw XML bytes from the legal endpoint.

    Returns:
        List of dicts with ``date``, ``code``, ``description`` and ``country``
        for each legal event, in document order. ``country`` is the state the
        event concerns, from the ``L500EP`` container's ``L501EP`` child, and is
        empty on events that carry a different child (#405).
    """
    root = etree.fromstring(xml_data)
    events: list[dict[str, str]] = []

    for event in root.findall(".//ops:legal", _NS):
        # EPO pads the code to four characters ("17Q ", "AK  ").
        code = (event.get("code") or "").strip()
        description = (event.get("desc") or "").strip()
        # `L500EP` is a container, not a field, and which child it holds varies
        # by event: `L501EP` "Ref Country Code" on REG/PG25/PGFP, `L525EP`
        # "Effective DATE" on 17Q. Read the child, and leave `country` empty on
        # events that carry a different one.
        events.append(
            {
                "date": _date_fmt(_text(event.find("ops:L007EP", _NS))),
                "code": code,
                "description": description,
                "country": _text(event.find(".//ops:L501EP", _NS)),
            }
        )

    return events


def parse_citations_from_biblio(xml_data: bytes) -> dict[str, list[dict[str, Any]]]:
    """Parse cited references from EPO OPS biblio response.

    Splits citations into patent references and non-patent literature (NPL).
    Extracts DOIs from NPL citation strings where possible.

    Args:
        xml_data: Raw XML bytes from the published-data/biblio endpoint.

    Returns:
        Dict with ``patent_refs`` (list of dicts with ``country``, ``number``,
        ``kind``) and ``npl_refs`` (list of dicts with ``raw``, ``doi``).
    """
    root = etree.fromstring(xml_data)

    exchange_doc = root.find(".//exch:exchange-documents/exch:exchange-document", _NS)
    if exchange_doc is None:
        exchange_doc = root.find(f".//{{{_EXCH}}}exchange-document")
    if exchange_doc is None:
        return {"patent_refs": [], "npl_refs": []}

    refs_cited = exchange_doc.find(
        f"{{{_EXCH}}}bibliographic-data/{{{_EXCH}}}references-cited"
    )
    if refs_cited is None:
        return {"patent_refs": [], "npl_refs": []}

    patent_refs: list[dict[str, str]] = []
    npl_refs: list[dict[str, Any]] = []

    for citation in refs_cited.findall(f"{{{_EXCH}}}citation"):
        # Patent citation
        patcit = citation.find(f"{{{_EXCH}}}patcit")
        if patcit is not None:
            docdb_id = _find_docdb_id(patcit)
            if docdb_id is not None:
                patent_refs.append(
                    {
                        "country": _text(docdb_id.find(f"{{{_EXCH}}}country")),
                        "number": _text(docdb_id.find(f"{{{_EXCH}}}doc-number")),
                        "kind": _text(docdb_id.find(f"{{{_EXCH}}}kind")),
                    }
                )
            continue

        # Non-patent literature citation
        nplcit = citation.find(f"{{{_EXCH}}}nplcit")
        if nplcit is not None:
            text_el = nplcit.find(f"{{{_EXCH}}}text")
            raw = _text(text_el)
            npl_refs.append({"raw": raw, "doi": extract_doi(raw)})

    return {"patent_refs": patent_refs, "npl_refs": npl_refs}


# ---------------------------------------------------------------------------
# Private helpers (continued)
# ---------------------------------------------------------------------------


def _pick_lang(
    parent: etree._Element,
    tag: str,
    *,
    text_only: bool,
) -> str:
    """Find the best language variant of a repeated element.

    Scans all direct children of *parent* matching *tag* and returns the
    text content of the English (``lang="en"``) variant when available,
    falling back to the first variant found.

    Args:
        parent: Parent element to search within.
        tag: Clark-notation tag name (e.g. ``"{ns}invention-title"``).
        text_only: When ``True``, use ``el.text``; when ``False``, collect
            all descendant text (for elements with ``<p>`` children).

    Returns:
        Best-match text content, or an empty string when no matching element
        exists.
    """

    def _extract(el: etree._Element) -> str:
        if text_only:
            return _text(el)
        # Concatenate all text nodes within the element (handles <p> wrappers).
        parts = [el.text or ""] + [
            (child.text or "") + (child.tail or "") for child in el
        ]
        return " ".join(p.strip() for p in parts if p.strip())

    first: str | None = None
    for el in parent.iterchildren(tag):
        lang = el.get("lang", "")
        text = _extract(el)
        if lang == "en":
            return text
        if first is None:
            first = text
    return first or ""


def _empty_biblio() -> PatentRecord:
    """Return an empty biblio record with correct key structure.

    Returns:
        PatentRecord with all expected biblio keys set to empty values.
    """
    return PatentRecord(
        title="",
        abstract="",
        applicants={"original": [], "standardised": []},
        inventors={"original": [], "standardised": []},
        publication_number="",
        publication_date="",
        filing_date="",
        priority_date="",
        family_id="",
        classifications=[],
        url="",
    )
