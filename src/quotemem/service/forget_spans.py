"""Merge the sentence picks of a complete forget by statement."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_state import MAX_RESTATING_SPANS


class _Judgment(Protocol):
    @property
    def span(self) -> QuoteSpanV1: ...

    @property
    def role(self) -> str | None: ...

    @property
    def target(self) -> bool: ...


def merge_sentences[Judgment: _Judgment](
    picked_spans: Sequence[QuoteSpanV1],
    judgments: Sequence[Judgment],
    quotes: Sequence[QuoteSpanV1],
) -> tuple[list[QuoteSpanV1], list[Judgment]]:
    """Keep request spans first, then other spans by position, up to the span cap.

    The caller supplies spans and judgments in pick-wave order. A target's own forget
    handles any overlapping sentence, except a request taken without a vote. Eligible
    judgments are retained even when their spans fall past the cap.
    """
    def key(span: QuoteSpanV1) -> tuple[str, int, int]:
        return span.evidence_id, span.byte_start, span.byte_end

    held: dict[str, list[tuple[int, int]]] = {}
    for span in quotes:
        held.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    taken = {key(entry.span) for entry in judgments if entry.role is None}

    def quoted(span: QuoteSpanV1) -> bool:
        return key(span) not in taken and any(
            span.byte_start < high and low < span.byte_end
            for low, high in held.get(span.evidence_id, ()))

    spans: dict[tuple[str, int, int], QuoteSpanV1] = {}
    for span in picked_spans:
        if not quoted(span):
            spans.setdefault(key(span), span)
    judged: dict[tuple[str, int, int], Judgment] = {}
    for entry in judgments:
        if not quoted(entry.span) and (key(entry.span) not in judged or entry.target):
            judged[key(entry.span)] = entry
    requests = [spans[found] for found in spans if found in taken]
    picked = sorted(found for found in spans if found not in taken)
    return ([*requests, *(spans[found] for found in picked)][:MAX_RESTATING_SPANS],
            list(judged.values()))
