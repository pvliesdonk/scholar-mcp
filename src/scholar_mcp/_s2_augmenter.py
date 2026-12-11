"""Fill an OpenAlex-served paper record with what only S2 has (#948).

OpenAlex has no S2 ``paperId``, no TLDR and no S2 fields of study, so a
record it served leaves them null. When S2 was not already consulted for the
paper, one S2 request fills them in, by DOI, for every such record a call
returns. It never delays the answer by more than a short bound: it is
skipped while S2 cools down or is held after a failure, it asks once without
retrying, a request left unanswered starts S2's failure hold while time
spent queueing for the shared rate limit never does, and it runs outside the tool's S2 retry context, so a throttle
never turns the call into a background job. The completed record is not
cached, because the paper cache holds S2's own records only; what S2 answered
for each DOI is cached on its own (``s2_augment``), so a repeated lookup asks
S2 again only once that entry expires (#979).

See ``docs/design/providers.md``, "Augmentation".
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
from typing import TYPE_CHECKING, Any

import httpx

from ._rate_limiter import S2_RETRY_CONTEXT, RateLimitedError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ._providers import RouteResult
    from ._record_types import PaperRecord
    from .domain import Service

logger = logging.getLogger(__name__)

#: The fields S2 fills on an OpenAlex-served record.
AUGMENTED_FIELDS = ("paperId", "tldr", "fieldsOfStudy")

#: How long S2 may take before the answer goes without it. A request that
#: times out at the bound counts as S2 not answering and starts its failure
#: hold, so a hanging S2 costs this once per hold rather than on every call.
_AUGMENT_TIMEOUT_S = 5.0

#: How far past the bound a turn on the shared rate limit may run before the
#: answer goes without S2; no hold starts for it.
_GRACE_S = 0.5

#: The most ids S2's ``/paper/batch`` takes in one request.
_S2_BATCH_MAX = 500


def _needs_s2(route: RouteResult) -> bool:
    """Whether *route* was served by another source without asking S2."""
    answered = route.answered
    return (
        answered is not None
        and answered.provider != "s2"
        and "s2" not in route.consulted
        and not answered.record.get("paperId")
    )


def _doi_of(record: dict[str, Any]) -> str | None:
    """Return the record's DOI, lower-cased, or None."""
    doi = (record.get("externalIds") or {}).get("DOI")
    return str(doi).lower() if doi else None


def _fill(
    records: list[dict[str, Any]], s2_record: PaperRecord, wanted: list[str]
) -> None:
    """Copy S2's values for *wanted* into each record, where it has none."""
    for record in records:
        for field in wanted:
            value = s2_record.get(field)
            if value is not None and not record.get(field):
                record[field] = value


async def augment_from_s2(
    routes: Sequence[RouteResult], fields: str, service: Service
) -> None:
    """Fill ``paperId``, ``tldr`` and ``fieldsOfStudy`` from S2, in place.

    Only records another source served without S2 being asked or skipped
    are filled, and only the fields of *fields* they leave empty. A record
    without a DOI is left as it is.

    Args:
        routes: How each lookup of the call ended.
        fields: The S2 field set the records were mapped onto.
        service: The service whose S2 client and cache answer.
    """
    wanted = [f for f in AUGMENTED_FIELDS if f in fields.split(",")]
    by_doi: dict[str, list[dict[str, Any]]] = {}
    for route in routes:
        if wanted and route.answered is not None and _needs_s2(route):
            doi = _doi_of(route.answered.record)
            if doi:
                by_doi.setdefault(doi, []).append(route.answered.record)
    if not by_doi:
        return
    misses = await _fill_from_cache(by_doi, wanted, service)
    if not misses:
        return
    s2 = service.s2
    if s2.limiter.cooling_down() or s2.failure_hold.holding():
        logger.debug("s2_augment_skipped papers=%s", len(misses))
        return
    # An S2 that could not answer gives an empty list, which fills nothing.
    answers = await _ask_s2(misses, wanted, service)
    await _remember(misses, answers, wanted, service)
    for doi, s2_record in zip(misses, answers, strict=False):
        if s2_record:
            _fill(by_doi[doi], s2_record, wanted)


async def _fill_from_cache(
    by_doi: dict[str, list[dict[str, Any]]], wanted: list[str], service: Service
) -> list[str]:
    """Fill the records S2 has answered for before; return the other DOIs.

    S2's own record in the paper cache answers first, then what S2 answered
    this augmenter (``s2_augment``) when that covers every wanted field.
    """
    misses: list[str] = []
    for doi, records in by_doi.items():
        identifier = f"DOI:{doi}"
        cached = await service.cache.get_paper(
            await service.cache.get_alias(identifier) or identifier
        )
        if cached:
            _fill(records, cached, wanted)
            continue
        answered = await service.cache.get_s2_augment(doi)
        if answered is not None and set(wanted) <= answered["fields"].keys():
            _fill(records, answered["fields"], wanted)
        else:
            misses.append(doi)
    return misses


async def _remember(
    dois: list[str],
    answers: list[PaperRecord | None],
    wanted: list[str],
    service: Service,
) -> None:
    """Cache what S2 answered for each DOI it answered, a null included."""
    entries = {
        doi: {
            "found": s2_record is not None,
            "fields": {f: (s2_record or {}).get(f) for f in wanted},
        }
        for doi, s2_record in zip(dois, answers, strict=False)
    }
    if entries:
        await service.cache.set_s2_augments(entries)


async def _ask_s2(
    dois: list[str], wanted: list[str], service: Service
) -> list[PaperRecord | None]:
    """Ask S2 once for *dois*, within the bound; what it answered in time.

    A request S2 leaves unanswered times out at the bound and starts S2's
    failure hold, as any unanswered request does. Time spent waiting for a
    turn on the shared rate limit never does: a request with too little of
    the bound left is not sent.

    Args:
        dois: The DOIs to look up.
        wanted: The fields to fetch.
        service: The service whose S2 client answers.

    Returns:
        One S2 record or None per DOI, in order, for as many DOIs as S2
        answered before it throttled, failed or the bound ran out.
    """
    found: list[PaperRecord | None] = []
    deadline = asyncio.get_running_loop().time() + _AUGMENT_TIMEOUT_S
    # Outside the tool's retry context: a throttle never defers the call.
    context = contextvars.copy_context()
    context.run(S2_RETRY_CONTEXT.set, None)
    task = asyncio.create_task(
        _batches(dois, ",".join(wanted), deadline, found, service), context=context
    )
    try:
        # The request times out at the deadline itself; the grace only
        # catches a turn on the rate limit that came too late to send.
        await asyncio.wait_for(task, _AUGMENT_TIMEOUT_S + _GRACE_S)
    except TimeoutError:
        logger.debug("s2_augment_cut_off papers=%s", len(dois) - len(found))
    except (RateLimitedError, httpx.HTTPError, ValueError) as exc:
        logger.debug(
            "s2_augment_failed papers=%s detail=%s",
            len(dois) - len(found),
            type(exc).__name__,
        )
    return found


async def _batches(
    dois: list[str],
    fields: str,
    deadline: float,
    found: list[PaperRecord | None],
    service: Service,
) -> None:
    """Look *dois* up in S2's batch endpoint, 500 per request, into *found*."""
    for start in range(0, len(dois), _S2_BATCH_MAX):
        chunk = dois[start : start + _S2_BATCH_MAX]
        found.extend(
            await service.s2.batch_resolve(
                [f"DOI:{doi}" for doi in chunk],
                fields=fields,
                retry=False,
                deadline=deadline,
            )
        )
