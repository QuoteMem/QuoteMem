"""Identity decisions an Add records on the entity and name rows it commits.

An Add already decides who a mention denotes: it binds a mention to a stored entity, or
holds a fact apart on an entity of its own when the sources do not tell whether the user
meant a stored one (``UnresolvedChoiceV1(reason="as_written")``), and it checks whether a
name an extraction gives a stored entity renames it (``core/name_check``). These records keep
those decisions on the rows the same commit writes, so a forget reads them instead of
deriving them again from text.

The records hold ids, byte spans, closed codes and version numbers, never text: a span
points into Evidence bytes, which a forget withholds where it withholds them, so a record
names nothing a forget has taken.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Annotated, Final, Literal, Self

from pydantic import Field, model_validator

from quotemem.core.entities import USER, EntityRef
from quotemem.core.identity import ULID
from quotemem.core.name_check import Current, Verdict
from quotemem.store.metadata import OpaqueIdSpec, StrictModel

IdentityState = Literal["complete", "partial", "unknown"]
"""How much of an entity's or a name's identity the rows record.

``complete``: what the Add decided is recorded. ``partial``: the commit wrote the rows but
the record could not be built; nothing else is recorded. ``unknown``: a row with no record
(the index reads a minted one so; it is never stored).
"""

HeldReason = Literal["as_written", "ambiguous", "check_unsure"]
"""Why an Add held an entity apart: a mention kept as written, a referent the sources leave
open among stored entities, or a name check that could not tell."""

ReplacedRelation = Literal["update", "correct", "retract"]
"""How a fact anchored on the entity replaced an earlier memory (its ``supersedes`` link)."""

AMBIGUOUS: Final[HeldReason] = "ambiguous"
MAX_HELD_APART: Final = 32
MAX_SPANS: Final = 16
MAX_REPLACED: Final = 32
MAX_FORMER: Final = 16
MAX_SPAN_BYTES: Final = 1_048_576

_Offset = Annotated[int, Field(ge=0, le=MAX_SPAN_BYTES)]


class WrittenSpanV1(StrictModel):
    """Half-open byte coordinates of a written spelling inside one Evidence part.

    The Evidence id is a locator only: the span keeps no Evidence alive and blocks no
    forget or erasure of it. A span preserves the source's spelling and case. Its bytes
    read as nothing once withheld or erased.
    """

    evidence_id: Annotated[ULID, OpaqueIdSpec("local")]
    byte_start: _Offset
    byte_end: _Offset

    @model_validator(mode="after")
    def check_range(self) -> Self:
        """Require a non-empty half-open range."""
        if self.byte_end <= self.byte_start:
            raise ValueError("A written span is non-empty and half-open")
        return self


class ReplacedRefV1(StrictModel):
    """An earlier memory version a fact anchored on the entity replaced."""

    memory_id: Annotated[ULID, OpaqueIdSpec("local")]
    revision_id: Annotated[ULID, OpaqueIdSpec("local")]
    relation: ReplacedRelation


class NameRefV1(StrictModel):
    """One name row by its key: ``naming[annotation_index]`` of a naming revision."""

    naming_revision_id: Annotated[ULID, OpaqueIdSpec("local")]
    annotation_index: Annotated[int, Field(ge=0, le=255)]


def _sorted_unique(values: list[str]) -> bool:
    return values == sorted(set(values))


class PersonHeadV1(StrictModel):
    """A participating head after a decision. A moved head links to its predecessor."""

    memory_id: Annotated[ULID, OpaqueIdSpec("local")]
    revision_id: Annotated[ULID, OpaqueIdSpec("local")]
    before: Annotated[ULID, OpaqueIdSpec("local")]
    moved: bool
    kept: bool


class PersonDecisionV1(StrictModel):
    """A confirmed change, with no copy of the name or the memories."""

    action: Literal["merge", "part"]
    other: Annotated[ULID, OpaqueIdSpec("local")]
    heads: list[PersonHeadV1]
    sequence: int
    held: Annotated[list[ULID], OpaqueIdSpec("local")]
    reason: HeldReason | None
    named: Annotated[ULID | None, OpaqueIdSpec("local")] = None
    start: int = 0
    end: int = 0


def undo_heads(
    decided: Iterable[tuple[str, str, bool, bool]], current: Mapping[str, str],
    erased: Callable[[str], bool],
) -> bool:
    """Only erased heads may be absent. Both sides must still have support."""
    kept = moved = False
    remaining = len(current)
    for mid, revision, was_kept, was_moved in decided:
        if mid not in current:
            if not erased(mid):
                return False
            continue
        if current[mid] != revision:
            return False
        kept |= was_kept
        moved |= was_moved
        remaining -= 1
    return kept and moved and not remaining


class IdentityFieldsV1(StrictModel):
    """The identity an Add decided for one entity, stored on its entity row.

    Attributes:
        schema_version: The record version.
        state: How much is recorded (`IdentityState`).
        held_apart_from: The stored entities the Add held this one apart from, sorted and
            unique, never ``user``. These are read-only possibilities. A merge-back
            replaces them with a confirmed link to the surviving entity.
        held_reason: Why it was held apart; None exactly when nothing is held apart.
        same_as: A confirmed merge's target. Only this link permits a forget to cross.
        as_written: Where the sources write the spelling the entity was stored under.
        not_names: Where a name check found that a spelling written for the entity is not
            one of its names (verdict ``other``).
        replaced: Earlier memory versions the entity's facts replaced, by the settlement's
            ``supersedes`` link.
    """

    schema_version: Literal[1] = 1
    state: IdentityState
    held_apart_from: Annotated[
        list[EntityRef], Field(max_length=MAX_HELD_APART), OpaqueIdSpec("local"),
    ] = Field(default_factory=lambda: [])
    held_reason: HeldReason | None = None
    same_as: Annotated[EntityRef | None, OpaqueIdSpec("local"),
                       Field(exclude_if=lambda value: value is None)] = None
    as_written: Annotated[list[WrittenSpanV1], Field(max_length=MAX_SPANS)] = Field(
        default_factory=lambda: [])
    not_names: Annotated[list[WrittenSpanV1], Field(max_length=MAX_SPANS)] = Field(
        default_factory=lambda: [])
    replaced: Annotated[list[ReplacedRefV1], Field(max_length=MAX_REPLACED)] = Field(
        default_factory=lambda: [])

    manual_link: bool = Field(default=False, exclude_if=lambda value: not value)
    decisions: list[PersonDecisionV1] = Field(
        default_factory=list[PersonDecisionV1], exclude_if=lambda value: not value)
    parted_from: Annotated[ULID | None, OpaqueIdSpec("local"),
                           Field(exclude_if=lambda value: value is None)] = None

    def confirmed_links(self) -> frozenset[str]:
        """Only a settled identity grants permission to follow a link for a write."""
        return frozenset() if self.same_as is None else frozenset({self.same_as})

    def possible_links(self) -> frozenset[str]:
        """Direct, unsettled matches for reads. They grant no authority over another row."""
        return frozenset(self.held_apart_from)

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        """Apply the state, order and held-apart rules."""
        if self.state != "complete" and (
            self.held_apart_from or self.held_reason is not None or self.as_written
            or self.not_names or self.replaced or self.same_as is not None
            or self.decisions or self.manual_link or self.parted_from
        ):
            raise ValueError("Only a complete identity record holds fields")
        if not _sorted_unique(self.held_apart_from) or "user" in self.held_apart_from:
            raise ValueError("held_apart_from is sorted, unique and excludes the user")
        if (self.held_reason is None) != (not self.held_apart_from):
            raise ValueError("A held-apart reason is given exactly when something is held apart")
        if self.manual_link and not self.same_as:
            raise ValueError("A manual link must name a person")
        if self.same_as == USER or self.same_as is not None and self.held_apart_from:
            raise ValueError("A confirmed identity cannot also have possible matches")
        for spans in (self.as_written, self.not_names):
            keys = [(span.evidence_id, span.byte_start, span.byte_end) for span in spans]
            if keys != sorted(set(keys)):
                raise ValueError("Written spans are sorted and unique")
        keys = [(ref.memory_id, ref.revision_id) for ref in self.replaced]
        if keys != sorted(set(keys)):
            raise ValueError("Replaced versions are sorted and unique")
        return self


class NameIdentityV1(StrictModel):
    """The identity an Add decided for one name, stored on its name row.

    Attributes:
        schema_version: The record version.
        state: How much is recorded (`IdentityState`).
        as_written: Where the naming quote writes the name; None when it is not found there
            byte for byte.
        check: The name check's verdict on this naming, None when no check ran.
        check_current: Which name the check found current, with ``check``.
        former: The name rows this naming replaced (a rename), sorted and unique.
    """

    schema_version: Literal[1] = 1
    state: IdentityState
    as_written: WrittenSpanV1 | None = None
    check: Verdict | None = None
    check_current: Current | None = None
    former: Annotated[list[NameRefV1], Field(max_length=MAX_FORMER)] = Field(
        default_factory=lambda: [])

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        """Apply the state, verdict and order rules."""
        if self.state != "complete" and (
            self.as_written is not None or self.check is not None
            or self.check_current is not None or self.former
        ):
            raise ValueError("Only a complete name record holds fields")
        if (self.check is None) != (self.check_current is None):
            raise ValueError("A name check's verdict comes with its current name")
        keys = [(ref.naming_revision_id, ref.annotation_index) for ref in self.former]
        if keys != sorted(set(keys)):
            raise ValueError("Former name rows are sorted and unique")
        return self


COMPLETE: Final[IdentityState] = "complete"
"""A record that holds what the Add decided."""
UNKNOWN: Final[IdentityState] = "unknown"
"""What the index reads for a minted row with no record."""

PARTIAL_ENTITY: Final = IdentityFieldsV1(state="partial")
"""The record a commit writes when its builder failed: the rows commit, nothing else."""

PARTIAL_NAME: Final = NameIdentityV1(state="partial")
