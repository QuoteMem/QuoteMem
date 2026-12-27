"""The rows one transaction of a removal of kept privacy data writes, and what it leaves the
cleaner.

A removal takes the values that privacy data at Off hides out of the store for good
(``api.remove_kept``). `removal_rows` reads the named units and computes their new form with
``store.value_rows``; `check_owner` proves the caller. Both run inside
``Writer.commit_removal``.

The rows are not the only place. What an Add recorded of its model calls holds the same words,
and the plain digests of them (`value_rows.digests_gone`). The background cleaner
(``store.records_scrub``) deletes such records; it asks `leaving_of` what to look for.
"""

from __future__ import annotations

import threading
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from weakref import WeakKeyDictionary

from quotemem.core.errors import QuoteMemError
from quotemem.core.privacy import expire_candidate
from quotemem.core.run_inputs import RemoveKeptRunInputV1
from quotemem.core.semantic import ScopeKind
from quotemem.store.indexed import MAX_PAGE_SIZE, IndexedQuery, TombstoneRows
from quotemem.store.registry import extract_text_leaves
from quotemem.store.sealed_rows import seal_version
from quotemem.store.value_rows import (
    RowFinder,
    check_removed,
    message_after,
    stone_after,
    version_after,
)

if TYPE_CHECKING:
    from pydantic import BaseModel

    from quotemem.store.writer import RowDelete, RowWrite, Writer, WriteTicket

Row = dict[str, Any]

UnitKind = Literal["message", "memory", "fact", "forgotten"]
ADD_RUNS: Final = ("session_ingestion", "finalize", "publish")
"""The kinds of run an Add is made of."""


@dataclass(frozen=True, slots=True)
class RemovalUnit:
    """What one step reads again and writes whole.

    A ``message`` by the ids of its parts, a ``memory`` with all its versions, a ``fact`` that
    waits for its review, or the tombstones of old forgets (``forgotten``).
    """

    kind: UnitKind
    ids: tuple[str, ...]


@dataclass(slots=True)
class Work:
    """One transaction: its post-images, its deletes and the earlier versions, which are
    written as they are stored."""

    rows: list[RowWrite] = field(default_factory=list["RowWrite"])
    deletes: list[RowDelete] = field(default_factory=list["RowDelete"])
    versions: list[Row] = field(default_factory=list[Row])
    removing: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])
    """The stored rows it rewrites in place or deletes, each proved by ``check_removed``."""
    stones: bool = False

    def __bool__(self) -> bool:
        """Whether there is anything to write."""
        return bool(self.rows or self.deletes or self.versions)


def pages(writer: Writer, query: IndexedQuery) -> Iterator[Row]:
    """Every row of one indexed query."""
    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        yield from page
        if len(page) < MAX_PAGE_SIZE:
            return
        after = page[-1]["object_id"]


def open_adds(writer: Writer, scope_id: str) -> list[Row]:
    """The runs of the scope's Adds that are not saved yet, also one that a stop interrupted
    or that waits for attention: such an Add read the old words and may write them again.

    A reception that a forget overtook is none: its saved words went with the forget and the
    Writer refuses what it would still write, so it only waits for its time to run out."""
    epoch = writer.get_counter(f"erase_epoch:{scope_id}")
    return [run for run in writer.indexed_reader().open_runs(ADD_RUNS, scope_id)
            if not (run["run_kind"] == "session_ingestion" and run["input_ref"] is None
                    and run["admitted_erase_epoch"] != epoch)]


def unfinished(writer: Writer, scope_id: str) -> Literal["add", "attention", "forget"] | None:
    """What of the scope's Adds is not finished: one that is not saved (``add``), one that
    stopped until its next try (``attention``), or the forget work of a saved one, whose request
    is kept sealed until then (``forget``, ``store.owed_adds``).

    One write ends the run that received an Add and keeps its request, so the requests are read
    after the runs: an Add that is saved in between is seen."""
    if adds := open_adds(writer, scope_id):
        return "attention" if any(run["status"] == "manual_attention" for run in adds) else "add"
    return "forget" if writer.indexed_reader().scope_family_controls(
        "add_owed", scope_id, limit=1) else None


def check_owner(writer: Writer, ticket: WriteTicket) -> None:
    """Prove that ``ticket`` is a removal's run in its own scope, and that every Add of the scope
    is finished. The caller holds the write scope, so none can start before the commit.

    Raises:
        QuoteMemError: ``invalid_write_mode`` for another run, ``finalize_pending`` for an
            Add that is not finished.
    """
    run = None if ticket.run_id is None else writer.get_row("run", ticket.run_id)
    body = None if run is None or run["input_ref"] is None else writer.read_logical(
        run["input_ref"], "run_input")
    if run is None or run["status"] != "running" or run["run_kind"] != "entity_update" or (
            not isinstance(body, RemoveKeptRunInputV1)) or ticket.scope_id is None:
        raise QuoteMemError("invalid_write_mode", "Only a removal's run takes values out of rows")
    if unfinished(writer, ticket.scope_id) is not None:
        raise QuoteMemError("finalize_pending", "An Add of the scope is not finished")


