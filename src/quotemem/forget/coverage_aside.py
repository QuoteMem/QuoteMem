"""Bind a correction's displaced value to its own ballot or its approved predecessor."""

from __future__ import annotations

from collections.abc import Mapping

from quotemem.core.ended_parts import replaced_part, replaced_text
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_reword import code_forms, ended_projection, linked_projection
from quotemem.core.privacy import support_words
from quotemem.core.recall_agent import SHORT_NOT_NAMES, content_terms, states_change
from quotemem.core.shared_clause import only_words
from quotemem.core.statement import (
    own_token,
    statement_digest,
    token_contained,
    token_seq,
    token_spans,
)
from quotemem.forget.guard import valid_edit
from quotemem.forget.request_record import DROP_ASIDE, WHOLE, UnitV1
from quotemem.forget.units import CandidateRow, old_words, subtract_spans, support_left


def _displaced(tail: str, prior: str, kept: str) -> str:
    """An old field qualifier may precede its value in one version only."""
    for _, start, _ in token_spans(tail, original=True):
        if not support_words(tail[:start]) <= support_words(prior):
            break
        value = tail[start:]
        if not token_seq(value) or token_contained(value, kept):
            continue
        if token_contained(value, prior) or code_forms(value, prior):
            return value
    return ""


def _survives(
    prior: str, before: str, kept: str, source: str, span: QuoteSpanV1,
    cuts: tuple[QuoteSpanV1, ...],
) -> bool:
    """Verify the new value in the unmasked part of the same citation.

    A correction can have a translated field label. Compare the new content
    with the old assertion and require its changed words on the retained side.
    """
    raw = source.encode()
    if len(raw) != span.byte_end - span.byte_start:
        return False
    try:
        parts = [raw[q.byte_start - span.byte_start:q.byte_end - span.byte_start].decode()
                 for q in subtract_spans((span,), cuts)]
    except UnicodeDecodeError:
        return False
    if valid_edit(before, kept, parts):
        return True
    changed = content_terms(kept) - content_terms(prior) - SHORT_NOT_NAMES
    values = {word for word in changed if not states_change(word)}
    if values and values <= content_terms(" ".join(parts)):
        return True
    # A translated change may retain the spelling of both values while
    # translating the surrounding predicate and time. Require the complete
    # new run, absent in the prior assertion, in one surviving source piece.
    run = "".join(word for word in token_seq(kept) if own_token(word))
    return (len(run) > 1 and run in kept and not token_contained(run, prior)
            and any(token_contained(run, part) for part in parts))


def _bound(
    before: str, after: str, value: str, said: tuple[str, ...], span: QuoteSpanV1,
    quote: str, cuts: tuple[QuoteSpanV1, ...],
) -> bool:
    """Each cut must tell the displaced value and stay within its own source range."""
    raw = quote.encode()
    if len(raw) != span.byte_end - span.byte_start:
        return False
    # A repeated value may lose its qualifier or share groups with the
    # current value. Bind just the words the two versions differ on.
    lost = tuple(span.model_copy(update={
        "byte_start": span.byte_start + start, "byte_end": span.byte_start + end})
        for start, end in only_words(quote, before, after))
    allowed = (*old_words(((span, quote),), value, said, kept=after), *lost)
    for source in cuts:
        low, high = source.byte_start - span.byte_start, source.byte_end - span.byte_start
        try:
            piece = raw[low:high].decode()
        except UnicodeDecodeError:
            return False
        told = token_contained(value, piece) or bool(code_forms(value, piece))
        if source in lost or told and not subtract_spans((source,), allowed):
            continue
        # The planner can keep some or all of an opening separator. Accept
        # only the complete clause within its own original boundaries.
        if not any(len(quote[:a].encode()) <= low < high <= len(quote[:b].encode())
                   and token_seq(quote[a:b]) == token_seq(piece)
                   for a, b in replaced_text(quote)):
            return False
        if not told and not any(not subtract_spans((part,), (source,)) for part in lost):
            return False
    return True


