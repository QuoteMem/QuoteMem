"""What a person can read of one scope, computed from its rows before and after a transaction.

Every page, list and answer renders four kinds of entry: a current or past memory, a version
of one in its history, a name, and the readable bytes of a stored message part. `ReadableRows`
computes each from rows with the predicates the reads themselves call
(`quotemem.core.readability`, and the history's own rules for earlier versions). `footprint`
compares the two states of a transaction and returns the entries it would change, each as it
is and as it would be; an entry that stays as it is is never part of a footprint. Run over a
plan that is not written, it says what the plan would do.

A forget's withheld bytes change only the message part they lie in, so a changed row reaches
few entries and the cost follows the transaction, never the size of the scope. Nothing here
reads a forget request, compares words or asks a model; an entry holds digests and byte
ranges, never text.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, NamedTuple, cast

from quotemem.core.entities import (
    EndedV1,
    LinkType,
    MemoryKind,
    QuoteSpanV1,
    RevisionOp,
    RevisionReason,
)
from quotemem.core.readability import CorrectionRef, IncomingLink, Readability, WorldMemory
from quotemem.core.recall_snapshot import MemoryLinkV2
from quotemem.core.semantic import AnchorV1, ScopeKind, TimeGranularity
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    EntityNameRows,
    IndexedQuery,
    LinkTargetRows,
    RevisionLinks,
)

if TYPE_CHECKING:
    from quotemem.store.domain import RevisionRowV2
    from quotemem.store.writer import Writer

type Row = Mapping[str, Any]
type RowKey = tuple[str, str]
type Change = tuple[str, Row | None, Row | None]
"""A row a transaction writes or deletes: its kind, its stored image and its image after."""
type EntryKey = tuple[EntryKind, *tuple[str, ...]]
"""An entry's kind with the ids of `EntryDiff.key`."""

EVIDENCE: Final = "evidence"
ITEM: Final = "item"
REVISION: Final = "revision"
LINK: Final = "link"
ENTITY_NAME: Final = "entity_name"
READABLE_KINDS: Final = frozenset({EVIDENCE, ITEM, REVISION, LINK, ENTITY_NAME})
"""The kinds whose rows decide what a person can read."""

_ACTIVE: Final = "active"
_HISTORICAL: Final = "historical"
_SUPERSEDES: Final = "supersedes"
_CORRECTS: Final = "corrects_history"
_CONTRADICTS: Final = "contradicts"
_CONTRADICTION: Final = "contradiction"
_STATE: Final = "state"
CURRENT: Final = "current"
CONTRADICTED: Final = "contradicted"
"""A current state memory that another current one contradicts, as "I no longer visit her" does
"I visit her" when the review ended neither. Only the other one tells that this one may be over:
the List calls it possibly outdated when the other rests on a newer message."""
_OBSERVED: Final = "source_observed_at"


class EntryKind(StrEnum):
    """What a person reads: a memory, a version in its history, a name, a message part."""

    MEMORY = "memory"
    VERSION = "version"
    NAME = "name"
    EVIDENCE = "evidence"


@dataclass(frozen=True, slots=True)
class EntryDiff:
    """One readable entry a transaction changes; None is "not readable".

    ``before`` and ``after`` hold no content: a memory's bucket (`CURRENT`, `CONTRADICTED` or
    ``past``), statement digest and end; a version's statement digest; a name's presence; a message
    part's readable ranges with the digest of their bytes.
    """

    kind: EntryKind
    key: tuple[str, ...]
    """(memory), (memory, revision), (entity, digest of the name) or (message part)."""
    before: tuple[object, ...] | None
    after: tuple[object, ...] | None
    memories: tuple[str, ...] = ()
    """For a name, the memories that gave it before."""


def returns(diff: EntryDiff) -> bool:
    """Whether a memory or a version of one would show again, or a contradicted memory would
    stand as if nothing had ever spoken against it."""
    if diff.after is None or diff.kind not in (EntryKind.MEMORY, EntryKind.VERSION):
        return False
    return diff.before is None or diff.before[0] == CONTRADICTED and diff.after[0] == CURRENT


# The two states of the rows ---------------------------------------------------------------------


