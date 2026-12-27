"""Read committed NL (natural-language) rows into the RecallSnapshot projections.

A cold rebuild reads every committed row of the projected kinds; a commit delta
re-reads the rows its transaction wrote or deleted. Both build each projection
through the same constructors (``MemoryRowV2.from_rows`` and its peers), so a
delta root and a cold root of one commit hold the same state.

A memory is projected with its whole version chain, followed from its head
through ``previous_revision_id``; a revision or link whose memory no longer
exists is not read.
"""

from __future__ import annotations

from array import array
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from pydantic_core import from_json

from quotemem.core.entities import MemorySnapshotV2
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import vector_encodings
from quotemem.core.recall_snapshot import (
    EntityDeletion,
    EntityNameDeletion,
    EntityNameRowV1,
    EntityRowV1,
    HeldEvidenceRelease,
    HeldEvidenceV1,
    MemoryDeletion,
    MemoryRowV2,
    RecallSnapshot,
    SourceDeletion,
    SourceRowV2,
    SpentMintV1,
)
from quotemem.core.snapshot_memo import ProjectionSnapshots, StoredSnapshot, remember_unit
from quotemem.store.domain import DOMAIN_ADAPTERS, RevisionRowV2
from quotemem.store.indexed import MAX_PAGE_SIZE, RevisionLinks
from quotemem.store.opening import RowProgress, counted
from quotemem.store.row_cache import sized_copy
from quotemem.store.scope_heads import Postings, remember
from quotemem.store.sealed_rows import is_sealed_version, open_row
from quotemem.store.withheld_bytes import restored_row

if TYPE_CHECKING:
    from quotemem.store.writer import CommittedRows, Writer

Row = Mapping[str, Any]
RowLookup = Callable[[str], Row | None]
"""Return the row of one identity, or None when it does not exist."""
_AUDITED: Final = frozenset({"item", "entity_name"})
"""The kinds whose rows both the name audit and the cold projection read (`ColdRows.read`)."""


@dataclass(frozen=True, slots=True)
class ColdProjections:
    """Every NL projection of a cold root."""

    memories: tuple[MemoryRowV2, ...]
    entities: tuple[EntityRowV1 | SpentMintV1, ...]
    names: tuple[EntityNameRowV1, ...]
    held: tuple[HeldEvidenceV1, ...]


@dataclass(frozen=True, slots=True)
class CommitDelta:
    """The changes of one committed NL transaction."""

    sources: tuple[SourceRowV2 | SourceDeletion, ...]
    memories: tuple[MemoryRowV2 | MemoryDeletion, ...]
    entities: tuple[EntityRowV1 | EntityDeletion | SpentMintV1, ...]
    names: tuple[EntityNameRowV1 | EntityNameDeletion, ...]
    held: tuple[HeldEvidenceV1 | HeldEvidenceRelease, ...]


def strict_row(kind: str, raw: Row) -> dict[str, Any]:
    """Return a stored row's strict JSON image.

    Args:
        kind: The row's kind.
        raw: The row as storage returned it.

    Returns:
        The row parsed by its strict model and dumped as JSON.
    """
    return DOMAIN_ADAPTERS[kind].validate_python(raw).model_dump(mode="json")


def version_chain(item: Row, revision: RowLookup) -> list[Row]:
    """Return a memory's revisions from version 1 to its head.

    Args:
        item: The memory's strict JSON row.
        revision: A revision's strict JSON row by identity.

    Returns:
        The chain followed from the head through ``previous_revision_id``.

    Raises:
        QuoteMemError: ``parity_mismatch`` when a revision of the chain is missing
            or the versions do not descend by one.
    """
    chain: list[Row] = []
    identity: str | None = item["current_revision_id"]
    while identity is not None:
        row = revision(identity)
        if row is None or (chain and row["version"] != chain[-1]["version"] - 1):
            raise QuoteMemError("parity_mismatch", "A stored Item lost a version of its chain")
        chain.append(row)
        identity = row["previous_revision_id"]
    chain.reverse()
    return chain


