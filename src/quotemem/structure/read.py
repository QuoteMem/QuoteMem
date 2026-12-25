"""Readers of a memory version's structure, for the forget path.

A forget reads structure only through these functions. Each returns ids, offsets and closed
codes; none reads natural language. A version without a usable structure reads as
`StructureAbsent`, and its forget takes the conservative path: whole memories only, never a
rewording, never ``verified`` on the strength of a structure it does not have.

The readers return confirmed bindings only: what a take, a withheld span or a rewording may
use (`records.Agreement`). An ``unconfirmed`` or a ``conflict`` binding is never returned.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from quotemem.core.entities import NamingAnnotationV1, QuoteSpanV1
from quotemem.structure.records import (
    MemoryStructureV1,
    StructureMentionV1,
    TieKind,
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


def confirmed(mention: StructureMentionV1) -> bool:
    """Whether a mention may be used for a substitution, a rewording or a direct take."""
    return mention.agreement == "confirmed"


def mentions_of(
    structure: MemoryStructureV1, entity_id: str,
) -> tuple[StructureMentionV1, ...]:
    """The confirmed mentions of one entity.

    Args:
        structure: A usable structure (from `structure_of`).
        entity_id: The entity, or ``user``.

    Returns:
        tuple[StructureMentionV1, ...]: The entity's mentions, in record order.
    """
    return tuple(mention for mention in structure.mentions
                 if mention.entity_id == entity_id and confirmed(mention))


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


def tie_of(structure: MemoryStructureV1, entity_id: str) -> TieKind | None:
    """The entity's tie to the user as this version states it, or None."""
    for tie in structure.ties:
        if tie.entity_id == entity_id:
            return tie.tie
    return None
