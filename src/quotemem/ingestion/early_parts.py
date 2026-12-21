"""Early parts: the parts of saved Adds that are not ordered yet, searchable meanwhile.

An Add is saved at once (its 202), and ordered (its parts written as Evidence and made
searchable) only when its user's preceding Add has finished extraction and review. A user
who sends a second message while the first is still being read into memory would otherwise
wait for that whole cycle before a Search finds what they just said. The agent service's
interactive Search therefore also reads the parts of the user's saved, unordered Adds ("early
parts"), and shows each as a message hit with the line ``Status: not_reviewed``.

Nothing here is stored. `EarlyParts` keeps, in process memory, the rows the next ordering
attempt of each saved Add writes (`AddService._evidence`, the same ids, text and vectors), and
ordering takes those rows once (`EarlyParts.rows_for`), so a part keeps its id when it is
stored. Once the stored part is in the read view, it replaces the early one.

A scope's early parts are shown only when all of these hold (`EarlyParts.readable`):

- every saved Add of the scope that is not ordered was listed from the store in this process
  and prepared (an unprepared one, or more than the bounds, shows nothing);
- no saved Add of the scope asks to forget something whose in-chat forget has not run
  (`asks_forget`, the finder as the in-chat forget reads it);
- no forget of the scope is running, or planned and neither carried out nor expired, and
  the scope's forget state (`forget_stamp`) and epochs are the ones each part was prepared
  under: a part prepared before a forget is never shown as it was, but prepared again under
  the new state;
- once a forget has written a tombstone in the scope (its ``tombstone_seq`` counter is above
  0), a part is shown only when its Add passed the early check (``ingestion/early_check.py``,
  ``core/early_check.py``): a model reads the forgotten statements beside the Add's user
  messages, with the session's previous batch, and beside its unusual words taken out of
  their sentences, and finds that the Add touches none of them. A check is sent only for an
  Add still waiting `CHECK_DELAY_MS` after it was saved, outside the half hour after the
  registry is bound (`RESTART_HOLD_MS`) and outside a fuse (`FUSE_MS`); any other outcome
  holds the Add (fail closed), and an Add held for what it says also holds the other Adds of
  its session received within `SESSION_HOLD_MS` of it, before or after. Without a check
  bound, none of such a user's parts is shown. Assistant parts are never shown. The
  forgotten statements are read only to be sent with the check's calls; the verdicts are
  kept in process memory and hold no words.

The ranking then filters early parts with the same forget shadow as stored parts, with no
relearn lift (``core/recall.recall_interactive``). A Search reads only this process memory.

The parts of a user with a tombstone that are stored but not reviewed yet (above the scope's
completed prefix) are shown only when their Add passed the check before it was stored
(`EarlyParts.cleared`, read by ``api/bench_search.py``); a user for whom the review withheld a
part the check showed, as a restatement, is shown no early part and no unreviewed part for a
day (`FUSE_MS`), also across restarts (``early-fuse.json`` in the data folder).
The preparation (the saved input, the request finder, the embedding) runs on worker threads
(`WORKERS`); one refused by another write runs again shortly, its Adds kept. A failed
embedding is tried again on no timer: after a pause (`PROVIDER_PAUSE_SECONDS`, doubled per
failure of the scope's in a row, and for the store's per outage), the preparation calls the
provider again only when an Add, a storing, a drop or a successful embedding asks for it.
An embedded text keeps its vector until its Add is stored or dropped (a forget meanwhile keeps
it too, and so does a forget that drops the Add for its admission again), so the storing
embeds nothing again.
When the service starts, the scopes with saved Adds are prepared a few at a time
(`EarlyParts.list_saved`, at most `MAX_STARTUP_SCOPES`, found in at most 64 pages of saved
Adds, oldest first), so what a user said before a restart is shown again without waiting for
their next Add; another scope is prepared by its next Add.
``QUOTEMEM_EARLY_SEARCH=0`` turns all of this off.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import threading
import time
import weakref
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file
from quotemem.core.recall_snapshot import ScopeFence, SourceRowV2
from quotemem.core.run_inputs import InputMessageV1
from quotemem.ingestion.boundary import PriorEvidenceSpan
from quotemem.ingestion.early_check import (
    SESSION_HOLD_MS,
    AddKind,
    CheckContext,
    EarlyCheck,
    ForgottenSet,
    check_input,
)
from quotemem.ingestion.forget_requests import forget_requests
from quotemem.store.domain import EvidenceRowV1
from quotemem.store.erasure_gate import hold_generation, known_gate

if TYPE_CHECKING:
    from quotemem.store.writer import Writer

_LOG = logging.getLogger(__name__)

EARLY_SEARCH_ENV: Final = "QUOTEMEM_EARLY_SEARCH"
"""``0`` (or ``false``, ``no``, ``off``) turns early parts off."""
MAX_RECEIPTS: Final = 32
"""Saved, unordered Adds one scope's early view covers; past it the scope shows none until
its Adds are ordered down to it."""
MAX_SCOPE_PARTS: Final = 128
"""Early parts of one scope."""
MAX_PARTS: Final = 4_096
"""Early parts of all scopes."""
MAX_LISTED: Final = 64
"""Saved Adds read from the store for one scope; past it the scope shows none."""
MAX_AGE_MS: Final = 30 * 60_000
"""An early part older than this is not shown. A forget request blocks its scope whatever
its age, until its in-chat forget ran or its Add was dropped."""
ORDERED_KEEP_MS: Final = 60_000
"""How long an ordered Add's parts stay, for Searches of a read view that lacks them."""
SWEEP_MS: Final = 1_000
"""The least time between two sweeps of every scope for ordered Adds past `ORDERED_KEEP_MS`."""
MAX_VECTORS: Final = 4_096
"""Part texts whose vectors are kept for the Add's ordering."""
WORKERS: Final = 8
"""Preparation threads: a preparation mostly waits for the embedding, and users whose
messages arrive together are prepared side by side."""
RETRY_SECONDS: Final = 0.05
"""The pause before a refused preparation of a scope runs again; it doubles per refusal."""
RETRY_MAX_SECONDS: Final = 0.5
"""The longest pause between two refused preparations of a scope."""
RETRY_LIMIT_SECONDS: Final = 10.0
"""How long a scope's preparation may keep being refused by a store read that met another
write, its receipts kept, before they are listed from the store again."""
RELIST_SECONDS: Final = 1.0
"""The pause before a scope whose preparation failed is listed from the store again."""
MAX_RELISTS: Final = 8
"""Failed preparations of a scope in a row, each followed by a new listing."""
PROVIDER_PAUSE_SECONDS: Final = 5.0
"""After a failed embedding, the least time before a preparation calls the provider again. A
scope's pause doubles per failure of its preparation in a row; the store's doubles per failure
of an embedding that started after its previous pause ended, so the failures of one outage at
the same moment, for many users, count once."""
PROVIDER_PAUSE_MAX_SECONDS: Final = 300.0
"""The longest such pause."""
VECTOR_WAIT_SECONDS: Final = 30.0
"""The longest ordering waits for a preparation's embedding of the same text."""
FORGET_CONTROLS: Final = ("forget_shadow", "forget_marks", "forget_withdrawn", "forget_kept",
                          "forget_add", "forget_handled")
"""The Controls of a scope that only a forget writes (``agent/admin.FORGET_CONTROLS``)."""
MAX_STARTUP_SCOPES: Final = 512
"""Scopes with saved Adds prepared when the service starts (`EarlyParts.list_saved`)."""
STARTUP_POLL_SECONDS: Final = 0.1
"""How often the start-up preparation checks whether it may submit its next scope."""
VECTOR_KEEP_MS: Final = 600_000
"""How long the vectors of an Add a forget dropped for its admission again are kept."""
CHECK_DELAY_MS: Final = 1_500
"""An Add of a user with a tombstone is checked only when it is still waiting this long after
it was saved (an earlier batch of the user's is still being read); one ordered sooner waits
for its review."""
RESTART_HOLD_MS: Final = SESSION_HOLD_MS
"""After the registry is bound (a start of the service), no check is sent for this long: the
session marks of the previous lifetime are gone, and the Adds it saved are past `MAX_AGE_MS`
when it ends."""
CLEARED_KEEP_MS: Final = 2 * 3_600_000
"""How long a cleared Add's part ids are kept, for its stored parts and the fuse."""
MAX_CLEARED: Final = 8_192
"""Cleared part ids kept in all."""
MAX_CLEARED_SCOPE: Final = 512
"""Cleared part ids kept per scope; also the fuse's lookups per Search."""
FUSE_MS: Final = 24 * 3_600_000
"""How long a scope (or, after `FUSE_STORE` scopes, the store) shows no early part once the
review withheld a part the check showed, as a restatement."""
FUSE_STORE: Final = 3
"""Scope fuses that fuse the whole store."""
FUSE_FILE: Final = "early-fuse.json"
"""The data folder's file of fuses: scope ids and expiry times only."""
CHECK_WORKERS: Final = 4
"""Threads that run checks (one scope's at a time each)."""
MAX_OUTSTANDING_CHECKS: Final = 256
"""Scopes whose check may wait in the queue; past it a check is not sent."""
CHECK_CALLS_PER_SCOPE_HOUR: Final = 240
"""Check calls one scope may make in any hour."""
CHECK_CALLS_PER_HOUR: Final = 2_400
"""Check calls the store may make in any hour."""
MAX_HELD_MARKS: Final = 32
"""Session marks kept per session."""
CHECK_CALLS_PER_ADD: Final = 7
"""The most calls one checked Add makes (two user messages)."""
_MARKING: Final = frozenset({"touch", "unsure", "untrusted", "invalid", "withheld", "bounds",
                             "order"})
