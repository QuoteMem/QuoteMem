"""Bind a vote on an original sentence to the exact source loss it showed."""

from __future__ import annotations

from typing import TYPE_CHECKING

from quotemem.core.forget_reword import leaves_assignment

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from quotemem.core.entities import QuoteSpanV1
    from quotemem.forget.effect import Effect
    from quotemem.forget.request_record import UnitV1


def source_loss(
    unit: UnitV1, effect: Effect, context: Sequence[QuoteSpanV1],
    texts: Mapping[QuoteSpanV1, str],
) -> bool:
    """Check the before, interval and after against the same original message parts.

    This establishes only what a vote was about. The guard still decides whether
    the target permits that loss and whether the original ballots agreed.
    """
    if unit.item is not None or not unit.now or not context or not unit.sources:
        return False
    start = context[0].byte_start
    joined = bytearray()
    for part in context:
        if part.byte_start != start + len(joined):
            return False
        data = texts.get(part, "").encode()
        if len(data) != part.byte_end - part.byte_start:
            return False
        joined.extend(data)
    raw = bytes(joined)
    if raw != effect.now.encode():
        return False
    low, high = unit.sources[0].byte_start, unit.sources[-1].byte_end
    if not start <= low < high <= start + len(joined):
        return False
    expected = [(part.evidence_id, max(low, part.byte_start), min(high, part.byte_end))
                for part in context if part.byte_start < high and part.byte_end > low]
    if expected != [(s.evidence_id, s.byte_start, s.byte_end) for s in unit.sources]:
        return False
    left, right = low - start, high - start
    return (raw[left:right] == unit.now.encode()
            and raw[:left] + raw[right:] == (effect.after or "").encode()
            and not leaves_assignment(raw[right:].decode()))