def removal_rows(
    writer: Writer, ticket: WriteTicket, units: Sequence[RemovalUnit], finder: RowFinder, *,
    now: int,
) -> Work:
    """What the named units become without their values. A unit without one adds nothing.

    Raises:
        QuoteMemError: ``scope_denied`` for a row of another scope, and the refusals of
            ``value_rows.check_removed``.
    """
    work = Work()
    sequence = writer.get_counter("commit_seq") + 1
    # The rows of all units in one read each: a step spends most of its time between reads.
    messages = [unit for unit in units if unit.kind == "message"]
    writer.read_ahead("evidence", [part for unit in messages for part in unit.ids])
    memories = [identity for unit in units if unit.kind == "memory" for identity in unit.ids]
    if memories:
        _memories(writer, ticket, memories, finder, work, sequence)
    for unit in units:
        if unit.kind == "message":
            _message(writer, ticket, unit, finder, work)
        elif unit.kind == "fact":
            _fact(writer, ticket, unit, work, sequence, now)
    stones = [identity for unit in units if unit.kind == "forgotten" for identity in unit.ids]
    if stones:
        _stones(writer, ticket, stones, finder, work)
    return work


def _own(ticket: WriteTicket, row: Mapping[str, Any] | None) -> Row | None:
    if row is not None and (row["scope_kind"], row["scope_id"]) != (
            ticket.scope_kind, ticket.scope_id):
        raise QuoteMemError("scope_denied", "A removal reads only its own scope")
    return cast("Row | None", row)


def _put(writer: Writer, work: Work, kind: str, row: Row) -> None:
    from quotemem.store.writer import RowWrite

    work.rows.append(RowWrite(kind, writer.parse_row(kind, row)))
    work.removing.add((kind, row["object_id"]))


def _message(writer: Writer, ticket: WriteTicket, unit: RemovalUnit, finder: RowFinder,
             work: Work) -> None:
    parts = [part for row in writer.get_rows("evidence", list(unit.ids))
             if (part := _own(ticket, row)) is not None]
    for part in message_after(writer.withheld_seal(), parts, finder):
        _put(writer, work, "evidence", part)


def _memories(writer: Writer, ticket: WriteTicket, ids: Sequence[str], finder: RowFinder,
              work: Work, sequence: int) -> None:
    from quotemem.store.writer import RowDelete

    seal = writer.withheld_seal()
    versions: dict[str, dict[str, Row]] = {}
    for row in writer.indexed_reader().versions_of(ids):
        versions.setdefault(row["memory_id"], {})[row["object_id"]] = row
    for item in writer.get_rows("item", ids):
        if _own(ticket, item) is None or item is None:
            continue
        before = versions.get(item["object_id"], {})
        after = {identity: found for identity, row in before.items()
                 if (found := version_after(row, finder.at((row,)))) is not None}
        if not after:
            continue
        earlier = [identity for identity in after if identity != item["current_revision_id"]]
        unsealed = set(writer.unsealed("revision", earlier)) if earlier else set[str]()
        for identity in earlier:
            row = after[identity]
            check_removed("revision", before[identity], row, seal=seal)
            work.versions.append(row if identity in unsealed else seal_version(seal, row))
        head = after.get(item["current_revision_id"])
        if head is not None:
            stored = {**head, "commit_seq": sequence} if "commit_seq" in head else head
            _put(writer, work, "revision", stored)
            names = _names(writer, item, before[head["object_id"]], head)
            for name, index in names:
                if index is None:
                    work.deletes.append(RowDelete("entity_name", name["object_id"]))
                    work.removing.add(("entity_name", name["object_id"]))
                elif index != name["annotation_index"]:
                    _put(writer, work, "entity_name", {
                        **name, "annotation_index": index, "commit_seq": sequence})
        _put(writer, work, "item", {
            **item, "commit_seq": sequence,
            "statement_digest": item["statement_digest"] if head is None
            else head["snapshot"]["statement_digest"]})