"""Held kinds that mark the Add's session: it holds the session's other Adds."""
_PAUSING: Final = frozenset({"failed", "reserve"})
"""Held kinds that pause the scope's checks."""
_UNCHECKED: Final = frozenset({"failed", "reserve", "paused", "unsupported", "unreadable"})
"""Held kinds that record no verdict: the Add is checked again later."""


def early_search_enabled(environment: Mapping[str, str]) -> bool:
    """Whether ``QUOTEMEM_EARLY_SEARCH`` leaves early parts on (the default)."""
    value = environment.get(EARLY_SEARCH_ENV, "").strip().lower()
    return value not in {"0", "false", "no", "off"}


def asks_forget(messages: Sequence[InputMessageV1], rule: str | None) -> bool:
    """Whether a user message of ``messages`` asks to forget something, as the in-chat forget
    under ``rule`` reads it (``forget_requests``);
    with no rule given, a request either form of the finder reads counts."""
    if rule is None:
        return any(forget_requests(messages, complete=complete) for complete in (True, False))
    return bool(forget_requests(messages, complete=True))


@dataclass(frozen=True, slots=True)
class ForgetStamp:
    """A scope's forget state: its erase, consent and tombstone counters (-1 when absent),
    the version and time of each forget Control (`FORGET_CONTROLS`, -1 when absent) and its
    erasure gate's hold generation."""

    erase_epoch: int
    consent_epoch: int
    tombstone_seq: int
    controls: tuple[tuple[int, int], ...]
    holds: int


def forget_stamp(writer: Writer, scope_id: str) -> ForgetStamp:
    """Read one scope's `ForgetStamp`."""

    def counter(name: str) -> int:
        key = f"{name}:{scope_id}"
        return -1 if writer.get_control(key) is None else writer.get_counter(key)

    controls: list[tuple[int, int]] = []
    for name in FORGET_CONTROLS:
        row = writer.get_control(f"{name}:{scope_id}")
        controls.append((-1, -1) if row is None else (int(row["version"]), int(row["updated_at"])))
    return ForgetStamp(counter("erase_epoch"), counter("consent_epoch"), counter("tombstone_seq"),
                       tuple(controls), hold_generation(writer, scope_id))


@dataclass(frozen=True, slots=True)
class SavedAdd:
    """A saved Add as its preparation reads it.

    Attributes:
        request: The saved request (an ``AddRequestV1``).
        session_id: Its session.
        received_at: When it was received, on the Writer's clock.
        order: Its place in the scope's source order.
        asks_forget: Whether a user message of it asks to forget something.
        projected: Whether local screening blanked a known forgotten value.
    """

    request: Any
    session_id: str
    received_at: int
    order: tuple[object, ...]
    asks_forget: bool
    projected: bool = False


class EarlyPreparer(Protocol):
    """What the Add service gives the preparation (``ingestion/service.AddService``)."""

    def early_listed(self, scope_id: str, limit: int) -> list[str]:
        """The scope's saved, unordered Adds, at most ``limit``."""
        ...

    def early_saved(self, run_id: str) -> SavedAdd | None:
        """A saved Add, or None once it is ordered or gone."""
        ...

    def early_embedding(self) -> tuple[dict[str, Any], str] | None:
        """The store's embedding Control and its state token, or None."""
        ...

    def early_rows(
        self, saved: SavedAdd, prior: Sequence[PriorEvidenceSpan], embedding: dict[str, Any],
        token: str,
    ) -> list[EvidenceRowV1] | None:
        """The rows its ordering writes, or None when the secret check would refuse it."""
        ...

    def early_forgotten(self, scope_id: str, tombstone_seq: int) -> ForgottenSet | None:
        """The scope's forgotten statements for the check, or None when unreadable."""
        ...

    def early_context(self, saved: SavedAdd, *, now_ms: int) -> CheckContext:
        """The session's previous batch as the check reads it."""
        ...


@dataclass(frozen=True, slots=True)
class EarlyEntry:
    """The prepared rows of one saved Add.

    Attributes:
        rows: What its next ordering attempt writes.
        shown: The rows as a Search shows them (received at ``received_at``).
        stamp: The scope's forget state when it was prepared.
        admitted: The Add's admitted erase and consent epochs.
        token: The embedding state its vectors belong to.
    """

    rows: tuple[EvidenceRowV1, ...]
    shown: tuple[SourceRowV2, ...]
    stamp: ForgetStamp
    admitted: tuple[int, int]
    token: str


@dataclass(frozen=True, slots=True)
class AddVerdict:
    """The early check's verdict on one prepared Add.

    Attributes:
        kind: ``clear`` or the kind that holds it (``ingestion/early_check.AddKind``).
        key: A keyed digest of everything the check read; an equal key reuses the verdict.
        entry: The prepared entry it was given for; it counts only while it is the receipt's.
    """

    kind: AddKind
    key: str
    entry: EarlyEntry
    word_target: str = ""
    """Keyed target of a single message whose only marked term and sentence both matched."""


@dataclass(frozen=True, slots=True)
class _Cleared:
    scope_id: str
    session_id: str
    run_id: str
    tombstone_seq: int
    received_at: int
    keep_until: int


@dataclass(slots=True)
class _Receipt:
    run_id: str
    state: str = "noted"
    """``noted`` (not prepared), ``ready``, ``ordered`` or ``purged``."""
    saved: SavedAdd | None = None
    request: bool = False
    settled: bool = False
    """Whether its in-chat forget ran (a scan that ends after it sets no request)."""
    entry: EarlyEntry | None = None
    consumed: bool = False
    ordered_at: int = 0
    verdict: AddVerdict | None = None
    """The early check's verdict; it counts only for the entry it names."""


@dataclass(slots=True)
class _Scope:
    receipts: dict[str, _Receipt] = field(default_factory=dict[str, _Receipt])
    generation: int = 0
    listed: bool = False
    overflow: bool = False
    """The last listing found more saved Adds than `MAX_LISTED`: the next preparation lists
    the scope again."""
    deferred: bool = False
    """A bound left a saved Add unprepared: an ordering or a drop prepares it again."""
    suspended: dict[str, int] = field(default_factory=dict[str, int])
    """Each planned forget of the scope: until when it hides the scope's early parts."""
    paused: int = 0
    running: bool = False
    again: bool = False
    failures: int = 0
    """Refused preparations in a row."""
    failing_since: float = 0.0
    """When the first of them was refused (``time.monotonic``)."""
    relists: int = 0
    """Failed preparations in a row, each followed by a new listing."""
    provider: bool = False
    """Its preparation stopped at a failed embedding: it is prepared again only when asked
    (an Add, a storing or a drop, or an embedding that succeeds) after `provider_until`."""
    provider_failures: int = 0
    """Embeddings of its preparation that failed in a row."""
    provider_until: float = 0.0
    """Before this (``time.monotonic``) its preparation does not call the provider."""
    held_marks: dict[str, list[int]] = field(default_factory=dict[str, list[int]])
    """Per session, when its Adds held for what they say were received: each holds the
    session's other Adds received within `SESSION_HOLD_MS` of it."""
    checking: bool = False
    check_again: bool = False
    check_failures: int = 0
    """Checks of the scope that failed in a row."""
    check_until: float = 0.0
    """Before this (``time.monotonic``) the scope's checks send no call."""
    retries: dict[threading.Timer, float] = field(default_factory=dict[threading.Timer, float])
    """The scope's pending check timers and when each fires (``time.monotonic``): a new one
    starts only when none fires at or before it (`_check_later`)."""


_RETRY_SLACK: Final = 0.05
"""A pending check timer that fires at most this many seconds after a new one would serves
for it (`_check_later`)."""


class _ProviderWait(Exception):
    """A preparation's embedding failed (``called``) or waits out a pause: its scope stays
    unprepared, with no timer."""

    def __init__(self, *, called: bool) -> None:
        super().__init__("embedding unavailable")
        self.called = called


@dataclass(frozen=True, slots=True)
class EarlyView:
    """What one Search may show of a scope's early parts.

    Attributes:
        rows: The parts, oldest Add first.
        generation: The scope's `EarlyParts.generation` the view was read at.
    """

    rows: tuple[SourceRowV2, ...] = ()
    generation: int = 0

    @property
    def ids(self) -> tuple[str, ...]:
        """The parts' ids."""
        return tuple(row.object_id for row in self.rows)


