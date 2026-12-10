import asyncio
import contextlib

import httpx
import pytest
import respx

from scholar_mcp._rate_limiter import (
    FailureHold,
    RateLimitedError,
    RateLimiter,
    with_s2_retry,
    with_s2_try_once,
)


async def test_delay_between_requests() -> None:
    limiter = RateLimiter(delay=0.05)
    t0 = asyncio.get_event_loop().time()
    await limiter.acquire()
    await limiter.acquire()
    elapsed = asyncio.get_event_loop().time() - t0
    assert elapsed >= 0.04  # at least one delay cycle


async def test_retry_on_429(respx_mock: respx.MockRouter) -> None:  # noqa: ARG001
    limiter = RateLimiter(delay=0.0)
    call_count = 0

    async def flaky() -> str:
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise httpx.HTTPStatusError(
                "rate limited",
                request=httpx.Request("GET", "http://x"),
                response=httpx.Response(429),
            )
        return "ok"

    result = await with_s2_retry(flaky, limiter, max_retries=3, base_delay=0.01)
    assert result == "ok"
    assert call_count == 3


async def test_retry_exhausted() -> None:
    limiter = RateLimiter(delay=0.0)

    async def always_429() -> None:
        raise httpx.HTTPStatusError(
            "rate limited",
            request=httpx.Request("GET", "http://x"),
            response=httpx.Response(429),
        )

    with pytest.raises(httpx.HTTPStatusError):
        await with_s2_retry(always_429, limiter, max_retries=2, base_delay=0.01)


async def test_exhausted_429_slows_the_next_caller() -> None:
    limiter = RateLimiter(delay=0.0)

    async def refused() -> None:
        raise httpx.HTTPStatusError(
            "rate limited",
            request=httpx.Request("GET", "http://x"),
            response=httpx.Response(429),
        )

    with pytest.raises(httpx.HTTPStatusError):
        await with_s2_retry(refused, limiter, max_retries=0, base_delay=0.04)

    started = asyncio.get_running_loop().time()
    await limiter.acquire()
    assert asyncio.get_running_loop().time() - started >= 0.03


async def test_try_once_429_slows_the_next_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from scholar_mcp import _rate_limiter

    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 0.04)
    limiter = RateLimiter(delay=0.0)

    async def refused() -> None:
        raise httpx.HTTPStatusError(
            "rate limited",
            request=httpx.Request("GET", "http://x"),
            response=httpx.Response(429),
        )

    with pytest.raises(RateLimitedError):
        await with_s2_try_once(refused, limiter)

    started = asyncio.get_running_loop().time()
    await limiter.acquire()
    assert asyncio.get_running_loop().time() - started >= 0.03


async def test_shorter_cooldown_does_not_release_earlier() -> None:
    limiter = RateLimiter(delay=0.0)
    limiter.cooldown(0.04)
    limiter.cooldown(0.01)

    started = asyncio.get_running_loop().time()
    await limiter.acquire()
    assert asyncio.get_running_loop().time() - started >= 0.03


async def test_waiting_caller_rechecks_extended_cooldown() -> None:
    limiter = RateLimiter(delay=0.0)
    limiter.cooldown(0.1)
    started = asyncio.get_running_loop().time()
    waiting = asyncio.create_task(limiter.acquire())
    await asyncio.sleep(0)
    limiter.cooldown(0.15)
    await waiting
    assert asyncio.get_running_loop().time() - started >= 0.12


async def test_acquire_fails_fast_on_a_cooldown_it_was_told_not_to_wait_out() -> None:
    limiter = RateLimiter(delay=0.0)
    limiter.cooldown(30)
    with pytest.raises(RateLimitedError):
        await limiter.acquire(fail_on_cooldown=True)
    assert 0 < limiter.cooldown_remaining() <= 30


