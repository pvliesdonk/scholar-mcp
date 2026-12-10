import asyncio

import httpx
import pytest
import respx

from scholar_mcp._rate_limiter import (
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