class EarlyParts:
    """One store's early parts (module documentation).

    Every hook catches its own failure: it logs one content-free line, forgets the scope's
    receipts and has the scope listed again, so it shows nothing until then.

    Args:
        writer: The store's Writer.
        clock: The Writer's millisecond clock.
    """

    def __init__(self, writer: Writer, *, clock: Callable[[], int]) -> None:
        self._writer_ref = weakref.ref(writer)
        self._clock = clock
        self._lock = threading.Lock()
        self._scopes: dict[str, _Scope] = {}
        self._runs: dict[str, str] = {}
        self._vectors: dict[tuple[str, str, str, str], Future[Sequence[float]]] = {}
        self._kept_until: dict[tuple[str, str, str, str], int] = {}
        """Vectors of Adds a forget dropped for their admission again, and until when (the
        Writer's clock) they are kept without an Add that uses them."""
        self._preparer: EarlyPreparer | None = None
        self._clears_requests = True
        self._closed = False
        self._ticks = itertools.count(1)
        self._swept = 0
        self._provider_failures = 0
        """Failed source embeddings (preparation or ordering) that started after the store's
        previous pause ended, since the last success: the doublings of its pause."""
        self._provider_until = 0.0
        """Before this (``time.monotonic``) no preparation calls the provider."""
        self._pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="quotemem-early")
        self._check: EarlyCheck | None = None
        self._checks = ThreadPoolExecutor(CHECK_WORKERS, thread_name_prefix="quotemem-early-check")
        self._check_failures = 0
        """Failed checks in a row, one per outage and only from a scope other than the previous
        one counted: from two on, every scope pauses. A scope whose own checks keep failing
        pauses only itself."""
        self._check_failed_scope: str | None = None
        """The scope of the last failed check counted in `_check_failures`."""
        self._check_until = 0.0
        """Before this (``time.monotonic``) no check sends a call."""
        self._outstanding = 0
        self._cleared: OrderedDict[str, _Cleared] = OrderedDict()
        """The user part ids of cleared Adds (stored ones included), oldest first."""
        self._fused: dict[str, int] = {}
        """Fused scopes and until when (the Writer's clock)."""
        self._store_fused_until = 0
        self._fuse_path: Path | None = None
        self._restart_until = 0
        self._calls_scope: dict[str, deque[float]] = {}
        self._calls_store: deque[float] = deque()
        self._counters: Counter[str] = Counter()

    # Wiring ----------------------------------------------------------------------------
    def bind(self, preparer: EarlyPreparer, *, settles_requests: bool,
             check: EarlyCheck | None = None) -> None:
        """Give the preparation its Add service.

        Args:
            preparer: The served reception.
            settles_requests: Whether the service carries out in-chat forget requests and
                calls `settled` when one Add's did; otherwise ordering clears the request.
            check: The early check that may show a part of a user with a tombstone; None
                shows none of such a user's parts. Binding one reads the fuse file and starts
                the half hour in which no check is sent.
        """
        self._preparer = preparer
        self._clears_requests = not settles_requests
        self._check = check
        if check is not None:
            self._fuse_path = check.settings.fuse_path
            self._restart_until = self._clock() + RESTART_HOLD_MS
            self._read_fuses()

    def close(self) -> None:
        """Stop the workers and drop everything kept."""
        with self._lock:
            self._closed = True
            timers = [timer for state in self._scopes.values() for timer in state.retries]
            self._scopes.clear()
            self._runs.clear()
            self._vectors.clear()
            self._kept_until.clear()
            self._cleared.clear()
            self._calls_scope.clear()
            self._calls_store.clear()
            self._counters.clear()
            check = self._check
        for timer in timers:
            timer.cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)
        self._checks.shutdown(wait=False, cancel_futures=True)
        if check is not None:
            check.close()

    @property
    def parts(self) -> int:
        """How many early parts are kept (content-free)."""
        with self._lock:
            return sum(len(receipt.entry.rows) for state in self._scopes.values()
                       for receipt in state.receipts.values()
                       if receipt.entry is not None and receipt.state == "ready")

    # Hooks -----------------------------------------------------------------------------
    def noted(self, scope_id: str, run_id: str) -> None:
        """An Add of the scope was saved (before its 202): it blocks the scope until it is
        prepared. Only dictionaries are touched."""
        with self._guard("noted", scope_id):
            with self._lock:
                if self._closed:
                    return
                self._sweep()
                state = self._scope(scope_id)
                if run_id not in state.receipts:
                    state.receipts[run_id] = _Receipt(run_id)
                    self._runs[run_id] = scope_id

    def submit(self, scope_id: str) -> None:
        """Prepare the scope's saved Adds on a worker."""
        with self._guard("submit", scope_id):
            with self._lock:
                if self._closed or self._preparer is None:
                    return
                state = self._scope(scope_id)
                if state.running:
                    state.again = True
                    return
                state.running = True
            try:
                self._pool.submit(self._work, scope_id)
            except RuntimeError:
                with self._lock:
                    state.running = False

    def list_saved(self, scopes: Iterable[str]) -> int:
        """Prepare the scopes that have saved Adds when the service starts, a few at a time.

        A scope is submitted only while fewer than `WORKERS` scopes it submitted are still
        being prepared and the parts' vectors fill under half of `MAX_VECTORS` (so the vectors
        stay for the ordering of the same Adds), at most `MAX_STARTUP_SCOPES` in all; a scope
        past it is prepared by its next Add. Call it on a thread of its own: it waits.

        Returns:
            How many scopes it submitted before it ended or the registry closed.
        """
        submitted: list[str] = []
        for scope_id in itertools.islice(dict.fromkeys(scopes), MAX_STARTUP_SCOPES):
            while True:
                with self._lock:
                    if self._closed:
                        return len(submitted)
                    running = sum(1 for earlier in submitted
                                  if (state := self._scopes.get(earlier)) is not None
                                  and state.running)
                    ready = running < WORKERS and len(self._vectors) < MAX_VECTORS // 2
                if ready:
                    break
                time.sleep(STARTUP_POLL_SECONDS)
            self.submit(scope_id)
            submitted.append(scope_id)
        return len(submitted)

    def ordered(self, scope_id: str, run_id: str) -> None:
        """The Add was ordered (inside its publication, under the Writer mutex)."""
        with self._guard("ordered", scope_id):
            with self._lock:
                receipt = self._receipt(scope_id, run_id)
                if receipt is not None:
                    receipt.state = "ordered"
                    receipt.ordered_at = self._clock()
                    if not receipt.consumed:
                        # Ordering wrote rows of its own: the prepared ones were never stored.
                        receipt.entry = None
                    if self._clears_requests:
                        receipt.request = False
                    self._forget_vectors(scope_id, receipt)
                self._sweep()
                again = self._deferred()
            for deferred in again:
                self.submit(deferred)

    def dropped(self, run_id: str, *, readmitted: bool = False) -> None:
        """The saved Add was rejected or abandoned: it will never be ordered.

        Args:
            run_id: Its Run.
            readmitted: A forget dropped it and the service admits the same messages again
                (``erase_fenced``): its vectors are kept for `VECTOR_KEEP_MS`, so the new
                admission embeds nothing again.
        """
        scope_id = self._runs.get(run_id, "")
        with self._guard("dropped", scope_id):
            with self._lock:
                scope_id = self._runs.pop(run_id, "")
                state = self._scopes.get(scope_id)
                receipt = None if state is None else state.receipts.pop(run_id, None)
                if state is not None and receipt is not None:
                    self._bump(state)
                    if readmitted:
                        self._keep_vectors(scope_id, receipt)
                    else:
                        self._forget_vectors(scope_id, receipt)
                self._sweep()
                again = self._deferred()
            for deferred in again:
                self.submit(deferred)

    def settled(self, scope_id: str, run_id: str) -> None:
        """The in-chat forget of the Add's requests ran."""
        with self._guard("settled", scope_id):
            with self._lock:
                receipt = self._receipt(scope_id, run_id)
                if receipt is not None:
                    receipt.request, receipt.settled = False, True

    def purge(self, scope_id: str) -> None:
        """A forget of the scope erases: none of its present early parts is shown again. The
        vectors of their texts stay for their storing (they depend on the text only)."""
        with self._guard("purge", scope_id):
            with self._lock:
                self._purge(scope_id, keep_vectors=True)

    def suspend(self, scope_id: str, until_ms: int, plan: str = "") -> None:
        """A forget of the scope was planned: show none of its early parts until the plan is
        carried out (`lift`) or ``until_ms``, when it expires."""
        with self._guard("suspend", scope_id):
            with self._lock:
                state = self._scope(scope_id)
                state.suspended[plan] = max(state.suspended.get(plan, 0), until_ms)
                self._bump(state)

    def lift(self, scope_id: str, plan: str) -> None:
        """The planned forget ``plan`` was carried out: it hides the scope's early parts no
        more (its erasure purged the ones it could take, `purge`)."""
        with self._guard("lift", scope_id):
            with self._lock:
                state = self._scopes.get(scope_id)
                if state is not None:
                    state.suspended.pop(plan, None)

    @contextmanager
    def paused(self, scope_id: str) -> Iterator[None]:
        """Show none of the scope's early parts while the body runs (a user's deletion), and
        purge them at both ends."""
        with self._lock:
            state = self._scope(scope_id)
            state.paused += 1
            self._purge(scope_id)
        try:
            yield
        finally:
            with self._lock:
                state = self._scope(scope_id)
                state.paused = max(0, state.paused - 1)
                self._purge(scope_id)

    def attempt_failed(self, run_id: str) -> None:
        """An ordering attempt took the Add's rows and failed: prepare new ones (new ids)."""
        scope_id = self._runs.get(run_id, "")
        with self._guard("attempt_failed", scope_id):
            with self._lock:
                receipt = self._receipt(scope_id, run_id)
                if receipt is None or not receipt.consumed:
                    return
                receipt.state, receipt.entry, receipt.consumed = "noted", None, False
                self._bump(self._scopes[scope_id])
            self.submit(scope_id)

    def rows_for(self, run_id: str, token: str) -> tuple[EvidenceRowV1, ...] | None:
        """The prepared rows of an Add for its ordering, once; None when there are none.

        Call under the Run's executor lock, so that two attempts never take the same rows.
        """
        scope_id = self._runs.get(run_id, "")
        with self._guard("rows_for", scope_id):
            with self._lock:
                receipt = self._receipt(scope_id, run_id)
                entry = None if receipt is None else receipt.entry
                if (receipt is None or entry is None or receipt.state != "ready"
                        or receipt.consumed or entry.token != token):
                    return None
                receipt.consumed = True
                return entry.rows
        return None

    def generation(self, scope_id: str) -> int:
        """A count that changes whenever an early part of the scope stops being shown (other
        than by its ordering): a delivery compares it with the one its view was read at."""
        with self._lock:
            state = self._scopes.get(scope_id)
            return 0 if state is None else state.generation

    def vectors(
        self, scope_id: str, token: str, model: str, texts: Sequence[str],
        embed: Callable[[list[str]], Mapping[str, Sequence[float]]], *, preparing: bool = False,
    ) -> dict[str, Sequence[float]]:
        """Each text's vector, embedded once for the preparation and the ordering of an Add.

        The first caller of a text embeds it; a concurrent caller waits for that result,
        and a failed embedding is not kept, so a waiting ordering embeds it itself. Each
        failure pauses the preparations (`PROVIDER_PAUSE_SECONDS`), and each success ends the
        store's pause. A preparation (``preparing``) calls the provider neither during a pause
        nor for a text whose concurrent embedding failed: it raises `_ProviderWait`, and its
        scope waits to be asked again (`_work`).
        """
        mine: list[str] = []
        waits: dict[str, Future[Sequence[float]]] = {}
        with self._lock:
            unique = list(dict.fromkeys(texts))
            if preparing and any((scope_id, token, model, text) not in self._vectors
                                 for text in unique) and not self._may_call(scope_id):
                raise _ProviderWait(called=False)
            for text in unique:
                key = (scope_id, token, model, text)
                kept = self._vectors.get(key)
                if kept is None:
                    while len(self._vectors) >= MAX_VECTORS:
                        oldest = next(iter(self._vectors))
                        del self._vectors[oldest]
                        self._kept_until.pop(oldest, None)
                    kept = self._vectors[key] = Future()
                    mine.append(text)
                else:
                    # An Add uses it again: it is kept for that Add from now on.
                    self._kept_until.pop(key, None)
                waits[text] = kept
        if mine:
            started = time.monotonic()
            try:
                made = embed(mine)
            except BaseException as error:
                with self._lock:
                    for text in mine:
                        key = (scope_id, token, model, text)
                        if self._vectors.get(key) is waits[text]:
                            del self._vectors[key]
                    if isinstance(error, Exception):
                        self._provider_failed(started)
                for text in mine:
                    waits[text].set_exception(error)
                if preparing and isinstance(error, Exception):
                    raise _ProviderWait(called=True) from error
                raise
            for text in mine:
                waits[text].set_result(made[text])
            for again in self._provider_ok():
                self.submit(again)
        found: dict[str, Sequence[float]] = {}
        missing: list[str] = []
        for text, future in waits.items():
            try:
                found[text] = future.result(timeout=VECTOR_WAIT_SECONDS)
            except (FutureTimeout, Exception):  # noqa: BLE001 - embed it here instead
                missing.append(text)
        if missing:
            if preparing:
                # The ordering's embedding of it failed: the provider is not called again.
                raise _ProviderWait(called=False)
            found.update(embed(missing))
        return found

    # Search ----------------------------------------------------------------------------
    def shown_texts(self, scope_id: str) -> list[tuple[str, str]]:
        """(part id, text) of every part the scope's prepared Adds would show a Search, read
        under the registry's lock whatever the fences say (the forget path's check of what
        early Search may still show)."""
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None:
                return []
            return [(row.object_id, row.text) for receipt in state.receipts.values()
                    if receipt.entry is not None for row in receipt.entry.shown]

    def readable(
        self, scope_id: str, *, fence: ScopeFence, stamp: Callable[[], ForgetStamp], token: str,
        now_ms: int, stored: Callable[[str], bool],
        restated: Callable[[str], bool] | None = None,
    ) -> EarlyView:
        """The scope's early parts a Search may show now; empty unless every fence holds.

        Args:
            scope_id: The Search's scope.
            fence: The scope's fence at the Search's pin.
            stamp: Reads the scope's forget state now (`forget_stamp`); called only for a
                scope with saved Adds, outside the registry's lock.
            token: The pin's embedding state token.
            now_ms: The Search's time on the Writer's clock.
            stored: Whether the pin's read view holds a part id.
            restated: Whether the review withheld a stored part as a restatement of what was
                forgotten; a part the check showed for which it holds fuses the scope.
        """
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None or not state.receipts:
                return EarlyView(generation=0 if state is None else state.generation)
        writer = self._writer_ref()
        gate = None if writer is None else known_gate(writer)
        if gate is not None and (gate.busy(scope_id) or gate.withheld(scope_id)):
            return EarlyView(generation=self.generation(scope_id))
        if (fence.tomb or fence.active_erasure or fence.maintenance or fence.quarantined
                or fence.visibility_barrier):
            return EarlyView(generation=self.generation(scope_id))
        current = stamp()
        fenced = current.tombstone_seq > 0
        if fenced and restated is not None:
            self.missed(scope_id, current.tombstone_seq, restated, now_ms)
        view, stale = self._read(scope_id, fence, current, token, now_ms, stored, fenced=fenced)
        if stale:
            # Parts prepared before the scope's last forget are prepared again under it.
            self.submit(scope_id)
        if fenced:
            with self._lock:
                checkable = self._checkable(scope_id, now_ms)
            if not checkable:
                # A forget wrote a tombstone and no check may show its parts: they are shown
                # only once stored and reviewed.
                return EarlyView(generation=view.generation)
        return view

    def _read(
        self, scope_id: str, fence: ScopeFence, current: ForgetStamp, token: str, now_ms: int,
        stored: Callable[[str], bool], *, fenced: bool = False,
    ) -> tuple[EarlyView, bool]:
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None:
                return EarlyView(), False
            self._sweep()
            stale = False
            for receipt in state.receipts.values():
                entry = receipt.entry
                if entry is None or (entry.stamp == current and entry.admitted == (
                        fence.erase_epoch, fence.consent_epoch)):
                    continue
                # A forget happened since it was prepared: it is never shown as it was.
                receipt.entry, receipt.consumed = None, False
                if receipt.state == "ready":
                    receipt.state = "noted"
                # Its vectors stay: they depend on the text only, so it is not embedded again.
                self._bump(state)
                stale = True
            return self._view(state, token, now_ms, stored, fenced=fenced), stale

    def _view(self, state: _Scope, token: str, now_ms: int,
              stored: Callable[[str], bool], *, fenced: bool = False) -> EarlyView:
        """The scope's view under the lock, its entries' stamps already checked; for a scope
        with a tombstone (``fenced``), only the user parts of Adds the check cleared."""
        empty = EarlyView(generation=state.generation)
        # Completeness is read from the receipts held now, so a scope that was past a bound
        # shows its parts again once its Adds are ordered down to it.
        if not state.receipts or not state.listed or state.overflow or state.paused or any(
                now_ms < until for until in state.suspended.values()) or (
                len(self._unordered(state)) > MAX_RECEIPTS):
            return empty
        shown: list[tuple[tuple[object, ...], tuple[SourceRowV2, ...]]] = []
        count = 0
        for receipt in state.receipts.values():
            if receipt.request:
                # A forget request whose in-chat forget has not run, however old.
                return empty
            entry = receipt.entry
            if receipt.state == "ordered":
                if entry is None or entry.token != token:
                    continue
            elif receipt.state != "ready" or entry is None or entry.token != token:
                return empty
            else:
                count += len(entry.shown)
            assert receipt.saved is not None
            if now_ms - receipt.saved.received_at > MAX_AGE_MS:
                continue
            if fenced and not self._cleared_for(state, receipt, now_ms):
                continue
            rows = tuple(row for row in entry.shown if not stored(row.object_id) and (
                not fenced or row.role == "user"))
            if rows:
                shown.append((receipt.saved.order, rows))
        if count > MAX_SCOPE_PARTS:
            return empty
        shown.sort(key=lambda item: item[0])
        return EarlyView(tuple(row for _, rows in shown for row in rows), state.generation)

    # Preparation -----------------------------------------------------------------------
    def _work(self, scope_id: str) -> None:
        while True:
            retry: float | None = None
            try:
                self._refresh(scope_id)
            except _ProviderWait as wait:
                # No timer: an Add, a storing, a drop or a successful embedding asks again.
                self._provider_wait(scope_id, called=wait.called)
            except QuoteMemError as error:
                # A store read that met another write: the scope keeps its receipts (and shows
                # nothing meanwhile), and its preparation runs again shortly.
                retry = self._refused(scope_id, error)
            except Exception as error:  # noqa: BLE001 - the scope shows nothing until relisted
                self._failed("prepare", scope_id, error)
            else:
                with self._lock:
                    state = self._scopes.get(scope_id)
                    if state is not None:
                        state.failures = state.relists = state.provider_failures = 0
                        state.provider = False
            with self._lock:
                state = self._scopes.get(scope_id)
                if state is None:
                    return
                if state.again and not self._closed:
                    state.again = False
                    continue
                state.running = False
            if retry is not None:
                self._later(retry, scope_id)
            return

    def _refused(self, scope_id: str, error: QuoteMemError) -> float | None:
        """The pause before a refused preparation runs again, or None once the scope was
        refused for `RETRY_LIMIT_SECONDS` and is listed again instead (`_failed`), or while it
        waits for the embedding provider (no timer: it waits for an Add, a storing, a drop or
        a successful embedding)."""
        _LOG.info("early_parts: prepare refused: %s", error.code)
        now = time.monotonic()
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None or state.provider:
                return None
            if not state.failures:
                state.failing_since = now
            state.failures += 1
            failures, since = state.failures, state.failing_since
        if now - since < RETRY_LIMIT_SECONDS:
            return min(RETRY_SECONDS * 2 ** min(failures - 1, 16), RETRY_MAX_SECONDS)
        self._failed("prepare", scope_id, error)
        return None

    def _provider_wait(self, scope_id: str, *, called: bool) -> None:
        """The scope's preparation stopped at the embedding: it keeps its receipts, shows
        nothing, and is prepared again only when asked after its pause (`_may_call`)."""
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None:
                return
            state.provider = True
            if called:
                _LOG.info("early_parts: prepare waits for the embedding provider")
                state.provider_failures += 1
                state.provider_until = time.monotonic() + _pause(state.provider_failures)

    def _later(self, seconds: float, scope_id: str) -> None:
        """Prepare the scope again after ``seconds``, on a worker."""
        timer = threading.Timer(seconds, self.submit, (scope_id,))
        timer.daemon = True
        timer.start()

    def _refresh(self, scope_id: str) -> None:
        preparer = self._preparer
        writer = self._writer_ref()
        if preparer is None or writer is None:
            return
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None or self._closed:
                return
            listed = state.listed and not state.overflow
        if not listed:
            ids = preparer.early_listed(scope_id, MAX_LISTED + 1)
            with self._lock:
                for run_id in ids[:MAX_LISTED]:
                    if run_id not in state.receipts:
                        state.receipts[run_id] = _Receipt(run_id)
                        self._runs[run_id] = scope_id
                state.overflow = len(ids) > MAX_LISTED
                state.listed = True
        with self._lock:
            state.deferred = False
            if state.overflow or len(self._unordered(state)) > MAX_RECEIPTS:
                # Past a bound: nothing is read until its Adds are ordered down to it, and
                # each ordering or drop prepares it again.
                state.deferred = True
                return
            unscanned = [receipt for receipt in state.receipts.values()
                         if receipt.saved is None and receipt.state == "noted"]
        for receipt in unscanned:
            saved = preparer.early_saved(receipt.run_id)
            with self._lock:
                if state.receipts.get(receipt.run_id) is not receipt:
                    continue
                if saved is None:
                    if receipt.state == "noted":
                        # Ordered or gone meanwhile: nothing of it to show or wait for.
                        del state.receipts[receipt.run_id]
                        self._runs.pop(receipt.run_id, None)
                    continue
                receipt.saved = saved
                # A request whose in-chat forget already ran, or that an ordering cleared,
                # blocks nothing.
                if saved.asks_forget and not receipt.settled and not (
                        self._clears_requests and receipt.state == "ordered"):
                    receipt.request = True
                    self._bump(state)
        with self._lock:
            pending = sorted((receipt for receipt in state.receipts.values()
                              if receipt.saved is not None and receipt.state != "ordered"),
                             key=lambda receipt: receipt.saved.order if receipt.saved else ())
        blocked: set[str] = set()
        chain: dict[str, list[PriorEvidenceSpan]] = {}
        for receipt in pending:
            saved = receipt.saved
            assert saved is not None
            session = saved.session_id
            if session in blocked:
                continue
            if receipt.state == "purged":
                # Its rows are gone: a later Add of its session has no complete chain.
                blocked.add(session)
                continue
            if receipt.state == "ready" and receipt.entry is not None:
                chain.setdefault(session, []).extend(_spans(receipt.entry.rows))
                continue
            entry = self._prepare(writer, preparer, scope_id, receipt, chain.get(session, []))
            with self._lock:
                if entry is None or state.receipts.get(receipt.run_id) is not receipt or (
                        receipt.state != "noted"):
                    blocked.add(session)
                    continue
                if self._parts(state) + len(entry.rows) > MAX_SCOPE_PARTS or (
                        self._total() + len(entry.rows) > MAX_PARTS):
                    # Left unprepared, so the scope shows nothing until an ordering or a
                    # drop makes room.
                    state.deferred = True
                    blocked.add(session)
                    continue
                receipt.entry, receipt.state = entry, "ready"
            chain.setdefault(session, []).extend(_spans(entry.rows))
        self._schedule_checks(scope_id)

    def _prepare(
        self, writer: Writer, preparer: EarlyPreparer, scope_id: str, receipt: _Receipt,
        prior: Sequence[PriorEvidenceSpan],
    ) -> EarlyEntry | None:
        saved = receipt.saved
        assert saved is not None
        with writer.mutex:
            run = writer.get_row("run", receipt.run_id)
            if run is None or run["status"] != "queued" or run["input_ref"] is not None:
                return None
            admitted = (int(run["admitted_erase_epoch"]), int(run["admitted_consent_epoch"]))
            if admitted != (writer.get_counter(f"erase_epoch:{scope_id}"),
                            writer.get_counter(f"consent_epoch:{scope_id}")):
                return None
            stamp = forget_stamp(writer, scope_id)
            embedding = preparer.early_embedding()
        gate = known_gate(writer)
        if embedding is None or gate is not None and (
                gate.busy(scope_id) or gate.withheld(scope_id)):
            return None
        control, token = embedding
        rows = preparer.early_rows(saved, prior, control, token)
        if rows is None:
            return None
        with writer.mutex:
            run = writer.get_row("run", receipt.run_id)
            current = preparer.early_embedding()
            if run is None or run["status"] != "queued" or run["input_ref"] is not None or (
                    current is None or forget_stamp(writer, scope_id) != stamp
                    or current[1] != token):
                return None
        shown = tuple(SourceRowV2.from_evidence({
            **row.model_dump(mode="json"), "ingested_at": saved.received_at,
        }) for row in rows)
        return EarlyEntry(tuple(rows), shown, stamp, admitted, token)

    # The early check -------------------------------------------------------------------
    def cleared(self, scope_id: str, tombstone_seq: int) -> frozenset[str]:
        """The user part ids of the scope's Adds the check cleared under ``tombstone_seq``,
        stored ones included: what a Search may show of them before their review. Empty
        without a check, for a fused scope or store, and for an Add a session mark covers."""
        now = self._clock()
        with self._lock:
            state = self._scopes.get(scope_id)
            if self._check is None or self._is_fused(scope_id, now):
                return frozenset()
            return frozenset(
                part_id for part_id, entry in self._cleared.items()
                if entry.scope_id == scope_id and entry.tombstone_seq == tombstone_seq
                and now < entry.keep_until and not (
                    state is not None and _marked(state, entry.session_id, entry.received_at)))

    def word_match(self, row: EvidenceRowV1, target: str) -> bool:
        """Confirm both early readers matched this Add's only message and target."""
        with self._lock:
            state = self._scopes.get(row.scope_id)
            if not state or not target:
                return False
            now = self._clock()
            for receipt in state.receipts.values():
                verdict = _current(receipt)
                if (not verdict or verdict.word_target != target or len(verdict.entry.rows) != 1
                        or not receipt.consumed or receipt.state != "ordered"
                        or now - receipt.ordered_at > ORDERED_KEEP_MS):
                    continue
                part, = verdict.entry.rows
                if (part.object_id == row.object_id and part.content_hash == row.content_hash
                        and part.session_id == row.session_id
                        and part.request_id == row.request_id):
                    return True
            return False

    def check_status(self) -> dict[str, object]:
        """The early check's counts and pauses for ``/agent/status`` (content-free)."""
        now = self._clock()
        with self._lock:
            return {
                "bound": self._check is not None,
                "restart_hold_until_ms": self._restart_until if self._check is not None
                and now < self._restart_until else None,
                "paused_seconds": max(0.0, round(self._check_until - time.monotonic(), 1)),
                "fused_scopes": sum(1 for until in self._fused.values() if now < until),
                "store_fused": now < self._store_fused_until,
                **{name: self._counters[name] for name in (
                    "checks", "calls", "clear", "touch", "unsure", "failed", "untrusted",
                    "invalid", "held_without_call", "misses")},
            }

    def _checkable(self, scope_id: str, now: int) -> bool:
        """Whether a check may show (and send a call for) the scope's parts: a check is
        bound, the restart hold is over, and neither the scope nor the store is fused."""
        return self._check is not None and now >= self._restart_until and not self._is_fused(
            scope_id, now)

    def _is_fused(self, scope_id: str, now: int) -> bool:
        return now < self._store_fused_until or now < self._fused.get(scope_id, 0)

    def _cleared_for(self, state: _Scope, receipt: _Receipt, now: int) -> bool:
        """Whether a receipt of a scope with a tombstone may be shown (under the lock): the
        check cleared its current entry, no session mark covers it, and every earlier
        unordered Add of its session is shown or older than `MAX_AGE_MS`."""
        saved = receipt.saved
        if not _clear(receipt) or saved is None or _marked(
                state, saved.session_id, saved.received_at):
            return False
        for earlier in state.receipts.values():
            other = earlier.saved
            if earlier is receipt or other is None or earlier.state == "ordered" or (
                    other.session_id != saved.session_id or other.order >= saved.order):
                continue
            if now - other.received_at > MAX_AGE_MS:
                continue
            if not _clear(earlier) or _marked(state, other.session_id, other.received_at):
                return False
        return True

    def _schedule_checks(self, scope_id: str, *, read_at: int | None = None) -> None:
        """Submit the scope's check when an Add of it is due (`CHECK_DELAY_MS` after it was
        saved), and once more just after the first due time of an Add not due yet (the end of
        `_refresh`, and of each check). After a check (``read_at``: the clock when its last
        pass began), only an Add that fell due after that is submitted: one the check read
        and held stays held until something changes, and one that fell due while the check
        ran is checked now (no timer of its own waits for it)."""
        due, later = False, None
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None or self._check is None or self._closed:
                return
            now = self._clock()
            if not self._checkable(scope_id, now):
                return
            for receipt in state.receipts.values():
                entry, saved = receipt.entry, receipt.saved
                if receipt.state != "ready" or entry is None or saved is None or (
                        entry.stamp.tombstone_seq <= 0 or _current(receipt) is not None
                        or now - saved.received_at > MAX_AGE_MS):
                    continue
                wait = saved.received_at + CHECK_DELAY_MS - now
                if wait <= 0:
                    due = due or read_at is None or saved.received_at + CHECK_DELAY_MS > read_at
                else:
                    later = wait if later is None else min(later, wait)
        if due:
            self._submit_check(scope_id)
        if later is not None:
            self._check_later(later / 1000 + 0.05, scope_id)

    def _check_later(self, seconds: float, scope_id: str) -> None:
        """Submit the scope's check after ``seconds``, unless a pending timer of the scope
        fires by then (within `_RETRY_SLACK`): the checks of a paused scope's sessions share
        one timer, and `close` cancels the pending ones."""
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None or self._closed:
                return
            due = time.monotonic() + seconds
            if any(at <= due + _RETRY_SLACK for at in state.retries.values()):
                return

            def fire() -> None:
                with self._lock:
                    state.retries.pop(timer, None)
                self._submit_check(scope_id)

            timer = threading.Timer(seconds, fire)
            timer.daemon = True
            state.retries[timer] = due
            timer.start()

    def _submit_check(self, scope_id: str) -> None:
        """Run the scope's check on a check worker (one job per scope at a time)."""
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None or self._check is None or self._closed:
                return
            if state.checking:
                state.check_again = True
                return
            if self._outstanding >= MAX_OUTSTANDING_CHECKS:
                self._counters["held_without_call"] += 1
                return
            state.checking = True
            self._outstanding += 1
        try:
            self._checks.submit(self._check_job, scope_id)
        except RuntimeError:
            with self._lock:
                state.checking = False
                self._outstanding -= 1

    def _check_job(self, scope_id: str) -> None:
        try:
            while True:
                read_at = self._clock()
                try:
                    self._check_once(scope_id)
                except Exception as error:  # noqa: BLE001 - the scope's Adds stay held
                    _LOG.warning("early_parts: check failed: %s %s", type(error).__name__,
                                 getattr(error, "code", ""))
                with self._lock:
                    state = self._scopes.get(scope_id)
                    if state is None:
                        return
                    if state.check_again and not self._closed:
                        state.check_again = False
                        continue
                    state.checking = False
                break
        finally:
            with self._lock:
                self._outstanding -= 1
        # An Add that fell due while the check ran is checked now; one saved during it that is
        # not due yet gets its own timer.
        self._schedule_checks(scope_id, read_at=read_at)

    def _check_once(self, scope_id: str) -> None:
        """Check the scope's due Adds, session by session in source order, and record each
        session's verdicts once it is checked, while each receipt and entry are still the
        ones it read and no forget happened since."""
        check, preparer, writer = self._check, self._preparer, self._writer_ref()
        if check is None or preparer is None or writer is None:
            return
        with self._lock:
            state = self._scopes.get(scope_id)
            now = self._clock()
            if state is None or self._closed or not self._checkable(scope_id, now):
                return
            unordered = sorted((receipt for receipt in state.receipts.values()
                                if receipt.state != "ordered" and receipt.saved is not None),
                               key=_order)
            due = [receipt for receipt in unordered if _due(receipt, now)]
            if not due:
                return
            first = due[0].entry
            assert first is not None
            stamp = first.stamp
            due = [receipt for receipt in due if receipt.entry is not None
                   and receipt.entry.stamp == stamp]
            sessions = {receipt.saved.session_id for receipt in due if receipt.saved}
            groups = {session: [(receipt, receipt.entry, receipt.verdict)
                                for receipt in unordered if receipt.saved is not None
                                and receipt.saved.session_id == session]
                      for session in sessions}
            marks = {session: list(state.held_marks.get(session, ())) for session in sessions}
        forgotten = _Forgotten(preparer, scope_id, stamp.tombstone_seq)
        wanted = {receipt.run_id for receipt in due}
        for session in sorted(sessions, key=lambda name: min(
                _order(receipt) for receipt, _, _ in groups[name])):
            verdicts = self._check_session(
                check, preparer, scope_id, groups[session], marks[session], wanted,
                forgotten, now)
            with writer.mutex:
                moved = forget_stamp(writer, scope_id) != stamp
            if moved:
                # A forget meanwhile: the receipts are prepared again under it and checked
                # anew.
                return
            # Each session's verdicts are kept as soon as they are known.
            self._record(scope_id, verdicts)

    def _check_session(
        self, check: EarlyCheck, preparer: EarlyPreparer, scope_id: str,
        group: list[tuple[_Receipt, EarlyEntry | None, AddVerdict | None]], marks: list[int],
        wanted: set[str], forgotten: _Forgotten, now: int,
    ) -> list[tuple[_Receipt, AddVerdict]]:
        """The verdicts of one session's due Adds, in source order (outside the lock).

        An Add waits, with no verdict, while an earlier unordered Add of its session younger
        than `MAX_AGE_MS` is not cleared; a session mark (an Add held for what it says
        within `SESSION_HOLD_MS`) holds it; an Add of the session that arrived after one
        later in source order holds the whole session (``order``)."""
        verdicts: list[tuple[_Receipt, AddVerdict]] = []
        first = group[0][0].saved
        assert first is not None
        context: CheckContext | None = None
        received = sorted(group, key=lambda item: (cast(SavedAdd, item[0].saved).received_at,
                                                    item[0].run_id))
        late = [item[0].run_id for item in group] != [item[0].run_id for item in received]
        shown: list[bool] = []
        """Per Add of ``group`` so far, whether it is cleared (for the session's later Adds)."""
        cleared: list[tuple[str, str]] = []
        """The messages of the session's cleared earlier unordered Adds, in order."""
        for position, (receipt, entry, previous) in enumerate(group):
            saved = receipt.saved
            assert saved is not None
            if receipt.run_id not in wanted or entry is None:
                shown.append(previous is not None and previous.kind == "clear" and (
                    previous.entry is entry) and not _covered(marks, saved.received_at))
                if shown[-1]:
                    cleared.extend(_messages(saved))
                continue
            earlier_held = any(
                not shown[index] and now - cast(SavedAdd, other.saved).received_at <= MAX_AGE_MS
                for index, (other, _, _) in enumerate(group[:position]))
            kind: AddKind | None
            key = word_target = ""
            statements = None if _covered(marks, saved.received_at) or late else forgotten.get()
            if _covered(marks, saved.received_at):
                kind = "session"
            elif late:
                kind = "order"
            elif statements is None:
                kind = "unreadable"
            elif statements.over:
                kind = "bounds"
            elif earlier_held:
                # An earlier Add of the session is not cleared: this one waits for it.
                kind = None
            else:
                if context is None:
                    context = preparer.early_context(first, now_ms=now)
                kind, key, word_target = self._judge_one(
                    check, scope_id, receipt, saved, statements, context, cleared, previous)
            shown.append(kind == "clear")
            if kind == "clear":
                cleared.extend(_messages(saved))
            if kind in _UNCHECKED:
                # No verdict: the Add stays due, waits unchecked and holds the session's
                # later Adds until it is checked or stored.
                with self._lock:
                    self._counters["failed" if kind in _PAUSING else "held_without_call"] += 1
            elif kind is not None:
                verdicts.append((receipt, AddVerdict(kind, key, entry, word_target)))
                if kind in _MARKING:
                    marks.append(saved.received_at)
        return verdicts

    def _judge_one(
        self, check: EarlyCheck, scope_id: str, receipt: _Receipt, saved: SavedAdd,
        forgotten: ForgottenSet, context: CheckContext, cleared: list[tuple[str, str]],
        previous: AddVerdict | None,
    ) -> tuple[AddKind, str, str]:
        """One Add's kind and key: a hold without a call, the verdict of an earlier
        preparation of it with the same key (no call), or a check."""
        if context.order:
            return "order", "", ""
        if context.over or context.participant:
            return "bounds", "", ""
        # A masked continuation can answer a question in a previously
        # cleared turn. The provider cannot judge that link after blanking.
        # Keep the session held until the local review reads both turns.
        if context.withheld_recent or (saved.projected and (cleared or context.messages)):
            return "withheld", "", ""
        settings = check.settings
        messages = _messages(saved)
        prepared = check_input(
            receipt.run_id, forgotten.statements, messages, (*context.messages, *cleared),
            participant=any(message.source_participant is not None
                            for message in getattr(saved.request, "messages", ())),
            scrub=settings.scrub, pii=settings.pii)
        if isinstance(prepared, str):
            return prepared, "", ""
        key = check.bind("early-check-verdict", {
            "tombstone_seq": forgotten.tombstone_seq, "forgotten": forgotten.digest,
            "context": context.key, "cleared": [list(item) for item in cleared],
            "messages": [list(item) for item in messages], "terms": list(prepared.terms),
            "prompts": ["early-check-v2", "early-word-check-v1"], "model": check.model,
            "votes": 3,
        })
        if previous is not None and previous.key == key:
            return previous.kind, key, previous.word_target
        if settings.thinking_refused():
            return "unsupported", key, ""
        wait = self._check_wait(scope_id)
        if wait > 0:
            # Checked again as soon as the pause ends or the hourly windows have room.
            self._check_later(wait + 0.05, scope_id)
            return "paused", key, ""
        outcome = check.judge(prepared)
        self._spent(scope_id, outcome.calls, outcome.kind)
        target = ""
        if (len(prepared.statements) == len(prepared.terms) == len(messages) == 1
                and outcome.steps == ((("sentence", "touch"), ("word", "touch")),)):
            target = forgotten.digest
        return outcome.kind, key, target

    def _check_wait(self, scope_id: str) -> float:
        """The seconds before a check of the scope may send its calls: 0 when it may now (no
        pause of the scope's or the store's, and room in both hourly call windows for a
        whole check), else until the later pause ends or enough calls leave the windows."""
        with self._lock:
            now = time.monotonic()
            state = self._scopes.get(scope_id)
            paused = max(self._check_until, state.check_until if state is not None else 0.0)
            if now < paused:
                self._counters["held_without_call"] += 1
                return paused - now
            scope = self._calls_scope.setdefault(scope_id, deque())
            wait = 0.0
            for window, cap in ((scope, CHECK_CALLS_PER_SCOPE_HOUR),
                                (self._calls_store, CHECK_CALLS_PER_HOUR)):
                while window and now - window[0] > 3_600:
                    window.popleft()
                over = len(window) + CHECK_CALLS_PER_ADD - cap
                if over > 0:
                    leaves = window[over - 1] if over <= len(window) else now
                    wait = max(wait, leaves + 3_600 - now, 0.001)
            if wait > 0:
                self._counters["held_without_call"] += 1
            return wait

    def _spent(self, scope_id: str, calls: int, kind: AddKind) -> None:
        """Count a check's calls in the windows, and pause the scope after a failed one."""
        failed = kind in _PAUSING
        with self._lock:
            now = time.monotonic()
            scope = self._calls_scope.setdefault(scope_id, deque())
            scope.extend([now] * calls)
            self._calls_store.extend([now] * calls)
            self._counters["checks"] += 1
            self._counters["calls"] += calls
            state = self._scopes.get(scope_id)
            if not failed:
                if state is not None:
                    state.check_failures = 0
                self._check_failures = 0
                self._check_failed_scope = None
                return
            if state is not None:
                state.check_failures += 1
                state.check_until = now + _pause(state.check_failures)
            if now >= self._check_until and scope_id != self._check_failed_scope:
                # One step per outage (a failure during the store's pause adds none), and only
                # from another scope: a batch that fails again and again pauses its own scope.
                self._check_failures += 1
                self._check_failed_scope = scope_id
            if self._check_failures >= 2:
                # Failures of two scopes' checks in a row: the provider is out for every scope.
                self._check_until = max(self._check_until,
                                        now + _pause(self._check_failures - 1))
            wait = max(state.check_until if state is not None else 0.0, self._check_until) - now
        self._check_later(max(wait, 0.0) + 0.05, scope_id)

    def _record(self, scope_id: str, verdicts: Sequence[tuple[_Receipt, AddVerdict]]) -> None:
        """Keep each verdict whose receipt still holds the entry it judged (ready, or ordered
        with its prepared rows), and the marks and cleared parts it makes (under the lock)."""
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None or self._closed:
                return
            for receipt, verdict in verdicts:
                saved = receipt.saved
                if saved is None or state.receipts.get(receipt.run_id) is not receipt or (
                        receipt.entry is not verdict.entry) or not (
                        receipt.state == "ready"
                        or (receipt.state == "ordered" and receipt.consumed)):
                    continue
                receipt.verdict = verdict
                self._counters[verdict.kind if verdict.kind in (
                    "clear", "touch", "unsure", "untrusted", "invalid")
                    else "held_without_call"] += 1
                if verdict.kind in _MARKING:
                    self._mark(scope_id, state, saved.session_id, saved.received_at)
                elif verdict.kind == "clear":
                    for row in verdict.entry.rows:
                        if row.role == "user":
                            self._clear_part(row.object_id, _Cleared(
                                scope_id, saved.session_id, receipt.run_id,
                                verdict.entry.stamp.tombstone_seq, saved.received_at,
                                saved.received_at + CLEARED_KEEP_MS))

    def _mark(self, scope_id: str, state: _Scope, session: str, received_at: int) -> None:
        """Hold the session's other Adds within `SESSION_HOLD_MS` of ``received_at``, before
        and after; their stored parts lose their clearance (under the lock)."""
        marks = state.held_marks.setdefault(session, [])
        marks.append(received_at)
        del marks[:-MAX_HELD_MARKS]
        for part_id, entry in list(self._cleared.items()):
            if entry.scope_id == scope_id and entry.session_id == session and abs(
                    entry.received_at - received_at) <= SESSION_HOLD_MS:
                del self._cleared[part_id]
        self._bump(state)

    def _clear_part(self, part_id: str, entry: _Cleared) -> None:
        self._cleared.pop(part_id, None)
        self._cleared[part_id] = entry
        while len(self._cleared) > MAX_CLEARED:
            self._cleared.popitem(last=False)
        mine = [key for key, kept in self._cleared.items() if kept.scope_id == entry.scope_id]
        for key in mine[:max(0, len(mine) - MAX_CLEARED_SCOPE)]:
            del self._cleared[key]

    def missed(self, scope_id: str, tombstone_seq: int, restated: Callable[[str], bool],
               now: int) -> None:
        """Fuse the scope when the review withheld a part the check cleared, as a
        restatement (at most `MAX_CLEARED_SCOPE` lookups; a part cleared under a lower
        tombstone counter goes without one). A Search of a scope with a tombstone calls it
        (``api/bench_search.py``), whether or not the scope still has saved Adds."""
        with self._lock:
            entries = [(part_id, entry) for part_id, entry in self._cleared.items()
                       if entry.scope_id == scope_id][:MAX_CLEARED_SCOPE]
            for part_id, entry in entries:
                if entry.tombstone_seq < tombstone_seq:
                    del self._cleared[part_id]
        for part_id, entry in entries:
            if entry.tombstone_seq == tombstone_seq and restated(part_id):
                self._fuse(scope_id, now)
                return

    def _fuse(self, scope_id: str, now: int) -> None:
        """No early part of the scope for `FUSE_MS`; after `FUSE_STORE` scopes, none of the
        store; kept in the fuse file."""
        with self._lock:
            self._counters["misses"] += 1
            self._fused[scope_id] = now + FUSE_MS
            if sum(1 for until in self._fused.values() if now < until) >= FUSE_STORE:
                self._store_fused_until = now + FUSE_MS
            for part_id in [key for key, entry in self._cleared.items()
                            if entry.scope_id == scope_id]:
                del self._cleared[part_id]
            state = self._scopes.get(scope_id)
            if state is not None:
                self._bump(state)
            fuses = {name: until for name, until in self._fused.items() if now < until}
            store = self._store_fused_until
        _LOG.warning("early_parts: a part the check showed was withheld as a restatement")
        self._write_fuses(fuses, store)

    def _read_fuses(self) -> None:
        """Read the fuse file; an unreadable one counts as no fuse."""
        path = self._fuse_path
        if path is None or not (path.exists() or path.is_symlink()):
            return
        try:
            descriptor = open_private_file(path, os.O_RDONLY)
            with os.fdopen(descriptor, "rb") as stream:
                raw = json.loads(stream.read())
        except (OSError, ValueError, QuoteMemError):
            return
        if not isinstance(raw, dict):
            return
        values = cast(dict[str, object], raw)
        scopes, store = values.get("scopes"), values.get("store_until")
        with self._lock:
            if isinstance(scopes, dict):
                for name, until in cast(dict[object, object], scopes).items():
                    if isinstance(name, str) and type(until) is int:
                        self._fused[name] = max(self._fused.get(name, 0), until)
            if type(store) is int:
                self._store_fused_until = max(self._store_fused_until, store)

    def _write_fuses(self, fuses: Mapping[str, int], store: int) -> None:
        """Write the fuse file (scope ids and expiry times) as ``spend.json`` is written."""
        path = self._fuse_path
        if path is None:
            return
        staged = path.with_name(path.name + ".tmp")
        try:
            if staged.exists():
                staged.unlink()
            descriptor = open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(json.dumps({"format_version": 1, "scopes": dict(fuses),
                                         "store_until": store}, sort_keys=True) + "\n")
            os.replace(staged, path)
        except (OSError, QuoteMemError):
            # The fuse holds in process memory for this lifetime.
            pass

    # Under the lock ---------------------------------------------------------------------
    def _receipt(self, scope_id: str, run_id: str) -> _Receipt | None:
        state = self._scopes.get(scope_id)
        return None if state is None else state.receipts.get(run_id)

    def _purge(self, scope_id: str, *, keep_vectors: bool = False) -> None:
        state = self._scope(scope_id)
        for receipt in state.receipts.values():
            if receipt.state != "ordered":
                receipt.state, receipt.entry, receipt.consumed = "purged", None, False
            else:
                receipt.entry = None
            if not keep_vectors:
                self._forget_vectors(scope_id, receipt)
        self._bump(state)

    def _forget_vectors(self, scope_id: str, receipt: _Receipt) -> None:
        saved = receipt.saved
        if saved is None:
            return
        texts = {message.content for message in getattr(saved.request, "messages", ())}
        for key in [key for key in self._vectors if key[0] == scope_id and (
                key[3] in texts or any(key[3] in text for text in texts))]:
            del self._vectors[key]
            self._kept_until.pop(key, None)

    def _keep_vectors(self, scope_id: str, receipt: _Receipt) -> None:
        """Keep the vectors of a dropped Add's texts for `VECTOR_KEEP_MS` (`dropped`)."""
        saved = receipt.saved
        if saved is None:
            return
        until = self._clock() + VECTOR_KEEP_MS
        texts = {message.content for message in getattr(saved.request, "messages", ())}
        for key in [key for key in self._vectors if key[0] == scope_id and (
                key[3] in texts or any(key[3] in text for text in texts))]:
            self._kept_until[key] = max(self._kept_until.get(key, 0), until)

    def _scope(self, scope_id: str) -> _Scope:
        state = self._scopes.get(scope_id)
        if state is None:
            # A new scope's generation is one no earlier state of it had.
            state = self._scopes[scope_id] = _Scope(generation=next(self._ticks))
        return state

    def _bump(self, state: _Scope) -> None:
        state.generation = next(self._ticks)

    def _sweep(self) -> None:
        """Drop ordered Adds past `ORDERED_KEEP_MS` whose forget requests ran, and scopes left
        with nothing, in every scope; at most once per `SWEEP_MS`."""
        now = self._clock()
        if now - self._swept < SWEEP_MS:
            return
        self._swept = now
        for scope_id, state in list(self._scopes.items()):
            for run_id, receipt in list(state.receipts.items()):
                if receipt.state == "ordered" and not receipt.request and (
                        now - receipt.ordered_at > ORDERED_KEEP_MS):
                    del state.receipts[run_id]
                    if self._runs.get(run_id) == scope_id:
                        del self._runs[run_id]
            for plan, until in list(state.suspended.items()):
                if now >= until:
                    del state.suspended[plan]
            for session, marks in list(state.held_marks.items()):
                # A mark covers Adds received within SESSION_HOLD_MS after it, each shown for
                # at most MAX_AGE_MS: it is kept as long as such an Add may be shown.
                marks[:] = [at for at in marks if now - at <= SESSION_HOLD_MS + MAX_AGE_MS]
                if not marks:
                    del state.held_marks[session]
            if state.receipts:
                continue
            state.listed = state.overflow = state.deferred = False
            if not (state.running or state.paused or state.suspended or state.relists
                    or state.checking or state.held_marks):
                del self._scopes[scope_id]
        for key, until in list(self._kept_until.items()):
            if now >= until:
                del self._kept_until[key]
                self._vectors.pop(key, None)
        for part_id, entry in list(self._cleared.items()):
            if now >= entry.keep_until:
                del self._cleared[part_id]
        for scope_id, until in list(self._fused.items()):
            if now >= until:
                del self._fused[scope_id]

    def _deferred(self) -> list[str]:
        return [scope_id for scope_id, state in self._scopes.items() if state.deferred or (
            state.provider and self._may_call(scope_id))]

    def _may_call(self, scope_id: str) -> bool:
        """Whether a preparation of the scope may call the provider now: neither the store's
        nor the scope's pause after a failed embedding is running."""
        state = self._scopes.get(scope_id)
        until = max(self._provider_until, 0.0 if state is None else state.provider_until)
        return time.monotonic() >= until

    def _provider_failed(self, started: float) -> None:
        """A source embedding that started at ``started`` (``time.monotonic``) failed: the
        store's pause runs at least its present length from now, and doubles only when that
        embedding started after the previous pause ended (one step per outage, however many
        embeddings fail in it)."""
        if started >= self._provider_until:
            self._provider_failures += 1
        self._provider_until = max(self._provider_until,
                                   time.monotonic() + _pause(self._provider_failures))

    def _provider_ok(self) -> list[str]:
        """An embedding succeeded: the store's pause ends, and the scopes that waited for the
        provider, their own pause over, are prepared again."""
        with self._lock:
            if self._closed:
                return []
            self._provider_failures, self._provider_until = 0, 0.0
            return [scope_id for scope_id, state in self._scopes.items()
                    if state.provider and self._may_call(scope_id)]

    @staticmethod
    def _unordered(state: _Scope) -> list[_Receipt]:
        return [receipt for receipt in state.receipts.values() if receipt.state != "ordered"]

    def _parts(self, state: _Scope) -> int:
        """The prepared parts of the scope's Adds not ordered yet."""
        return sum(len(receipt.entry.rows) for receipt in self._unordered(state)
                   if receipt.entry is not None)

    def _total(self) -> int:
        return sum(self._parts(state) for state in self._scopes.values())

    @contextmanager
    def _guard(self, hook: str, scope_id: str) -> Iterator[None]:
        try:
            yield
        except Exception as error:  # noqa: BLE001 - a hook never fails its caller
            self._failed(hook, scope_id, error)

    def _failed(self, hook: str, scope_id: str, error: Exception) -> None:
        """Log content-free, forget the scope's receipts and list it again: at once when an
        unordered Add of it was forgotten (`RELIST_SECONDS`, at most `MAX_RELISTS` in a row)
        and it does not wait for the embedding provider, otherwise when it is next asked."""
        _LOG.warning("early_parts: %s failed: %s %s", hook, type(error).__name__,
                     getattr(error, "code", ""))
        with self._lock:
            state = self._scopes.get(scope_id)
            if state is None:
                return
            waiting = any(getattr(receipt, "state", None) != "ordered"
                          for receipt in state.receipts.values())
            relist = waiting and not self._closed and not state.provider and (
                state.relists < MAX_RELISTS)
            state.failures = 0
            if relist:
                state.relists += 1
            self._drop(scope_id, state)
        if relist:
            self._later(RELIST_SECONDS, scope_id)

    def _drop(self, scope_id: str, state: _Scope) -> None:
        """Forget a scope's receipts and have it listed again (`_failed`), under the lock."""
        # A pending forget request and a purged Add keep blocking: no listing finds an
        # ordered request again, and a purged Add is never prepared again.
        kept = {run_id: receipt for run_id, receipt in state.receipts.items()
                if getattr(receipt, "request", False) is True
                or getattr(receipt, "state", None) == "purged"}
        for run_id in state.receipts:
            if run_id not in kept:
                self._runs.pop(run_id, None)
        for receipt in kept.values():
            receipt.entry, receipt.consumed = None, False
            if receipt.state == "ready":
                receipt.state = "noted"
        state.receipts = kept
        state.listed = state.overflow = state.deferred = False
        self._bump(state)
        for key in [key for key in self._vectors if key[0] == scope_id]:
            del self._vectors[key]
            self._kept_until.pop(key, None)


