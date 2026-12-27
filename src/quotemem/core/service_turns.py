"""Bound how long an eligible operation gives way to other work."""

from __future__ import annotations

from typing import Final

BACKGROUND_SECONDS: Final = 60.0
"""Give a waiting import or removal a chance at least once a minute."""

ERASE_TURN_ROWS: Final = 64
"""Target effects per Writer turn. A source and its dependents always stay together."""


class Turn:
    """One chance to compete. New work can extend quiet time, never the original limit.

    The caller serializes observations, uses one clock in seconds and still
    checks admission, outstanding work and safety before acting.
    """

    def __init__(self, limit: float, *, quiet: float = 0.0) -> None:
        self._limit = limit
        self._quiet = quiet
        self._deadline: float | None = None
        self._last = 0.0

    def due(self, now: float) -> bool:
        """Whether this turn has waited its full allowance."""
        return self._deadline is not None and now >= self._deadline

    def defer(self, busy: bool, now: float) -> float:
        """Seconds to yield, or zero for an idle resource or an earned turn."""
        if busy:
            if self._deadline is None:
                self._deadline = now + self._limit
            self._last = now
        if self._deadline is None:
            return 0.0
        end = self._deadline if busy else min(self._deadline, self._last + self._quiet)
        return max(0.0, end - now)
