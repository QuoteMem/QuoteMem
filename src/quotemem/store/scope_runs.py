"""One process-local index of each scope's session-ingestion Runs, kept current by journal.

Every Add's reception census (``ingestion.finalize_receipts``) enumerated the scope's
``session_ingestion`` Runs, one per Add of the user's history, and an Add runs its census
again whenever another Add of the scope is received meanwhile. On a busy host each such
scan cost seconds (every row fetched hands the interpreter lock over), so Adds sent during a
forget queued past their client's retry window and were lost (stress
``adds_during_confirm``, three cases at once: 32 of 116).

This index reads a scope's Runs once, then applies only the Run rows the Writer's
retirement ledger journals as retired since (``RowCache.retired_since``): a new Run, a
changed Run and a deleted Run each name their key, so a census re-reads only the Runs of the
Adds since its last read. A full retirement or a forgotten journal prefix rescans the scope.
A snapshot is exactly what a complete scan started at its token returns.

Nothing here is durable, shared across processes or a source of authority.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from quotemem.core.query import ScopeV1
from quotemem.store.indexed import MAX_PAGE_SIZE, IndexedReader, ScopedRunRows
from quotemem.store.row_cache import RowCache, note_unprovable_read, suspended_reads

if TYPE_CHECKING:
    from quotemem.store.writer import Writer

type RunEntry = tuple[str, str, str | None, str | None]
"""One Run: its id, commit mode, admission digest and input reference."""

SCOPE_RUNS = 2_000_000
"""Runs the index keeps over all scopes before the least recent scopes go."""

_KIND = "session_ingestion"


@dataclass(frozen=True, slots=True)
class ScopeRuns:
    """Every ``session_ingestion`` Run of one scope, current as of ``token``.

    Attributes:
        token: The admission token read before the snapshot's reads.
        runs: Each Run by id: its target (the session hash) and its entry.
        by_target: Each target's entries in ascending id order, as a scan of that target
            returns them. Shared: callers must not change it.
    """

    token: int
    runs: Mapping[str, tuple[str, RunEntry]]
    by_target: Mapping[str, tuple[RunEntry, ...]] = field(init=False)

    def __post_init__(self) -> None:
        grouped: dict[str, list[RunEntry]] = {}
        for identity in sorted(self.runs):
            target, entry = self.runs[identity]
            grouped.setdefault(target, []).append(entry)
        object.__setattr__(self, "by_target",
                           {target: tuple(entries) for target, entries in grouped.items()})


def _entry(row: Mapping[str, Any]) -> tuple[str, RunEntry]:
    return row["target_id"], (row["object_id"], row["commit_mode"], row["admission_digest"],
                              row["input_ref"])


def _ours(row: Mapping[str, Any] | None, scope: ScopeV1) -> bool:
    return row is not None and row["run_kind"] == _KIND and (
        row["scope_kind"], row["scope_id"]) == (scope.scope_kind, scope.scope_id)


def scan_scope_runs(reader: IndexedReader, scope: ScopeV1, check: Callable[[], None],
                    ) -> dict[str, tuple[str, RunEntry]]:
    """Every ``session_ingestion`` Run of ``scope`` by a complete scan, by id."""
    runs: dict[str, tuple[str, RunEntry]] = {}
    after: str | None = None
    while page := reader.page(ScopedRunRows(
        scope_kind=scope.scope_kind, scope_id=scope.scope_id, run_kind=_KIND,
    ), after=after, limit=MAX_PAGE_SIZE):
        check()
        for raw in page:
            runs[raw["object_id"]] = _entry(raw)
        after = page[-1]["object_id"]
    return runs


class ScopeRunIndex:
    """The per-scope Run snapshots of one Writer's process (`ScopeRuns`).

    No lock is held while a snapshot reads: a census may run inside a read-model consumer
    that holds the workspace's read lock, and a lock held across reads here would let two
    censuses and a waiting writer block each other for good. Two snapshots of one scope may
    read at the same time; the newer one is kept.
    """

    def __init__(self, cache: RowCache, budget: int = SCOPE_RUNS) -> None:
        self._cache = cache
        self.budget = budget
        self._lock = threading.Lock()
        self._scopes: OrderedDict[tuple[str, str], ScopeRuns] = OrderedDict()
        self._count = 0

    def snapshot(self, writer: Writer, reader: IndexedReader, scope: ScopeV1,
                 check: Callable[[], None] = lambda: None) -> ScopeRuns:
        """Return ``scope``'s Runs current as of a token read during this call.

        The read counts as the complete scan it replaces: it makes every active read
        record unprovable, as a Run page of a scope does.
        """
        key = (scope.scope_kind, scope.scope_id)
        with suspended_reads():
            token = self._cache.token
            with self._lock:
                previous = self._scopes.get(key)
            retired = None if previous is None else self._cache.retired_since(
                "run", previous.token)
            if previous is not None and retired is not None:
                if not retired:
                    current = previous
                else:
                    runs = dict(previous.runs)
                    for identity in retired:
                        row = writer.get_row("run", identity)
                        if _ours(row, scope):
                            assert row is not None
                            runs[identity] = _entry(row)
                        else:
                            runs.pop(identity, None)
                    current = ScopeRuns(token, runs)
            else:
                current = ScopeRuns(token, scan_scope_runs(reader, scope, check))
        self._keep(key, current)
        note_unprovable_read()
        return current

    def _keep(self, key: tuple[str, str], value: ScopeRuns) -> None:
        with self._lock:
            previous = self._scopes.get(key)
            if previous is not None and previous.token > value.token:
                return
            if previous is not None:
                del self._scopes[key]
                self._count -= len(previous.runs)
            if len(value.runs) > self.budget:
                return
            while self._scopes and self._count + len(value.runs) > self.budget:
                _, evicted = self._scopes.popitem(last=False)
                self._count -= len(evicted.runs)
            self._scopes[key] = value
            self._count += len(value.runs)
