"""What the Writer tried to write since the store and the read model last agreed.

A write that failed leaves one question open: is its transaction in the store? Only the
store can answer, and each of its transactions is whole. ``StoreReadModel.settle`` asks it and
brings the published root to the answer. The record here names the rows and the users to ask
about, so a settlement reads those alone, however many memories the store holds.

Every storage mutation is noted before it runs (``Writer._hook_retiring``), whatever becomes of
it. The record is dropped once the store and the root agree.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any, cast

from quotemem.core import service_log
from quotemem.core.controls import control_scope_id
from quotemem.core.storage_faults import is_damage

if TYPE_CHECKING:
    from quotemem.core.recall_snapshot import RecallSnapshot
    from quotemem.store.writer import Writer

Row = dict[str, Any]

_PROJECTED = frozenset(
    {"evidence", "item", "revision", "link", "entity", "entity_name", "candidate"})
"""The kinds whose rows the root projects."""

_NAMING = frozenset({"revision", "link", "control"})
"""Kinds whose own row says what it belongs to: a memory, or a user. A deletion removes that
row, so it is read before."""

_ROOT_POLICIES = frozenset({"policy:recall", "policy:embedding_space"})
"""The workspace policies that every projected row depends on."""


class Attempted:
    """The rows and users of the mutations noted since the last agreement.

    Attributes:
        rows: Each projected row's kind and id, with the stored row of a revision or link
            that a mutation deletes.
        scopes: The users whose rows or Controls a mutation named.
        cycles: Those whose finalize lease or marker a mutation named.
        generation: The commit sequence a mutation wrote last, or None.
        complete: False once a mutation could not be named or changed a policy of the whole
            root: then only the whole store can answer.
        open: Whether a write or a publication did not end well, so what the store holds
            is to be asked.
        damaged: Whether a write found the stored data damaged. Nothing the store then says
            is taken, and only a start that checks it whole ends that.
    """

    __slots__ = ("complete", "cycles", "damaged", "generation", "open", "rows", "scopes")

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], Row | None] = {}
        self.scopes: set[str] = set()
        self.cycles: set[str] = set()
        self.generation: int | None = None
        self.complete = True
        self.open = False
        self.damaged = False

    def __bool__(self) -> bool:
        return self.open or bool(self.rows or self.scopes) or not self.complete or (
            self.generation is not None)

    def clear(self) -> None:
        """Drop the record: the store and the root agree."""
        self.rows.clear()
        self.scopes.clear()
        self.cycles.clear()
        self.generation = None
        self.complete, self.open = True, False

    def failed(self, error: BaseException) -> None:
        """Note that a mutation did not end well."""
        self.open = True
        if is_damage(error):
            self.found_damaged(error)

    def found_damaged(self, error: BaseException) -> None:
        """Note that the stored data is damaged, or that its file holds another content. The log
        has the cause once: whatever is refused from then on says only that the store is not
        read any more."""
        if not self.damaged:
            service_log.fault(service_log.Place.STORE_DAMAGED, error)
        self.open = self.damaged = True

    def note(
        self, ops: Iterable[tuple[str, str, Any, Any]] | None, kinds: Mapping[str, str] | None,
        read: Callable[[str, str], Row | None],
    ) -> None:
        """Name a mutation's rows before it runs.

        Args:
            ops: Each row's entity id, operation, post-image and object id, or None for a
                mutation that cannot be inspected.
            kinds: The kind of each entity id; another entity is HeavenBase's own.
            read: Reads a stored row by its kind and id.
        """
        if ops is None or kinds is None:
            self.complete = False
            return
        try:
            for entity_id, operation, values, identity in ops:
                if (kind := kinds.get(entity_id)) is not None:
                    self._note(kind, str(identity), operation == "delete", values, read)
        except Exception as error:
            service_log.hidden(error)
            self.complete = False  # The mutation itself says what is wrong with it.

    def _note(
        self, kind: str, identity: str, is_deleted: bool, values: Any,
        read: Callable[[str, str], Row | None],
    ) -> None:
        row = cast("Row | None", values) if not is_deleted else (
            read(kind, identity) if kind in _NAMING else None)
        if kind in _PROJECTED and self.rows.get((kind, identity)) is None:
            self.rows[kind, identity] = row if is_deleted else None
        if row is not None:
            self._note_scope(kind, row)

    def _note_scope(self, kind: str, row: Row) -> None:
        if kind != "control":
            if isinstance(scope := row.get("scope_id"), str):
                self.scopes.add(scope)
            return
        key = str(row.get("key"))
        if key == "commit_seq":
            value = row["value"]
            self.generation = int((json.loads(value) if isinstance(value, str) else value)["seq"])
        elif key in _ROOT_POLICIES:
            self.complete = False
        elif (scope := control_scope_id(key)) is not None:
            self.scopes.add(scope)
            if key.startswith(("lease:finalize:", "finalized:")):
                self.cycles.add(scope)

    def changes(
        self, writer: Writer, root: RecallSnapshot,
    ) -> tuple[tuple[tuple[str, Row], ...], tuple[tuple[str, Row], ...]]:
        """The noted rows as the store holds them now: those that are there, and those gone.

        A row that a failed mutation never wrote reads as before, and one that neither
        the store nor the root knows changes nothing.
        """
        written: list[tuple[str, Row]] = []
        deleted: list[tuple[str, Row]] = []
        for (kind, identity), before in self.rows.items():
            stored = writer.get_row(kind, identity)
            if stored is not None:
                written.append((kind, stored))
            elif before is not None:
                deleted.append((kind, before))
            elif kind in {"item", "entity", "candidate"} or (
                kind == "evidence" and root.get_source(identity) is not None
                or kind == "entity_name" and root.get_entity_name(identity) is not None
            ):
                deleted.append((kind, {"object_id": identity}))
        return tuple(written), tuple(deleted)
