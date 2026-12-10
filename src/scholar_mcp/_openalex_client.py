"""OpenAlex API client for metadata enrichment.

External behaviour: the work object in ``docs/design/reference/openalex-works.md``;
keys, limits and refusals in ``docs/design/reference/openalex-auth.md``.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

# Statuses that mean OpenAlex refused the request, not that the DOI is absent:
# 403 for a key it rejects (``key_not_activated`` until the emailed link is
# clicked) and 429 for an exhausted rate or daily budget.
# External behaviour: ``docs/design/reference/openalex-auth.md``.
_REFUSED_STATUSES = frozenset({403, 429})

#: The most values one OpenAlex filter takes, and the page size that returns
#: them all.
DOI_LIST_MAX = 100

# OpenAlex answers a request URL over 8,190 bytes with a 400, and the filter
# takes most of it: 100 Wiley SICI DOIs came to 9,249 bytes. The rest of the
# URL needs under 100 bytes, so this leaves a wide margin.
# External behaviour: ``docs/design/reference/openalex-search-and-graph.md``.
_DOI_FILTER_MAX_BYTES = 7_500
_DOI_FILTER_PREFIX = len(quote("doi:", safe=""))
_DOI_SEPARATOR = len(quote("|", safe=""))


def doi_list_chunks(dois: list[str]) -> list[list[str]]:
    """Split *dois* into the list calls OpenAlex accepts.

    Each chunk holds at most 100 DOIs, and its filter stays within the URL
    length OpenAlex takes, counted as the request encodes it.

    Args:
        dois: DOIs without prefix, in the order to keep.

    Returns:
        The chunks, in order; a DOI too long to share a call is one alone.
    """
    chunks: list[list[str]] = []
    current: list[str] = []
    size = _DOI_FILTER_PREFIX
    for doi in dois:
        cost = len(quote(doi, safe="")) + _DOI_SEPARATOR
        full = len(current) == DOI_LIST_MAX or size + cost > _DOI_FILTER_MAX_BYTES
        if current and full:
            chunks.append(current)
            current, size = [], _DOI_FILTER_PREFIX
        current.append(doi)
        size += cost
    if current:
        chunks.append(current)
    return chunks


class OpenAlexRefusedError(Exception):
    """OpenAlex refused a request: a rejected key (403) or a throttle (429).

    Attributes:
        status: The HTTP status OpenAlex answered with.
        code: The ``error`` field of the response body, when it had one.
        retryable: Whether the same request can succeed later unchanged.
    """

    def __init__(self, status: int, code: str | None) -> None:
        """Record the refusal.

        Args:
            status: The HTTP status OpenAlex answered with.
            code: The ``error`` field of the response body, or None.
        """
        super().__init__(f"OpenAlex refused the request with HTTP {status}")
        self.status = status
        self.code = code
        self.retryable = status == 429


def _error_code(response: httpx.Response) -> str | None:
    """Return the ``error`` field of a JSON error body, or None."""
    try:
        body = response.json()
    except ValueError:
        return None
    code = body.get("error") if isinstance(body, dict) else None
    return code if isinstance(code, str) else None


def _refusal(response: httpx.Response, work: str) -> OpenAlexRefusedError:
    """Log a refused request and build the exception that reports it.

    A throttle heals itself, so it logs WARNING; a rejected key needs the
    operator, so it logs ERROR. Neither line carries the key.
    """
    error = OpenAlexRefusedError(response.status_code, _error_code(response))
    if error.retryable:
        logger.warning(
            "openalex_rate_limited work=%s retry_after=%s",
            work,
            response.headers.get("Retry-After"),
        )
    else:
        logger.error(
            "openalex_key_rejected work=%s status=%s code=%s",
            work,
            error.status,
            error.code,
        )
    return error


class OpenAlexClient:
    """Thin async client for the OpenAlex API.

    Args:
        http_client: Pre-configured httpx.AsyncClient pointed at OpenAlex.
    """

    def __init__(self, http_client: httpx.AsyncClient) -> None:
        self._client = http_client

    async def get_by_doi(self, doi: str) -> dict[str, Any] | None:
        """Fetch OpenAlex work metadata by DOI.

        Args:
            doi: DOI string (without ``https://doi.org/`` prefix).

        Returns:
            OpenAlex work dict, or None when OpenAlex has no such DOI or
            answers with another error status.

        Raises:
            OpenAlexRefusedError: OpenAlex rejected the key (403) or throttled
                the request (429), so the DOI's presence is unknown.
        """
        try:
            return await self.get_work(f"https://doi.org/{doi}")
        except httpx.HTTPStatusError as exc:
            logger.warning(
                "openalex_error doi=%s status=%s", doi, exc.response.status_code
            )
            return None

    async def get_work(self, key: str) -> dict[str, Any] | None:
        """Fetch one OpenAlex work by any id its singleton endpoint takes.

        Args:
            key: ``https://doi.org/<doi>``, ``pmid:<n>``, ``pmcid:<n>`` or an
                OpenAlex work id (``W...``).

        Returns:
            The work, or None when OpenAlex has no work under *key* (404).

        Raises:
            OpenAlexRefusedError: OpenAlex rejected the key (403) or throttled
                the request (429), so the work's presence is unknown.
            httpx.HTTPStatusError: OpenAlex answered with another error status.
        """
        r = await self._client.get(f"/works/{key}")
        if r.status_code == 404:
            return None
        if r.status_code in _REFUSED_STATUSES:
            raise _refusal(r, key)
        r.raise_for_status()
        return r.json()  # type: ignore[no-any-return]  # httpx returns Any

    async def get_works_by_dois(self, dois: list[str]) -> list[dict[str, Any]]:
        """Fetch the works for up to 100 DOIs in one list call (1 credit).

        The works come back in no particular order, a DOI OpenAlex does not
        know is left out, and a work keeps only its first 100 authorships
        (``is_authors_truncated`` says so); see
        ``docs/design/reference/openalex-search-and-graph.md``.

        Args:
            dois: Lower-cased DOIs without prefix, none holding ``,`` or ``|``,
                which the filter syntax reserves; one chunk of
                :func:`doi_list_chunks`.

        Returns:
            The works OpenAlex found.

        Raises:
            OpenAlexRefusedError: OpenAlex rejected the key (403) or throttled
                the request (429).
            httpx.HTTPStatusError: OpenAlex answered with another error status.
        """
        r = await self._client.get(
            "/works",
            params={"filter": "doi:" + "|".join(dois), "per_page": DOI_LIST_MAX},
        )
        if r.status_code in _REFUSED_STATUSES:
            raise _refusal(r, f"doi_list:{len(dois)}")
        r.raise_for_status()
        return r.json()["results"]  # type: ignore[no-any-return]  # httpx returns Any


# URI prefixes OpenAlex puts on the external IDs it lists under ``ids``.
_ID_PREFIXES = (
    "https://doi.org/",
    "https://pubmed.ncbi.nlm.nih.gov/",
    "https://www.ncbi.nlm.nih.gov/pmc/articles/",
    "https://openalex.org/",
    "https://arxiv.org/abs/",
)

# OpenAlex ``ids`` key -> the S2 ``externalIds`` key for the same identifier.
_EXTERNAL_ID_KEYS = {
    "doi": "DOI",
    "mag": "MAG",
    "pmid": "PubMed",
    "pmcid": "PubMedCentral",
    "openalex": "OpenAlex",
    "arxiv": "ArXiv",
}

# The DOI prefix arXiv registers for every paper (DataCite, since 2022): the
# rest of such a DOI is the arXiv id, in whatever case OpenAlex returns it.
_ARXIV_DOI_PREFIX = "10.48550/arxiv."

# OpenAlex work ``type`` -> S2 ``publicationTypes`` value. A type with no S2
# counterpart (``preprint``, ``dissertation``, ``paratext`` ...) is dropped,
# so a reader falls back to what it does for a record without the field.
_PUBLICATION_TYPES = {
    "article": "JournalArticle",
    "review": "Review",
    "conference-paper": "Conference",
    "book": "Book",
    "book-chapter": "BookSection",
    "dataset": "Dataset",
    "editorial": "Editorial",
    "letter": "LettersAndComments",
}


def work_venue(work: dict[str, Any]) -> str | None:
    """Return the venue name of an OpenAlex work, or None.

    Args:
        work: An OpenAlex work object.

    Returns:
        ``primary_location.source.display_name`` when present.
    """
    source = (work.get("primary_location") or {}).get("source") or {}
    venue = source.get("display_name")
    return venue if isinstance(venue, str) and venue else None


def _strip_id(value: Any) -> str:
    text = str(value)
    for prefix in _ID_PREFIXES:
        if text.startswith(prefix):
            return text[len(prefix) :]
    return text


def _external_ids(work: dict[str, Any]) -> dict[str, str]:
    # ``ids.doi`` and ``ids.openalex`` repeat the top-level ``doi`` and ``id``,
    # so either place serves.
    ids = {
        "doi": work.get("doi"),
        "openalex": work.get("id"),
        **(work.get("ids") or {}),
    }
    mapped = {
        s2_key: _strip_id(ids[oa_key])
        for oa_key, s2_key in _EXTERNAL_ID_KEYS.items()
        if ids.get(oa_key)
    }
    doi = mapped.get("DOI", "")
    if "ArXiv" not in mapped and doi.lower().startswith(_ARXIV_DOI_PREFIX):
        mapped["ArXiv"] = doi[len(_ARXIV_DOI_PREFIX) :]
    return mapped


def _source(work: dict[str, Any]) -> dict[str, Any]:
    """Return the work's primary source object, or an empty mapping."""
    source = (work.get("primary_location") or {}).get("source")
    return source if isinstance(source, dict) else {}


def _text(value: Any) -> str | None:
    """Return *value* when it is a non-empty string, else None."""
    return value if isinstance(value, str) and value else None


def _journal(work: dict[str, Any]) -> dict[str, str] | None:
    """Describe where the work appears, S2-style (``name``, ``volume``, ``pages``).

    ``pages`` joins ``biblio.first_page`` and ``last_page`` with ``-``, the
    form S2 uses; a work with a first page only gets that page.
    """
    biblio = work.get("biblio") or {}
    first, last = _text(biblio.get("first_page")), _text(biblio.get("last_page"))
    pages = f"{first}-{last}" if first and last and first != last else first
    journal = {
        "name": work_venue(work),
        "volume": _text(biblio.get("volume")),
        "pages": pages,
    }
    present = {key: value for key, value in journal.items() if value}
    return present or None


def _issn(source: dict[str, Any]) -> str | None:
    """Return the source's linking ISSN, or its first ISSN."""
    if issn := _text(source.get("issn_l")):
        return issn
    listed = source.get("issn")
    return _text(listed[0]) if isinstance(listed, list) and listed else None


def _publication_venue(work: dict[str, Any]) -> dict[str, str] | None:
    """Describe the work's venue, S2-style (``name``, ``type``, ``issn``).

    S2's ``id`` is its own venue id and is left out: OpenAlex has no S2 id.
    """
    source = _source(work)
    venue = {
        "name": _text(source.get("display_name")),
        "type": _text(source.get("type")),
        "issn": _issn(source),
    }
    present = {key: value for key, value in venue.items() if value}
    return present or None


def _publication_types(work: dict[str, Any]) -> list[str] | None:
    """Map the work's ``type`` onto S2's ``publicationTypes`` vocabulary.

    A conference source adds ``Conference``: OpenAlex can still type a
    proceedings paper ``article``, because ``conference-paper`` is still
    being rolled out.
    """
    types: list[str] = []
    if mapped := _PUBLICATION_TYPES.get(str(work.get("type"))):
        types.append(mapped)
    if _source(work).get("type") == "conference" and "Conference" not in types:
        types.append("Conference")
    return types or None


def _abstract(work: dict[str, Any]) -> str | None:
    """Rebuild plain text from ``abstract_inverted_index`` (word -> positions)."""
    index = work.get("abstract_inverted_index")
    if not index:
        return None
    placed = sorted(
        (position, word) for word, positions in index.items() for position in positions
    )
    return " ".join(word for _, word in placed)


def _open_access_pdf(work: dict[str, Any]) -> dict[str, Any] | None:
    """Describe the best open-access PDF, S2-style, or None.

    Only ``pdf_url`` qualifies: ``openAccessPdf.url`` is followed as a PDF
    download, and OpenAlex's ``oa_url`` or ``landing_page_url`` is often an
    HTML page.
    """
    url = (work.get("best_oa_location") or {}).get("pdf_url")
    if not url:
        return None
    status = (work.get("open_access") or {}).get("oa_status")
    return {
        "url": url,
        "status": status.upper() if isinstance(status, str) else None,
        "license": None,
    }


def _reference_count(work: dict[str, Any]) -> int | None:
    count = work.get("referenced_works_count")
    if isinstance(count, int):
        return count
    referenced = work.get("referenced_works")
    return len(referenced) if isinstance(referenced, list) else None


def work_to_paper(work: dict[str, Any], fields: str) -> dict[str, Any]:
    """Map an OpenAlex work to an S2-shaped paper record.

    Keys follow the S2 Graph API names so a caller reads an OpenAlex-sourced
    record the way it reads an S2 one (#478). ``paperId`` is null because
    OpenAlex has no S2 id, and ``tldr`` and ``fieldsOfStudy`` are null because
    OpenAlex has no counterpart in S2's vocabulary. ``externalIds.ArXiv``,
    ``journal``, ``publicationVenue`` and ``publicationTypes`` are filled
    wherever OpenAlex holds them (#939), so the PDF tools find the arXiv copy
    and the access links carry the journal details whichever source served
    the record.

    Args:
        work: An OpenAlex work object.
        fields: Comma-separated S2 field names to keep, as in ``FIELD_SETS``.

    Returns:
        A mapping holding exactly the requested fields.
    """
    authorships = work.get("authorships") or []
    mapped: dict[str, Any] = {
        "paperId": None,
        "title": work.get("title") or work.get("display_name"),
        "year": work.get("publication_year"),
        "venue": work_venue(work),
        "citationCount": work.get("cited_by_count"),
        "authors": [
            {"authorId": None, "name": (a.get("author") or {}).get("display_name")}
            for a in authorships
        ],
        "externalIds": _external_ids(work),
        "abstract": _abstract(work),
        "tldr": None,
        "openAccessPdf": _open_access_pdf(work),
        "fieldsOfStudy": None,
        "referenceCount": _reference_count(work),
        "journal": _journal(work),
        "publicationVenue": _publication_venue(work),
        "publicationTypes": _publication_types(work),
    }
    return {name: mapped.get(name) for name in fields.split(",")}


def openalex_refusal_payload(error: OpenAlexRefusedError) -> dict[str, Any]:
    """Return the error fields a tool reports for a refused OpenAlex request.

    A throttle reads as ``rate_limited`` like every other upstream throttle;
    a rejected key reads as ``openalex_unavailable``, which only the operator
    can clear.

    Args:
        error: The refusal raised by :meth:`OpenAlexClient.get_by_doi`.

    Returns:
        ``error`` and ``retryable`` fields to merge into a result entry.
    """
    return {
        "error": "rate_limited" if error.retryable else "openalex_unavailable",
        "retryable": error.retryable,
    }
