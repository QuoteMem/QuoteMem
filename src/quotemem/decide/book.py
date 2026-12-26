"""Where the readings of a typed decision are kept until the operation that asked for them ends.

Each `DecisionRecordV1` is one Control, ``forget_decision:{scope}:{input digest}``: an operation
that stops and runs again reads its votes back (``typed_call.resume``). It holds ids and
offsets only. The operation removes its records when it ends (`KeptBook.finish`), and with
them what an operation that never ended left more than a day ago.

Small questions use a MemoryBook. An unfinished forget reading stays with its turn.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Collection, Mapping, Sequence
from threading import Lock
from typing import Any, Final, Protocol, cast

from quotemem.decide.records import DecisionRecordV1
from quotemem.store.metadata import StrictModel

DECISION_FAMILY: Final = "forget_decision"
KEPT_MS: Final = 86_400_000
"""How long the records of an operation that never ended are kept."""
_PAGE: Final = 128
MAX_IN_MEMORY: Final = 1024
"""Records of a `MemoryBook`; the oldest go first."""


class Book(Protocol):
    """Where an operation's readings are kept and read back."""

    def decision(self, scope_id: str, input_digest: str) -> DecisionRecordV1 | None: ...

    def keep_decision(self, scope_id: str, record: DecisionRecordV1) -> None: ...


class MemoryBook:
    """The latest decision records of this process, each under the operation it belongs to."""

    def __init__(self) -> None:
        self._records: OrderedDict[tuple[str, str], DecisionRecordV1] = OrderedDict()
        self._lock = Lock()

    def decision(self, scope_id: str, input_digest: str) -> DecisionRecordV1 | None:
        """The record kept for this input of the operation, or None."""
        with self._lock:
            return self._records.get((scope_id, input_digest))

    def keep_decision(self, scope_id: str, record: DecisionRecordV1) -> None:
        """Keep the record in place of an earlier one of the same input."""
        with self._lock:
            self._records[scope_id, record.input_digest] = record
            self._records.move_to_end((scope_id, record.input_digest))
            while len(self._records) > MAX_IN_MEMORY:
                self._records.popitem(last=False)

    def answers(self) -> dict[str, list[DecisionRecordV1]]:
        """The answers by operation, in insertion order within each operation."""
        found: dict[str, list[DecisionRecordV1]] = {}
        with self._lock:
            for (scope, _), record in self._records.items():
                found.setdefault(scope, []).append(record)
        return found


class ControlStore(Protocol):
    """The Control reads and writes of the hook store."""

    def now(self) -> int: ...

    def read_control(self, key: str) -> Mapping[str, object] | None: ...

    def write_control(self, key: str, value: StrictModel) -> None: ...

    def family_controls(self, family: str, scope_id: str, *,
                        limit: int) -> Sequence[Mapping[str, Any]]: ...

    def drop_controls(self, keys: Collection[str]) -> None: ...


def _key(scope_id: str, input_digest: str) -> str:
    return f"{DECISION_FAMILY}:{scope_id}:{input_digest}"


class KeptBook:
    """The decision records of one operation over Controls. It knows those it read back or
    kept, whether or not the operation came to its end."""

    def __init__(self, store: ControlStore) -> None:
        self._store = store
        self._used: set[str] = set()

    def decision(self, scope_id: str, input_digest: str) -> DecisionRecordV1 | None:
        """The record kept for this input; None without one that can be read."""
        key = _key(scope_id, input_digest)
        control = self._store.read_control(key)
        if control is None:
            return None
        self._used.add(key)
        try:
            return DecisionRecordV1.model_validate(control["value"])
        except ValueError:
            return None

    def keep_decision(self, scope_id: str, record: DecisionRecordV1) -> None:
        """Keep the record in place of an earlier one of the same input, with its tries."""
        earlier = self.decision(scope_id, record.input_digest)
        if earlier is not None:
            record = record.model_copy(update={"unread": earlier.unread})
        self._write(scope_id, record)

    def unanswered(self, scope_id: str, input_digest: str) -> int:
        """Count one more try of a decision the provider left without a reading it needs while
        it answers others. Returns how many there were."""
        record = self.decision(scope_id, input_digest)
        if record is None:
            return 1
        tried = record.model_copy(update={"unread": record.unread + 1})
        self._write(scope_id, tried)
        return tried.unread

    def _write(self, scope_id: str, record: DecisionRecordV1) -> None:
        key = _key(scope_id, record.input_digest)
        self._used.add(key)
        self._store.write_control(key, record)

    def recorded(self, scope_id: str, operation: str) -> list[DecisionRecordV1]:
        """The records another book kept for ``operation``, the latest last. This one removes
        them with its own (`finish`)."""
        found: list[DecisionRecordV1] = []
        for row in self._store.family_controls(DECISION_FAMILY, scope_id, limit=_PAGE):
            if cast(Mapping[str, Any], row["value"]).get("operation") == operation and (
                    record := self.decision(scope_id, str(row["key"]).rpartition(":")[2])):
                found.append(record)
        return sorted(found, key=lambda record: record.created_ms)

    def finish(self, scope_id: str) -> None:
        """Remove the ended operation's records, and those older than ``KEPT_MS``."""
        if not self._used:
            return
        before = self._store.now() - KEPT_MS
        left = [str(row["key"]) for row in self._store.family_controls(
                    DECISION_FAMILY, scope_id, limit=_PAGE)
                if cast(Mapping[str, Any], row["value"]).get("created_ms", 0) < before]
        self._store.drop_controls(sorted({*self._used, *left}))
