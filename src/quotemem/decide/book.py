"""The decision book of the forget planner (``forget/view.py``, behind the ``planner`` switch).

Each decision record is kept under ``forget_decision:{scope}:{input digest}``; a record the
store refuses to keep is kept in this process instead (`KeptBook`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Protocol

from quotemem.core.errors import QuoteMemError
from quotemem.decide.records import DecisionRecordV1
from quotemem.store.metadata import StrictModel

ACTIVE: Final = "active"
DECISION_FAMILY: Final = "forget_decision:"


class ControlStore(Protocol):
    """The Control reads and writes of the hook store."""

    def read_control(self, key: str) -> Mapping[str, object] | None: ...

    def write_control(self, key: str, value: StrictModel) -> None: ...


def _value(control: Mapping[str, object] | None) -> object | None:
    return None if control is None else control.get("value")


_KEPT: dict[str, object] = {}
"""Records a store refused to keep, in this process (`KeptBook`)."""


class KeptBook:
    """Decision records over Controls, kept in this process when the store refuses the Control
    (its family not registered): the records then last as long as the process."""

    def __init__(self, store: ControlStore) -> None:
        self._store = store

    def decision(self, scope_id: str, input_digest: str) -> DecisionRecordV1 | None:
        kept = _KEPT.get(f"{DECISION_FAMILY}{scope_id}:{input_digest}")
        if isinstance(kept, DecisionRecordV1):
            return kept
        found = _value(self._store.read_control(f"{DECISION_FAMILY}{scope_id}:{input_digest}"))
        if found is None:
            return None
        try:
            return DecisionRecordV1.model_validate(found)
        except ValueError:
            return None

    def keep_decision(self, scope_id: str, record: DecisionRecordV1) -> None:
        try:
            self._store.write_control(f"{DECISION_FAMILY}{scope_id}:{record.input_digest}",
                                      record)
        except QuoteMemError:
            _KEPT[f"{DECISION_FAMILY}{scope_id}:{record.input_digest}"] = record
