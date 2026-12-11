"""OpenAlex's daily credit budget and its cooldowns, kept per cost class.

OpenAlex charges by the kind of call: a singleton get costs nothing, a list
call 1 credit and a search 10 (``free``, ``list`` and ``search``). Its
refusals are scoped the same way, so a refusal of one class must not switch
the others off (``docs/design/providers.md``, "OpenAlex budget"):

- a 429 whose ``reason`` names a search limit cools the ``search`` class
  for ``Retry-After``;
- ``requests_per_second``, ``first_dollar``, a short reasonless 429, and
  any refusal of a ``free`` call cool every class for ``Retry-After``;
- ``daily_budget``, or a reasonless 429 whose ``Retry-After`` passes an
  hour, cools ``list`` and ``search`` until the budget resets.

Each answered request reports what is left: today's free credits in
``X-RateLimit-Remaining`` and the prepaid balance, drawn after them, in
``X-RateLimit-Prepaid-Remaining-Usd``. Searches stop while fewer than a
reserve of 10% of the daily limit remain, so they never spend the credits
the 1-credit list calls need. A refusal carries no counters, so until the
first answer, and after the reset, the budget is unknown and skips nothing.

External behaviour: ``docs/design/reference/openalex-auth.md``.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: A cost class: OpenAlex's 0-, 1- and 10-credit calls.
CostClass = Literal["free", "list", "search"]

COST_CLASSES: tuple[CostClass, ...] = ("free", "list", "search")

#: ``reason`` values of a 429 that only search calls trigger.
_SEARCH_REASONS = frozenset(
    {"broad_boolean_query", "semantic_search", "wide_or_filter"}
)

#: A reasonless 429 asking for a longer wait than this reads as a spent budget.
_BUDGET_WAIT_S = 3600.0

#: The share of the daily limit kept back from searches.
_RESERVE_SHARE = 0.10

#: Credits per US dollar: OpenAlex's headers count a credit as $0.0001.
_CREDITS_PER_USD = 10_000

#: How long to wait on a 429 that names no ``Retry-After``.
_DEFAULT_WAIT_S = 1.0


def _number(value: str | None) -> float | None:
    """Parse a header value as a number, or None when absent or malformed."""
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


class OpenAlexBudget:
    """What is left of OpenAlex's budget, and which cost classes cool down.

    Args:
        clock: Monotonic seconds; a test passes its own.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until: dict[CostClass, float] = dict.fromkeys(COST_CLASSES, 0.0)
        self._credits: float | None = None
        self._limit: float | None = None
        self._reset_at: float | None = None

    def observe(self, headers: Mapping[str, str]) -> None:
        """Record the counters of an answered request.

        Args:
            headers: The response headers; a header missing from them leaves
                the budget as it was.
        """
        get = headers.get
        remaining = _number(get("X-RateLimit-Remaining"))
        if remaining is None:
            return
        prepaid = _number(get("X-RateLimit-Prepaid-Remaining-Usd")) or 0.0
        self._credits = remaining + prepaid * _CREDITS_PER_USD
        self._limit = _number(get("X-RateLimit-Limit")) or self._limit
        reset = _number(get("X-RateLimit-Reset"))
        self._reset_at = self._clock() + reset if reset is not None else None

    def refused(
        self, cost: CostClass, reason: str | None, retry_after_s: float | None
    ) -> None:
        """Cool the classes a 429 of a *cost* call is scoped to.

        Args:
            cost: The class of the refused call.
            reason: The body's ``reason``, or None when it named none.
            retry_after_s: The ``Retry-After`` seconds, or None.
        """
        wait = retry_after_s if retry_after_s is not None else _DEFAULT_WAIT_S
        now = self._clock()
        spent = reason == "daily_budget" or (reason is None and wait > _BUDGET_WAIT_S)
        if spent and cost != "free":
            until = max(now + wait, self._reset_at or 0.0)
            self._cool(("list", "search"), until)
            # The counters date from before the refusal; none are left now.
            self._credits = 0.0
        elif reason in _SEARCH_REASONS and cost == "search":
            self._cool(("search",), now + wait)
        else:
            self._cool(COST_CLASSES, now + wait)

    def _cool(self, classes: tuple[CostClass, ...], until: float) -> None:
        for cost in classes:
            self._until[cost] = max(self._until[cost], until)

    def cooling_down(self, cost: CostClass) -> float:
        """Return the seconds *cost* calls still wait out a refusal, else 0.

        Args:
            cost: The cost class.

        Returns:
            The seconds left, 0 when the class is open.
        """
        return max(0.0, self._until[cost] - self._clock())

    def credits_left(self) -> float | None:
        """Return the credits left today, prepaid included, or None if unknown.

        Returns:
            The last answer's total, or None before the first answer and
            after the daily reset.
        """
        if self._reset_at is not None and self._clock() >= self._reset_at:
            self._credits, self._reset_at = None, None
        return self._credits

    def below_reserve(self) -> bool:
        """Say whether a search would eat into the credits kept for list calls.

        Returns:
            True when the credits left are known and under the reserve.
        """
        credits = self.credits_left()
        if credits is None or self._limit is None:
            return False
        return credits < self._limit * _RESERVE_SHARE

    def blocked(self, cost: CostClass) -> float | None:
        """Return why a *cost* call must not be sent now, as seconds to wait.

        Args:
            cost: The cost class of the call.

        Returns:
            The seconds until the call may be sent, or None when it may be
            sent now. A search held back by the reserve waits for the reset.
        """
        cooling = self.cooling_down(cost)
        if cooling > 0:
            return cooling
        if cost == "search" and self.below_reserve():
            return max(0.0, (self._reset_at or self._clock()) - self._clock())
        return None
