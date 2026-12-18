"""Offer current memories supported by what the user said during a requested period."""

from __future__ import annotations

from quotemem.core.add_read_view import MessageKey, MessageRecord
from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
from quotemem.core.forget_time import source_reference, source_window
from quotemem.core.query import ScopeV1
from quotemem.core.recall_snapshot import SourceRowV2, evidence_record
from quotemem.core.statement import token_contained
from quotemem.ingestion.sources import attribute, source_runs
from quotemem.service.forget_evidence import scoped_quote_texts
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import EvidenceRows, MemoryTableRows
from quotemem.store.memory_commit import readability
from quotemem.store.source_labels import source_label_view
from quotemem.store.writer import Writer


def user_ranges(txn: TxnRows, key: MessageKey) -> tuple[tuple[int, int], ...]:
    """Resolve all parts together so a speaker label governs later parts too."""
    query = EvidenceRows(scope_kind=txn.scope_kind, scope_id=txn.scope_id,
                         session_id=key.session_id, request_id=key.request_id)
    parts = [evidence_record(SourceRowV2.from_evidence(row)) for row in txn.pages(query)
             if row["ordinal"] == key.ordinal]
    if not parts:
        return ()
    message = MessageRecord(key, tuple(sorted(parts, key=lambda part: part.part_no)))
    labels = source_label_view(txn.writer, readability(txn), [message])
    return tuple((run.byte_start, run.byte_end) for run in source_runs(message.parts, labels)
                 if attribute(run, txn.scope_id).authenticated_self)


def _said_at(
    txn: TxnRows, span: QuoteSpanV1, window: tuple[int, int],
    speakers: dict[MessageKey, tuple[tuple[int, int], ...]],
) -> int | None:
    """Read only the date of an in-scope quote wholly attributed to the user."""
    source = txn.get("evidence", span.evidence_id)
    if (source is None or source["scope_kind"] != txn.scope_kind
            or source["scope_id"] != txn.scope_id or source["kind"] != "user_message"):
        return None
    when = source["source_observed_at"]
    if when is None or not window[0] <= when < window[1]:
        return None
    key = MessageKey(source["session_id"], source["request_id"], source["ordinal"])
    if key not in speakers:
        speakers[key] = user_ranges(txn, key)
    if any(lo <= span.byte_start and span.byte_end <= hi for lo, hi in speakers[key]):
        return when
    return None


def time_choices(
    writer: Writer, scope: ScopeV1, text: str, *, now: int, offset_minutes: int = 0,
) -> tuple[str, ...] | None:
    """Find choices for a dated reference to prior speech in the authenticated sentence.

    None leaves other requests alone. An empty result keeps an unresolved time
    constraint from falling through to a broader search. Even one ID needs a choice.
    """
    reference = source_reference(text)
    if reference is None:
        return None
    if reference.period is None:
        return ()
    window = source_window(reference.period, now=now, offset_minutes=offset_minutes)
    if window is None:
        return ()
    speakers: dict[MessageKey, tuple[tuple[int, int], ...]] = {}
    latest: dict[str, int] = {}
    with writer.write_scope():
        txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, now, "")
        read = readability(txn)
        query = MemoryTableRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)
        for item, head in txn.heads(txn.pages(query), sources=True):
            if head is None:
                continue
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            if not read.p_mem(item["lifecycle_state"], snapshot):
                continue
            if reference.topic and not token_contained(reference.topic, snapshot.statement):
                continue
            indices = {index for group in read.p_quote(snapshot).groups
                       for index in snapshot.support_groups[group]}
            for index in indices:
                span = snapshot.quote_spans[index]
                when = _said_at(txn, span, window, speakers)
                if when is None:
                    continue
                if reference.topic and not any(
                    token_contained(reference.topic, quote)
                    for quote in scoped_quote_texts(writer, scope, [span])
                ):
                    continue
                memory_id = item["object_id"]
                latest[memory_id] = max(when, latest.get(memory_id, when))
    return tuple(sorted(latest, key=lambda key: (-latest[key], key))[:5])
