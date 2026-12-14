"""Project caller-confirmed predecessor and successor values onto a source quote."""

from __future__ import annotations

from dataclasses import dataclass, replace

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.extraction_structure import locate
from quotemem.core.forget_reword import reworded_statement
from quotemem.core.privacy import clause_pieces, support_words
from quotemem.core.recall_agent import request_sentences
from quotemem.core.statement import folded, token_spans
from quotemem.ingestion.temporal_lexicon import clock_value_spans
from quotemem.structure.records import ValueKind


@dataclass(frozen=True, slots=True)
class PastValue:
    """The kind and exact source spelling of an already bound property value."""

    kind: ValueKind
    text: str


@dataclass(frozen=True, slots=True)
class PastSupport:
    """Independent original-message ranges for the confirmed predecessor and successor."""

    predecessor: QuoteSpanV1
    successor: QuoteSpanV1


def project_past_support(
    quote_text: str,
    quote_span: QuoteSpanV1,
    *,
    predecessor: PastValue,
    successor: PastValue,
) -> PastSupport | None:
    """Find separate source clauses for two already bound values of the same property.

    The caller supplies both role bindings and confirms the same property before calling.

    Args:
        quote_text (str): Original user text covered exactly by the quote span.
        quote_span (QuoteSpanV1): Original-message UTF-8 coordinates of the quote.
        predecessor (PastValue): The exact value and kind already confirmed by the pick.
        successor (PastValue): The exact value and kind already confirmed by the current head.

    Returns:
        PastSupport | None: Original-message spans of both clauses in role order when both
            values have exactly one occurrence each, in separate clauses. None for missing,
            ambiguous or overlapping support.
    """
    old_words = folded(predecessor.text).split()
    new_words = folded(successor.text).split()
    if (predecessor.kind != successor.kind or not old_words or not new_words
            or old_words == new_words):
        return None

    encoded = quote_text.encode("utf-8")
    base = quote_span.byte_start
    if base + len(encoded) != quote_span.byte_end:
        return None

    old = _support_clause(quote_text, encoded, predecessor.text)
    new = _support_clause(quote_text, encoded, successor.text)
    if old is None or new is None or (old[0] < new[1] and new[0] < old[1]):
        return None

    return PastSupport(
        predecessor=QuoteSpanV1(
            evidence_id=quote_span.evidence_id, byte_start=base + old[0], byte_end=base + old[1],
        ),
        successor=QuoteSpanV1(
            evidence_id=quote_span.evidence_id, byte_start=base + new[0], byte_end=base + new[1],
        ),
    )


def _support_clause(text: str, encoded: bytes, value: str) -> tuple[int, int] | None:
    hits = locate(value, text).spans
    if len(hits) != 1:
        return None
    (start, end), = hits
    anchor_start = len(text[:start].encode("utf-8"))
    anchor_end = len(text[:end].encode("utf-8"))
    for first, last in request_sentences(text):
        if first <= start < end <= last:
            for low, high in clause_pieces(text, first, last):
                if low <= anchor_start < anchor_end <= high:
                    # The clause splitter leaves ASCII periods on sentence ends.
                    body = encoded[low:high].rstrip(b".").rstrip()
                    return low, max(anchor_end, low + len(body))
            break
    return None


def clock_values(text: str) -> tuple[str, ...]:
    """Return exact explicit clock spellings in source order."""
    return tuple(folded(text[start:end]) for start, end in clock_value_spans(text))


def project_clock_successor(
    old: str, current: str, text: str, quote: QuoteSpanV1, placement: PastSupport,
    old_time: str, new_time: str,
) -> tuple[PastSupport, str, tuple[QuoteSpanV1, ...]] | None:
    """Keep the moved predicate and the independently stated new event time."""
    result = reworded_statement(current, names={}, values=[old_time])
    label = support_words(old) - support_words(old_time)
    encoded = text.encode("utf-8")
    successor = encoded[placement.successor.byte_start - quote.byte_start:
                        placement.successor.byte_end - quote.byte_start].decode("utf-8")
    if (result is None or result[1] is not None or clock_values(result[0]) != (new_time,)
            or not label or not label <= support_words(current) & support_words(successor)
            or placement.predecessor.byte_end > placement.successor.byte_start):
        return None
    ranges = [(start, end) for start, end in clock_value_spans(text)
              if folded(text[start:end]) == old_time]
    if len(ranges) != 1:
        return None
    (start, end), = ranges
    low = placement.predecessor.byte_start - quote.byte_start
    lead = encoded[low:len(text[:start].encode("utf-8"))].decode("utf-8")
    needed = support_words(result[0]) - support_words(successor)
    if not lead.isascii():
        return None
    end_of_lead = max((end for token, _, end in token_spans(lead)
                       if support_words(token) & needed), default=0)
    if not end_of_lead:
        return None
    cut = QuoteSpanV1(evidence_id=quote.evidence_id,
                      byte_start=quote.byte_start + len(text[:start].encode("utf-8")),
                      byte_end=quote.byte_start + len(text[:end].encode("utf-8")))
    prefix = QuoteSpanV1(evidence_id=quote.evidence_id,
                         byte_start=placement.predecessor.byte_start,
                         byte_end=placement.predecessor.byte_start + end_of_lead)
    return replace(placement, predecessor=cut), result[0], (prefix, placement.successor)
