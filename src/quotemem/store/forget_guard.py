"""Validate the actual rows of an erasure against its frozen changes."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence, Set
from typing import TYPE_CHECKING

from quotemem.core.ended_parts import replaced_part, replaced_text
from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.forget_consent import PART_REWORD, PART_VERSIONS, PART_WHOLE, ConsentV1
from quotemem.core.forget_parts import has_content
from quotemem.core.forget_reword import contrast_tail, linked_projection
from quotemem.core.forget_state import ErasureFenceV1, ForgetRewordV1
from quotemem.core.inference import StoredInferenceOutput
from quotemem.core.judge_output import JudgeV8
from quotemem.core.judge_records import JudgeResultIndexV8
from quotemem.core.neighbor_snapshot import NeighborSnapshotV1
from quotemem.core.privacy import clause_separator
from quotemem.core.query import ScopeV1
from quotemem.core.statement import statement_digest, token_seq
from quotemem.forget.footprint import needed_words
from quotemem.forget.guard import bound_spans, translated_cut, valid_edit
from quotemem.store.guard_add import within_mask
from quotemem.store.readable_effect import (
    EVIDENCE,
    ITEM,
    REVISION,
    EntryKind,
    ReadableRows,
    Row,
    RowKey,
    remaining,
)
from quotemem.store.withheld_bytes import merged_ranges, original_row

if TYPE_CHECKING:
    from quotemem.store.writer import Writer


def accepted_group(writer: Writer, head: MemorySnapshotV2, *, update: bool = False) -> bool:
    """Reopen one complete, user-authored support group at its original byte positions."""
    quotes = head.quote_spans
    if not head.verdict_ref or head.support_groups != [list(range(len(quotes)))]:
        return False
    with writer.write_scope():
        if writer.get_row("artifact", head.verdict_ref) is None or any(
                (row := original_row(writer, writer.get_row("evidence", q.evidence_id)))
                is None or row["role"] != USER or row["withheld_spans"] for q in quotes):
            return False
        result = writer.read_logical(head.verdict_ref, "result_index")
        if (not isinstance(result, JudgeResultIndexV8) or not result.output_ref
                or not result.resolved or update != any(
                    link.relation in ("update", "correct") for link in result.resolved.relations)
                or writer.get_row("artifact", result.snapshot_ref) is None
                or writer.get_row("artifact", result.output_ref) is None):
            return False
        seen = writer.read_logical(result.snapshot_ref, "decision_set")
        reply = writer.read_logical(result.output_ref, "llm_output")
    if (not isinstance(seen, NeighborSnapshotV1) or len(seen.quotes) != len(quotes)
            or seen.member_input_digest != result.member_input_digest
            or not isinstance(reply, StoredInferenceOutput) or not isinstance(reply.output, JudgeV8)
            or not reply.output.faithful or reply.output.group_support != ["supported"]):
        return False
    return (reply.output.change_span == (seen.quotes[0].handle if update else None)
            and {(s.evidence_id, s.byte_start, s.byte_end) for s in seen.quotes}
            == {(q.evidence_id, q.byte_start, q.byte_end) for q in quotes})


def checked_edit(writer: Writer, scope_id: str, consent: ConsentV1, edit: ForgetRewordV1) -> bool:
    """Only reuse the service's grounding proof for the same recorded transition."""
    from quotemem.store.forget_request import load

    record = load(writer, ScopeV1(scope_kind="user", scope_id=scope_id),
                  consent.request.rsplit(":", 1)[-1])
    return record is not None and any(
        unit.exact_sources and unit.basis is not None and not unit.protected
        and unit.row == edit.memory_id
        and unit.statement_digest == edit.base_digest and unit.item is not None
        and unit.item.part == PART_REWORD and unit.item.after_digest == statement_digest(
            edit.statement) and all(s in consent.sources for s in unit.sources)
        for unit in record.units)