class StoredRows:
    """The scope's stored rows, each read at most once."""

    def __init__(self, writer: Writer, scope_kind: ScopeKind, scope_id: str) -> None:
        self.writer = writer
        self.scope_kind: ScopeKind = scope_kind
        self.scope_id = scope_id
        self._rows: dict[RowKey, Row | None] = {}
        self._pages: dict[tuple[str, str], tuple[Row, ...]] = {}

    def load(self, kind: str, ids: Iterable[str]) -> None:
        """Read several rows together."""
        missing = [key for key in dict.fromkeys(ids) if (kind, key) not in self._rows]
        for key, row in zip(missing, self.writer.get_rows(kind, missing), strict=True):
            self._rows[kind, key] = row

    def get(self, kind: str, object_id: str) -> Row | None:
        """One stored row, or None."""
        key = kind, object_id
        if key not in self._rows:
            self._rows[key] = self.writer.get_row(kind, object_id)
        return self._rows[key]

    def _paged(self, key: tuple[str, str], query: IndexedQuery) -> tuple[Row, ...]:
        if key not in self._pages:
            reader, rows, after = self.writer.indexed_reader(), list[Row](), None
            while True:
                page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
                rows.extend(page)
                if len(page) < MAX_PAGE_SIZE:
                    break
                after = page[-1]["object_id"]
            self._pages[key] = tuple(rows)
        return self._pages[key]

    def links_of(self, revision_id: str) -> tuple[Row, ...]:
        """The links one revision carries."""
        return self._paged(("source", revision_id), RevisionLinks(source_revision_id=revision_id))

    def links_to(
        self, link_type: LinkType, target: str,
    ) -> tuple[Row, ...]:
        """The links of one type that name one memory or revision."""
        return self._paged((link_type, target), LinkTargetRows(
            scope_kind=self.scope_kind, scope_id=self.scope_id, link_type=link_type,
            target_key=target))

    def names_of(self, entity_id: str) -> tuple[Row, ...]:
        """The name rows of one entity."""
        return self._paged(("name", entity_id), EntityNameRows(
            scope_kind=self.scope_kind, scope_id=self.scope_id, entity_id=entity_id))


class RowsAfter:
    """The same rows as a transaction would leave them."""

    def __init__(
        self, stored: StoredRows, written: Mapping[RowKey, Row], deleted: Iterable[RowKey],
    ) -> None:
        self.stored, self.written, self.deleted = stored, written, frozenset(deleted)
        self._links: dict[tuple[str, str], list[Row]] = {}
        self._names: dict[str, list[Row]] = {}
        for (kind, _), row in written.items():
            if kind == LINK:
                for key in (("source", row["source_revision_id"]),
                            (row["link_type"], row["target_key"])):
                    self._links.setdefault(key, []).append(row)
            elif kind == ENTITY_NAME:
                self._names.setdefault(row["entity_id"], []).append(row)

    def changes(self, kind: str, object_id: str) -> bool:
        """Whether the transaction writes or deletes this row."""
        return (kind, object_id) in self.written or (kind, object_id) in self.deleted

    def get(self, kind: str, object_id: str) -> Row | None:
        """One row after the transaction, or None."""
        if (kind, object_id) in self.deleted:
            return None
        found = self.written.get((kind, object_id))
        return self.stored.get(kind, object_id) if found is None else found

    def _left(self, kind: str, rows: Iterable[Row]) -> Iterator[Row]:
        return (row for row in rows if not self.changes(kind, row["object_id"]))

    def links_of(self, revision_id: str) -> tuple[Row, ...]:
        """The links one revision carries."""
        new = self.changes("revision", revision_id) and (
            self.stored.get("revision", revision_id) is None)
        return (*self._left("link", () if new else self.stored.links_of(revision_id)),
                *self._links.get(("source", revision_id), ()))

    def links_to(
        self, link_type: LinkType, target: str,
    ) -> tuple[Row, ...]:
        """The links of one type that name one memory or revision."""
        return (*self._left("link", self.stored.links_to(link_type, target)),
                *self._links.get((link_type, target), ()))

    def names_of(self, entity_id: str) -> tuple[Row, ...]:
        """The name rows of one entity."""
        return (*self._left("entity_name", self.stored.names_of(entity_id)),
                *self._names.get(entity_id, ()))


