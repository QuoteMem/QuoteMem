"""Source binding for coordinated named members of a shared predicate."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
from quotemem.core.forget_reword import coordinated_remainder, left_out, value_pattern
from quotemem.core.privacy import quote_pieces, shown_terms, support_words
from quotemem.core.readability import Readability


def shared_role_terms(
    snapshot: MemorySnapshotV2,
    statement: str,
    read: Readability,
    quoted: Callable[[QuoteSpanV1], str | None],
    *,
    any_script: bool,
    support: Sequence[Sequence[QuoteSpanV1]] = (),
) -> frozenset[str]:
    """Resolve the words that belong to the retained members of the same source quote: the
    role they share with the one removed, and what their own names share with the removed one
    ("Xiao" of Xiao Li beside a removed Xiao Wang).

    A candidate must render the existing predicate with exactly one named member removed.
    The original quote must put that member in withheld bytes and a retained one, whole, in
    readable bytes. Once the plan has support, it must carry the retained member itself.
    """
    shown = shown_terms if any_script else support_words
    for removed_name in left_out(snapshot.statement, statement):
        binding = coordinated_remainder(snapshot.statement, removed_name)
        if binding is None or binding.statement != statement:
            continue
        removed = value_pattern(removed_name)
        for span in snapshot.quote_spans:
            evidence = read.evidence(span.evidence_id)
            if evidence is None or not read.p_src(evidence):
                continue
            readable, withheld = quote_pieces(span, evidence.withheld_spans)
            if not any(
                (text := quoted(part)) is not None and removed.search(text) for part in withheld
            ):
                continue
            candidates = readable if not support else tuple(
                part for group in support for part in group
                if part.evidence_id == span.evidence_id and span.byte_start <= part.byte_start
                and part.byte_end <= span.byte_end and read.p_span(part)
            )
            texts = [text for part in candidates if (text := quoted(part)) is not None]
            retained = [name for name in binding.retained_names
                        if any(value_pattern(name).search(text) for text in texts)]
            if retained:
                return shown(binding.role).union(*map(shown, retained))
    return frozenset()
