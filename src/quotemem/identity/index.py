"""Read a scope's identity rows and its revisions' confirmed name occurrences.

The row index reads held-apart edges from the entity records and earlier names from
the revision history supplied by the caller.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Protocol, cast

from quotemem.core.entities import DESCRIPTIVE, MemorySnapshotV2, QuoteSpanV1, given_naming
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.statement import is_name, name_norm
from quotemem.identity.records import (
    COMPLETE,
    UNKNOWN,
    IdentityFieldsV1,
    IdentityState,
    NameIdentityV1,
)
from quotemem.structure.read import StructureAbsent, confirmed, resolve_hits, structure_of
from quotemem.structure.records import ADMITTED_BASIS, NAMED_BASIS

_ERASED: Final = "erased"
_ACTIVE: Final = "active"
_ITEM: Final = "item"
_REVISION: Final = "revision"


@dataclass(frozen=True, slots=True)
class NameEntryV1:
    """One current name of an entity, as its name row holds it."""

    name: str
    name_norm: str
    name_kind: str
    naming_revision_id: str
    annotation_index: int
    identity: NameIdentityV1 | None


def _record(value: object, model: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, model):
        return value
    return model.model_validate(value)


class IdentityIndex:
    """The identity records of one scope, by entity and by name."""

    def __init__(self, entities: Iterable[Mapping[str, Any]],
                 names: Iterable[Mapping[str, Any]],
                 history: Mapping[str, Sequence[str]] | None = None) -> None:
        """Index the scope's entity rows, name rows and earlier names.

        Args:
            entities: The scope's entity rows.
            names: The scope's name rows.
            history: For an entity, the names earlier versions of its naming memories gave it.
        """
        self._records: dict[str, IdentityFieldsV1 | None] = {}
        self._minted: set[str] = set()
        self._erased: set[str] = set()
        for row in entities:
            entity = str(row["object_id"])
            self._records[entity] = _record(row.get("identity"), IdentityFieldsV1)
            if row.get("mint_key") is not None:
                self._minted.add(entity)
            if row.get("state") == _ERASED:
                self._erased.add(entity)
        self._names: dict[str, list[NameEntryV1]] = {}
        self._by_norm: dict[str, set[str]] = {}
        for row in names:
            if row["name_kind"] == DESCRIPTIVE:
                # No proper name (core/entities.StoredNameKind): a forget never withholds its
                # spelling elsewhere or finds another bearer by it.
                continue
            entry = NameEntryV1(
                name=str(row["name"]), name_norm=str(row["name_norm"]),
                name_kind=str(row["name_kind"]),
                naming_revision_id=str(row["naming_revision_id"]),
                annotation_index=int(row["annotation_index"]),
                identity=_record(row.get("identity"), NameIdentityV1),
            )
            entity = str(row["entity_id"])
            self._names.setdefault(entity, []).append(entry)
            self._by_norm.setdefault(entry.name_norm, set()).add(entity)
        for entries in self._names.values():
            entries.sort(key=lambda entry: (entry.naming_revision_id, entry.annotation_index))
        self._history = {entity: tuple(dict.fromkeys(found))
                         for entity, found in (history or {}).items()}
        self._apart: dict[str, set[str]] = {}
        self._same: dict[str, set[str]] = {}
        for entity, record in self._records.items():
            if record is None:
                continue
            for other in record.confirmed_links():
                self._same.setdefault(entity, set()).add(other)
                self._same.setdefault(other, set()).add(entity)
            for other in record.possible_links():
                self._apart.setdefault(entity, set()).add(other)
                self._apart.setdefault(other, set()).add(entity)

    def entity(self, entity_id: str) -> IdentityFieldsV1 | None:
        """The record on an entity's row; None for an unknown entity or a row without one."""
        return self._records.get(entity_id)

    def state(self, entity_id: str) -> IdentityState:
        """How much of an entity's identity is recorded.

        An entity no Add minted under a ``mint_key`` (the user, a participant, an SDK or a
        declared entity bound by the extraction) has nothing to hold apart, so a row without a
        record is ``complete``; a minted entity without one is ``unknown``.
        """
        record = self._records.get(entity_id)
        if record is not None:
            return record.state
        return UNKNOWN if entity_id in self._minted else COMPLETE

    def unknown(self) -> frozenset[str]:
        """The active entities whose identity is not recorded (`state` ``unknown``)."""
        return frozenset(entity for entity in self._records
                         if entity not in self._erased and self.state(entity) == UNKNOWN)

    def undecided(self, anchored: Iterable[str]) -> frozenset[str]:
        """The minted entities among ``anchored`` (those a current memory still anchors) whose
        held-apart record is not complete: ``partial`` (its commit could not build it) or
        ``unknown`` (no record). A forget that leaves one readable cannot
        tell whether it held a fact apart from what it took, so it answers ``incomplete``."""
        return frozenset(entity for entity in anchored
                         if entity in self._minted and entity not in self._erased
                         and self.state(entity) != COMPLETE)

    def names(self, entity_id: str) -> tuple[NameEntryV1, ...]:
        """An entity's current names, by naming revision and annotation."""
        return tuple(self._names.get(entity_id, ()))

    def confirmed_links(self, entity_id: str) -> frozenset[str]:
        """Only settled joins, in both directions, for the forget closure."""
        return frozenset(self._same.get(entity_id, ()))

    def held_apart(self, entity_id: str) -> frozenset[str]:
        """The possible matches of this one, in either direction."""
        return frozenset(self._apart.get(entity_id, ()))

    def held_apart_closure(self, entities: Iterable[str]) -> frozenset[str]:
        """Every entity reachable from ``entities`` through held-apart records, both ways,
        without the starting entities themselves unless a record reaches them."""
        start = set(entities)
        seen: set[str] = set()
        frontier = list(start)
        while frontier:
            for other in self._apart.get(frontier.pop(), ()):
                if other not in seen:
                    seen.add(other)
                    frontier.append(other)
        return frozenset(seen - start)

    def history(self, entity_id: str) -> tuple[str, ...]:
        """Every name the entity had: its current names, then the earlier ones."""
        current = [entry.name for entry in self.names(entity_id)]
        return tuple(dict.fromkeys([*current, *self._history.get(entity_id, ())]))

    def by_name(self, name_norm: str) -> frozenset[str]:
        """The entities a current name row gives this normalized name."""
        return frozenset(self._by_norm.get(name_norm, ()))