def surface(row: Row, span: QuoteSpanV1) -> str | None:
    """The exact surface at absolute offsets. A broken character is never evidence."""
    start, end = span.byte_start - row["byte_start"], span.byte_end - row["byte_start"]
    raw = row["text"].encode()
    if not 0 <= start < end <= len(raw) or row["object_id"] != span.evidence_id:
        return None
    try:
        return raw[start:end].decode("utf-8")
    except UnicodeDecodeError:
        return None


def crosses_quote(
    quote: QuoteSpanV1, run: QuoteSpanV1, row: Row, approved: Sequence[tuple[int, int]],
    statement: str,
) -> bool:
    """An exact vote with and without terminal punctuation has one common word boundary."""
    low, high = run.byte_start, run.byte_end
    start, end = quote.byte_start, quote.byte_end
    if start < low < end < high:
        inside, edge = (low, end), (end, high)
    elif low < start < high < end:
        inside, edge = (start, high), (low, start)
    else:
        return False
    if (low, high) not in approved:
        return True
    if inside not in approved:
        # A separately voted contrast can include the sentence stop even
        # when the retained citation ends just before it. Prove the entire
        # retained assertion up to the exact first byte of that contrast.
        citation = surface(row, quote)
        if not (citation and start < low and contrast_tail(citation)
                and bound_spans(statement, citation, quote, protect=True) == (
                    quote.model_copy(update={"byte_end": low}),)):
            return True
    text = surface(row, run.model_copy(update={"byte_start": edge[0], "byte_end": edge[1]}))
    return not text or has_content(text)


def kept_words(
    snapshot: MemorySnapshotV2, quote: QuoteSpanV1, read: Callable[[QuoteSpanV1], str | None],
    leaving: Collection[str], *, apart: bool, worded: Collection[str] = (),
) -> tuple[QuoteSpanV1, ...] | None:
    """`footprint.needed_words` of a version of a memory, with the original text of its
    citations as ``read`` gives it."""
    spans = snapshot.quote_spans
    return needed_words(
        snapshot.statement, quote, {span: text for span in spans if (text := read(span))},
        [[spans[at] for at in group] for group in snapshot.support_groups], leaving,
        apart=apart, worded=worded, single=len(snapshot.anchors) == 1)


def grounded(
    before: str, after: str, groups: Iterable[Sequence[QuoteSpanV1]],
    evidence: Callable[[str], Row | None], *, named: bool, tie: str | None,
) -> bool:
    """Check one complete group at a time, on the bytes still visible in that image."""
    if before == after:
        return True
    for group in groups:
        quotes: list[str] = []
        for span in group:
            row = evidence(span.evidence_id)
            if row is None or surface(row, span) is None:
                break
            for low, high in remaining(
                    [(span.byte_start, span.byte_end)], merged_ranges(row)):
                piece = span.model_copy(update={"byte_start": low, "byte_end": high})
                text = surface(row, piece)
                if text is None:
                    return False
                quotes.append(text)
        else:
            if quotes and valid_edit(before, after, quotes, named=named, tie=tie):
                return True
    return False


