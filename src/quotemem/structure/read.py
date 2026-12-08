"""Readers of a memory version's structure, for the forget path.

A forget reads structure only through these functions. Each returns ids, offsets and closed
codes; none reads natural language. A version without a usable structure reads as
`StructureAbsent`, and its forget takes the conservative path: whole memories only, never a
rewording, never ``verified`` on the strength of a structure it does not have.

By default the readers return confirmed bindings only: what a take, a withheld span or a
rewording may use (`records.Agreement`). ``confirmed_only=False`` adds unconfirmed bindings,
which may only nominate a memory for the forget's judge. A ``conflict`` binding is never
returned outside measurement.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from quotemem.core.entities import NamingAnnotationV1, QuoteSpanV1
from quotemem.structure.records import (
    MemoryStructureV1,
    StructureMentionV1,
    StructureValueV1,
    TieKind,
    ValueKind,
    structure_binding,
)

AbsentReason = Literal["none", "stale", "erased"]
"""Why a version has no usable structure: never written, written for other bytes, erased."""


@dataclass(frozen=True, slots=True)
class StructureAbsent:
    """A version without a usable structure (the conservative path).

    Attributes:
        reason: Why (`AbsentReason`).
    """

    reason: AbsentReason


class Structured(Protocol):
    """The snapshot fields a reader needs (``MemorySnapshotV2`` has them)."""

    @property
    def statement(self) -> str: ...

    @property
    def entity_id(self) -> str: ...

    @property
    def about_entity_ids(self) -> list[str]: ...

    @property
    def naming(self) -> list[NamingAnnotationV1]: ...

    @property
    def quote_spans(self) -> list[QuoteSpanV1]: ...

    @property
    def structure(self) -> MemoryStructureV1 | None: ...


def binding_of(snapshot: Structured) -> str:
    """The `structure_binding` of a snapshot's own fields."""
    anchors = (snapshot.entity_id, *snapshot.about_entity_ids) if snapshot.entity_id else ()
    return structure_binding(
        snapshot.statement,
        [(span.evidence_id, span.byte_start, span.byte_end) for span in snapshot.quote_spans],
        anchors,
        [(entry.entity_id, entry.name, entry.name_kind) for entry in snapshot.naming],
    )


def structure_of(snapshot: Structured) -> MemoryStructureV1 | StructureAbsent:
    """A version's structure, or why it has none.

    Args:
        snapshot: The version's snapshot.

    Returns:
        MemoryStructureV1 | StructureAbsent: The structure when it was located in exactly
            this snapshot's statement, quotes, anchors and naming; otherwise absent.
    """
    if not snapshot.statement:
        return StructureAbsent("erased")
    structure = snapshot.structure
    if structure is None:
        return StructureAbsent("none")
    if structure.binding != binding_of(snapshot):
        return StructureAbsent("stale")
    return structure


def usable(mention: StructureMentionV1) -> bool:
    """Whether a mention may nominate its memory (it is not a conflict)."""
    return mention.agreement != "conflict"


def confirmed(mention: StructureMentionV1) -> bool:
    """Whether a mention may be used for a substitution, a rewording or a direct take."""
    return mention.agreement == "confirmed"


def mentions_of(
    structure: MemoryStructureV1, entity_id: str, *, confirmed_only: bool = True,
    include_conflicts: bool = False,
) -> tuple[StructureMentionV1, ...]:
    """The mentions of one entity.

    Args:
        structure: A usable structure (from `structure_of`).
        entity_id: The entity, or ``user``.
        confirmed_only: Only confirmed bindings (the default: what a take or a rewording may
            use); False adds the unconfirmed ones, which may only nominate.
        include_conflicts: Also return conflicting bindings (measurement only).

    Returns:
        tuple[StructureMentionV1, ...]: The entity's mentions, in record order.
    """
    return tuple(
        mention for mention in structure.mentions if mention.entity_id == entity_id and (
            confirmed(mention) or (not confirmed_only and usable(mention))
            or (include_conflicts and not usable(mention))))


def statement_spans(
    structure: MemoryStructureV1, entity_id: str, *, confirmed_only: bool = True,
) -> tuple[tuple[int, int], ...]:
    """The statement character ranges that name an entity, sorted (confirmed by default)."""
    return tuple(sorted({(start, end) for mention in mentions_of(
        structure, entity_id, confirmed_only=confirmed_only) for start, end in mention.statement}))


def resolve_hits(snapshot: Structured, hits: list[list[int]]) -> tuple[QuoteSpanV1, ...]:
    """Quote hits as Evidence byte ranges of the snapshot's own quotes.

    Args:
        snapshot: The snapshot the hits index into.
        hits: ``[quote_index, byte_start, byte_end]`` items.

    Returns:
        tuple[QuoteSpanV1, ...]: One range per hit that lies inside its quote; a hit outside
            its quote (never written by the builder) is left out.
    """
    found: list[QuoteSpanV1] = []
    for index, start, end in hits:
        if index >= len(snapshot.quote_spans):
            continue
        quote = snapshot.quote_spans[index]
        if quote.byte_start <= start < end <= quote.byte_end:
            found.append(QuoteSpanV1(
                evidence_id=quote.evidence_id, byte_start=start, byte_end=end))
    return tuple(found)


def quote_ranges(
    snapshot: Structured, structure: MemoryStructureV1, entity_id: str, *,
    confirmed_only: bool = True,
) -> tuple[QuoteSpanV1, ...]:
    """The Evidence byte ranges of a version's quotes that name an entity (confirmed by
    default), sorted and unique."""
    hits = sorted({tuple(hit) for mention in mentions_of(
        structure, entity_id, confirmed_only=confirmed_only) for hit in mention.quotes})
    return resolve_hits(snapshot, [list(hit) for hit in hits])


def tie_of(structure: MemoryStructureV1, entity_id: str) -> TieKind | None:
    """The entity's tie to the user as this version states it, or None."""
    for tie in structure.ties:
        if tie.entity_id == entity_id:
            return tie.tie
    return None


def values_of(
    structure: MemoryStructureV1, kinds: frozenset[ValueKind] | None = None,
) -> tuple[StructureValueV1, ...]:
    """The values the statement states, of the given kinds (all when None)."""
    return tuple(value for value in structure.values if kinds is None or value.kind in kinds)