# What one state lets a person read --------------------------------------------------------------


class _Bytes(NamedTuple):
    byte_start: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class _Part:
    """An Evidence part's header, as the predicates read it."""

    object_id: str
    scope_kind: str
    scope_id: str
    state: str
    route_state: str
    expires_at: int | None
    withheld_spans: tuple[_Bytes, ...]

    @classmethod
    def of(cls, row: Row) -> _Part:
        return cls(row["object_id"], row["scope_kind"], row["scope_id"], row["state"],
                   row["route_state"], row["expires_at"],
                   tuple(_Bytes(span["byte_start"], span["byte_end"])
                         for span in row["withheld_spans"]))


class _Wording(NamedTuple):
    statement_digest: str


@dataclass(frozen=True, slots=True)
class _Version:
    """One memory version, as the predicates and the history's rules read it."""

    object_id: str
    memory_id: str
    version: int
    op: RevisionOp
    previous: str | None
    reason: RevisionReason
    commit_seq: int
    statement: str
    snapshot: _Wording
    quote_spans: tuple[QuoteSpanV1, ...]
    support_groups: tuple[tuple[int, ...], ...]
    kind: MemoryKind
    valid_from: int | None
    valid_to: int | None
    time_granularity: TimeGranularity
    anchored_from: AnchorV1
    named: tuple[str, ...]

    @classmethod
    def of(cls, row: Row) -> _Version:
        snapshot = cast(Row, row["snapshot"])
        return cls(
            object_id=row["object_id"], memory_id=row["memory_id"], version=row["version"],
            op=row["op"], previous=row["previous_revision_id"], reason=row["reason_code"],
            commit_seq=row["commit_seq"], statement=snapshot["statement"],
            snapshot=_Wording(snapshot["statement_digest"]),
            quote_spans=tuple(QuoteSpanV1.model_construct(
                evidence_id=span["evidence_id"], byte_start=span["byte_start"],
                byte_end=span["byte_end"]) for span in snapshot["quote_spans"]),
            support_groups=tuple(tuple(group) for group in snapshot["support_groups"]),
            kind=snapshot["kind"], valid_from=snapshot["valid_from"],
            valid_to=snapshot["valid_to"], time_granularity=snapshot["time_granularity"],
            anchored_from=AnchorV1.model_validate(snapshot["anchored_from"]),
            named=tuple(dict.fromkeys(name["entity_id"] for name in snapshot["naming"])),
        )


class _Naming(NamedTuple):
    naming_memory_id: str
    naming_revision_id: str


class _Holder(NamedTuple):
    lifecycle_state: str
    current_revision_id: str


