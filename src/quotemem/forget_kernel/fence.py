"""Check a forget plan's reads for changes before it commits."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

type ChangeKind = str
"""What changed since a plan's read point: a memory it reads, an Evidence it reads, a
tombstone of its facts, an entity it names, or a new memory stating one of its facts."""


@dataclass(frozen=True, slots=True)
class MemoryState:
    """A memory as the change check reads it: its scope, the commits of its item and head
    rows, and the ranges its head quotes (Evidence id, byte start, byte end)."""

    scope_id: str
    item_seq: int
    head_seq: int | None
    quotes: tuple[tuple[str, int, int], ...] = ()


@dataclass(frozen=True, slots=True)
class WithheldRange:
    """A withheld byte range and the ``admitted_erase_epoch`` of the forget that withheld it
    (None when unknown). Withheld ranges carry no commit of their own."""

    byte_start: int
    byte_end: int
    run_epoch: int | None


@dataclass(frozen=True, slots=True)
class EvidenceState:
    """An Evidence row as the change check reads it."""

    scope_id: str
    active: bool
    withheld: tuple[WithheldRange, ...] = ()


@dataclass(frozen=True, slots=True)
class TombstoneState:
    """A tombstone as the change check reads it: its statement digest, cited Evidence and the
    ``admitted_erase_epoch`` of the forget that wrote it (None when unknown)."""

    statement_digest: str
    sources: tuple[str, ...] = ()
    run_epoch: int | None = None


class ChangeReader(Protocol):
    """Reads the rows a plan read, by id, with their commit sequence numbers."""

    def memory(self, memory_id: str) -> MemoryState | None:
        """The memory, or None when it is gone."""
        ...

    def evidence(self, evidence_id: str) -> EvidenceState | None:
        """The Evidence row, or None when it is gone."""
        ...

    def tombstones_after(self, scope_id: str, tombstone_seq: int) -> Iterable[TombstoneState]:
        """The scope's tombstones with a ``tombstone_seq`` above ``tombstone_seq``."""
        ...

    def entity_seq(self, entity_id: str) -> int | None:
        """The ``commit_seq`` of the entity's row, or None when it has none."""
        ...

    def stating(self, scope_id: str, digest: str) -> Iterable[tuple[str, int | None]]:
        """The memories whose statement digest is ``digest``, with their head's commit."""
        ...


@dataclass(frozen=True, slots=True)
class Change:
    """The first change since a plan's read point that the plan cannot stand: its kind and the
    id of the row."""

    kind: ChangeKind
    ref: str


@dataclass(frozen=True, slots=True)
class PlanReads:
    """What a plan read: the memories it targets, lists or rewords; the Evidence it reads whole;
    the sentences it reads beyond the memories' quotes; the statement digests of its facts and
    the entities its names and tombstones concern."""

    memories: frozenset[str] = frozenset()
    evidence: frozenset[str] = frozenset()
    spans: tuple[tuple[str, int, int], ...] = ()
    digests: frozenset[str] = frozenset()
    entities: frozenset[str] = frozenset()


def unchanged_since(
    reader: ChangeReader, scope_id: str, reads: PlanReads, *, read_seq: int, read_epoch: int,
    read_tombstone_seq: int | None,
) -> Change | None:
    """None when nothing the plan read changed after its read point, else the first change.

    Ordered by sequence numbers and erase epochs only, never by a clock (the read point and its
    epoch and tombstone point are read together):

    - every memory read exists in the scope, and its item and head rows were written at or
      before the read point; the ranges its head quotes are read too;
    - every Evidence read exists in the scope and is active; one read whole holds no range
      withheld since the read point, and one read through ranges holds none that overlaps or touches
      a range read: a range counts as withheld since the read point when the forget that withheld it
      was admitted at or after the epoch read with the read point (or is unknown);
    - no tombstone after the plan's tombstone point states one of its facts or cites an
      Evidence it reads whole; without a tombstone point, every tombstone whose forget was
      admitted at or after the epoch read with the read point (or is unknown) counts;
    - no entity it names was written after the read point;
    - no memory outside the plan that states one of its facts has a head written after the
      read point
      (or an unknown one).
    """
    ranges: dict[str, list[tuple[int, int]]] = {}
    for evidence_id, start, end in reads.spans:
        ranges.setdefault(evidence_id, []).append((start, end))
    for memory_id in sorted(reads.memories):
        memory = reader.memory(memory_id)
        if memory is None or memory.scope_id != scope_id or memory.item_seq > read_seq or (
                memory.head_seq is None or memory.head_seq > read_seq):
            return Change("memory", memory_id)
        for evidence_id, start, end in memory.quotes:
            ranges.setdefault(evidence_id, []).append((start, end))
    for evidence_id in sorted(reads.evidence | ranges.keys()):
        row = reader.evidence(evidence_id)
        if row is None or row.scope_id != scope_id or not row.active:
            return Change("evidence", evidence_id)
        read = ranges.get(evidence_id, [])
        for held in row.withheld:
            if held.run_epoch is not None and held.run_epoch < read_epoch:
                continue
            if evidence_id in reads.evidence or any(
                    held.byte_start <= end and held.byte_end >= start for start, end in read):
                return Change("evidence", evidence_id)
    for stone in reader.tombstones_after(scope_id, read_tombstone_seq or 0):
        if read_tombstone_seq is None and stone.run_epoch is not None and (
                stone.run_epoch < read_epoch):
            continue
        if stone.statement_digest in reads.digests or reads.evidence.intersection(stone.sources):
            return Change("tombstone", stone.statement_digest)
    for entity_id in sorted(reads.entities):
        seq = reader.entity_seq(entity_id)
        if seq is not None and seq > read_seq:
            return Change("entity", entity_id)
    for digest in sorted(reads.digests):
        for memory_id, head_seq in reader.stating(scope_id, digest):
            if memory_id not in reads.memories and (head_seq is None or head_seq > read_seq):
                return Change("stated", memory_id)
    return None
