"""Global content-free erasure receipt selection, separate from scoped cleanup."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, cast

from pydantic import BeforeValidator, ConfigDict, Field

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.identity import ULID, ArtifactId
from quotemem.store.metadata import OpaqueIdSpec, RefSpec, StrictModel


def sentence_count(spans: Iterable[QuoteSpanV1]) -> int:
    """How many sentences ``spans`` are, each counted once: spans of one message whose byte
    ranges overlap are one sentence (two targets quoting one sentence, or a quote inside a
    sentence the plan lists), so a sentence several forgets withhold is counted once."""
    ranges: dict[str, list[tuple[int, int]]] = {}
    for span in spans:
        ranges.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    count = 0
    for found in ranges.values():
        end: int | None = None
        for low, high in sorted(found):
            if end is None or low >= end:
                count, end = count + 1, high
            else:
                end = max(end, high)
    return count


def _array(value: object) -> object:
    """Accept JSON arrays without relaxing strict element validation."""
    return tuple(cast(list[object], value)) if isinstance(value, list) else value


_Memories = Annotated[
    tuple[Annotated[ULID, OpaqueIdSpec("local")], ...], BeforeValidator(_array),
    Field(exclude_if=lambda value: not value)]


class StayV1(StrictModel):
    """Words a forget was asked for and left: a memory that stays needs them."""

    model_config = ConfigDict(frozen=True)
    span: QuoteSpanV1
    memory_id: Annotated[ULID, OpaqueIdSpec("local")]
    about: bool = Field(default=False, exclude_if=lambda value: not value)
    """They only say whom or what the words that went were about, or tell nothing alone."""


class ForgetChangedV1(StrictModel):
    """What a person reads otherwise after one forget, by ids and byte ranges, never text.

    The Writer's comparison of the forget's whole effect found it before the first write
    (``store.consent.ReadableGuard.planned``), and no commit may change anything else. The
    request's record keeps it from the transaction that releases the forget, so a reply and a
    repeated reply name the same: of a forget that ended before its last step, the part that
    was written. The receipt is global and names no row."""

    model_config = ConfigDict(frozen=True)
    taken: _Memories = ()
    """The memories that are gone."""
    reworded: _Memories = ()
    """The memories that say something else now; their history starts there."""
    earlier: _Memories = ()
    """The memories that stay and whose history no longer tells an earlier version."""
    withheld: Annotated[
        tuple[QuoteSpanV1, ...], BeforeValidator(_array),
        Field(exclude_if=lambda value: not value)] = ()
    """The bytes that were readable in a stored message."""
    stays: Annotated[
        tuple[StayV1, ...], BeforeValidator(_array),
        Field(exclude_if=lambda value: not value)] = ()
    """The words it was asked for and left, each with a memory that needs them."""

    @property
    def anything(self) -> bool:
        """Whether a reader finds anything otherwise."""
        return bool(self.withheld) or not self.words_only

    @property
    def words_only(self) -> bool:
        """Only words of messages went. No memory is gone, says something else or lost an
        earlier version that told it."""
        return not (self.taken or self.reworded or self.earlier)

    def joined(self, other: ForgetChangedV1) -> ForgetChangedV1:
        """What two forgets changed together. Words the one left and the other hid are gone,
        and so are those a memory needed that went with the other."""
        gone = {*self.taken, *other.taken}
        withheld = tuple(dict.fromkeys((*self.withheld, *other.withheld)))
        return ForgetChangedV1(
            taken=tuple(sorted({*self.taken, *other.taken})),
            reworded=tuple(sorted({*self.reworded, *other.reworded})),
            earlier=tuple(sorted({*self.earlier, *other.earlier})),
            withheld=withheld, stays=tuple(dict.fromkeys(
                stay for stay in (*self.stays, *other.stays) if stay.memory_id not in gone
                and not any(stay.span.evidence_id == span.evidence_id
                            and span.byte_start <= stay.span.byte_start
                            and stay.span.byte_end <= span.byte_end for span in withheld))))


class ErasureReceiptResultIndexV1(StrictModel):
    """Select only this global controller's exact prepare or final receipt."""

    erasure_receipt_ref: Annotated[
        ArtifactId, RefSpec("artifact", scope_rule="global", artifact_kinds=("receipt",)),
    ]