def confirmed_name_occurrences(
    snapshot: MemorySnapshotV2,
    *,
    quote: Callable[[QuoteSpanV1], str | None],
) -> tuple[tuple[str, str, QuoteSpanV1], ...]:
    """Return confirmed bearer IDs, source spellings and their exact Evidence spans.

    The caller's quote reader checks live scope and support-group readability.
    The optional planner can confirm either side of a mention by name. Its source
    words must match the located statement words or a naming annotation for the bearer.
    """
    structure = structure_of(snapshot)
    if isinstance(structure, StructureAbsent):
        return ()
    anchors = set(snapshot.anchors)
    names = {(entry.entity_id, name_norm(entry.name)) for entry in given_naming(snapshot.naming)}
    occurrences: dict[tuple[str, str, int, int], tuple[str, str, QuoteSpanV1]] = {}
    for mention in structure.mentions:
        bearer = mention.entity_id
        if (
            bearer not in anchors or not confirmed(mention)
            or mention.basis not in (ADMITTED_BASIS, NAMED_BASIS)
        ):
            continue
        for span in resolve_hits(snapshot, mention.quotes):
            text = quote(span)
            if (
                text is None or WITHHELD_MARKER in text or not is_name(text)
                or len(text.encode("utf-8")) != span.byte_end - span.byte_start
            ):
                continue
            if mention.basis == NAMED_BASIS:
                norm = name_norm(text)
                if (bearer, norm) not in names and not any(
                    end <= len(snapshot.statement)
                    and name_norm(snapshot.statement[start:end]) == norm
                    for start, end in mention.statement
                ):
                    continue
            key = (bearer, span.evidence_id, span.byte_start, span.byte_end)
            occurrences.setdefault(key, (bearer, text, span))
    return tuple(occurrences.values())


