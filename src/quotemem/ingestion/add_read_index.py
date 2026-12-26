"""The Add read state of each scope, built once per process lifetime.

An Add proves its input against its scope's whole reception history: the receipt
census, the source digest, the inventory base and the completion split. The
Writer keeps those proofs in process-local indexes that its mutation journal
keeps current, so an Add reads only the rows written since the last one. A new
process holds none of them.

``AddReadIndex`` is one Writer's record of the scopes whose read state this
lifetime has built. ``build`` runs at most one build of a scope, and none once
the scope is closed to builds. An Add owner calls ``enter`` before it reads: it
waits for a build of its scope that is under way, then closes the scope, and
reads whatever is still missing itself. ``AddReadIndexBuilder`` is the
service's background thread: started after readiness, it builds the scopes that
received sources most recently, as many as the read model carries view state
for; any other scope is read by its first owner, as before.

A build calls the read functions the owner's freeze calls, with their checks.
It grants nothing and decides nothing: each entry it leaves is revalidated by
its reader against the mutation journal, exactly as an entry an earlier Add of
the same lifetime left.
"""

from __future__ import annotations

import threading
import weakref
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import TYPE_CHECKING, Final

from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError
from quotemem.core.query import ScopeV1
from quotemem.core.storage_faults import refused_for_now
from quotemem.ingestion.finalize_freeze import finalize_action_time, prepare_inventory_base
from quotemem.ingestion.finalize_heads import inspect_finalize_evidence_digest
from quotemem.ingestion.finalize_receipts import inspect_finalize_receipts
from quotemem.store.add_outcome import completion_requests
from quotemem.store.writer_mutex import ProgressCancellation

if TYPE_CHECKING:
    from quotemem.store.writer import Writer

__all__ = [
    "AddReadIndex",
    "AddReadIndexBuilder",
    "add_read_index",
    "build_scope",
    "recent_scopes",
]


class AddReadIndex:
    """Which scopes' Add read state this lifetime built or is building.

    A scope is built at most once per lifetime and by one thread at a time. An
    owner that enters a scope closes it: the owner's own reads fill in what no
    build left, so a later build would only repeat them.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._building: set[str] = set()
        self._closed: set[str] = set()

    def build(self, scope_id: str, body: Callable[[], None]) -> bool:
        """Run ``body`` as the scope's one build, unless the scope is closed or being built.

        Args:
            scope_id: The scope to build.
            body: The build; it runs outside this object's lock.

        Returns:
            Whether ``body`` ran. A build that raises still closes its scope.
        """
        with self._changed:
            if scope_id in self._closed or scope_id in self._building:
                return False
            self._building.add(scope_id)
        try:
            body()
        finally:
            with self._changed:
                self._building.discard(scope_id)
                self._closed.add(scope_id)
                self._changed.notify_all()
        return True

    def enter(self, scope_id: str, cancellation: ProgressCancellation | None = None) -> None:
        """Close ``scope_id`` to later builds and wait for the one under way, if any.

        The wait ends when that build ends or ``cancellation`` is cancelled. It
        decides nothing: an owner that stops waiting reads the missing state itself.

        Args:
            scope_id: The scope an Add owner is about to read.
            cancellation: The owner invocation's cancellation.
        """
        def wake() -> None:
            with self._changed:
                self._changed.notify_all()

        def ended() -> bool:
            return scope_id not in self._building or (
                cancellation is not None and cancellation.cancelled)

        with self._changed:
            self._closed.add(scope_id)
            if scope_id not in self._building:
                return
        # The subscription is entered and left outside the condition, as its protocol asks.
        with nullcontext() if cancellation is None else cancellation.on_cancel(wake):
            with self._changed:
                self._changed.wait_for(ended)

    def built(self, scope_id: str) -> bool:
        """Whether the scope is closed to builds: one ended, or an owner entered it."""
        with self._changed:
            return scope_id in self._closed and scope_id not in self._building


_CHANGED: Final = frozenset({"reception_stale", "stale_evidence"})
"""A row of the scope changed under the reads: an Add being received, a forget's page."""

_INDEXES: weakref.WeakKeyDictionary[object, AddReadIndex] = weakref.WeakKeyDictionary()
_INDEXES_LOCK = threading.Lock()


def add_read_index(writer: object) -> AddReadIndex:
    """The one record of a store's Writer; its builder and every Add owner share it."""
    with _INDEXES_LOCK:
        index = _INDEXES.get(writer)
        if index is None:
            index = _INDEXES[writer] = AddReadIndex()
        return index