class ReadableRows:
    """The readable entries of one state of a scope's rows, at one clock value.

    It serves `quotemem.core.readability.WorldIndex`, so a past memory is decided by the same
    function, over the same links, as in a list. ``base`` is the state before the transaction:
    what the transaction does not change is read from it.
    """

    def __init__(
        self, rows: StoredRows | RowsAfter, now: int, base: ReadableRows | None = None,
    ) -> None:
        self.rows, self._base = rows, base
        stored = rows.stored if isinstance(rows, RowsAfter) else rows
        self.read = Readability(stored.scope_kind, stored.scope_id, now, self.part)
        self._parts: dict[str, _Part | None] = {}
        self._versions: dict[str, _Version | None] = {}
        self._told_from: dict[str, int] = {}

    def _same(self, kind: str, object_id: str) -> ReadableRows | None:
        """The state before, when the transaction leaves this row as it is."""
        return self._base if isinstance(self.rows, RowsAfter) and not self.rows.changes(
            kind, object_id) else None

    def part(self, evidence_id: str) -> _Part | None:
        """An Evidence part's header, or None."""
        if (base := self._same("evidence", evidence_id)) is not None:
            return base.part(evidence_id)
        if evidence_id not in self._parts:
            row = self.rows.get("evidence", evidence_id)
            self._parts[evidence_id] = None if row is None else _Part.of(row)
        return self._parts[evidence_id]

    def version(self, revision_id: str) -> _Version | None:
        """One version, or None."""
        if (base := self._same("revision", revision_id)) is not None:
            return base.version(revision_id)
        if revision_id not in self._versions:
            row = self.rows.get("revision", revision_id)
            self._versions[revision_id] = None if row is None else _Version.of(row)
        return self._versions[revision_id]

    def head(self, memory_id: str) -> _Version | None:
        """The current version of a memory, or None."""
        item = self.rows.get("item", memory_id)
        return None if item is None else self.version(item["current_revision_id"])

    def chain(self, memory_id: str) -> Iterator[_Version]:
        """A memory's versions, the current one first."""
        version = self.head(memory_id)
        while version is not None:
            yield version
            version = None if version.previous is None else self.version(version.previous)

    def told_from(self, memory_id: str) -> int:
        """The first version of a memory its history still tells: an erasure and a forget's
        rewording end what came before them, and a forget may write where the history starts."""
        from quotemem.publication.history import erased_through, reworded_through

        if memory_id not in self._told_from:
            item = self.rows.get("item", memory_id)
            # The history's rules read a version's number, op and statement digest only.
            chain = cast("Sequence[RevisionRowV2]", tuple(self.chain(memory_id)))
            self._told_from[memory_id] = max(
                erased_through(chain) + 1, reworded_through(chain),
                0 if item is None else item.get("history_from") or 0)
        return self._told_from[memory_id]

    # The links world visibility follows

    def memory(self, memory_id: str) -> WorldMemory | None:
        """A memory as world visibility reads it, or None (`WorldIndex`)."""
        item, head = self.rows.get("item", memory_id), self.head(memory_id)
        if item is None or head is None:
            return None
        targets = {
            link["target_key"] for version in self.chain(memory_id)
            for link in self.rows.links_of(version.object_id)
            if link["link_type"] == _CORRECTS
        } if item["lifecycle_state"] == _HISTORICAL else set[str]()
        ended = item.get("ended")
        return WorldMemory(
            memory_id, item["lifecycle_state"], head.object_id, head.reason, head,
            tuple(MemoryLinkV2.from_row(link) for link in self.rows.links_of(head.object_id)),
            tuple(sorted(targets)), None if ended is None else EndedV1.model_validate(ended),
        )

    def head_memory(self, revision_id: str) -> WorldMemory | None:
        """The memory whose current version is this one, or None (`WorldIndex`)."""
        version = self.version(revision_id)
        if version is None:
            return None
        head = self.head(version.memory_id)
        return self.memory(version.memory_id) if head is version else None

    def incoming(self, memory_id: str) -> Sequence[IncomingLink]:
        """The links of current versions that end a memory (`WorldIndex`)."""
        found: list[IncomingLink] = []
        for link in self.rows.links_to("supersedes", memory_id):
            source = self.version(link["source_revision_id"])
            if source is None or self.head(source.memory_id) is not source:
                continue
            basis = link["effective_basis"]
            found.append(IncomingLink(
                link["object_id"], source.memory_id, link["relation"], link["effective_at"],
                # The day only orders equal ends; it never decides whether one exists.
                basis, "DAY" if basis == _OBSERVED else None,
            ))
        return found

    def corrections(self, revision_id: str) -> Sequence[CorrectionRef]:
        """The memories that correct one version's history (`WorldIndex`)."""
        found: dict[str, CorrectionRef] = {}
        for link in self.rows.links_to("corrects_history", revision_id):
            source = self.version(link["source_revision_id"])
            item = None if source is None else self.rows.get("item", source.memory_id)
            if source is None or item is None or item["lifecycle_state"] != _HISTORICAL:
                continue
            *_, first = self.chain(source.memory_id)
            found[source.memory_id] = CorrectionRef(source.memory_id, first.commit_seq)
        return list(found.values())

    # What decides other memories' entries

    def standing(self, memory_id: str) -> tuple[str, str, str, bool] | None:
        """All another memory's visibility reads of this one: its lifecycle, its current
        version, how that was reached and whether it is readable."""
        item, head = self.rows.get("item", memory_id), self.head(memory_id)
        return None if item is None or head is None else (
            item["lifecycle_state"], head.object_id, head.reason, self.read.p_ver(head))

    def ends(self, memory_id: str) -> set[str]:
        """The memories the current version of this one ends, corrects or contradicts."""
        head = self.head(memory_id)
        return set[str]() if head is None else {
            target for link in self.rows.links_of(head.object_id)
            if (target := self.target(link)) is not None
        }

    def target(self, link: Row) -> str | None:
        """The memory a link names, when it ends, corrects or contradicts one."""
        if link["link_type"] in {_SUPERSEDES, _CONTRADICTS}:
            return cast(str, link["target_key"])
        if link["link_type"] != _CORRECTS:
            return None
        version = self.version(link["target_key"])
        return None if version is None else version.memory_id

    def correctors(self, memory_id: str) -> set[str]:
        """The memories shown in place of this one's current version."""
        item, head = self.rows.get("item", memory_id), self.head(memory_id)
        return set[str]() if item is None or head is None or (
            item["lifecycle_state"] == _ACTIVE
        ) else {ref.memory_id for ref in self.corrections(head.object_id)}

    def names(self, memory_id: str) -> set[EntryKey]:
        """The names the current version of a memory gives."""
        head = self.head(memory_id)
        return set[EntryKey]() if head is None else {
            name_key(row) for entity in head.named for row in self.rows.names_of(entity)
            if row["naming_memory_id"] == memory_id
        }

    # The entries

    def entry(self, key: EntryKey) -> tuple[object, ...] | None:
        """One entry's value (`EntryDiff`), or None when a person cannot read it."""
        match key[0]:
            case EntryKind.MEMORY:
                return self._memory_entry(key[1])
            case EntryKind.VERSION:
                return self._version_entry(key[1], key[2])
            case EntryKind.NAME:
                return (EntryKind.NAME,) if self.givers(key) else None
            case EntryKind.EVIDENCE:
                return self._part_entry(key[1])

    def _memory_entry(self, memory_id: str) -> tuple[object, ...] | None:
        item, head = self.rows.get("item", memory_id), self.head(memory_id)
        if item is None or head is None or not self.read.p_ver(head):
            return None
        wording = head.snapshot.statement_digest
        if self.read.p_mem(item["lifecycle_state"], head):
            return CONTRADICTED if self._contradicted(memory_id, head) else CURRENT, wording, None
        if (world := self.memory(memory_id)) is None:
            return None
        past = self.read.p_past(world, self)
        if past is None and not self.read.p_replaced(world, self):
            return None
        return "past", wording, None if past is None or past.end is None else past.end.at

    def _contradicted(self, memory_id: str, head: _Version) -> bool:
        """Whether a current memory stored for that contradiction says this one no longer
        holds, and this one still says what it said then: one reworded to agree does not."""
        if head.kind != _STATE:
            return False
        for link in self.rows.links_to("contradicts", memory_id):
            source = self.version(link["source_revision_id"])
            item = None if source is None else self.rows.get("item", source.memory_id)
            if source is None or item is None or (
                    item["current_revision_id"] != source.object_id
                    or not self.read.p_mem(item["lifecycle_state"], source)):
                continue
            found = [version.commit_seq for version in self.chain(source.memory_id)
                     if version.reason == _CONTRADICTION]
            then = next((version for version in self.chain(memory_id)
                         if found and version.commit_seq < min(found)), head)
            if found and then.snapshot.statement_digest == head.snapshot.statement_digest:
                return True
        return False

    def _version_entry(self, memory_id: str, revision_id: str) -> tuple[object, ...] | None:
        version = self.version(revision_id)
        if version is None or self.rows.get("item", memory_id) is None or (
            version.version < self.told_from(memory_id) or not self.read.p_ver(version)
        ):
            return None
        return (version.snapshot.statement_digest,)

    def _part_entry(self, evidence_id: str) -> tuple[object, ...] | None:
        part, row = self.part(evidence_id), self.rows.get("evidence", evidence_id)
        if part is None or row is None or not self.read.p_src(part):
            return None
        data, start = cast(str, row["text"]).encode("utf-8"), cast(int, row["byte_start"])
        ranges = tuple(remaining([(start, row["byte_end"])], part.withheld_spans))
        content = hashlib.sha256()
        for low, high in ranges:
            content.update(data[low - start:high - start])
        return (ranges, content.hexdigest()) if ranges else None

    def givers(self, key: EntryKey) -> tuple[str, ...]:
        """The memories that give one name."""
        return tuple(sorted({
            row["naming_memory_id"] for row in self.rows.names_of(key[1])
            if name_key(row) == key and self._gives(row)}))

    def _gives(self, row: Row) -> bool:
        item = self.rows.get("item", row["naming_memory_id"])
        return self.read.p_name(
            _Naming(row["naming_memory_id"], row["naming_revision_id"]),
            None if item is None else _Holder(item["lifecycle_state"],
                                              item["current_revision_id"]),
            self.head(row["naming_memory_id"]),
        )


