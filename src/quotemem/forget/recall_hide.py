"""Keep the memories of a possible forget request out of recall until the user answers.

When the parse of a sentence is not settled, the Add stores the sentence's facts but hides them
from every read that returns memories to a caller: recall, Search and interactive search. A yes
forgets them; a no, or a session that ends unanswered, shows them again. The index here holds,
per scope, which memory ids a hidden request covers; `filter` is the read-side entry the
forget hooks call. Nothing is hidden until the wiring activates an index. An index with a
lifetime (``ttl_ms``) shows a request's memories again once it is older than that: no answer
by then is read as a no.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Sequence

from quotemem.forget.hidden import ForgetRequestHiddenV1


class HiddenIndex:
    """Memory ids hidden from recall, per scope, by the hidden request that covers them."""

    def __init__(self, records: Iterable[ForgetRequestHiddenV1] = (), *,
                 ttl_ms: int | None = None,
                 clock: Callable[[], int] = lambda: int(time.time() * 1000)) -> None:
        self._lock = threading.Lock()
        self._ttl_ms, self._clock = ttl_ms, clock
        self._requests: dict[str, ForgetRequestHiddenV1] = {}
        for record in records:
            self.apply(record)

    def apply(self, record: ForgetRequestHiddenV1) -> None:
        """Take a request's current state: hidden adds its memories, any answer removes them."""
        with self._lock:
            if record.state == "hidden":
                self._requests[record.request_id] = record
            else:
                self._requests.pop(record.request_id, None)

    def hidden(self, scope_id: str) -> frozenset[str]:
        """Every memory id a hidden request of a scope covers."""
        with self._lock:
            if self._ttl_ms is not None:
                oldest = self._clock() - self._ttl_ms
                for gone in [key for key, record in self._requests.items()
                             if record.created_ms < oldest]:
                    del self._requests[gone]
            return frozenset(memory for record in self._requests.values()
                             if record.scope_id == scope_id for memory in record.memory_ids)

    def open_requests(self, scope_id: str, session_id: str | None = None) -> tuple[str, ...]:
        """The ids of a scope's hidden requests, of one session when given."""
        with self._lock:
            return tuple(record.request_id for record in self._requests.values()
                         if record.scope_id == scope_id
                         and (session_id is None or record.session_id == session_id))

    def filter(self, scope_id: str, memory_ids: Sequence[str]) -> frozenset[str]:
        """The ids among ``memory_ids`` that a read of the scope must leave out."""
        hidden = self.hidden(scope_id)
        return frozenset(memory for memory in memory_ids if memory in hidden)


_active: HiddenIndex | None = None


def activate(index: HiddenIndex | None) -> None:
    """Set the index `filter` reads (None: hide nothing). Only the wiring calls it."""
    global _active
    _active = index


def active() -> HiddenIndex | None:
    """The index `filter` reads, if any."""
    return _active


def filter(scope_id: str, memory_ids: Sequence[str]) -> frozenset[str]:
    """The recall filter: the ids among ``memory_ids`` a read of the scope must leave out;
    none while no index is active."""
    index = _active
    return frozenset() if index is None else index.filter(scope_id, memory_ids)
