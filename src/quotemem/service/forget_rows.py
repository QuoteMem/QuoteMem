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

from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import timedelta, timezone
from typing import TYPE_CHECKING, cast

from quotemem.core.delivery import instant
from quotemem.core.entities import DESCRIPTIVE, QuoteSpanV1, given_naming
from quotemem.core.recall import SUMMARY_ONLY_ORIGINS
from quotemem.core.recall_agent import request_sentences
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import token_contained
from quotemem.core.time_zone import wall_clock
from quotemem.forget.units import CandidateRow, standing
from quotemem.service.forget_evidence import grouped_quotes, original_evidence, quote_texts
from quotemem.store.candidate_rows import candidate_rows
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_request import span_counts

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.query import ScopeV1
    from quotemem.service.forget_core import Rows
    from quotemem.service.forget_told import Reach
    from quotemem.store.scope_reading import ScopeReading
    from quotemem.store.writer import Writer

# The lifecycle state of an Item that no read shows whatever its head says.
_ERASED = "erased"
_ACTIVE = "active"


def _quoted(reading: ScopeReading, places: Sequence[int]) -> Iterator[list[str]]:
    return grouped_quotes(reading.writer, (reading.snapshot(place).quote_spans
                                           for place in places), whole=reading.scope)


def _pool(reading: ScopeReading) -> tuple[CandidateRow, ...]:
    """`StoreRows.pool` of a reading at its moment."""
    read = reading.reads()
    # The quotes of a summary cover a whole session: it is withdrawn, never taken.
    places = [place for place in reading.readable_places()
              if reading.items[place]["lifecycle_state"] != _ERASED
              and reading.snapshot(place).origin not in SUMMARY_ONLY_ORIGINS]
    found: list[CandidateRow] = []
    for place, texts in zip(places, reading.sourced(places, _quoted), strict=True):
        item, snapshot = reading.items[place], reading.told(place)
        quotes = tuple(snapshot.quote_spans)
        found.append(CandidateRow(
            memory_id=item["object_id"], revision_id=item["current_revision_id"],
            statement=snapshot.statement, statement_digest=snapshot.statement_digest,
            lifecycle=item["lifecycle_state"], readable=True, quotes=quotes,
            quote_texts=tuple(text if read.p_span(span) else ""
                              for span, text in zip(quotes, texts, strict=True)),
            groups=tuple(tuple(group) for group in snapshot.support_groups),
            entity_id=snapshot.entity_id, about=tuple(snapshot.about_entity_ids),
            names=tuple(entry.name for entry in given_naming(snapshot.naming)),
            keywords=tuple(snapshot.keywords),
            sensitive=bool(snapshot.sensitivity_classes),
            labels=tuple(entry.name for entry in snapshot.naming
                         if entry.name_kind == DESCRIPTIVE)))
    return tuple(found)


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
            rows = writer.scope_messages().read(writer, scope.scope_kind, scope.scope_id)
            return requested_ranges(writer, scope.scope_id, statement, rows)

    def said(self, spans: Sequence[QuoteSpanV1]) -> Sequence[tuple[QuoteSpanV1, str]]:
        """Each span of a message that can still be read, with its words."""
        return [(span, text) for span, text in zip(
            spans, quote_texts(self._writer, spans), strict=True) if text.strip()]

    def sentences(
        self, spans: Sequence[QuoteSpanV1]) -> Mapping[QuoteSpanV1, tuple[QuoteSpanV1, str]]:
        """The sentence, or the sentences, of a message that each span stands in, with their
        place, as they can still be read."""
        writer = self._writer
        whole: dict[str, QuoteSpanV1] = {}
        with writer.write_scope():
            for span in spans:
                if span.evidence_id not in whole and (
                        row := original_evidence(writer, span.evidence_id)) is not None:
                    whole[span.evidence_id] = QuoteSpanV1(
                        evidence_id=span.evidence_id, byte_start=row["byte_start"],
                        byte_end=row["byte_start"] + len(row["text"].encode()))
        texts = {part.evidence_id: (part.byte_start, text)
                 for part, text in self.said(list(whole.values()))}
        found: dict[QuoteSpanV1, tuple[QuoteSpanV1, str]] = {}
        for span in spans:
            base, text = texts.get(span.evidence_id, (0, ""))
            low, high = (len(text.encode()[:at - base].decode(errors="ignore"))
                         for at in (span.byte_start, span.byte_end))
            around = [(a, b) for a, b in request_sentences(text) if a < high and low < b]
            if around:
                start, end = around[0][0], around[-1][1]
                at = base + len(text[:start].encode())
                found[span] = span.model_copy(update={
                    "byte_start": at,
                    "byte_end": at + len(text[start:end].encode())}), text[start:end]
        return found

    def counted(self, spans: Sequence[QuoteSpanV1]) -> tuple[int, int]:
        """How many sentences the spans lie in, and how many messages."""
        return span_counts(self._writer, spans)

    def days(self, spans: Sequence[QuoteSpanV1]) -> Mapping[QuoteSpanV1, str]:
        """The local date and time of each message, including the sender's offset."""
        found: dict[QuoteSpanV1, str] = {}
        with self._writer.write_scope():
            for span in spans:
                row = self._writer.get_row("evidence", span.evidence_id)
                if row is None or (at := row["source_observed_at"]) is None:
                    continue
                offset = cast(Mapping[str, int | None], row["source_descriptor"] or {}).get(
                    "utc_offset_minutes")
                if (moment := instant(wall_clock(at, offset))) is not None:
                    local = moment.replace(tzinfo=timezone(timedelta(minutes=offset or 0)))
                    found[span] = local.isoformat(
                        " ", timespec="milliseconds" if local.microsecond else "seconds")
        return found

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
            messages = [(row["role"] == MESSAGE_ROLE_USER, QuoteSpanV1(
                evidence_id=row["object_id"], byte_start=row["byte_start"],
                byte_end=row["byte_start"] + len(row["text"].encode())), str(row["text"]))
                for row in writer.scope_messages().read(
                    writer, scope.scope_kind, scope.scope_id)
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
            return writer.scope_readings().of(TxnRows(
                writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")).whole(_pool)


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

    def sentences(
        self, spans: Sequence[QuoteSpanV1]) -> Mapping[QuoteSpanV1, tuple[QuoteSpanV1, str]]:
        return self.every.sentences(spans)

    def counted(self, spans: Sequence[QuoteSpanV1]) -> tuple[int, int]:
        return self.every.counted(spans)

    def days(self, spans: Sequence[QuoteSpanV1]) -> Mapping[QuoteSpanV1, str]:
        return self.every.days(spans)

    def pool(self, scope: ScopeV1) -> Sequence[CandidateRow]:
        return [row for row in self.every.pool(scope) if self._reach.eligible(row.quotes)]
