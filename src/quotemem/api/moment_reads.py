"""Readable photo anchors from the same Search pin as the live subjects.

Coordinates refer to the original UTF-8 message, even across evidence parts.
Only the stable digest, ids and byte offsets leave the pin.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum, auto
from typing import TYPE_CHECKING

from pydantic import AliasChoices, BaseModel, Field

from quotemem.core.entities import QuoteSpanV1

if TYPE_CHECKING:
    from quotemem.api.subject_reads import LiveSubject


@dataclass(frozen=True, order=True, slots=True)
class Locator:
    """One nonempty half-open passage of an original message."""

    message_key: str
    byte_start: int
    byte_end: int

    def excluding(self, ranges: Iterable[tuple[int, int]]) -> tuple[Locator, ...]:
        """Subtract sorted withheld ranges, including overlapping or adjacent ones."""
        start = self.byte_start
        visible: list[Locator] = []
        for left, right in ranges:
            if left >= self.byte_end:
                break
            if start < left:
                visible.append(Locator(self.message_key, start, left))
            start = max(start, right)
        if start < self.byte_end:
            visible.append(Locator(self.message_key, start, self.byte_end))
        return tuple(visible)


@dataclass(frozen=True, slots=True)
class Moment:
    """Readable support and suggested tags for one memory, with its update links."""

    locators: tuple[Locator, ...]
    subjects: frozenset[str]
    revision_id: str
    supersedes: frozenset[str]
    # Tie breaker for distinct facts with exactly the same quote support.
    fact_key: str = ""


@dataclass(frozen=True, slots=True)
class LivePart:
    """The new card and the exact revisions it took from the original."""

    other: str
    before: frozenset[str]


@dataclass(frozen=True, slots=True)
class LiveMoments:
    """The memories with a readable passage and the live subjects at one pin."""

    subjects: dict[str, LiveSubject]
    memories: dict[str, Moment]
    # Omitted by the agent read, but still present on the same published pin.
    hidden: frozenset[str] = frozenset()
    # Subjects whose only remaining support has an uncertain outcome at prepare.
    uncertain: frozenset[str] = frozenset()
    merged: dict[str, str] = field(default_factory=dict[str, str])
    parted: dict[str, str] = field(default_factory=dict[str, str])
    undo_part: dict[str, LivePart] = field(default_factory=dict[str, LivePart])


class _Target(BaseModel):
    memory_id: str
    expected_revision_id: str


class _Selection(BaseModel):
    memory_id: str | None = None
    expected_revision_id: str | None = None
    targets: list[_Target] = Field(
        default_factory=list[_Target], validation_alias=AliasChoices("targets", "memory_ids"))
    spans: list[QuoteSpanV1] = []


class PlanEffect(StrEnum):
    """Effects reported in a forget prepare's affected memories."""

    FORGOTTEN = auto()
    UNREADABLE = auto()
    REWORDED = auto()
    REQUOTED = auto()


class _Effect(BaseModel):
    memory_id: str
    effect: PlanEffect
    statement: str | None = Field(default=None, repr=False)


class MomentPlan(BaseModel):
    """Only the published effects of a successful prepare. Never sent to the client."""

    confirmation: _Selection
    affected: list[_Effect] = []
    cuts: list[QuoteSpanV1] = []
    """The source bytes the forget withholds, as its stored preview plans them: a kept memory
    loses these words of its quotes. Never read from the prepared answer."""