class _Forgotten:
    """The scope's forgotten statements, read at most once per check, when first needed."""

    def __init__(self, preparer: EarlyPreparer, scope_id: str, tombstone_seq: int) -> None:
        self._read = lambda: preparer.early_forgotten(scope_id, tombstone_seq)
        self._value: ForgottenSet | None = None
        self._done = False

    def get(self) -> ForgottenSet | None:
        if not self._done:
            self._value, self._done = self._read(), True
        return self._value


def _order(receipt: _Receipt) -> tuple[object, ...]:
    return () if receipt.saved is None else receipt.saved.order


def _current(receipt: _Receipt) -> AddVerdict | None:
    """The receipt's verdict while it is for its current entry."""
    verdict = receipt.verdict
    return verdict if verdict is not None and receipt.entry is not None and (
        verdict.entry is receipt.entry) else None


def _clear(receipt: _Receipt) -> bool:
    verdict = _current(receipt)
    return verdict is not None and verdict.kind == "clear"


def _due(receipt: _Receipt, now: int) -> bool:
    """Whether a prepared Add of a scope with a tombstone is due for its check."""
    entry, saved = receipt.entry, receipt.saved
    return receipt.state == "ready" and entry is not None and saved is not None and (
        entry.stamp.tombstone_seq > 0 and _current(receipt) is None
        and CHECK_DELAY_MS <= now - saved.received_at <= MAX_AGE_MS)


