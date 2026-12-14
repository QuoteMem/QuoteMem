"""Build a memory version's structure from what one model reply named for its fact.

The extraction call (or the backfill call for an old version) names, per fact, each name and
description of each anchor (as the message writes it and as the statement does), each anchor's
tie to the user and the values the fact states; it never gives a position. `build` locates and
checks them with the extraction structure's own locator (``core/extraction_structure.check_fact``:
exact substrings on word boundaries, refs among the fact's anchors, closed codes), maps each
handle to the entity its slot resolved to, and returns the record for the version's snapshot.

`build` is pure and runs before the commit's transaction. Any failure returns None: the
version is written without a structure and takes the conservative path; the commit never
fails because of it.

Each mention's agreement (`records.Agreement`) is decided from stored data only:

- ``conflict`` when its words hold a name the version's naming gives another anchor; when its
  words, case-folded, equal one of the user's own names while it is bound to another entity
  (one vote cannot move the user's name onto someone else); or when it is bound to the user
  and is not one of the user's own names (a role word bound to the user is a relation the fact
  does not anchor);
- ``confirmed`` with basis ``name`` when its words are a stored name of exactly one entity of
  the scope, the bound one; with basis ``tie`` when its words are no stored name, the version
  states the bound entity's tie to the user and exactly one entity of the scope holds that
  tie. Words the same reply bound to two different anchors (two people with one name) are never
  confirmed;
- ``unconfirmed`` otherwise.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast

from quotemem.core.entities import USER, MemorySnapshotV2, given_naming
from quotemem.core.extraction_structure import RawStructure, check_fact, locate
from quotemem.structure.read import binding_of
from quotemem.structure.records import (
    MAX_ITEM_SPANS,
    MAX_STRUCTURE_ITEMS,
    TIE_KINDS,
    VALUE_KINDS,
    Agreement,
    Basis,
    MemoryStructureV1,
    StructureMentionV1,
    StructureSource,
    StructureValueV1,
    ValueKind,
)

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FactSlots:
    """How one fact's handles resolved in the version.

    Attributes:
        handles: The fact's anchor handles, in slot order (``user``, ``E3``, ``N1`` ...).
        entities: The entity each slot resolved to (``user`` or an entity id), same order.
    """

    handles: tuple[str, ...]
    entities: tuple[str, ...]

    def mapping(self) -> dict[str, str] | None:
        """Handle to entity; None when the two lists do not pair one to one."""
        if len(self.handles) != len(self.entities) or len(set(self.handles)) != len(
            self.handles
        ):
            return None
        return dict(zip(self.handles, self.entities, strict=True))


@dataclass(frozen=True, slots=True)
class ScopeSignals:
    """What the scope already stores, for confirming bindings.

    Attributes:
        user_names: The user's own names.
        names: Each stored name, case-folded, with every entity of the scope bearing it.
        tie_holders: Each tie code with every entity of the scope that holds it (this
            version's ties are added by `build`); None when the scope's tie holders cannot be
            read, and then no binding is confirmed by its tie.
        contested: Words, case-folded, the same reply bound to two different anchors (two
            people with one name): never confirmed.
    """

    user_names: Collection[str] = ()
    names: Mapping[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])
    tie_holders: Mapping[str, frozenset[str]] | None = None
    contested: frozenset[str] = frozenset()


def _byte_hit(quote: str, start: int, end: int, base: int) -> list[int]:
    head = len(quote[:start].encode("utf-8"))
    return [head + base, head + base + len(quote[start:end].encode("utf-8"))]


_CONFLICT: Final[tuple[Agreement, Basis]] = ("conflict", "none")
_UNCONFIRMED: Final[tuple[Agreement, Basis]] = ("unconfirmed", "none")
_BY_NAME: Final[tuple[Agreement, Basis]] = ("confirmed", "name")
_BY_TIE: Final[tuple[Agreement, Basis]] = ("confirmed", "tie")


def _conflicts(text: str, entity: str, naming: Mapping[str, tuple[str, ...]],
               user_names: Collection[str]) -> bool:
    folded = text.casefold()
    is_user = entity == USER
    if not is_user and folded in user_names:
        return True
    holds = {owner for owner, given in naming.items()
             if any(locate(name, text).spans for name in given)}
    if holds - {entity}:
        return True
    return is_user and USER not in holds and folded not in user_names


def _binding(texts: Sequence[str], entity: str, naming: Mapping[str, tuple[str, ...]],
             user_names: Collection[str], names: Mapping[str, frozenset[str]],
             tie: str | None, tie_holders: Mapping[str, frozenset[str]] | None,
             contested: frozenset[str]) -> tuple[Agreement, Basis]:
    """The agreement and basis of one mention (see the module docstring)."""
    if any(_conflicts(text, entity, naming, user_names) for text in texts):
        return _CONFLICT
    folded = [text.casefold() for text in texts]
    if any(text in contested for text in folded):
        return _UNCONFIRMED
    alone = frozenset({entity})
    if any(names.get(text) == alone for text in folded):
        return _BY_NAME
    if tie is not None and tie_holders is not None and tie_holders.get(tie) == alone and not any(
            text in names for text in folded):
        return _BY_TIE
    return _UNCONFIRMED


_TRUST: Mapping[Agreement, int] = {"conflict": 0, "unconfirmed": 1, "confirmed": 2}


def build(
    snapshot: MemorySnapshotV2,
    named: RawStructure,
    slots: FactSlots,
    quote_texts: Sequence[str | None],
    signals: ScopeSignals,
    source: StructureSource = "extraction",
) -> MemoryStructureV1 | None:
    """The structure of one version, or None when it cannot be built.

    Args:
        snapshot: The version's snapshot as it will be written (no structure yet).
        named: What the reply named for the version's fact.
        slots: The fact's handles and the entities they resolved to.
        quote_texts: The text of each of ``snapshot.quote_spans``, None when unreadable.
        signals: What the scope already stores, for confirming bindings.
        source: Who named it.

    Returns:
        MemoryStructureV1 | None: The record; None when the snapshot is erased, the reply named
            no structure for the fact, the slots do not pair, or the record fails validation.
    """
    try:
        return _build(snapshot, named, slots, quote_texts, signals, source)
    except Exception as error:  # a structure never fails the commit (it is written without)
        _LOG.warning("Memory structure dropped: %s", type(error).__name__)
        return None


def _build(
    snapshot: MemorySnapshotV2,
    named: RawStructure,
    slots: FactSlots,
    quote_texts: Sequence[str | None],
    signals: ScopeSignals,
    source: StructureSource,
) -> MemoryStructureV1 | None:
    if snapshot.erased or len(named.missing) == 3:
        return None
    mapping = slots.mapping()
    if mapping is None or len(quote_texts) != len(snapshot.quote_spans):
        return None
    readable = [text or "" for text in quote_texts]
    checked = check_fact(named, snapshot.statement, readable, slots.handles)
    dropped = len(cast(list[object], checked["dropped"]))
    anchors = set(snapshot.anchors)
    user_names = {name.casefold() for name in signals.user_names}
    naming_lists: dict[str, list[str]] = defaultdict(list)
    for entry in given_naming(snapshot.naming):  # a descriptive name confirms nothing
        naming_lists[entry.entity_id].append(entry.name)
    naming = {entity: tuple(given) for entity, given in naming_lists.items()}
    names: dict[str, set[str]] = {name: set(holders) for name, holders in signals.names.items()}
    for entity, given in naming.items():
        for name in given:
            names.setdefault(name.casefold(), set()).add(entity)
    for name in user_names:
        names.setdefault(name, set()).add(USER)
    frozen_names = {name: frozenset(holders) for name, holders in names.items()}

    def hits(found: list[list[int]]) -> set[tuple[int, ...]]:
        out: set[tuple[int, ...]] = set()
        for index, start, end in found:
            text = quote_texts[index]
            if text is not None:
                span = snapshot.quote_spans[index]
                out.add((index, *_byte_hit(text, start, end, span.byte_start)))
        return out

    ties: dict[str, set[str]] = defaultdict(set)
    for item in cast(list[dict[str, Any]], checked["ties"]):
        entity = mapping[str(item["ref"])]
        if entity == USER or entity not in anchors or item["tie"] not in TIE_KINDS:
            dropped += 1
            continue
        ties[entity].add(str(item["tie"]))
    tie_items: list[dict[str, str]] = []
    known = signals.tie_holders
    holders: dict[str, set[str]] = {} if known is None else {
        tie: set(found) for tie, found in known.items()}
    for entity in sorted(ties):
        if len(ties[entity]) == 1:
            tie = next(iter(ties[entity]))
            tie_items.append({"entity_id": entity, "tie": tie})
            holders.setdefault(tie, set()).add(entity)
        else:
            dropped += len(ties[entity])
    tie_of = {item["entity_id"]: item["tie"] for item in tie_items}
    frozen_holders = None if known is None else {
        tie: frozenset(found) for tie, found in holders.items()}

    refs_of: dict[str, set[str]] = defaultdict(set)
    for item in cast(list[dict[str, Any]], checked["mentions"]):
        for text in (item.get("text"), item.get("source_text")):
            if text:
                refs_of[str(text).casefold()].add(str(item["ref"]))
    contested = signals.contested | {text for text, refs in refs_of.items() if len(refs) > 1}
    mentions: dict[tuple[str, tuple[int, ...], tuple[int, ...]], StructureMentionV1] = {}
    for item in cast(list[dict[str, Any]], checked["mentions"]):
        entity = mapping[str(item["ref"])]
        statement_spans = sorted({tuple(span) for span in item["spans"]})[:MAX_ITEM_SPANS]
        quote_hits = sorted(hits(item["quote_spans"]))[:MAX_ITEM_SPANS]
        if entity not in anchors or not (statement_spans or quote_hits):
            dropped += 1
            continue
        texts = [str(text) for text in (item.get("text"), item.get("source_text")) if text]
        agreement, basis = _binding(texts, entity, naming, user_names, frozen_names,
                                    tie_of.get(entity), frozen_holders, contested)
        mention = StructureMentionV1(
            entity_id=entity, statement=[list(span) for span in statement_spans],
            quotes=[list(hit) for hit in quote_hits], agreement=agreement, basis=basis)
        kept = mentions.get(mention.order_key)
        if kept is None or _TRUST[mention.agreement] < _TRUST[kept.agreement]:
            mentions[mention.order_key] = mention
    values: dict[tuple[tuple[int, ...], tuple[int, ...], str], StructureValueV1] = {}
    for item in cast(list[dict[str, Any]], checked["values"]):
        statement_spans = sorted({tuple(span) for span in item["spans"]})[:MAX_ITEM_SPANS]
        quote_hits = sorted(hits(item["quote_spans"]))[:MAX_ITEM_SPANS]
        if str(item["kind"]) not in VALUE_KINDS or not (statement_spans or quote_hits):
            dropped += 1
            continue
        value = StructureValueV1(
            kind=cast(ValueKind, item["kind"]), statement=[list(span) for span in statement_spans],
            quotes=[list(hit) for hit in quote_hits])
        values.setdefault(value.order_key, value)
    mention_items = [mentions[key] for key in sorted(mentions)]
    value_items = [values[key] for key in sorted(values)]
    over = sum(max(0, len(items) - MAX_STRUCTURE_ITEMS)
               for items in (mention_items, tie_items, value_items))
    return MemoryStructureV1.model_validate({
        "schema_version": 1, "source": source, "binding": binding_of(snapshot),
        "mentions": [item.model_dump(mode="json") for item in mention_items[:MAX_STRUCTURE_ITEMS]],
        "ties": tie_items[:MAX_STRUCTURE_ITEMS],
        "values": [item.model_dump(mode="json") for item in value_items[:MAX_STRUCTURE_ITEMS]],
        "dropped": dropped + over,
    })