def revision_links(writer: Writer, revision_id: str) -> list[dict[str, Any]]:
    """Return every stored link a revision carries, in object-id order.

    Args:
        writer: The sole owner, under its mutex.
        revision_id: The source revision.

    Returns:
        The links' strict JSON rows, read in bounded pages.
    """
    reader = writer.indexed_reader()
    query = RevisionLinks(source_revision_id=revision_id)
    rows: list[dict[str, Any]] = []
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        rows.extend(strict_row("link", row) for row in page)
        if len(page) < MAX_PAGE_SIZE:
            return rows
        after = page[-1]["object_id"]


def committed_memory(writer: Writer, memory_id: str) -> MemoryRowV2 | None:
    """Project one memory from its committed rows.

    Args:
        writer: The sole owner, under its mutex.
        memory_id: The memory.

    Returns:
        The memory's projection, or None when it no longer exists.
    """
    raw = writer.get_row("item", memory_id)
    if raw is None:
        return None
    item = strict_row("item", raw)

    def revision(identity: str) -> Row | None:
        found = writer.get_row("revision", identity)
        return None if found is None else strict_row("revision", found)

    with vector_encodings():
        # The head snapshot's vector is encoded, decoded and digested again by
        # the projection's own parity proof; it is formatted once.
        return MemoryRowV2.from_rows(
            item, version_chain(item, revision), lambda identity: revision_links(writer, identity),
        )