def _covered(marks: Sequence[int], received_at: int) -> bool:
    return any(abs(received_at - mark) <= SESSION_HOLD_MS for mark in marks)


def _marked(state: _Scope, session: str, received_at: int) -> bool:
    return _covered(state.held_marks.get(session, ()), received_at)


def _messages(saved: SavedAdd) -> tuple[tuple[str, str], ...]:
    """A saved Add's messages as (role, text)."""
    return tuple((str(message.role), str(message.content))
                 for message in getattr(saved.request, "messages", ()))


def _pause(failures: int) -> float:
    """The pause after ``failures`` counted failed embeddings (`PROVIDER_PAUSE_SECONDS`)."""
    return min(PROVIDER_PAUSE_SECONDS * 2 ** min(failures - 1, 16), PROVIDER_PAUSE_MAX_SECONDS)


def _spans(rows: Sequence[EvidenceRowV1]) -> list[PriorEvidenceSpan]:
    return [PriorEvidenceSpan(row.object_id, row.scope_id, row.session_id, row.text,
                              row.byte_start, row.byte_end) for row in rows]


_REGISTRIES: weakref.WeakKeyDictionary[object, EarlyParts] = weakref.WeakKeyDictionary()
_REGISTRIES_LOCK = threading.Lock()


def early_parts(writer: Writer, *, clock: Callable[[], int] | None = None) -> EarlyParts:
    """Make (or return) the early parts of a store's Writer; only the served runtime calls it,
    when it serves the interactive Search."""
    with _REGISTRIES_LOCK:
        found = _REGISTRIES.get(writer)
        if found is None:
            found = _REGISTRIES[writer] = EarlyParts(
                writer, clock=clock or (lambda: time.time_ns() // 1_000_000))
        return found


def known_early(writer: object) -> EarlyParts | None:
    """The early parts of ``writer`` if the runtime made them; hooks never make them."""
    with _REGISTRIES_LOCK:
        try:
            return _REGISTRIES.get(writer)
        except TypeError:
            return None


def forget_early(writer: object) -> None:
    """Close and drop the early parts of ``writer`` (the runtime's close)."""
    with _REGISTRIES_LOCK:
        try:
            found = _REGISTRIES.pop(writer, None)
        except TypeError:
            found = None
    if found is not None:
        found.close()
