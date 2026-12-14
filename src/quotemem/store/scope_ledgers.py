"""One process-local index of each scope's request ledgers, kept current by journal.

Every Add's reception census (``ingestion.finalize_receipts``) listed the scope's request
ledgers, one per session of the user's history, page by page, two or three times per
freeze: about 1.2 s of every freeze at 1k memories on a busy host, where each Add of a busy
client is a session of its own.

This index lists a scope's ledgers once, then applies only the Control rows the Writer's
retirement ledger journals as retired since (``RowCache.retired_since``): a new ledger, a
changed ledger and a deleted one each name their key, so a census re-reads only the ledgers
written since its last read. A full retirement or a forgotten journal prefix lists the scope
again. A snapshot is exactly what a complete listing started at its token returns.

Nothing here is durable, shared across processes or a source of authority.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from quotemem.core.query import ScopeV1
from quotemem.store.indexed import IndexedReader, request_ledger_header
from quotemem.store.row_cache import RowCache, note_unprovable_read, suspended_reads

if TYPE_CHECKING:
    from quotemem.store.writer import Writer

SCOPE_LEDGERS = 1_000_000
"""Ledger headers the index keeps over all scopes before the least recent scopes go."""


@dataclass(frozen=True, slots=True)
class ScopeLedgers:
    """Every request ledger of one scope, current as of ``token``.

    Attributes:
        token: The admission token read before the snapshot's reads.
        ledgers: Each ledger's header (object id, key, version) by object id.
        ordered: The headers in key order, as the paged listing returns them. Shared:
            callers must not change it.
    """

    token: int
    ledgers: Mapping[str, dict[str, Any]]
    ordered: tuple[dict[str, Any], ...] = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "ordered", tuple(
            sorted(self.ledgers.values(), key=lambda header: header["key"])))


def list_scope_ledgers(reader: IndexedReader, scope: ScopeV1, check: Callable[[], None],
                       ) -> dict[str, dict[str, Any]]:
    """Every request ledger of ``scope`` by a complete listing, by object id."""
    ledgers: dict[str, dict[str, Any]] = {}
    after: str | None = None
    while page := reader.scoped_request_ledger_headers(scope, after=after):
        check()
        for header in page:
            ledgers[header["object_id"]] = header
        after = page[-1]["key"].rsplit(":", 1)[1]
    return ledgers


class ScopeLedgerIndex:
    """The per-scope ledger snapshots of one Writer's process (`ScopeLedgers`).

    As ``ScopeRunIndex``, no lock is held while a snapshot reads; of two snapshots of one
    scope read at the same time, the newer one is kept.
    """

    def __init__(self, cache: RowCache, budget: int = SCOPE_LEDGERS) -> None:
        self._cache = cache
        self.budget = budget
        self._lock = threading.Lock()
        self._scopes: OrderedDict[tuple[str, str], ScopeLedgers] = OrderedDict()
        self._count = 0

    def snapshot(self, writer: Writer, reader: IndexedReader, scope: ScopeV1,
                 check: Callable[[], None] = lambda: None) -> ScopeLedgers:
        """Return ``scope``'s ledgers current as of a token read during this call.

        The read counts as the complete listing it replaces: it makes every active read
        record unprovable, as an unproven Control page does.
        """
        key = (scope.scope_kind, scope.scope_id)
        with suspended_reads():
            token = self._cache.token
            with self._lock:
                previous = self._scopes.get(key)
            retired = None if previous is None else self._cache.retired_since(
                "control", previous.token)
            if previous is not None and retired is not None:
                if not retired:
                    current = previous
                else:
                    ledgers = dict(previous.ledgers)
                    for identity in retired:
                        header = request_ledger_header(writer.get_row("control", identity),
                                                       scope)
                        if header is not None:
                            ledgers[identity] = header
                        else:
                            ledgers.pop(identity, None)
                    current = ScopeLedgers(token, ledgers)
            else:
                current = ScopeLedgers(token, list_scope_ledgers(reader, scope, check))
        self._keep(key, current)
        note_unprovable_read()
        return current

    def _keep(self, key: tuple[str, str], value: ScopeLedgers) -> None:
        with self._lock:
            previous = self._scopes.get(key)
            if previous is not None and previous.token > value.token:
                return
            if previous is not None:
                del self._scopes[key]
                self._count -= len(previous.ledgers)
            if len(value.ledgers) > self.budget:
                return
            while self._scopes and self._count + len(value.ledgers) > self.budget:
                _, evicted = self._scopes.popitem(last=False)
                self._count -= len(evicted.ledgers)
            self._scopes[key] = value
            self._count += len(value.ledgers)
