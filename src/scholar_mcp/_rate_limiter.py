"""Rate limiter and retry helper for external API calls.

S2 rate-limit reference: ``docs/design/reference/semantic-scholar-api.md``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class RateLimitedError(Exception):
    """Raised in try-once mode on HTTP 429, or without a request in a cooldown.

    Callers use it to distinguish throttling from other upstream failures. A
    raise chained from an ``httpx.HTTPStatusError`` means S2 sent the 429;
    one without a cause means the shared cooldown refused the request.
    """


class S2RetryDeadlineExceeded(Exception):
    """The caller's job can no longer retain an eventual S2 answer."""


@dataclass
class S2RetryContext:
    """Per-tool throttle signal and last useful retry deadline."""

    deadline: float
    throttled: asyncio.Event = field(default_factory=asyncio.Event)
    retry_after_s: float = 1.0

    def notify(self, wait: float) -> None:
        """Expose an S2 gate wait to the tool wrapper."""
        self.retry_after_s = max(wait, 0.001)
        self.throttled.set()


S2_RETRY_CONTEXT: ContextVar[S2RetryContext | None] = ContextVar(
    "s2_retry_context", default=None
)


@dataclass
class RateLimiter:
    """Inter-request delay enforcer with a shared cooldown.

    Args:
        delay: Minimum seconds between requests.
    """

    delay: float
    _last: float = field(default=0.0, init=False)
    _cooldown_until: float = field(default=0.0, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)
    _throttles: int = field(default=0, init=False)
    _throttle_hold_until: float = field(default=0.0, init=False)

    async def acquire(self, *, fail_on_cooldown: bool = False) -> None:
        """Wait for both spacing and the latest shared cooldown.

        Args:
            fail_on_cooldown: Raise instead of waiting out a cooldown, including
                one another request starts while this one waits its turn.

        Raises:
            RateLimitedError: When *fail_on_cooldown* and a cooldown holds.
        """
        loop = asyncio.get_running_loop()
        while True:
            async with self._lock:
                now = loop.time()
                if fail_on_cooldown and self._cooldown_until > now:
                    raise RateLimitedError()
                wait = max(self._last + self.delay, self._cooldown_until) - now
                if wait <= 0:
                    self._last = now
                    return
                context = S2_RETRY_CONTEXT.get()
                if context is not None and self._cooldown_until > now:
                    context.notify(self._cooldown_until - now)
            await asyncio.sleep(wait)

    def cooling_down(self) -> bool:
        """Return whether a shared cooldown is holding requests now.

        Returns:
            True while a throttle's cooldown has not run out.
        """
        return self._cooldown_until > asyncio.get_running_loop().time()

    def cooldown_remaining(self) -> float:
        """Return the seconds left in the shared cooldown, or 0 when none holds.

        Returns:
            How long a request started now would wait for the cooldown.
        """
        return max(0.0, self._cooldown_until - asyncio.get_running_loop().time())

    def cooldown(self, seconds: float) -> None:
        """Hold later requests after a throttle, without shortening an active hold.

        Args:
            seconds: Minimum wait from now before another request can start.
        """
        until = asyncio.get_running_loop().time() + seconds
        self._cooldown_until = max(self._cooldown_until, until)

    def throttled(self, started: float, base: float, cap: float) -> None:
        """Hold later requests after a 429, longer for each throttle in a row.

        Each throttle doubles the hold, from *base* up to *cap*, until
        :meth:`answered` resets the count. A 429 for a request that started
        before the last hold ran out is the same throttle, answered by
        several requests in flight, and does not lengthen the hold.

        Args:
            started: Loop time at which the refused request was sent.
            base: The first hold, in seconds.
            cap: The longest hold, in seconds.
        """
        if started < self._throttle_hold_until:
            return
        hold = min(base * 2 ** min(self._throttles, 16), cap)
        self._throttles += 1
        self.cooldown(hold)
        self._throttle_hold_until = self._cooldown_until

    def answered(self) -> None:
        """Note an answer other than a 429, so the next throttle starts short."""
        self._throttles = 0


