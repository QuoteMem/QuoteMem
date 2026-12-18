"""Read the locators of Add refusals and spend one, without changing a verdict.

The original remains withheld. The only bytes eligible for a new teaching are the exact
user range which that refusal sealed. A second cut overlapping it disqualifies it. A
rebuild carries that range sealed separately since its source contains only a marker.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from quotemem.core.controls import AddReviewV1
from quotemem.core.entities import EvidenceState, QuoteSpanV1, RouteState, WithheldReason
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import MAX_MESSAGE_BYTES, statement_digest
from quotemem.core.tool_names import shown_tool
from quotemem.store.metadata import StrictModel
from quotemem.store.withheld_bytes import WithheldSeal, original_row, restore

if TYPE_CHECKING:
    from quotemem.store.entity_ops import TxnRows
    from quotemem.store.writer import Writer

# Original byte starts are below this. Carried reviews use a separate range of keys.
CARRIED = MAX_MESSAGE_BYTES
_ACTIVE: EvidenceState = "active"
_INDEXED: RouteState = "indexed"


def review_key(scope: str, evidence: str) -> str:
    """A local decision register bound to one user's Evidence part."""
    return f"add_review:{scope}:{evidence}"


def decisions(writer: Writer, scope: str, evidence: str) -> AddReviewV1:
    """Read only the tool label and spent positions."""
    row = writer.get_control(review_key(scope, evidence))
    return AddReviewV1() if row is None else AddReviewV1.model_validate(row["value"])


def _carried(row: Mapping[str, Any]) -> list[str]:
    descriptor: Mapping[str, Any] = row.get("source_descriptor") or {}
    return descriptor.get("reviews") or []


def offer_review(writer: Writer, row: Mapping[str, Any], held: dict[str, Any],
                 digest: str) -> None:
    """Seal a refused assertion for one decision. Never re-offer a confirmation."""
    if row["role"] != MESSAGE_ROLE_USER or (
            row["session_id"].startswith("held-")
            and row["request_id"] == "confirm-" + row["session_id"][5:]):
        return
    held["review"] = writer.withheld_seal().seal_words(
        row["scope_id"], f'refused:{row["object_id"]}:{held["byte_start"]}', digest)


_FORGOTTEN: WithheldReason = "forgotten"
_LATE: ContextVar[tuple[ContentBindingDigest, ...]] = ContextVar("late_reviews", default=())


def review_binding(writer: Writer, row: Mapping[str, Any], start: int, end: int,
                   text: str) -> ContentBindingDigest:
    """Authenticate one exact assertion, including its original Add and byte coordinates."""
    return writer.bind_content("late-add-review", [
        row["scope_id"], row["session_id"], row["request_id"], row["object_id"],
        start, end, text])


@contextmanager
def reviewing(bindings: Sequence[ContentBindingDigest]) -> Iterator[None]:
    """Only the relearn pass of the current Add can supply reviewable assertions."""
    token = _LATE.set(tuple(bindings))
    try:
        yield
    finally:
        _LATE.reset(token)


def late_reviews() -> tuple[ContentBindingDigest, ...]:
    """The admitting fence freezes these before the first erasure batch."""
    return _LATE.get()


def offer_late(txn: TxnRows, touched: set[str], worker: str,
               bindings: Sequence[ContentBindingDigest]) -> None:
    """Offer an exact late refusal in the same transaction as the cut.

    A cascade, a wider or narrower cut or a different Add cannot use the
    decision. Ordinary forgetting still seals the original in the scrub step.
    """
    if not bindings:
        return
    for evidence in touched:
        original = original_row(txn.writer, stored := txn.get("evidence", evidence))
        if not original or not stored or original["role"] != MESSAGE_ROLE_USER:
            continue
        # The accessor can restore scrubbed bytes. Update only the metadata
        # on the stored post-image, never put the opened row back.
        row = {**stored, "withheld_spans": [dict(cut) for cut in stored["withheld_spans"]]}
        base = original["byte_start"]
        raw = original["text"].encode()
        changed = False
        for held in row["withheld_spans"]:
            if held["run_id"] != worker or held["reason"] != _FORGOTTEN:
                continue
            start, end = held["byte_start"], held["byte_end"]
            text = raw[start-base:end-base].decode()
            if review_binding(txn.writer, row, start, end, text) in bindings:
                offer_review(txn.writer, row, held, statement_digest(text))
                if held.get("review"):
                    held["reason"] = "forgotten_value"
                    # The citation can stop before the sentence's closing
                    # punctuation. Retain the full cut once, never coalesce
                    # a different refusal or a genuinely shorter assertion.
                    row["withheld_spans"] = [
                        cut for cut in row["withheld_spans"] if not (
                            cut["run_id"] == worker and cut["reason"] == _FORGOTTEN
                            and cut["byte_start"] == start and cut["byte_end"] < end
                            and statement_digest(raw[start-base:cut["byte_end"]-base].decode())
                            == statement_digest(text))]
                    changed = True
        if changed:
            txn.put("evidence", row)