def projected_edit(
    writer: Writer, scope_id: str, consent: ConsentV1, old: MemorySnapshotV2, edit: ForgetRewordV1,
) -> bool:
    """A bilingual contrast has a separate constructive proof on each language track."""
    if not edit.support or edit.tie or edit.substitution:
        return False

    def quote(span: QuoteSpanV1) -> str:
        row = original_row(writer, writer.get_row("evidence", span.evidence_id))
        return (surface(row, span) or "") if row is not None else ""

    texts = [quote(span) for span in old.quote_spans]
    if len(texts) == 1 and not consent.admin_kind:
        from quotemem.store.forget_request import load

        record = load(writer, ScopeV1(scope_kind="user", scope_id=scope_id),
                      consent.request.rsplit(":", 1)[-1])
        if record and any(
                u.row == edit.memory_id and u.item in consent.items and u.asked and not u.protected
                and u.statement_digest == edit.base_digest and u.details
                and all(s in consent.sources for s in u.sources)
                and translated_cut(u, old.statement, edit.statement, old.quote_spans[0], texts[0])
                for u in record.units):
            return True
    # A single message can state both values without a prior memory. Require
    # the same complete contrast split in the head and its one citation.
    replacement = replaced_part(old.statement)
    if (replacement and replacement[0] == edit.statement and len(texts) == 1
            and len(edit.support) == 1 and len(edit.support[0]) == 1):
        span, = old.quote_spans
        kept, = edit.support[0]
        text, = texts
        for low, high in replaced_text(text):
            if token_seq(text[high:]) or not token_seq(text[:low]):
                continue
            edge = span.byte_start + len(text[:low].encode())
            # The delimiter introducing a retired clause can survive the
            # mask. It contributes no predicate to either support group.
            stop = edge
            for char in text[low:]:
                if not clause_separator(char) or token_seq(char):
                    break
                stop += len(char.encode())
            if (kept.evidence_id == span.evidence_id and kept.byte_start == span.byte_start
                    and edge <= kept.byte_end <= stop
                    and any(s.evidence_id == span.evidence_id and s.byte_start <= stop
                            and span.byte_end <= s.byte_end for s in consent.sources)
                    and valid_edit(old.statement, edit.statement, [text[:low]],
                                   correspondence=replacement[0])):
                return True
    for item in consent.items:
        if item.part != PART_WHOLE:
            continue
        row = writer.get_row("revision", item.revision_id)
        if row is None or row["memory_id"] != item.memory_id:
            continue
        prior = MemorySnapshotV2.model_validate(row["snapshot"])
        if prior.entity_id != old.entity_id or len(prior.quote_spans) != 1:
            continue
        cut = linked_projection(prior.statement, quote(prior.quote_spans[0]), old.statement,
                                old.quote_spans, texts)
        if (cut and edit.statement == cut.statement and edit.support == (cut.support,)
                and all(any(s.evidence_id == part.evidence_id and s.byte_start <= part.byte_start
                            and part.byte_end <= s.byte_end for s in consent.sources)
                        for part in cut.cuts)):
            return True
    return False


def _same_bytes(old: Row, new: Row, approved: Iterable[tuple[int, int]]) -> bool:
    """Check the actual mask union and every surviving byte, also during fill and recovery."""
    return all(old.get(key) == new.get(key) for key in (
        "scope_id", "scope_kind", "byte_end", "state", "route_state", "expires_at",
    )) and within_mask(old, new, approved)


def active_bounds(
    fence: ErasureFenceV1, consent: ConsentV1, *, physical: bool = False,
) -> ConsentV1:
    """Restrict a multi-admission list to this fence for comparison only.

    The controller starts all selected histories. It may remove only the
    selected chain and apply only the wordings it actually froze.
    """
    # A source-only receipt cannot itself authorize an extra memory transition.
    if not physical and fence.changed is not None and fence.changed.words_only:
        return consent.model_copy(update={"items": (), "sources": fence.changed.withheld})
    chain = set(fence.chain_ids)
    if fence.memory_id is not None:
        chain.add(fence.memory_id)
    worded = {edit.memory_id for edit in fence.rewordings}
    items = tuple(item for item in consent.items if (
        item.part == PART_VERSIONS or item.part == PART_WHOLE and item.memory_id in chain
        or item.part == PART_REWORD and item.memory_id in worded))
    spans = fence.spans if fence.changed is None else fence.changed.withheld
    return consent.model_copy(update={"items": items, "sources": spans})


