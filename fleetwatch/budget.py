"""Sliding-window rate limiter for sandbox remediation.

Restarts are the only mutating action FleetWatch can take, and they are
capped per hour. When the budget is exhausted the policy degrades to
notify-only instead of acting.

Autopilot extension: :class:`BudgetBook` keeps one independent
:class:`RestartBudget` per *fleet* (a named group of nodes), so a sick
fleet burning through its restarts can never starve another fleet's
remediation budget. Fleets without an explicit limit fall back to the
global default.
"""

from __future__ import annotations

import time
from typing import Callable


class RestartBudget:
    def __init__(
        self,
        max_per_hour: int,
        window_seconds: float = 3600.0,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self.max_per_hour = max_per_hour
        self.window_seconds = window_seconds
        self._now = now_fn
        self._events: list[float] = []

    def _prune(self) -> None:
        cutoff = self._now() - self.window_seconds
        self._events = [t for t in self._events if t > cutoff]

    def allow(self) -> bool:
        """True if a restart would fit inside the current window."""
        self._prune()
        return len(self._events) < self.max_per_hour

    def consume(self) -> bool:
        """Reserve one restart slot. Returns False when the budget is spent."""
        if not self.allow():
            return False
        self._events.append(self._now())
        return True

    def remaining(self) -> int:
        self._prune()
        return max(0, self.max_per_hour - len(self._events))


class BudgetBook:
    """One restart budget per fleet, created lazily.

    ``limits`` maps fleet name -> max restarts per hour for that fleet.
    Any fleet not listed uses ``default_limit``. Budgets are fully
    independent: consuming from one fleet never affects another.
    """

    def __init__(
        self,
        default_limit: int,
        limits: dict | None = None,
        window_seconds: float = 3600.0,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self.default_limit = default_limit
        self.limits = dict(limits or {})
        self.window_seconds = window_seconds
        self._now = now_fn
        self._books: dict[str, RestartBudget] = {}

    def limit_for(self, fleet: str) -> int:
        return self.limits.get(fleet, self.default_limit)

    def _book(self, fleet: str) -> RestartBudget:
        book = self._books.get(fleet)
        if book is None:
            book = RestartBudget(
                self.limit_for(fleet),
                window_seconds=self.window_seconds,
                now_fn=self._now,
            )
            self._books[fleet] = book
        return book

    def allow(self, fleet: str) -> bool:
        return self._book(fleet).allow()

    def consume(self, fleet: str) -> bool:
        """Reserve one restart slot in ``fleet``'s own budget."""
        return self._book(fleet).consume()

    def remaining(self, fleet: str) -> int:
        return self._book(fleet).remaining()

    def known_fleets(self) -> list[str]:
        """Fleets that have a budget book so far (sorted)."""
        return sorted(self._books)

    def snapshot(self) -> dict:
        """{fleet: {"max": int, "remaining": int}} for every known fleet,
        plus every fleet with an explicit configured limit."""
        fleets = sorted(set(self._books) | set(self.limits))
        return {
            fleet: {
                "max": self.limit_for(fleet),
                "remaining": self.remaining(fleet),
            }
            for fleet in fleets
        }