@dataclass
class FailureHold:
    """How long to skip S2 after it failed, where another source follows.

    Unlike the limiter's cooldown, a failure hold delays no request: callers
    that can ask another source check :meth:`holding` and skip, while a
    caller with nowhere else to go still asks, and its answer ends the hold.
    """

    _failures: int = field(default=0, init=False)
    _until: float = field(default=0.0, init=False)

    def holding(self) -> bool:
        """Return whether S2 failed recently enough to skip.

        Returns:
            True while the hold from the last failure has not run out.
        """
        return self.remaining() > 0

    def remaining(self) -> float:
        """Return the seconds left in the hold, or 0 when none holds.

        Returns:
            How long a caller that can go elsewhere should skip S2.
        """
        return max(0.0, self._until - asyncio.get_running_loop().time())

    def failed(self, started: float) -> None:
        """Hold S2 after a failure, longer for each failure in a row.

        A failure of a request sent before the current hold began is the
        same failure, seen by several requests in flight, and does not
        lengthen the hold.

        Args:
            started: Loop time at which the failed request was sent.
        """
        if started < self._until:
            return
        hold = min(
            _S2_FAILURE_HOLD_S * 2 ** min(self._failures, 16), _S2_MAX_FAILURE_HOLD_S
        )
        self._failures += 1
        self._until = asyncio.get_running_loop().time() + hold
        logger.warning(
            "s2_failure_hold hold_s=%.1f failures_in_a_row=%d", hold, self._failures
        )

    def answered(self) -> None:
        """End the hold: S2 answered."""
        self._failures = 0
        self._until = 0.0


_S2_FAILURE_HOLD_S = 30.0
"""First failure hold in seconds, as long as one request's timeout."""

_S2_MAX_FAILURE_HOLD_S = 300.0
"""Longest failure hold in seconds."""


def _observe(
    limiter: RateLimiter,
    hold: FailureHold | None,
    started: float,
    exc: httpx.HTTPError | None = None,
) -> None:
    """Note an outcome other than a 429 for the throttle count and the hold.

    Args:
        limiter: The limiter whose throttle count an answer resets.
        hold: S2's failure hold, if the caller keeps one.
        started: Loop time at which the request was sent.
        exc: What the request raised, or None for a success.
    """
    no_answer = isinstance(exc, httpx.TransportError)
    if not no_answer:
        limiter.answered()
    if hold is None:
        return
    server_error = (
        isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500
    )
    if no_answer or server_error:
        hold.failed(started)
    else:
        hold.answered()


def _is_throttle(exc: httpx.HTTPError) -> bool:
    """Return whether *exc* is S2's 429."""
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429


_S2_MAX_RETRIES = 3
"""Attempts after the first failure when retrying a 429."""

_S2_BASE_DELAY_S = 1.0
"""First backoff wait in seconds; doubled on each subsequent retry."""

_S2_MAX_DELAY_S = 60.0
"""Longest backoff wait in seconds, for a retry and a single try alike."""


async def with_s2_retry(
    coro_func: Callable[[], Awaitable[Any]],
    limiter: RateLimiter,
    *,
    max_retries: int | None = None,
    base_delay: float | None = None,
    hold: FailureHold | None = None,
) -> Any:
    """Call an async function with a shared exponential cooldown on HTTP 429.

    Under an S2 tool context, retry until the job's last useful deadline.
    Direct client calls keep the finite retry ladder.

    Args:
        coro_func: Zero-argument async callable to invoke.
        limiter: Rate limiter to acquire before each attempt.
        max_retries: Attempts after the first failure. Defaults to
            :data:`_S2_MAX_RETRIES`, resolved at call time so tests can
            shrink it rather than sleeping for real seconds.
        base_delay: Base delay in seconds for exponential backoff. Defaults
            to :data:`_S2_BASE_DELAY_S`, resolved the same way.
        hold: S2's failure hold, which a 5xx or no answer starts
            and any other answer ends. Never consulted here: this caller asks
            whatever the hold says.

    Returns:
        The return value of ``coro_func`` on success.

    Raises:
        S2RetryDeadlineExceeded: If the contextual retry window closes.
        httpx.HTTPStatusError: If direct-call retries are exhausted or a
            non-429 error occurs.
    """
    retries = _S2_MAX_RETRIES if max_retries is None else max_retries
    delay_base = _S2_BASE_DELAY_S if base_delay is None else base_delay
    context = S2_RETRY_CONTEXT.get()
    attempt = 0
    while True:
        await _acquire_within_deadline(limiter, context)
        started = asyncio.get_running_loop().time()
        try:
            result = await coro_func()
        except httpx.HTTPError as exc:
            if not _is_throttle(exc):
                _observe(limiter, hold, started, exc)
                raise
            if hold is not None:
                hold.answered()
            if _back_off(limiter, context, attempt, retries, delay_base):
                raise
            attempt += 1
        else:
            _observe(limiter, hold, started)
            return result