def supported_aside(
    prior: UnitV1 | None, unit: UnitV1, rows: Mapping[str, CandidateRow], *, voted: bool = False,
) -> bool:
    """Verify the exact correction, including any separate loss in its citation."""
    if (unit.change != DROP_ASIDE or unit.item is None or not unit.now or not unit.after
            or unit.protected or unit.details):
        return False
    row = rows.get(unit.row)
    if (row is None or not row.readable
            or row.revision_id != unit.item.revision_id or row.statement != unit.now
            or unit.item.after_digest != statement_digest(unit.after)
            or len(row.quotes) != len(row.quote_texts) or not support_left(row, unit)):
        return False
    aside = replaced_part(unit.now)
    if (aside is None or aside[0] != unit.after
            or not valid_edit(unit.now, unit.after, (unit.now,))):
        return False
    if voted:
        for span, text in zip(row.quotes, row.quote_texts, strict=True):
            if (text and not subtract_spans(unit.sources, (span,))
                    and _bound(unit.now, unit.after, aside[1], (), span, text, unit.sources)):
                return True
        return False
    if (prior is None or prior.n != unit.n or prior.change != WHOLE or not prior.now
            or prior.followed_by != unit.row or prior.row == unit.row or prior.item is None):
        return False
    old = rows.get(prior.row)
    if (old is None or old.revision_id != prior.item.revision_id or old.statement != prior.now):
        return False
    # A translated quote can use a separate spelling. Check the link against
    # the predecessor's own quote and the correction in the same language.
    for text in old.quote_texts:
        cut = linked_projection(prior.now, text, unit.now, row.quotes, row.quote_texts)
        if (cut and cut.statement == unit.after and cut.support
                and not subtract_spans(unit.sources, cut.cuts)):
            return True
    value = _displaced(aside[1], prior.now, unit.after)
    if not value:
        return False
    for span, quote in zip(row.quotes, row.quote_texts, strict=True):
        if not quote or subtract_spans(unit.sources, (span,)):
            continue
        explicit = ended_projection(value, unit.now, span, quote)
        if (explicit and explicit.statement == unit.after and explicit.support
                and not subtract_spans(unit.sources, explicit.cuts)):
            return True
        if (_bound(unit.now, unit.after, value, old.quote_texts, span, quote, unit.sources)
                and _survives(prior.now, unit.now, unit.after, quote, span, unit.sources)):
            return True
    return False


def narrow_aside(
    prior: UnitV1 | None, unit: UnitV1, rows: Mapping[str, CandidateRow], *, voted: bool = False,
) -> UnitV1:
    """Keep only the independently grounded, displaced clause of a correction.

    An old and a new assertion can share the field label as well as the old
    value. A match on that label outside the correction is no reason to erase
    it. Never extend a proposed interval or discard a second mention of the
    displaced value to make an otherwise unsupported edit appear complete.
    """
    if (unit.change != DROP_ASIDE or not unit.now or not unit.after or unit.protected
            or len(unit.sources) < 2 or not (voted or prior)):
        return unit
    row = rows.get(unit.row)
    aside = replaced_part(unit.now)
    if (row is None or not aside or aside[0] != unit.after
            or len(row.quotes) != len(row.quote_texts)):
        return unit
    for span, quote in zip(row.quotes, row.quote_texts, strict=True):
        if not quote or subtract_spans(unit.sources, (span,)):
            continue
        # Use only what the correction itself sets apart, independent of
        # matches supplied by the predecessor's wording.
        retired = old_words(((span, quote),), aside[1])
        cuts = tuple(q for q in unit.sources if not subtract_spans((q,), retired))
        if not cuts or len(cuts) == len(unit.sources):
            continue
        if subtract_spans(retired, cuts):
            continue
        candidate = unit.model_copy(update={"sources": cuts})
        if supported_aside(prior, candidate, rows, voted=voted):
            return candidate
    return unit
