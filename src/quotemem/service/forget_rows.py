"""The store's memories as candidates of a forget request (``ForgetCore``'s ``Rows``).

A reader only. It turns stored rows into `CandidateRow`, by the same predicates the reads
use (``p_mem``, ``p_ver``, ``p_span``), so the unit builder and the votes see a memory as a
person does. It names rows; it can change none.

What it fills: the head (id, revision, statement and its digest), the Item's lifecycle,
whether the head reads, the quotes with their readable text, the support groups, the
entities, the names the memory gives and its keywords. ``heads`` reads them with what each
memory replaced and what followed it (``store.candidate_rows``); ``pool`` leaves the links
out, as it reads a whole scope.

Design: ``PLAN.md`` section 2.5. Lane ``plans`` owns this module.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from quotemem.core.entities import DESCRIPTIVE, MemorySnapshotV2, QuoteSpanV1, given_naming
from quotemem.core.recall import SUMMARY_ONLY_ORIGINS
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import token_contained
from quotemem.forget.units import CandidateRow, standing
from quotemem.service.forget_evidence import quote_texts
from quotemem.store.candidate_rows import candidate_rows
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import EvidenceRows, MemoryTableRows
from quotemem.store.memory_commit import readability

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.query import ScopeV1
    from quotemem.core.readability import Readability
    from quotemem.service.forget_core import Rows
    from quotemem.service.forget_told import Reach
    from quotemem.store.writer import Writer

# The lifecycle state of an Item that no read shows whatever its head says.
_ERASED = "erased"
_ACTIVE = "active"
_USER_MESSAGE = "user_message"


def candidate_row(
    writer: Writer, read: Readability, item: Mapping[str, Any], head: Mapping[str, Any],
    snapshot: MemorySnapshotV2, *, why: str = "",
) -> CandidateRow:
    """One stored memory as a candidate, read by its head."""
    quotes = tuple(snapshot.quote_spans)
    shown = [read.p_span(span) for span in quotes]
    texts = quote_texts(writer, [span for span, ok in zip(quotes, shown, strict=True) if ok])
    readable = iter(texts)
    return CandidateRow(
        memory_id=item["object_id"], revision_id=head["object_id"],
        statement=snapshot.statement, statement_digest=snapshot.statement_digest,
        lifecycle=item["lifecycle_state"], readable=read.p_ver(snapshot), quotes=quotes,
        quote_texts=tuple(next(readable) if ok else "" for ok in shown),
        groups=tuple(tuple(group) for group in snapshot.support_groups),
        entity_id=snapshot.entity_id, about=tuple(snapshot.about_entity_ids),
        names=tuple(entry.name for entry in given_naming(snapshot.naming)),
        keywords=tuple(snapshot.keywords), why=why,
        sensitive=bool(snapshot.sensitivity_classes),
        labels=tuple(entry.name for entry in snapshot.naming
                     if entry.name_kind == DESCRIPTIVE))


class StoreRows:
    """`quotemem.service.forget_core.Rows` over the single Writer.

    Args:
        writer: The single Writer.
        clock: The trusted millisecond clock the predicates read expiry with.
    """

    def __init__(self, writer: Writer, clock: Callable[[], int]) -> None:
        self._writer, self._clock = writer, clock

    def heads(self, scope: ScopeV1, memory_ids: Sequence[str]) -> Mapping[str, CandidateRow]:
        """Each named memory of the scope that still has a head, current or past, in the
        order named, with its links and earlier versions, then the memories those links
        name. A memory of another scope and one that is gone are left out."""
        return {row.memory_id: row for row in candidate_rows(
            self._writer, scope, memory_ids, now=self._clock())}

    def review(self, scope: ScopeV1, statement: str) -> list[QuoteSpanV1]:
        """Match sealed review items without exposing them to the judge."""
        from quotemem.store.add_review import requested_ranges

        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            rows = txn.pages(EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id))
            return requested_ranges(writer, scope.scope_id, statement, rows)

    def said(self, spans: Sequence[QuoteSpanV1]) -> Sequence[tuple[QuoteSpanV1, str]]:
        """Each span of a message that can still be read, with its words."""
        return [(span, text) for span, text in zip(
            spans, quote_texts(self._writer, spans), strict=True) if text.strip()]

    def given(self, scope: ScopeV1, memory_ids: Sequence[str]) -> Mapping[str, CandidateRow]:
        """`heads`, for a read-back: whatever of them the store still gives."""
        return self.heads(scope, memory_ids)

    def standing(self, scope: ScopeV1, forms: Sequence[str],
                 own: str) -> Mapping[str, tuple[QuoteSpanV1, ...]]:
        """Every place of a message, whoever said it, where one of ``forms`` can still be read.

        ``own`` is the Add of the request itself. A form counts only when the person said it.
        """
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            messages = [(row["role"] == MESSAGE_ROLE_USER, QuoteSpanV1(
                evidence_id=row["object_id"], byte_start=row["byte_start"],
                byte_end=row["byte_start"] + len(row["text"].encode())), str(row["text"]))
                for row in txn.pages(EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id))
                if row["state"] == _ACTIVE and row["request_id"] != own and row["text"]]
        found: dict[str, tuple[QuoteSpanV1, ...]] = {}
        for form in forms:
            shown = [(mine, standing([(span, text)], (form,))) for mine, span, text in messages
                     if token_contained(form, text)]
            places = [(mine, span) for mine, spans in shown
                      for span, text in self.said(spans) if token_contained(form, text)]
            if any(mine for mine, _ in places):
                found[form] = tuple(span for _, span in places)
        return found

    def pool(self, scope: ScopeV1) -> Sequence[CandidateRow]:
        """Every memory of the scope a read could show: the current ones, and the past ones
        whose head still reads (the memory list shows those as past)."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            query = MemoryTableRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                                    after_commit_seq=None)
            rows = self._candidates(txn, read, txn.heads(txn.pages(query), sources=True))
        return [row for row in rows.values()
                if row.readable and row.lifecycle != _ERASED]

    def _candidates(
        self, txn: TxnRows, read: Readability,
        heads: Iterable[tuple[Mapping[str, Any], Mapping[str, Any] | None]],
    ) -> dict[str, CandidateRow]:
        found: dict[str, CandidateRow] = {}
        for item, head in heads:
            if head is None:
                continue
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            if snapshot.origin in SUMMARY_ONLY_ORIGINS:
                continue  # Its quotes cover a whole session: it is withdrawn, never taken.
            row = candidate_row(self._writer, read, item, head, txn.named_as_told(head, snapshot))
            found[row.memory_id] = row
        return found


class ReachedRows:
    """The candidates of a request that reaches only what was told before it (`Reach`).

    A fact told again later, or first told later, is no candidate, however it is found.
    """

    def __init__(self, rows: Rows, reach: Reach) -> None:
        self.every = rows.every if isinstance(rows, ReachedRows) else rows
        self._reach = reach

    def heads(self, scope: ScopeV1, memory_ids: Sequence[str]) -> Mapping[str, CandidateRow]:
        return {memory_id: row for memory_id, row in self.every.heads(scope, memory_ids).items()
                if self._reach.eligible(row.quotes)}

    def given(self, scope: ScopeV1, memory_ids: Sequence[str]) -> Mapping[str, CandidateRow]:
        return self.every.given(scope, memory_ids)

    def said(self, spans: Sequence[QuoteSpanV1]) -> Sequence[tuple[QuoteSpanV1, str]]:
        return self.every.said(spans)

    def pool(self, scope: ScopeV1) -> Sequence[CandidateRow]:
        return [row for row in self.every.pool(scope) if self._reach.eligible(row.quotes)]