def positions(row: Mapping[str, Any], state: AddReviewV1) -> Iterator[int]:
    """The remaining positions, without opening any words, including a rebuild's markers."""
    if row["state"] != _ACTIVE or row["role"] != MESSAGE_ROLE_USER:
        return
    spans = row["withheld_spans"]
    for held in spans:
        if not held.get("review") or held["reason"] not in {
                "restated_forgotten", "forgotten_value"}:
            continue
        start = held["byte_start"]
        if start not in state.closed and not any(
                cut is not held and cut["byte_start"] < held["byte_end"]
                and start < cut["byte_end"] for cut in spans):
            yield start
    for index in range(len(_carried(row))):
        if CARRIED + index not in state.closed:
            yield CARRIED + index


class HeldReview(StrictModel):
    """Opened only for a decision, exact forget or re-encryption during export or replay."""

    words: str
    tool: str
    digest: str

    def matches(self, wanted: str) -> bool:
        """A repeat request can use the quoted words or the refused statement."""
        return wanted in (self.digest, statement_digest(self.words))


def review_of(seal: WithheldSeal, row: Mapping[str, Any], position: int,
              tool: str) -> HeldReview:
    """Authenticate one selected review. Only its user words can become a teaching."""
    evidence = row["object_id"]
    if position >= CARRIED:
        i = position - CARRIED
        return HeldReview.model_validate_json(seal.open_words(
            row["scope_id"], f"review:{evidence}:{i}", _carried(row)[i]))
    held = next(span for span in row["withheld_spans"]
                if span["byte_start"] == position and span.get("review"))
    start = row["byte_start"]
    data = restore(seal, row).encode("utf-8")
    words = data[position-start:held["byte_end"]-start].decode("utf-8")
    digest = seal.open_words(row["scope_id"], f"refused:{evidence}:{position}", held["review"])
    return HeldReview(words=words, tool=tool, digest=digest)


def decide(writer: Writer, scope: str, evidence: str, position: int, now: int, *,
           client: str | None = None, confirm: bool = False) -> str:
    """Stamp the first tool label or atomically spend a visible position before reception."""
    from quotemem.store.writer import RowWrite

    with writer.write_scope():
        row = writer.get_row("evidence", evidence)
        key = review_key(scope, evidence)
        current = writer.get_control(key)
        state = AddReviewV1() if current is None else AddReviewV1.model_validate(current["value"])
        if (row is None or row["scope_id"] != scope or row["route_state"] != _INDEXED
                or (row["expires_at"] is not None and row["expires_at"] <= now)
                or position not in positions(row, state)):
            raise QuoteMemError("scope_denied", "Held Add unavailable")
        if client is None:
            state.closed.append(position)
        elif current is None:
            state.tool = shown_tool(client).removeprefix("import:")
        else:
            return state.tool
        result = (review_of(writer.withheld_seal(), row, position, state.tool).words
                  if confirm else state.tool)
        control = writer.materialize_control(
            key, state.model_dump(mode="json"), 0 if current is None else current["version"]+1, now)
        _, plan = writer.plan_rows([RowWrite("control", control)], None)
        writer.write_plan(plan)
        return result


def requested_ranges(writer: Writer, scope: str, statement: str,
                     rows: Iterable[Mapping[str, Any]]) -> list[QuoteSpanV1]:
    """Bind an exact repeat forget to its still-open user ranges, without a model vote."""
    wanted = statement_digest(statement)
    result: list[QuoteSpanV1] = []
    for row in rows:
        if not _carried(row) and not any(span.get("review") for span in row["withheld_spans"]):
            continue
        evidence = row["object_id"]
        state = decisions(writer, scope, evidence)
        for start in positions(row, state):
            # A replay has only the withheld marker. Bind the plan to that marker
            # and repeat the exact match when closing it, since several can share one.
            spans = row["withheld_spans"]
            if not spans or not review_of(writer.withheld_seal(), row, start,
                                           state.tool).matches(wanted):
                continue
            held = spans[0] if start >= CARRIED else next(
                span for span in spans if span["byte_start"] == start)
            result.append(QuoteSpanV1(evidence_id=evidence, byte_start=held["byte_start"],
                                      byte_end=held["byte_end"]))
    return result


def close_forgotten(writer: Writer, scope: str, spans: Sequence[QuoteSpanV1], now: int,
                    statement: str | None) -> None:
    """A verified second forget also closes decisions on already withheld bytes."""
    with writer.mutex:
        for span in spans:
            row = writer.get_row("evidence", span.evidence_id)
            if row is None or row["scope_id"] != scope or not (_carried(row) or any(
                    cut.get("review") for cut in row["withheld_spans"])):
                continue
            state = decisions(writer, scope, span.evidence_id)
            for start in positions(row, state):
                if start >= CARRIED:
                    item = review_of(writer.withheld_seal(), row, start, state.tool)
                    if not statement or not item.matches(statement_digest(statement)):
                        continue
                elif not span.byte_start <= start < span.byte_end:
                    continue
                decide(writer, scope, span.evidence_id, start, now)
