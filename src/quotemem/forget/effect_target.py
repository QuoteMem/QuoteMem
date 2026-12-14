"""Select an effect-only detail and the current claim its source can still support."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
from quotemem.core.forget_detail import (
    DetailRequest,
    detail_values,
    owned,
    quote_ranges,
    rest_told,
)
from quotemem.core.privacy import TrimmedSupport, support_words, trimmed_support
from quotemem.core.readability import ByteRange, EvidenceHeader, Readability


@dataclass(frozen=True, slots=True)
class EffectTarget:
    """A source-only cut with proof that the existing statement can still be read.

    Attributes:
        cuts: Exact half-open UTF-8 spans to withhold in the checked source.
        statement: The current head's independently supported statement.
        support: The Writer's surviving quote groups and filtered keywords.
    """

    cuts: tuple[QuoteSpanV1, ...]
    statement: str
    support: TrimmedSupport


@dataclass(frozen=True, slots=True)
class _Projection:
    """Evidence readability with the tentative cut added to the existing withholding."""

    object_id: str
    scope_kind: str
    scope_id: str
    state: str
    route_state: str
    expires_at: int | None
    withheld_spans: tuple[ByteRange, ...]


def select_effect_target(
    detail: DetailRequest | None,
    head: MemorySnapshotV2,
    source: QuoteSpanV1,
    read: Readability,
    *,
    quoted: Callable[[QuoteSpanV1], str | None],
) -> EffectTarget | None:
    """Select a scoped cut on a source read as telling the requested property.

    The existing detail readers must locate the asked value, and the head must be
    independently supported by the original bytes left after the cut. The same
    support trim used during forget compensation supplies that proof.

    Args:
        detail: The explicitly requested property as read by the detail reader.
        head: A current candidate head associated with the judged source.
        source: The readable judged source span before any planned withholding.
        read: The current read's scope, clock and evidence.
        quoted: Exact original text of a readable span, or None when unavailable.

    Returns:
        The cut and the surviving head proof. None means no supported effect-only
        selection was found and authorizes no source or memory deletion.
    """
    if detail is None or not owned(head.statement, detail) or detail_values(head.statement, detail):
        return None
    header = read.evidence(source.evidence_id)
    if header is None or not read.p_span(source) or not read.p_ver(head):
        return None
    text = quoted(source)
    if text is None or len(text.encode("utf-8")) != source.byte_end - source.byte_start:
        return None
    values = detail_values(text, detail)
    ranges = quote_ranges(text, values, detail)
    if (not ranges or [text[start:end] for start, end in ranges] != values
            or not rest_told(text, ranges, (head.statement,), detail)):
        return None

    cuts = tuple(QuoteSpanV1(
        evidence_id=source.evidence_id,
        byte_start=source.byte_start + len(text[:start].encode("utf-8")),
        byte_end=source.byte_start + len(text[:end].encode("utf-8")),
    ) for start, end in ranges)
    projected = _Projection(
        header.object_id, header.scope_kind, header.scope_id, header.state,
        header.route_state, header.expires_at, (*header.withheld_spans, *cuts),
    )

    def evidence(evidence_id: str) -> EvidenceHeader | None:
        return projected if evidence_id == source.evidence_id else read.evidence(evidence_id)

    support = trimmed_support(
        head, replace(read, evidence=evidence), quoted=quoted,
        forgotten=frozenset(word for value in values for word in support_words(value)),
    )
    if support is None:
        return None
    groups = tuple(
        group for group in support.groups
        if all((piece := quoted(span)) is not None and not quote_ranges(piece, values, detail)
               for span in group)
    )
    if not groups:
        return None
    return EffectTarget(cuts, head.statement, replace(support, groups=groups))