def build_scope(
    writer: Writer, scope: ScopeV1, *, clock: Callable[[], int], check: Callable[[], None],
) -> None:
    """Read one scope's Add read state as its next owner's freeze reads it.

    The reads are the owner's own: the reception census at the store's current
    commit, the source digest, the inventory members and base, and the
    completion split. Each leaves its result in the Writer's indexes under the
    proof its reader checks. A session's request order is read by the owner
    whose request joins that session: it reads no other session's.

    Args:
        writer: The sole Writer, read outside its mutex.
        scope: The exact scope.
        clock: The trusted clock, in milliseconds.
        check: The caller's lifetime check, run between reads; it raises to stop.

    Raises:
        QuoteMemError: Whatever a read or ``check`` refuses; the scope's owner then
            reads the rest itself.
    """
    cutoff = writer.get_counter("commit_seq")
    now = finalize_action_time(clock)
    # This is one owner's working set. Its inventory must not evict its receipt proofs.
    with writer.binding_memo().fitted():
        receipts = inspect_finalize_receipts(
            writer, scope, receipt_high_watermark=cutoff, check=check)
        inspect_finalize_evidence_digest(
            writer, scope, freeze_time=now, receipt_high_watermark=cutoff, check=check)
        prepare_inventory_base(writer, scope, receipts, freeze_time=now, check=check)
        completion_requests(writer, scope, receipts.past, check=check)


def recent_scopes(
    writer: Writer, limit: int, *, check: Callable[[], None] = lambda: None,
) -> list[ScopeV1]:
    """The user scopes that received sources most recently, the latest first.

    Args:
        writer: The sole Writer, read outside its mutex.
        limit: How many scopes to return.
        check: The caller's lifetime check, run between pages; it raises to stop.
    """
    reader = writer.indexed_reader()
    found: list[tuple[int, str]] = []
    after: str | None = None
    while page := reader.bench_scope_activity(writer.tenant_id, after=after):
        check()
        found.extend((value.last_ingested_at, value.scope_id) for value in page)
        after = page[-1].scope_id
    found.sort(reverse=True)
    return [ScopeV1(scope_kind="user", scope_id=scope_id) for _, scope_id in found[:limit]]


class AddReadIndexBuilder:
    """The service's background thread that builds the Add read state of recent scopes.

    Args:
        writer: The sole Writer.
        clock: The trusted clock, in milliseconds.
        admission: Reserves the service's lifetime around the reads of one scope
            (``ServiceLifetime.admission``); it raises once the service stops accepting.
        stopping: Whether the service is stopping (``ServiceLifetime.stopping``).
        scopes: How many scopes to build, the most recently active first: as many as the
            read model carries view state for. A scope beyond them is read by its first
            owner, and building it here would displace what a nearer scope's owner reads.
        reads: Further reads of the store an Add's answer makes, each given the scope; they
            run inside the same admission.
        views: Derivations from the published root alone, each given the scope; they read
            no storage and run outside the admission.
    """

    def __init__(
        self, writer: Writer, *, clock: Callable[[], int],
        admission: Callable[[], AbstractContextManager[None]],
        stopping: Callable[[], bool], scopes: int,
        reads: Sequence[Callable[[ScopeV1], object]] = (),
        views: Sequence[Callable[[ScopeV1], object]] = (),
    ) -> None:
        self._writer = writer
        self._clock = clock
        self._admission = admission
        self._stopping = stopping
        self._scopes_built = scopes
        self._reads = tuple(reads)
        self._views = tuple(views)
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the thread once; it ends by itself after the last scope."""
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name="quotemem-add-read-index", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """Ask the thread to end at its next check."""
        self._stopped.set()

    def wait(self, timeout: float) -> bool:
        """Wait at most ``timeout`` seconds for a started thread to end; whether it has."""
        if self._thread is None:
            return False
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _ending(self) -> bool:
        return self._stopped.is_set() or self._stopping()

    def _ordinary(self, error: Exception) -> bool:
        """Whether a stop, a temporary refusal or changing rows interrupted the build."""
        return self._ending() or refused_for_now(error) or (
            isinstance(error, QuoteMemError)
            and (error.code in _CHANGED or error.code == "delivery_busy"))

    def _check(self) -> None:
        if self._ending():
            raise QuoteMemError("reader_busy", "The service is stopping")

    def _build(self, scope: ScopeV1) -> None:
        with self._admission():
            try:
                build_scope(self._writer, scope, clock=self._clock, check=self._check)
            except QuoteMemError as changed:
                if changed.code not in _CHANGED:
                    raise
                # What the reads found is kept by session and by row, so one more pass reads
                # only what changed; a second change leaves the rest to the scope's owner.
                self._check()
                build_scope(self._writer, scope, clock=self._clock, check=self._check)
            for read in self._reads:
                self._check()
                read(scope)
        for view in self._views:
            self._check()
            view(scope)

    def _run(self) -> None:
        index = add_read_index(self._writer)
        try:
            with self._admission():
                scopes = recent_scopes(self._writer, self._scopes_built, check=self._check)
        except Exception as error:  # noqa: BLE001 - each owner then reads its own scope
            if not self._ordinary(error):
                service_log.fault(service_log.Place.SCOPE, error, file=AddReadIndexBuilder,
                                  told=True)
            return
        for scope in scopes:
            if self._ending():
                return
            try:
                index.build(scope.scope_id, lambda scope=scope: self._build(scope))
            except Exception as error:  # noqa: BLE001 - the scope's owner reads the rest
                if not self._ordinary(error):
                    service_log.fault(service_log.Place.SCOPE, error, file=AddReadIndexBuilder,
                                      told=True)
