"""Search-first scheduling of one interactive service process (plugin profile).

Python runs one thread at a time. A Search that runs while an Add owner writes
shares that core with it, and a full garbage collection started by any thread
stops every thread. In a plugin, the user waits for the Search, while the Add
of earlier turns runs unseen in the background. ``SearchActivity`` gives the
Search the core for its short run:

- **Write scopes yield.** A background Add worker that is about to enter an
  outermost Writer scope (``Writer.write_scope``) first waits until every
  Search that was already running when it arrived has finished. A query
  embedding opens a short turn for ordinary writes on a cache miss.
  A removal waits for the whole read. Searches that
  start later do not extend the wait, and the wait is bounded by
  ``SEARCH_YIELD_SECONDS``. A write scope that has started always finishes: its
  fences, lease checks and writes are unchanged. Only threads marked as
  background work wait (``mark_background``, or a bench worker named
  ``quotemem-bench-<n>``), and work that is not urgent may wait longer
  (``unhurried``); the lease heartbeat, the discovery pass, the Search
  threads and every other thread never do.
- **Adds get their turn.** Searches that follow one another without a pause take
  nearly the whole core, and an Add beside them would take minutes. Once they
  used ``SEARCHES_TURN_SECONDS`` of it and an Add came to a write scope
  meanwhile, a Search that arrives waits for ``ADDS_TURN_SECONDS`` while the Adds
  have the core. That is longer, because what the Searches leave to do (their
  answers and recall rows) runs in it too. The turn ends early when no Add comes
  to a write scope any more. A Search after a pause never waits here, nor do a
  few Searches at once or Searches that wait for their query's embedding.
- **Collection waits.** While a Search runs, automatic garbage collection is
  paused, and it resumes when the last running Search ends: a collection that
  became due during the Search runs then. A pause never lasts longer than
  ``MAX_GC_PAUSE_SECONDS``, so continuous Search load still collects.

Nothing here decides a storage effect. Waiting only delays a write scope; it
never skips one, and ``bench`` serving never constructs this object.
"""

from __future__ import annotations

import gc
import math
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from quotemem.core.service_turns import Turn

SEARCH_YIELD_SECONDS = 0.5
"""Longest wait of one background write scope for the Searches already running."""

SEARCHES_TURN_SECONDS = 0.1
"""What Searches that follow one another use of the core before the Adds get a turn."""

ADDS_TURN_SECONDS = 1.0
"""Length of a turn of the Adds, and so the longest wait of a Search for them; well under
the deadline of an interactive Search (``api/interactive_search.py``)."""

PAUSE_SECONDS = 0.1
"""Searches with less time than this between them follow one another without a pause."""

MAX_GC_PAUSE_SECONDS = 5.0
"""Longest time automatic collection stays paused while Searches keep running."""

_WORKER_NAME = re.compile(r"quotemem-bench-\d+")
"""The bench Add work pool's worker threads (``service/bench_workers.py``)."""

_local = threading.local()


def mark_background() -> None:
    """Mark the calling thread as background work that yields to running Searches."""
    _local.background = True


@contextmanager
def unhurried(seconds: float) -> Iterator[None]:
    """Run a block as background work that lets running Searches finish for up to ``seconds``.

    For work that changes a user's memories again and again: a Search has to read the changed
    memories anew, and it is refused when they change a second time before it is done.
    """
    before = getattr(_local, "patience", None)
    _local.patience = seconds
    try:
        yield
    finally:
        _local.patience = before


def _adding() -> bool:
    return _WORKER_NAME.fullmatch(threading.current_thread().name) is not None


def _background() -> bool:
    return (getattr(_local, "background", False) or getattr(_local, "patience", None) is not None
            or _adding())


def in_search() -> bool:
    """Whether the calling thread is running a Search inside ``SearchActivity.searching``."""
    return getattr(_local, "searching", 0) > 0