class ColdRows:
    """One boot's stored rows, each read and checked once, for the name audit and the cold root.

    `revisions` proves every revision's digest on its stored text and keeps that text; the
    vectors, which the audit does not read, are decoded by `memories`, which validates every
    revision and keeps one decoding for its projection, its unit vector and a forget's walk.
    """

    def __init__(
        self, writer: Writer | None = None, *, progress: RowProgress | None = None,
    ) -> None:
        self.progress = progress
        self.complete = False
        self.writer = writer
        self.epoch = writer.storage_epoch if writer is not None else None
        self.snapshots = ProjectionSnapshots()
        self.rows: dict[str, Row] = {}
        """Each validated revision's strict row by id, its snapshot as canonical text."""
        self._proven: deque[tuple[Row, StoredSnapshot]] = deque()
        self._vectors: dict[str, array[float]] = {}
        self._read: dict[str, list[Row]] = {}

    def current(self, writer: Writer) -> bool:
        """Require a completed audit on this exact Writer with no intervening mutation."""
        return self.complete and self.writer is writer and self.epoch == writer.storage_epoch

    def read(self, kind: str) -> Iterable[Row]:
        """Every stored row of a kind but ``revision``; the audited kinds are read once."""
        assert self.writer is not None
        if kind not in _AUDITED:
            return counted(self.writer.indexed_reader().cold_rows(kind), self.progress)
        if kind not in self._read:
            self._read[kind] = list(self.writer.indexed_reader().cold_rows(kind))
        return self._read[kind]

    def revisions(self) -> list[tuple[str, Mapping[str, Any]]]:
        """Read every stored revision and prove its digest.

        Returns:
            Each revision's id and its snapshot's fields. The vector of a snapshot proven on
            its stored text is not decoded: an empty list stands in its place.
        """
        assert self.writer is not None
        rows = self.writer.indexed_reader().cold_revisions()
        return [(row["object_id"], self.record(row)) for row in counted(rows, self.progress)]

    def record(self, row: Row) -> Mapping[str, Any]:
        """Prove one revision's digest and return its snapshot's fields.

        Args:
            row: The revision, its ``snapshot`` as the column's text or as a mapping.
        """
        column = row["snapshot"]
        if isinstance(column, str):
            stored = StoredSnapshot.read(column, row["content_hash"])
            if stored is not None and not is_sealed_version({"snapshot": stored.fields}):
                self._proven.append(({**row, "snapshot": None}, stored))
                return stored.fields
            row = {**row, "snapshot": from_json(from_json(column, cache_strings=False),
                                                cache_strings=False)}
        return self._ordinary(row)

    def _ordinary(self, row: Row) -> Mapping[str, Any]:
        """Open, validate and keep one revision through the ordinary reader and encoder."""
        opened = dict(row)
        if self.writer is not None and self.epoch is not None:
            self.writer.cover_revision(self.epoch, *sized_copy(opened))
            opened = open_row(self.writer.withheld_seal, "revision", opened)
        self._keep(opened)
        return opened["snapshot"]

    def _keep(self, row: Row) -> None:
        revision = RevisionRowV2.model_validate(row, context=self.snapshots)
        strict = revision.model_dump(mode="json", exclude={"snapshot"})
        strict["snapshot"] = self.snapshots.text(revision.content_hash)
        self.rows[revision.object_id] = strict

    def _decode(self) -> None:
        """Validate every revision `record` only proved, decoding its vector once."""
        def pending() -> Iterable[tuple[Row, StoredSnapshot]]:
            while self._proven:
                yield self._proven.popleft()

        for row, stored in counted(pending(), self.progress):
            numbers = stored.numbers()
            if numbers is None:
                self._ordinary({**row, "snapshot": from_json(stored.text)})
                continue
            self.snapshots.expect(row["content_hash"], stored)
            self._keep({**row, "snapshot": {**stored.fields, "embedding": numbers}})
            vector = self._vectors[row["object_id"]] = array("d", numbers)
            if self.writer is not None and self.epoch is not None:
                self.writer.cover_revision(
                    self.epoch, {**row, "snapshot": {**stored.fields, "embedding": vector}},
                    stored.size)

    def memories(self, rows: Callable[[str], Iterable[Row]]) -> tuple[MemoryRowV2, ...]:
        """Join the verified version chains to their items and carried links."""
        self._decode()
        links: dict[str, list[dict[str, Any]]] = {}
        for raw in rows("link"):
            link = strict_row("link", raw)
            links.setdefault(link["source_revision_id"], []).append(link)

        def carried(identity: str) -> list[dict[str, Any]]:
            return links.get(identity, [])

        memories: list[MemoryRowV2] = []
        scopes: dict[tuple[str, str], list[Row]] = {}
        with self.snapshots.projecting():
            for raw in counted(rows("item"), self.progress):
                item = strict_row("item", raw)
                memories.append(
                    MemoryRowV2.from_rows(item, version_chain(item, self.rows.get), carried),
                )
                vector = self._vectors.get(item["current_revision_id"])
                if vector is not None and (snapshot := self._head(item)) and not snapshot.erased:
                    remember_unit(snapshot, vector)
                if self.writer is not None:
                    scopes.setdefault((item["scope_kind"], item["scope_id"]), []).append(item)
            if self.writer is not None and self.epoch is not None:
                for scope, items in scopes.items():
                    table = Postings(tuple(sorted(items, key=lambda item: item["object_id"])))
                    for place, item in enumerate(table.items):
                        snapshot = self._head(item)
                        if snapshot is None:
                            break
                        table.add(place, self.rows[item["current_revision_id"]]["evidence_ids"],
                                  snapshot.verdict_ref)
                    else:
                        remember(self.writer, self.epoch, scope, table)
        return tuple(memories)

    def _head(self, item: Row) -> MemorySnapshotV2 | None:
        """The decoded head of an item, inside ``projecting``."""
        head = self.rows[item["current_revision_id"]]
        return self.snapshots.proved(head["snapshot"], head["content_hash"])