async def _acquire_within_deadline(
    limiter: RateLimiter, context: S2RetryContext | None
) -> None:
    """Acquire the limiter, within the job's deadline once S2 has throttled.

    Args:
        limiter: Rate limiter to acquire.
        context: The S2 tool's retry context, or ``None`` for a direct call.

    Raises:
        S2RetryDeadlineExceeded: If the context's retry window has closed.
    """
    if context is None or not context.throttled.is_set():
        await limiter.acquire()
        return
    remaining = context.deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise S2RetryDeadlineExceeded()
    try:
        await asyncio.wait_for(limiter.acquire(), timeout=remaining)
    except TimeoutError as exc:
        raise S2RetryDeadlineExceeded() from exc


def _back_off(
    limiter: RateLimiter,
    context: S2RetryContext | None,
    attempt: int,
    retries: int,
    delay_base: float,
) -> bool:
    """Start the shared cooldown after a 429 and say whether to give up.

    Under an S2 tool context the job is told how long to wait and the retry
    continues until its deadline; a direct call gives up after *retries*.

    Args:
        limiter: Rate limiter whose cooldown every caller shares.
        context: The S2 tool's retry context, or ``None`` for a direct call.
        attempt: Attempts that have failed so far, minus one.
        retries: Attempts a direct call may make after the first failure.
        delay_base: Base delay in seconds for exponential backoff.

    Returns:
        True when a direct call has used up its retries and should re-raise.
    """
    wait = min(delay_base * (2 ** min(attempt, 16)), _S2_MAX_DELAY_S)
    limiter.cooldown(wait)
    if context is not None:
        context.notify(wait)
        logger.warning("s2_rate_limited attempt=%d waiting_s=%.1f", attempt + 1, wait)
        return False
    if attempt == retries:
        return True
    logger.warning(
        "s2_rate_limited attempt=%d max_attempts=%d waiting_s=%.1f",
        attempt + 1,
        retries + 1,
        wait,
    )
    return False


async def with_s2_try_once(
    coro_func: Callable[[], Awaitable[Any]],
    limiter: RateLimiter,
    *,
    hold: FailureHold | None = None,
) -> Any:
    """Call an async function once; raise :class:`RateLimitedError` on 429.

    Unlike :func:`with_s2_retry`, this does not retry, and it never waits on
    a throttle: a shared cooldown that holds, or starts while the call waits
    for its turn, raises :class:`RateLimitedError` without a request. Its
    callers want an answer now or none: the keepalive probe, the PDF tools'
    bounded lookup, and a provider asked before the last in a route (#940).
    A 429 still delays later requests through the limiter, for longer with
    each throttle in a row (#960), so a run of single tries spends less of
    the shared budget while S2 keeps refusing.

    Args:
        coro_func: Zero-argument async callable to invoke.
        limiter: Rate limiter to acquire before the attempt.
        hold: S2's failure hold, which a 5xx or no answer starts
            and any other answer ends (#959). The caller decides whether to
            skip while it holds.

    Returns:
        The return value of ``coro_func`` on success.

    Raises:
        RateLimitedError: If the API responds with HTTP 429, or a shared
            cooldown holds.
        httpx.HTTPStatusError: For non-429 HTTP errors.
    """
    await limiter.acquire(fail_on_cooldown=True)
    started = asyncio.get_running_loop().time()
    try:
        result = await coro_func()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            limiter.throttled(started, _S2_BASE_DELAY_S, _S2_MAX_DELAY_S)
            if hold is not None:
                hold.answered()
            raise RateLimitedError() from exc
        _observe(limiter, hold, started, exc)
        raise
    except httpx.TransportError as exc:
        _observe(limiter, hold, started, exc)
        raise
    _observe(limiter, hold, started)
    return result