def name_key(row: Row) -> EntryKey:
    """The entry a name row belongs to: rows giving an entity one name share it."""
    return EntryKind.NAME, row["entity_id"], hashlib.sha256(
        cast(str, row["name"]).encode("utf-8")).hexdigest()


def remaining(
    ranges: Iterable[tuple[int, int]], taken: Iterable[tuple[int, int]],
) -> Iterator[tuple[int, int]]:
    """The parts of byte ranges that lie outside other ranges, in order."""
    cuts = sorted(taken)
    for start, end in ranges:
        for low, high in cuts:
            if high <= start or low >= end:
                continue
            if low > start:
                yield start, low
            start = max(start, high)
            if start >= end:
                break
        if start < end:
            yield start, end


# The entries a transaction changes --------------------------------------------------------------


def footprint(
    before: ReadableRows, after: ReadableRows, changes: Sequence[Change],
) -> tuple[EntryDiff, ...]:
    """The readable entries a transaction changes, each as it is and as it would be.

    Each predicate reads a few known rows, so a changed row reaches only: for a message part,
    itself; for a memory, version or link, the memories it names; and from a memory whose
    standing changes, the memories it ends or corrects and the names it gives. Where a
    memory's history starts later than before, its earlier versions are reached too. A new
    version that says what its memory said before is no change.

    Args:
        before: The stored state.
        after: The state the transaction would leave.
        changes: Every row it writes or deletes, with both images.

    Returns:
        The entries that differ, in key order.
    """
    memories, keys = set[str](), set[EntryKey]()
    for kind, old, new in changes:
        row = new if new is not None else old
        if row is None:
            continue
        if kind == EVIDENCE:
            keys.add((EntryKind.EVIDENCE, row["object_id"]))
        elif kind == ITEM:
            memories.add(row["object_id"])
            if old is not None and new is not None and (
                    before.told_from(row["object_id"]) != after.told_from(row["object_id"])):
                keys.update((EntryKind.VERSION, version.memory_id, version.object_id)
                            for version in before.chain(row["object_id"]))
        elif kind == REVISION:
            memories.add(row["memory_id"])
            keys.add((EntryKind.VERSION, row["memory_id"], row["object_id"]))
        elif kind == ENTITY_NAME:
            keys.update(name_key(image) for image in (old, new) if image is not None)
        elif kind == LINK:
            for state in (before, after):
                source = state.version(row["source_revision_id"])
                memories.update(found for found in (
                    None if source is None else source.memory_id, state.target(row),
                ) if found is not None)
    for memory_id in tuple(memories):
        if before.standing(memory_id) != after.standing(memory_id):
            for state in (before, after):
                memories |= state.ends(memory_id)
                keys |= state.names(memory_id)
    for memory_id in tuple(memories):
        for state in (before, after):
            memories |= state.correctors(memory_id)
    keys.update((EntryKind.MEMORY, memory_id) for memory_id in memories)

    def repeats(key: EntryKey, new: tuple[object, ...] | None) -> bool:
        head = before.head(key[1]) if key[0] is EntryKind.VERSION else None
        return new is not None and head is not None and before.read.p_ver(head) and (
            new == (head.snapshot.statement_digest,))

    return tuple(
        EntryDiff(key[0], key[1:], old, new, before.givers(key) if key[0] is EntryKind.NAME else ())
        for key in sorted(keys)
        if (old := before.entry(key)) != (new := after.entry(key)) and not (
            old is None and repeats(key, new))
    )