def cold_projections(
    rows: Callable[[str], Iterable[Row]], audited: ColdRows | None = None,
) -> ColdProjections:
    """Project every committed memory, active entity, spent declaration, name and hold.

    Args:
        rows: Every stored row of a kind.
        audited: The rows of the same Writer and storage epoch, their revisions read.

    Returns:
        The NL projections of a cold root.
    """
    if audited is None:
        audited = ColdRows()
        for raw in rows("revision"):
            audited.record(raw)
    memories = audited.memories(rows)
    entities = tuple(
        EntityRowV1.from_row(row) if row["state"] == "active" else SpentMintV1.from_row(row)
        for row in (strict_row("entity", raw) for raw in rows("entity"))
        if row["state"] == "active" or row["mint_key"] is not None
    )
    names = tuple(EntityNameRowV1.from_row(strict_row("entity_name", raw))
                  for raw in rows("entity_name"))
    held = tuple(
        HeldEvidenceV1.from_candidate(row)
        for row in (strict_row("candidate", raw) for raw in rows("candidate"))
        if row["hold_evidence"]
    )
    return ColdProjections(memories, entities, names, held)


def commit_delta(writer: Writer, root: RecallSnapshot, commit: CommittedRows) -> CommitDelta:
    """Prove one committed transaction's rows against storage and project its changes.

    Every written row must equal its stored post-image and every deleted row
    must be gone. A memory is re-projected from its committed rows when the
    transaction wrote or deleted it, one of its revisions or a link one of its
    revisions carries.

    Args:
        writer: The sole owner, under its mutex, right after the commit.
        root: The root the delta applies to.
        commit: The committed transaction.

    Returns:
        The projection changes; a deletion only for a projected row.

    Raises:
        QuoteMemError: ``parity_mismatch`` when storage differs from the committed
            rows or a written link lost its source revision.
    """
    sources: list[SourceRowV2 | SourceDeletion] = []
    entities: list[EntityRowV1 | EntityDeletion | SpentMintV1] = []
    names: list[EntityNameRowV1 | EntityNameDeletion] = []
    held: list[HeldEvidenceV1 | HeldEvidenceRelease] = []
    memory_ids: set[str] = set()
    revisions: dict[str, Row] = {}
    links: list[Row] = []
    for kind, row, deleted in (
        *((kind, row, False) for kind, row in commit.written),
        *((kind, row, True) for kind, row in commit.deleted),
    ):
        identity = row["object_id"]
        stored = writer.get_row(kind, identity)
        if (stored is not None) if deleted else (stored != row):
            raise QuoteMemError("parity_mismatch", "Committed rows differ from storage")
        if kind == "evidence":
            sources.append(SourceDeletion(identity) if deleted else SourceRowV2.from_evidence(
                restored_row(writer.withheld_seal(), row)))
        elif kind == "item":
            memory_ids.add(identity)
        elif kind == "revision":
            memory_ids.add(row["memory_id"])
            revisions[identity] = row
        elif kind == "link":
            links.append(row)
        elif kind == "entity":
            if not deleted and row["state"] == "active":
                entities.append(EntityRowV1.from_row(row))
            elif not deleted and row["mint_key"] is not None:
                # Also for an entity minted and erased in this one transaction.
                entities.append(SpentMintV1.from_row(row))
            elif root.get_entity(identity) is not None:
                entities.append(EntityDeletion(identity))
        elif kind == "entity_name":
            names.append(EntityNameDeletion(identity) if deleted else EntityNameRowV1.from_row(row))
        elif kind == "candidate":
            if not deleted and row["hold_evidence"]:
                held.append(HeldEvidenceV1.from_candidate(row))
            elif root.get_hold(identity) is not None:
                held.append(HeldEvidenceRelease(identity))
    for link in links:
        source = revisions.get(link["source_revision_id"]) or writer.get_row(
            "revision", link["source_revision_id"],
        )
        if source is None:
            raise QuoteMemError("parity_mismatch", "A committed link lost its source revision")
        memory_ids.add(source["memory_id"])
    memories: list[MemoryRowV2 | MemoryDeletion] = []
    for identity in sorted(memory_ids):
        memory = committed_memory(writer, identity)
        if memory is not None:
            memories.append(memory)
        elif root.get_memory(identity) is not None:
            memories.append(MemoryDeletion(identity))
    return CommitDelta(
        tuple(sources), tuple(memories), tuple(entities), tuple(names), tuple(held),
    )
