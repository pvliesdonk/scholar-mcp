"""Hold S2's shared cooldown until a test lets it go (#984).

A deferral test needs the call to meet S2's cooldown at the rate limiter. A
cooldown timed in seconds runs out on a slow runner before the call gets
there, and the call then answers inline. :func:`s2_held` holds the cooldown
for as long as the ``with`` block runs, then lifts it, so a call waiting on
it goes on at once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from scholar_mcp import _rate_limiter
from scholar_mcp.domain import Service

#: Longer than any test runs; the hold ends when the block does, not on time.
_HOLD_S = 3600.0


class _HeldAsyncio:
    """``asyncio`` as the rate limiter sees it: a wait ends on release."""

    def __init__(self, release: asyncio.Event) -> None:
        self._release = release

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    async def sleep(self, delay: float, result: Any = None) -> Any:  # noqa: ARG002
        """Wait for the release instead of the cooldown's length."""
        await self._release.wait()
        return result


@contextmanager
def s2_held(service: Service) -> Generator[None]:
    """Hold *service*'s S2 cooldown for the block; lift it when the block ends.

    Args:
        service: The service whose S2 rate limiter is held.

    Yields:
        Nothing; a call made inside the block waits on the cooldown.
    """
    limiter = service.s2.limiter
    release = asyncio.Event()
    limiter.cooldown(_HOLD_S)
    with patch.object(_rate_limiter, "asyncio", _HeldAsyncio(release)):
        try:
            yield
        finally:
            # No public call shortens a cooldown, by design: lift it here so
            # the waiting call finds it gone when its wait ends.
            limiter._cooldown_until = 0.0
    release.set()