class SearchActivity:
    """Track the running Searches of one process and give them the core first.

    Args:
        pause_collection: Pause automatic garbage collection while any Search runs.
        yield_seconds: Bound on one background write scope's wait.
        max_pause_seconds: Bound on one continuous collection pause.
        turn_seconds: Length of a turn of the Adds.

    Construction starts no thread and changes no collector state.
    """

    def __init__(
        self, *, pause_collection: bool = True, yield_seconds: float = SEARCH_YIELD_SECONDS,
        max_pause_seconds: float = MAX_GC_PAUSE_SECONDS, turn_seconds: float = ADDS_TURN_SECONDS,
    ) -> None:
        if not (yield_seconds >= 0 and max_pause_seconds >= 0):
            raise ValueError("Search priority bounds must be nonnegative")
        self._condition = threading.Condition(threading.Lock())
        self._running: set[int] = set()
        self._working: set[int] = set()
        self._started = 0
        self._pause_collection = pause_collection
        self._yield_seconds = yield_seconds
        self._max_pause = max_pause_seconds
        self._turn = turn_seconds
        self._paused_at: float | None = None
        self._went_on = 0.0
        """Since when Searches have followed one another without a pause or a turn of the Adds."""
        self._used = 0.0
        """What they used of the core since then."""
        self._idle: Turn | None = None
        """A gap with all Searches either finished or waiting for an embedding."""
        self._asked = 0.0
        """When an Add last came to a write scope."""
        self._adds: Turn | None = None
        self.turns = 0
        """Turns the Adds got."""
        self.yields = 0
        """Background write scopes that waited for a running Search."""
        self.yield_seconds_total = 0.0
        """Total time those write scopes waited."""

    @property
    def running(self) -> int:
        """The number of Searches running now."""
        with self._condition:
            return len(self._running)

    @contextmanager
    def searching(self, deadline: float = math.inf) -> Iterator[None]:
        """Run one Search on the calling thread with priority over background writes.

        Yields:
            None while the Search runs; nested entry on the same thread is one Search.
        """
        depth = getattr(_local, "searching", 0)
        if depth:
            _local.searching = depth + 1
            try:
                yield
            finally:
                _local.searching = depth
            return
        with self._condition:
            self._wait_for_adds(deadline)
            self._started += 1
            number = self._started
            self._running.add(number)
            self._working.add(number)
            self._pause(time.monotonic())
        _local.searching = 1
        _local.ticket = (self, number)
        used = time.thread_time()
        try:
            yield
        finally:
            _local.searching = 0
            del _local.ticket
            with self._condition:
                self._used += time.thread_time() - used
                self._running.discard(number)
                self._leave_core(number)
                if not self._running:
                    self._resume()
                self._condition.notify_all()

    def _leave_core(self, number: int) -> None:
        self._working.remove(number)
        if not self._working:
            self._idle = Turn(PAUSE_SECONDS)
            self._idle.defer(True, time.monotonic())

    def _resume_core(self, now: float) -> None:
        if self._idle is not None and self._idle.due(now):
            self._went_on, self._used = now, 0.0
        self._idle = None

    @contextmanager
    def preparing(self) -> Iterator[Callable[[], None]]:
        """Give the embedding worker a way to announce a miss until the wait ends."""
        owner, number = getattr(_local, "ticket", (None, 0))
        open_wait = owner is self
        suspended = False

        def miss() -> None:
            nonlocal suspended
            with self._condition:
                if open_wait and number in self._working:
                    suspended = True
                    self._leave_core(number)
                    self._condition.notify_all()

        try:
            yield miss
        finally:
            with self._condition:
                open_wait = False
                if suspended:
                    self._resume_core(time.monotonic())
                    self._working.add(number)

    def _wait_for_adds(self, deadline: float) -> None:
        """Hold back a Search that arrives while the Adds have, or now get, their turn."""
        now = time.monotonic()
        self._resume_core(now)
        if self._adds is None and self._asked > self._went_on and (
                self._used >= SEARCHES_TURN_SECONDS):
            self._adds = Turn(self._turn, quiet=self._turn / 2)
            self._adds.defer(True, now)
            self.turns += 1
            self._condition.notify_all()
        while self._adds is not None:
            now = time.monotonic()
            left = self._adds.defer(False, now)
            if left > 0:
                if now >= deadline:
                    return
                self._condition.wait(min(left, deadline - now))
            else:
                self._adds, self._went_on, self._used = None, now, 0.0

    def _pause(self, now: float) -> None:
        """Pause automatic collection for the running Searches, within its bound."""
        if not self._pause_collection:
            return
        if self._paused_at is None:
            if gc.isenabled():
                gc.disable()
                self._paused_at = now
        elif now - self._paused_at >= self._max_pause:
            # Continuous Search load: let the collector run again until the
            # next time no Search runs.
            gc.enable()
            self._paused_at = None

    def _resume(self) -> None:
        if self._paused_at is not None:
            self._paused_at = None
            gc.enable()

    def yield_to_searches(self) -> None:
        """Wait, on a background thread, for the Searches already running to finish.

        Returns at once on a thread that is not background work or that runs a
        Search itself, when no Search runs, and in a turn of the Adds. Otherwise
        waits until every Search that started before this call has finished, or
        for at most the configured bound; work that is not urgent waits for its
        own bound, also in a turn of the Adds (``unhurried``). Call it before
        taking the Writer mutex, never while owning it.
        """
        if in_search() or not _background():
            return
        with self._condition:
            began = time.monotonic()
            if _adding():
                self._asked = began
                if self._adds is not None:
                    self._adds.defer(True, began)
            patience: float | None = getattr(_local, "patience", None)
            # Do not start another long write as a reply approaches.
            protected = patience is not None or self._idle is not None and self._idle.due(began)
            earlier = self._running if protected else self._working
            if not earlier or patience is None and self._adds is not None:
                return
            horizon = self._started
            turn = Turn(self._yield_seconds if patience is None else patience)
            remaining = turn.defer(True, began)
            while remaining and earlier and min(earlier) <= horizon and (
                    patience is not None or self._adds is None):
                self._condition.wait(remaining)
                remaining = turn.defer(True, time.monotonic())
            self.yields += 1
            self.yield_seconds_total += time.monotonic() - began
