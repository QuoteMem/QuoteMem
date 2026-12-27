"""Bind a vote on an original sentence to the exact source loss it showed."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from quotemem.core.forget_reword import leaves_assignment
from quotemem.core.statement import token_seq

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from quotemem.core.entities import QuoteSpanV1
    from quotemem.forget.effect import Effect
    from quotemem.forget.request_record import UnitV1


_GAP: Final = b"\xff"
"""No text holds this byte."""


def in_place(context: Sequence[QuoteSpanV1], texts: Mapping[QuoteSpanV1, str]) -> bytes | None:
    """The bytes of some parts of one message, each at its place. What another change already
    withholds between them is a gap; None where a part does not have the bytes it covers."""
    joined = bytearray()
    for part in context:
        at = part.byte_start - context[0].byte_start
        data = texts.get(part, "").encode()
        if at < len(joined) or len(data) != part.byte_end - part.byte_start:
            return None
        joined += _GAP * (at - len(joined)) + data
    return bytes(joined)


def as_shown(raw: bytes) -> str:
    """The text a reader sees of ``in_place`` bytes: a gap is an ellipsis."""
    return re.sub(_GAP + b"+", "\N{HORIZONTAL ELLIPSIS}".encode(), raw).decode(errors="ignore")


def single_span(parts: Sequence[QuoteSpanV1]) -> QuoteSpanV1 | None:
    """A paired cut needs one uninterrupted span of original text."""
    return parts[0] if len(parts) == 1 else None


def paired_loss(
    text: str, context: QuoteSpanV1, sources: Sequence[QuoteSpanV1],
) -> tuple[str, str] | None:
    """Two values in one sentence, preserving every byte between them."""
    if len(sources) != 2 or any(s.evidence_id != context.evidence_id for s in sources):
        return None
    a, b = sources
    base = context.byte_start
    data = text.encode()
    low, end = a.byte_start - base, a.byte_end - base
    start, high = b.byte_start - base, b.byte_end - base
    if not 0 <= low < end < start < high <= context.byte_end - base == len(data):
        return None
    try:
        first, second = data[low:end].decode(), data[start:high].decode()
        after = (data[:low] + data[end:start] + data[high:]).decode()
        if leaves_assignment(data[high:].decode()):
            return None
    except UnicodeDecodeError:
        return None
    return first + "\N{HORIZONTAL ELLIPSIS}" + second, after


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
    start, raw = context[0].byte_start, in_place(context, texts)
    if raw is None or as_shown(raw) != effect.now:
        return False
    if len(unit.sources) == 2 and (span := single_span(context)) is not None:
        return paired_loss(effect.now, span, unit.sources) == (unit.now, effect.after)
    low, high = unit.sources[0].byte_start, unit.sources[-1].byte_end
    if not start <= low < high <= start + len(raw):
        return False
    expected = [(part.evidence_id, max(low, part.byte_start), min(high, part.byte_end))
                for part in context if part.byte_start < high and part.byte_end > low]
    if expected != [(s.evidence_id, s.byte_start, s.byte_end) for s in unit.sources]:
        return False
    left, right = low - start, high - start
    after = as_shown(raw[:left] + raw[right:])
    return (raw[left:right] == unit.now.encode()
            and (after == effect.after if effect.after else not token_seq(after))
            and not leaves_assignment(as_shown(raw[right:])))