async def test_acquire_fails_fast_on_a_cooldown_started_while_it_waits() -> None:
    """A try queued behind the spacing must not wait out a new cooldown (#940)."""
    limiter = RateLimiter(delay=0.3)
    await limiter.acquire()
    waiting = asyncio.create_task(limiter.acquire(fail_on_cooldown=True))
    # One tick puts the task in its spacing sleep, well inside the 0.3 s.
    await asyncio.sleep(0)
    assert not waiting.done()
    limiter.cooldown(30)
    with pytest.raises(RateLimitedError):
        await waiting


async def test_cooldown_remaining_is_zero_without_a_cooldown() -> None:
    assert RateLimiter(delay=0.0).cooldown_remaining() == 0.0


# --- A throttle in a row holds longer (#960) ---


def _status(code: int) -> httpx.HTTPStatusError:
    return httpx.HTTPStatusError(
        "refused",
        request=httpx.Request("GET", "http://x"),
        response=httpx.Response(code),
    )


async def _refused() -> None:
    raise _status(429)


async def _hold_ends(limiter: RateLimiter) -> None:
    # A margin, so the try is sent rather than refused by the hold itself.
    await asyncio.sleep(limiter.cooldown_remaining() + 0.005)


async def _try_until_refused(limiter: RateLimiter) -> float:
    """Wait out the hold, send one refused try, and return the new hold."""
    await _hold_ends(limiter)
    with pytest.raises(RateLimitedError):
        await with_s2_try_once(_refused, limiter)
    return limiter.cooldown_remaining()


@pytest.fixture
def short_ladder(monkeypatch: pytest.MonkeyPatch) -> None:
    from scholar_mcp import _rate_limiter

    monkeypatch.setattr(_rate_limiter, "_S2_BASE_DELAY_S", 0.02)
    monkeypatch.setattr(_rate_limiter, "_S2_MAX_DELAY_S", 0.06)


@pytest.mark.usefixtures("short_ladder")
async def test_each_throttle_in_a_row_doubles_the_hold_up_to_the_cap() -> None:
    limiter = RateLimiter(delay=0.0)
    holds = [await _try_until_refused(limiter) for _ in range(4)]
    assert 0.01 < holds[0] <= 0.02
    assert 0.03 < holds[1] <= 0.04
    assert 0.05 < holds[2] <= 0.06
    assert 0.05 < holds[3] <= 0.06


@pytest.mark.usefixtures("short_ladder")
async def test_requests_in_flight_together_are_one_throttle() -> None:
    limiter = RateLimiter(delay=0.0)
    sent = asyncio.Event()
    in_flight = 0

    async def refused_together() -> None:
        nonlocal in_flight
        in_flight += 1
        if in_flight == 3:
            sent.set()
        await sent.wait()
        raise _status(429)

    results = await asyncio.gather(
        *(with_s2_try_once(refused_together, limiter) for _ in range(3)),
        return_exceptions=True,
    )
    assert all(isinstance(r, RateLimitedError) for r in results)
    assert 0.01 < limiter.cooldown_remaining() <= 0.02
    assert 0.03 < await _try_until_refused(limiter) <= 0.04


@pytest.mark.usefixtures("short_ladder")
@pytest.mark.parametrize("answer", [200, 404, 503], ids=["record", "absent", "5xx"])
async def test_an_answer_from_s2_restarts_the_ladder(answer: int) -> None:
    limiter = RateLimiter(delay=0.0)
    await _try_until_refused(limiter)
    await _try_until_refused(limiter)

    async def answering() -> str:
        if answer != 200:
            raise _status(answer)
        return "ok"

    await _hold_ends(limiter)
    with contextlib.suppress(httpx.HTTPStatusError):
        await with_s2_try_once(answering, limiter)
    assert 0.01 < await _try_until_refused(limiter) <= 0.02


@pytest.mark.usefixtures("short_ladder")
async def test_an_answer_on_the_waiting_path_restarts_the_ladder() -> None:
    limiter = RateLimiter(delay=0.0)
    await _try_until_refused(limiter)
    await _try_until_refused(limiter)

    async def ok() -> str:
        return "ok"

    assert await with_s2_retry(ok, limiter) == "ok"
    assert 0.01 < await _try_until_refused(limiter) <= 0.02