def within_image(
    writer: Writer, before: ReadableRows, written: Mapping[RowKey, Row], deleted: Set[RowKey],
    fence: ErasureFenceV1,
) -> bool:
    """Check physical changes, including revisions hidden on both sides of a transaction.

    The fence is the result of projecting this admission. A broader list may cover other
    admissions, and cannot authorize an additional deletion or mask here.
    """
    consent = fence.consent
    if consent is None:
        return True  # checked separately by the unlisted admission and recovery rules
    given = consent
    # A source-only selection has no implicit citations. Whole IDs also
    # authorize their own aligned ranges, projected in _within_consent.
    selected: dict[str, list[tuple[int, int]]] = {}
    for span in consent.sources:
        selected.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    if any(kind == ITEM and key not in consent.whole() for kind, key in deleted):
        return False
    if any(kind in (ITEM, REVISION) for kind, _ in (*deleted, *written)):
        consent = active_bounds(fence, consent, physical=True)
    whole = consent.whole()

    for kind, identity in deleted:
        if kind == EVIDENCE:
            return False
        if kind == ITEM and identity not in whole:
            return False
        if kind == REVISION:
            prior = before.version(identity)
            if prior is not None and prior.memory_id not in whole:
                return False

    def evidence(key: str) -> Row | None:
        return written.get((EVIDENCE, key)) or before.rows.get(EVIDENCE, key)

    edits = consent.reworded()
    histories = consent.versions() | edits.keys()
    ranges: dict[str, list[tuple[int, int]]] = {}
    for span in fence.spans:
        ranges.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    expected: dict[str, list[tuple[int, int]]] = {}
    if fence.changed is not None:
        for span in fence.changed.withheld:
            expected.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
    for (kind, identity), row in written.items():
        if kind == ITEM:
            prior_item = before.rows.get(kind, identity)
            if prior_item is None or row["lifecycle_state"] != prior_item["lifecycle_state"]:
                return False
            if row.get("history_from") != prior_item.get("history_from") and (
                    identity not in histories):
                return False
            if row["current_revision_id"] != prior_item["current_revision_id"]:
                replacement = written.get((REVISION, row["current_revision_id"]))
                if replacement is None or replacement["memory_id"] != identity:
                    return False
        if kind == EVIDENCE:
            old = before.rows.get(kind, identity)
            if old is None or not _same_bytes(old, row, ranges.get(identity, ())):
                return False
            if not whole and any(remaining(merged_ranges(row), [
                    *merged_ranges(old), *selected.get(identity, ())])):
                return False
            if (fence.changed is not None
                    and before.entry((EntryKind.EVIDENCE, identity)) is not None
                    and any(remaining(merged_ranges(row), [
                        *merged_ranges(old), *expected.get(identity, ())]))):
                return False
        if kind != REVISION:
            continue
        mid = row["memory_id"]
        head = before.head(mid)
        if head is None:
            return False
        image = MemorySnapshotV2.model_validate(row["snapshot"])
        if image.statement == head.statement:
            continue
        admitted = next((edit for edit in fence.rewordings if edit.memory_id == mid
                         and edit.statement == image.statement
                         and edit.base_digest == head.snapshot.statement_digest), None)
        if edits.get(mid) != statement_digest(image.statement) or admitted is None:
            return False
        # Taking back an addition under administrative proof restores the exact earlier
        # statement on its own citations. Every other edit needs a constructive split.
        if consent.admin_kind and any(
                version.statement == image.statement for version in before.chain(mid)):
            continue
        groups = [tuple(image.quote_spans[i] for i in group) for group in image.support_groups]
        if checked_edit(writer, fence.scope_id, given, admitted):
            # The approved text can retain its own sources or the supported
            # pieces the admission froze. It cannot move to a different quote.
            if any(span not in head.quote_spans and not any(
                    span in group for group in admitted.support) for span in image.quote_spans):
                return False
            continue
        named = fence.name_asked or bool(head.named or admitted.tie)
        if not grounded(head.statement, image.statement, groups, evidence,
                        named=named, tie=admitted.tie):
            base = before.rows.get(REVISION, head.object_id)
            if base is None or tuple(groups) != admitted.support or any(
                    (part := evidence(s.evidence_id)) is None or surface(part, s) is None
                    or any(low < s.byte_end and s.byte_start < high
                           for low, high in merged_ranges(part))
                    for group in groups for s in group):
                return False
            old = MemorySnapshotV2.model_validate(base["snapshot"])
            if not projected_edit(writer, fence.scope_id, given, old, admitted):
                return False
    return True