def _names(writer: Writer, item: Row, before: Row, after: Row) -> list[tuple[Row, int | None]]:
    """Each stored name a memory's head gives, with its place among the names that stay, or
    None for one that goes."""
    from quotemem.store.indexed import EntityNameRows

    if item["lifecycle_state"] != "active":
        return []
    old, new = before["snapshot"]["naming"], after["snapshot"]["naming"]
    places: dict[int, int | None] = {}
    position = 0
    for index, entry in enumerate(old):
        stays = position < len(new) and new[position] == entry
        places[index] = position if stays else None
        position += stays
    return [(row, places[row["annotation_index"]])
            for entity in dict.fromkeys(entry["entity_id"] for entry in old)
            for row in pages(writer, EntityNameRows(
                scope_kind=item["scope_kind"], scope_id=item["scope_id"], entity_id=entity))
            if row["naming_revision_id"] == before["object_id"]]


def _fact(writer: Writer, ticket: WriteTicket, unit: RemovalUnit, work: Work, sequence: int,
          now: int) -> None:
    from quotemem.store.writer import RowWrite

    for row in writer.get_rows("candidate", list(unit.ids)):
        if _own(ticket, row) is not None and row is not None and row["status"] == "pending":
            work.rows.append(RowWrite("candidate", writer.parse_row("candidate", expire_candidate(
                row, commit_seq=sequence, now=now, key=writer.withheld_seal().forgotten_key))))


def _stones(writer: Writer, ticket: WriteTicket, ids: Sequence[str], finder: RowFinder,
            work: Work) -> None:
    """The named tombstones without their values. Where two of an entity then say the same,
    the newer one stays."""
    from quotemem.store.writer import RowDelete

    assert ticket.scope_id is not None
    sequence = writer.get_counter(f"tombstone_seq:{ticket.scope_id}") + 1
    named = set(ids)
    stored = {row["object_id"]: row for row in pages(writer, TombstoneRows(
        scope_kind=cast(ScopeKind, ticket.scope_kind), scope_id=ticket.scope_id,
        after_tombstone_seq=0))}
    changed = {identity: found for identity, row in stored.items() if identity in named and (
        found := stone_after(writer.withheld_seal(), row, finder, sequence)) is not None}
    if not changed:
        return
    kept: dict[tuple[str, str], str] = {}
    for identity, row in sorted(stored.items(), reverse=True,
                                key=lambda pair: (pair[1]["created_at"], pair[0])):
        says = changed.get(identity, row)
        if kept.setdefault((says["entity_id"], says["statement_digest"]), identity) == identity:
            if identity in changed:
                _put(writer, work, "tombstone", says)
        else:
            work.deletes.append(RowDelete("tombstone", identity))
            work.removing.add(("tombstone", identity))
    work.stones = True


# What the cleaner looks for ---------------------------------------------------------------
@dataclass(slots=True)
class Leaving:
    """What of one scope's records leaves with a removal that is under way.

    Attributes:
        finder: What says whether a text of a record holds a value of this user.
        prints: The plain digests of the words that held one, before they changed.
        ids: The ids a client sent that are a value themselves. They stay as they were sent, so
            a record that says one as an id, whole, is no record of a value.
        ready: Whether the scope's rows are done. Until then the cleaner leaves the scope
            alone: what it deleted before could be written again by a review that still waits.
    """

    finder: RowFinder
    prints: Collection[str]
    ids: Collection[str] = ()
    ready: bool = False

    def holds(self, body: BaseModel) -> bool:
        """Whether a record holds a value, or the plain digest of words that held one."""
        return self.values(body.model_dump(mode="json")) or any(
            leaf.value not in self.ids and self.finder.lists(leaf.value)
            for leaf in extract_text_leaves(body))

    def values(self, value: object) -> bool:
        """Whether a decoded value holds such a digest."""
        pending = [value]
        while pending:
            current = pending.pop()
            if isinstance(current, str):
                if current.rpartition(":")[2] in self.prints:
                    return True
            elif isinstance(current, dict):
                pending += cast("dict[str, object]", current).values()
            elif isinstance(current, list):
                pending += cast("list[object]", current)
        return False


_LEAVING: WeakKeyDictionary[Writer, dict[str, Leaving]] = WeakKeyDictionary()
_LOCK = threading.Lock()


def set_leaving(writer: Writer, scope_id: str, leaving: Leaving | None) -> None:
    """Say what of a scope's records leaves, or that nothing does any more."""
    with _LOCK:
        scopes = _LEAVING.setdefault(writer, {})
        if leaving is None:
            scopes.pop(scope_id, None)
        else:
            scopes[scope_id] = leaving


def leaving_of(writer: Writer, scope_id: str) -> Leaving | None:
    """What a removal under way takes out of a scope's records, or None."""
    with _LOCK:
        return _LEAVING.get(writer, {}).get(scope_id)