@pytest.mark.usefixtures("short_ladder")
async def test_a_transport_error_leaves_the_ladder_where_it_was() -> None:
    limiter = RateLimiter(delay=0.0)
    await _try_until_refused(limiter)

    async def unreachable() -> None:
        raise httpx.ConnectError("down")

    await _hold_ends(limiter)
    with pytest.raises(httpx.ConnectError):
        await with_s2_try_once(unreachable, limiter)
    assert 0.03 < await _try_until_refused(limiter) <= 0.04


# --- A failing upstream is held, longer for each failure in a row (#959) ---


@pytest.fixture
def short_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    from scholar_mcp import _rate_limiter

    monkeypatch.setattr(_rate_limiter, "_S2_FAILURE_HOLD_S", 0.02)
    monkeypatch.setattr(_rate_limiter, "_S2_MAX_FAILURE_HOLD_S", 0.06)


async def _fail_after_hold(hold: FailureHold) -> float:
    await asyncio.sleep(hold.remaining() + 0.005)
    hold.failed(asyncio.get_running_loop().time())
    return hold.remaining()


@pytest.mark.usefixtures("short_hold")
async def test_each_failure_in_a_row_doubles_the_hold_up_to_the_cap() -> None:
    hold = FailureHold()
    assert not hold.holding()
    holds = [await _fail_after_hold(hold) for _ in range(4)]
    assert 0.01 < holds[0] <= 0.02
    assert 0.03 < holds[1] <= 0.04
    assert 0.05 < holds[2] <= 0.06
    assert 0.05 < holds[3] <= 0.06


@pytest.mark.usefixtures("short_hold")
async def test_failures_of_requests_sent_together_are_one_failure() -> None:
    hold = FailureHold()
    sent = asyncio.get_running_loop().time()
    for _ in range(3):
        hold.failed(sent)
    assert 0.01 < hold.remaining() <= 0.02


@pytest.mark.usefixtures("short_hold")
async def test_an_answer_ends_the_hold_and_the_count() -> None:
    hold = FailureHold()
    await _fail_after_hold(hold)
    await _fail_after_hold(hold)
    hold.answered()
    assert not hold.holding()
    assert 0.01 < await _fail_after_hold(hold) <= 0.02


_OUTCOMES = {
    "no-answer": (httpx.ConnectError("down"), True),
    "5xx": (_status(503), True),
    "404": (_status(404), False),
    "429": (_status(429), False),
    "record": (None, False),
}


async def _ask(
    limiter: RateLimiter,
    hold: FailureHold,
    outcome: Exception | None,
    *,
    retrying: bool,
) -> None:
    async def call() -> str:
        if outcome is not None:
            raise outcome
        return "ok"

    with contextlib.suppress(httpx.HTTPError, RateLimitedError):
        if retrying:
            await with_s2_retry(call, limiter, max_retries=0, base_delay=0.0, hold=hold)
        else:
            await with_s2_try_once(call, limiter, hold=hold)


@pytest.mark.parametrize("name", list(_OUTCOMES))
@pytest.mark.parametrize("retrying", [False, True], ids=["try-once", "waiting"])
async def test_only_a_5xx_or_no_answer_starts_the_hold(
    name: str, retrying: bool
) -> None:
    outcome, held = _OUTCOMES[name]
    hold = FailureHold()
    await _ask(RateLimiter(delay=0.0), hold, outcome, retrying=retrying)
    assert hold.holding() is held


@pytest.mark.parametrize("name", ["404", "429", "record"])
@pytest.mark.parametrize("retrying", [False, True], ids=["try-once", "waiting"])
async def test_any_answer_ends_the_hold(name: str, retrying: bool) -> None:
    hold = FailureHold()
    hold.failed(asyncio.get_running_loop().time())
    await _ask(RateLimiter(delay=0.0), hold, _OUTCOMES[name][0], retrying=retrying)
    assert not hold.holding()
