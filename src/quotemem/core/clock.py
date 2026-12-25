"""The clock of the service: the computer's time, which never runs backwards here.

What a store records stands in the order in which it happened: a row is no older than the row
it names, a lease is renewed forward, a wait counts from the time that began it. The clock of
a computer can be set back: by hand, by a time server after it ran ahead, or by another system
on the same computer that keeps it in local time. `now_ms` then goes on from the time it had
reached, at half speed, until the computer's clock has caught up with it.

One process reads one clock, so that times written by different parts compare. Opening a store
raises it to the newest time written there (`not_before`): the clock may have been set back
while the service was stopped.

What is shown or counted by the calendar and never compared with a store's time (the log, the
day of a spending limit, a certificate, the date of a message typed on the page) reads the
computer's clock itself (`computer_ms`).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final

_NS_PER_MS: Final = 1_000_000


class ForwardClock:
    """The computer's clock, except that no reading is earlier than the one before it."""

    def __init__(self, *, wall_ns: Callable[[], int] = lambda: time.time_ns(),
                 steady_ns: Callable[[], int] = lambda: time.monotonic_ns()) -> None:
        self._wall_ns, self._steady_ns = wall_ns, steady_ns
        self._lock = threading.Lock()
        self._reached, self._read_at = wall_ns(), steady_ns()

    def now_ms(self) -> int:
        """The time in epoch milliseconds."""
        with self._lock:
            read_at = self._steady_ns()
            # Half speed: waits still end, and the computer's clock catches up.
            passed = max(0, read_at - self._read_at) // 2
            self._reached, self._read_at = max(self._wall_ns(), self._reached + passed), read_at
            return self._reached // _NS_PER_MS

    def not_before(self, at_ms: int) -> None:
        """Let no later reading be earlier than ``at_ms``."""
        with self._lock:
            self._reached = max(self._reached, at_ms * _NS_PER_MS)


_process = ForwardClock()


def now_ms() -> int:
    """The time of this process in epoch milliseconds, never earlier than a reading before it."""
    return _process.now_ms()


def computer_ms() -> int:
    """What the computer's clock says now in epoch milliseconds, right or wrong."""
    return time.time_ns() // _NS_PER_MS


def not_before(at_ms: int) -> None:
    """Raise the clock of this process to the newest time a store it opens holds."""
    _process.not_before(at_ms)
