"""What a carried-out request leaves that its own record says still tells it.

Pure, over the units a record closed: their numbers, votes and byte ranges. Every route that
reports a forget names these, and is not done while one of them still reads
(``service.forget_core`` after a carry-out, ``service.forget_confirm`` after a confirmation).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence, Set
from typing import TYPE_CHECKING

from quotemem.core.forget_consent import (
    PART_REWORD,
    PART_VERSIONS,
    PART_WHOLE,
    VOTE_ASKED,
    VOTE_NOT_ASKED,
    VOTE_PART,
)
from quotemem.core.statement import token_contained
from quotemem.decide.policy import one_mind

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.forget.request_record import UnitV1


def _inside(piece: QuoteSpanV1, quotes: Iterable[QuoteSpanV1]) -> bool:
    return any(piece.evidence_id == quote.evidence_id and quote.byte_start <= piece.byte_start
               and piece.byte_end <= quote.byte_end for quote in quotes)


def loses_only_its_words(sentence: UnitV1, units: Sequence[UnitV1], taken: Set[int]) -> bool:
    """Whether a sentence of a message holds more than was asked and the asked words in it go by
    themselves: "Neill fixed my fence." loses the name, and the rest is nobody's question. They
    go so too where a memory resting on the sentence loses just them."""
    return sentence.item is None and one_mind(sentence.votes, VOTE_NOT_ASKED, VOTE_PART) and any(
            (unit.item is None or unit.item.part == PART_REWORD)
            and unit.n in taken and unit.n != sentence.n
            and any(_inside(span, sentence.sources) for span in unit.sources) for unit in units)


def _quoted_detail(units: Sequence[UnitV1], taken: Set[int]) -> set[str]:
    """A detail left between two removed spans still links it to every fact citing both.

    A whole memory may withhold less than one of its own cuts, because a separate
    fact needs the words of the cut. Only the same gap in the same source counts.
    """
    gone = [unit for unit in units if unit.n in taken]
    withheld = [span for unit in gone for span in unit.sources]
    kept = {unit.row: unit.sources for unit in units
            if unit.change == PART_WHOLE and unit.n not in taken}
    linked: set[str] = set()
    for whole in gone:
        if whole.change != PART_WHOLE or len(whole.sources) < 2:
            continue
        pieces = [span for part in units if part.row == whole.row and part.asked and part.details
                  for span in part.sources if not _inside(span, withheld)]
        for left, right in zip(whole.sources, whole.sources[1:], strict=False):
            if any(left.evidence_id == span.evidence_id == right.evidence_id
                   and left.byte_end <= span.byte_start and span.byte_end <= right.byte_start
                   for span in pieces):
                linked.update(row for row, spans in kept.items()
                              if left in spans and right in spans)
    return linked


def told_beside(units: Sequence[UnitV1], taken: Set[int], *,
                shown: Set[int] = frozenset()) -> tuple[UnitV1, ...]:
    """One unit of each memory or sentence that stayed although the request reached it.

    Args:
        units: The closed, voted units of one record.
        taken: The numbers that were carried out or confirmed.
        shown: The numbers a person was offered and did not pick: they chose to keep those.

    Returns:
        Each row nothing was taken of, that a vote called asked or asked in part, and each
        that rests on words the request took out of its quote and still says them. Whatever
        held such a row back, its id was known when the units were closed.
    """
    changed = {unit.row for unit in units if unit.n in taken}
    chosen = {unit.row for unit in units if unit.n in shown}
    words = [unit for unit in units if unit.n in taken and unit.item is None and unit.now]
    linked = _quoted_detail(units, taken)
    left: dict[str, UnitV1] = {}
    for unit in units:
        if unit.row in changed or unit.row in chosen or unit.row in left or (
                unit.item is not None and unit.item.part == PART_VERSIONS) or (
                loses_only_its_words(unit, units, taken)):
            continue
        if unit.row in linked or VOTE_ASKED in unit.votes or VOTE_PART in unit.votes:
            left[unit.row] = unit
        elif unit.item is not None and any(
                token_contained(word.now or "", unit.now or "") and any(
                    _inside(span, unit.sources) for span in word.sources) for word in words):
            left[unit.row] = unit
    return tuple(left.values())
