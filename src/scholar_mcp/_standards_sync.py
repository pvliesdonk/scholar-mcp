"""Standards sync dispatcher — loader protocol, report type, run driver.

This module is intentionally loader-agnostic. It defines the contract
that each body-specific loader must implement and the top-level
:func:`run_sync` function that the CLI calls.

Loaders ship in subsequent PRs: Relaton-backed ISO / IEC / IEEE in PR 2
and PR 3, CSV-backed Common Criteria and Formex-XML CEN/CENELEC in PR 4.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from ._protocols import CacheProtocol

logger = logging.getLogger(__name__)


@dataclass
class SyncReport:
    """Outcome of one body's sync run.

    Attributes:
        body: Standards body key (e.g. ``"ISO"``, ``"IEC"``).
        added: Number of records newly inserted.
        updated: Number of records whose content changed.
        unchanged: Number of records unchanged since last sync.
        withdrawn: Number of records marked ``status="withdrawn"``
            because they disappeared from the upstream dump.
        removed: Number of synced records deleted because they disappeared
            from an upstream dump that keeps withdrawn records (Relaton).
        errors: Non-fatal error strings encountered during the run.
            Fatal errors should raise instead.
        upstream_ref: Commit SHA, ``Last-Modified`` header, or similar
            marker identifying the upstream version that was synced.
            ``None`` if the loader has no such concept.
        started_at: Unix timestamp (seconds) when the run began.
        finished_at: Unix timestamp (seconds) when the run finished.
    """

    body: str
    added: int
    updated: int
    unchanged: int
    withdrawn: int
    errors: list[str] = field(default_factory=list)
    removed: int = 0
    upstream_ref: str | None = None
    started_at: float = 0.0
    finished_at: float = 0.0


@runtime_checkable
class Loader(Protocol):
    """Structural type for per-body sync loaders.

    Each loader is responsible for exactly one upstream data source
    (Relaton YAML, CC CSV, EUR-Lex Formex XML, …). Multiple loaders may
    share an implementation module when they share a data format — see
    ``_sync_relaton.py`` in PR 2 for the multi-body pattern.

    Attributes:
        body: Standards body key. Also used as the ``standards.source``
            column value for every record written.
    """

    body: str

    async def sync(self, cache: CacheProtocol, *, force: bool = False) -> SyncReport:
        """Pull upstream data into *cache* and return a SyncReport.

        Implementations SHOULD:

        * Check upstream freshness cheaply (commit SHA,
          ``If-Modified-Since``) and return an ``unchanged`` report
          when nothing has changed, unless ``force=True``.
        * Write records via ``cache.set_standard(..., source=body,
          synced=True)`` so they bypass TTL expiry.
        * Mark removed identifiers with ``status="withdrawn"`` rather
          than deleting them. The exception is a source whose dump keeps
          its withdrawn records, such as Relaton's or the CEN table: an
          identifier missing from it was renamed, advanced or never
          belonged there, so the loader deletes the row and counts it in
          ``removed``.
        * Accumulate non-fatal errors into the report; re-raise fatal
          ones.
        """
        ...


async def run_sync(
    loaders: list[Loader],
    cache: CacheProtocol,
    *,
    force: bool = False,
) -> list[SyncReport]:
    """Run every loader concurrently; persist each report; return them.

    Loaders execute in parallel via :mod:`asyncio`. A failure in one
    loader does not abort the others — its report carries the error.

    Args:
        loaders: Loaders to run. Empty list is valid (returns ``[]``).
        cache: Open :class:`ScholarCache` (or any ``CacheProtocol``).
        force: Passed through to each loader's ``sync()``.

    Returns:
        One :class:`SyncReport` per loader, in the same order as
        *loaders*.
    """
    if not loaders:
        logger.info("sync_no_loaders_registered")
        return []

    async def _run_one(loader: Loader) -> SyncReport:
        started = time.time()
        try:
            report = await loader.sync(cache, force=force)
        except Exception as exc:
            logger.error(
                "sync_loader_crashed body=%s err=%s",
                loader.body,
                exc,
                exc_info=True,
            )
            report = SyncReport(
                body=loader.body,
                added=0,
                updated=0,
                unchanged=0,
                withdrawn=0,
                errors=[f"{type(exc).__name__}: {exc}"],
                upstream_ref=None,
                started_at=started,
                finished_at=time.time(),
            )
        for err in report.errors:
            logger.warning("sync_error body=%s msg=%s", report.body, err)
        # Persist a row per body for get_sync_status — on both the
        # success and crash paths, so operators see the failure via
        # get_sync_status instead of "last successful run" or silence.
        try:
            await cache.set_sync_run(
                body=report.body,
                upstream_ref=report.upstream_ref,
                added=report.added,
                updated=report.updated,
                unchanged=report.unchanged,
                withdrawn=report.withdrawn,
                removed=report.removed,
                errors=report.errors,
                started_at=report.started_at or started,
                finished_at=report.finished_at or time.time(),
            )
        except Exception as exc:
            # The report still reaches the CLI summary. Raising here would
            # end every other body's sync with it (#692).
            logger.error(
                "sync_run_record_failed body=%s err=%s",
                report.body,
                exc,
                exc_info=True,
            )
            report.errors.append(f"run not recorded: {type(exc).__name__}: {exc}")
        return report

    reports = list(await asyncio.gather(*(_run_one(loader) for loader in loaders)))
    if any(_may_have_changed(r) for r in reports):
        await _clear_search_cache(cache)
    return reports


def _may_have_changed(report: SyncReport) -> bool:
    """Say whether *report*'s sync may have changed the synced records.

    A run with errors counts: a loader that stopped partway may have
    written records before it stopped.

    Args:
        report: One body's sync report.

    Returns:
        True unless the run finished cleanly and changed nothing.
    """
    changed = report.added + report.updated + report.withdrawn + report.removed
    return changed > 0 or bool(report.errors)


async def _clear_search_cache(cache: CacheProtocol) -> None:
    """Drop the cached standards searches a sync may have made stale (#658).

    A failure here is logged, not raised: the sync itself succeeded, and the
    stale searches still expire on their own TTL.

    Args:
        cache: The cache the sync wrote to.
    """
    try:
        dropped = await cache.clear_standards_search()
    except Exception as exc:
        logger.error(
            "standards_search_clear_failed err=%s",
            exc,
            exc_info=True,
        )
        return
    logger.info("standards_search_cleared rows=%d", dropped)


def format_reports(reports: list[SyncReport]) -> str:
    """Render *reports* as a human-readable multi-line string.

    Args:
        reports: One report per body.

    Returns:
        One line per body plus a final summary line. Empty *reports*
        returns a single "no loaders registered" line.
    """
    if not reports:
        return "no loaders registered"
    lines = []
    total_added = total_updated = total_unchanged = total_withdrawn = 0
    total_removed = total_errors = 0
    for r in reports:
        lines.append(
            f"{r.body} added={r.added} updated={r.updated} "
            f"unchanged={r.unchanged} withdrawn={r.withdrawn} "
            f"removed={r.removed} errors={len(r.errors)}"
        )
        total_added += r.added
        total_updated += r.updated
        total_unchanged += r.unchanged
        total_withdrawn += r.withdrawn
        total_removed += r.removed
        total_errors += len(r.errors)
    lines.append(
        f"total added={total_added} updated={total_updated} "
        f"unchanged={total_unchanged} withdrawn={total_withdrawn} "
        f"removed={total_removed} errors={total_errors}"
    )
    return "\n".join(lines)