class TieStore(Protocol):
    """What the tie index reads of a store: its rows by kind and by id."""

    def iter_rows(self, kind: str) -> Iterator[dict[str, Any]]: ...

    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, Any] | None]: ...


@dataclass
class _Contribution:
    """What one active memory's current version says of ties to the user."""

    ties: frozenset[tuple[str, str]]
    """(entity id, tie code) pairs its structure states."""
    known: bool
    """Whether its version carries a complete structure."""


def _contribution(snapshot: Mapping[str, Any]) -> _Contribution:
    from quotemem.structure.records import ADMISSION_SOURCE, MemoryStructureV1

    raw = snapshot.get("structure")
    if raw is None:
        return _Contribution(frozenset(), False)
    found = MemoryStructureV1.model_validate(raw)
    pairs = frozenset((str(item.entity_id), str(item.tie)) for item in found.ties)
    return _Contribution(pairs, found.complete and found.source != ADMISSION_SOURCE)


@dataclass
class _ScopeTies:
    memories: dict[str, _Contribution] = field(default_factory=dict[str, _Contribution])


class TieIndex:
    """The ties to the user that the scope's current memory versions state, by tie code.

    A scope is built once from its active memories' current versions (`tie_holders`) and
    kept from then on by every committed transaction (`published`), so a read scans no heads.
    A memory whose current version carries no complete structure leaves the scope's ties
    unknown: `tie_holders` then answers None, never a set that may miss a holder.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scopes: dict[tuple[int, str], _ScopeTies] = {}

    def tie_holders(self, store: TieStore, scope_id: str, tie: str) -> frozenset[str] | None:
        """The entities a current memory of the scope ties to the user with ``tie``; None
        while any active memory of the scope has no complete structure."""
        key = (id(store), scope_id)
        with self._lock:
            scope = self._scopes.get(key)
        if scope is None:
            scope = self._cold(store, scope_id)
            with self._lock:
                scope = self._scopes.setdefault(key, scope)
        with self._lock:
            contributions = list(scope.memories.values())
        if not all(found.known for found in contributions):
            return None
        return frozenset(entity for found in contributions for entity, code in found.ties
                         if code == tie)

    def _cold(self, store: TieStore, scope_id: str) -> _ScopeTies:
        items = [row for row in store.iter_rows(_ITEM)
                 if row["scope_id"] == scope_id and row["lifecycle_state"] == _ACTIVE]
        heads = store.get_rows(_REVISION, [row["current_revision_id"] for row in items])
        scope = _ScopeTies()
        for item, head in zip(items, heads, strict=True):
            if head is not None:
                scope.memories[str(item["object_id"])] = _contribution(head["snapshot"])
        return scope

    def published(self, rows: Any) -> None:
        """Keep every built scope of the transaction's scope current (a published listener)."""
        written = cast(tuple[tuple[str, dict[str, Any]], ...], rows.written)
        deleted = cast(tuple[tuple[str, dict[str, Any]], ...], rows.deleted)
        revisions = {str(row["object_id"]): row for kind, row in written if kind == _REVISION}
        with self._lock:
            scopes = [scope for (_store, scope_id), scope in self._scopes.items()
                      if scope_id == rows.scope_id]
            for scope in scopes:
                for kind, row in deleted:
                    if kind == _ITEM:
                        scope.memories.pop(str(row["object_id"]), None)
                for kind, row in written:
                    if kind != _ITEM:
                        continue
                    memory = str(row["object_id"])
                    if row["lifecycle_state"] != _ACTIVE:
                        scope.memories.pop(memory, None)
                        continue
                    head = revisions.get(str(row["current_revision_id"]))
                    if head is not None:
                        scope.memories[memory] = _contribution(head["snapshot"])
                    elif memory not in scope.memories:
                        scope.memories[memory] = _Contribution(frozenset(), False)


TIE_INDEX = TieIndex()
"""The process's tie index, kept by `TieIndex.published` once `install` registers it."""


def tie_holders(store: TieStore, scope_id: str, tie: str) -> frozenset[str] | None:
    """The entities a current memory of the scope ties to the user with ``tie`` (a code of
    ``structure.records.TieKind``); None while the scope's ties are not all known."""
    return TIE_INDEX.tie_holders(store, scope_id, tie)
