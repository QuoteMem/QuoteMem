"""Quote and Evidence reads for forget decisions, including sealed originals."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from itertools import batched
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_remainder import readable_text
from quotemem.core.query import ScopeV1
from quotemem.store.row_cache import copy_row, row_binding_bytes, sized_copy
from quotemem.store.withheld_bytes import original_row

if TYPE_CHECKING:
    from quotemem.core.entities import EvidenceState, QuoteSpanV1
    from quotemem.store.writer import Writer


_ACTIVE: Final[EvidenceState] = "active"


@dataclass
class _Parts:
    """One complete read, ordered by Evidence id, with private copies of its rows."""

    writer: Writer
    epoch: int
    scope: tuple[str, str]
    rows: dict[str, dict[str, Any]]
    remaining: int

    def refresh(self, writer: Writer) -> bool:
        """Under the Writer, refresh just the parts changed since this complete scan.

        Refresh a private copy. A failed read, a forgotten prefix of the journal
        or too much new data cannot publish a partial inventory. Charge the new
        images in full, even on replacement, to stay inside the scan budget.
        """
        if self.writer is not writer:
            return False
        epoch = writer.storage_epoch
        changed = writer.changed_evidence_ids(self.epoch)
        if changed is None:
            return False
        if changed:
            rows = self.rows.copy()
            remaining = self.remaining
            for identity in changed:
                row = original_evidence(writer, identity)
                if row is None or (row["scope_kind"], row["scope_id"]) != self.scope:
                    rows.pop(identity, None)
                else:
                    rows[identity], cost = sized_copy(row)
                    remaining -= cost
                    if remaining < 0:
                        return False
            self.rows = {key: rows[key] for key in sorted(rows)}
            self.remaining = remaining
        self.epoch = epoch
        return True

    def current(self, writer: Writer) -> bool:
        return self.writer is writer and not writer.evidence_changed_since(self.epoch)


_SCAN: Final = ContextVar[_Parts | None]("forget_parts", default=None)
_READING: Final = ContextVar("reading_forget_parts", default=False)


@contextmanager
def reading_evidence() -> Iterator[None]:
    """Share only the last completed scope scan within a forget operation."""
    enabled = _READING.set(True)
    token = _SCAN.set(None)
    try:
        yield
    finally:
        _SCAN.reset(token)
        _READING.reset(enabled)


def scanned_parts(
    writer: Writer, kind: str, identity: str, parts: Iterator[dict[str, Any]],
) -> Iterator[dict[str, Any]]:
    """Reuse a full ordered scan after refreshing every changed row, including insertions.

    Runs inside the caller's write scope. A short read, a filtered query, or an
    oversized scope cannot publish a partial inventory for later readers.
    """
    if not _READING.get():
        yield from parts
        return
    scope = kind, identity
    previous = _SCAN.get()
    if previous is not None and previous.scope == scope and previous.refresh(writer):
        for row in previous.rows.values():
            yield copy_row(row)
        return
    _SCAN.set(None)
    epoch = writer.storage_epoch
    remaining = row_binding_bytes()
    saved: dict[str, dict[str, Any]] = {}
    parts = _indexed_parts(writer, scope, parts)
    for part in parts:
        frozen, cost = sized_copy(part)
        remaining -= cost
        if remaining < 0:
            saved.clear()
            yield part
            yield from parts
            return
        saved[part["object_id"]] = frozen
        yield part
    _SCAN.set(_Parts(writer, epoch, scope, saved, remaining))


def _indexed_parts(
    writer: Writer, scope: tuple[str, str], fallback: Iterator[dict[str, Any]],
) -> Iterator[dict[str, Any]]:
    """Read the exact ordered inventory through the Writer's normalized images.

    A large uncovered range is cheaper to fetch by page. Choose the path before
    yielding any row and restore withheld bytes on both paths.
    """
    query = ScopeV1.model_validate({"scope_kind": scope[0], "scope_id": scope[1]})
    inventory = writer.scope_evidence().snapshot(writer.indexed_reader(), query)
    inventory.note(query)
    missing = 0
    for identity in inventory.headers:
        if not writer.keeps_evidence_image(identity):
            missing += 1
            if missing > 32:
                yield from fallback
                return
    for identity in inventory.headers:
        row = original_evidence(writer, identity)
        if row is None or (row["scope_kind"], row["scope_id"]) != scope:
            raise QuoteMemError("service_unhealthy", "Evidence inventory changed under the Writer")
        yield row


def original_evidence(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    """Read an Evidence part as it was received, restoring its sealed bytes."""
    return original_row(writer, writer.get_row("evidence", evidence_id))


def _active_original(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    row = original_evidence(writer, evidence_id)
    return row if row is not None and row["state"] == _ACTIVE else None


def _said(row: Mapping[str, Any], span: QuoteSpanV1) -> str:
    raw = row["text"].encode("utf-8")
    base = row["byte_start"]
    return raw[span.byte_start - base:span.byte_end - base].decode("utf-8", "replace")


def _quote_text(row: Mapping[str, Any], span: QuoteSpanV1) -> str:
    """A quote's text for every later read, with the bytes a forget withheld blank (the quote
    keeps its offsets), and empty once none of its words is left. The memory it supports stays
    readable (``Readability.p_ver``), so its quote is read again by later Adds, Searches and
    forgets and may go to a provider: a withheld word never does."""
    if not row["withheld_spans"]:
        return _said(row, span)
    text = _said({**row, "text": readable_text(
        row["text"], row["byte_start"], _withheld(row))}, span)
    return text if text.strip() else ""


def _withheld(row: Mapping[str, Any]) -> Iterator[tuple[int, int]]:
    return ((held["byte_start"], held["byte_end"]) for held in row["withheld_spans"])


def unheld_pieces(
    part: Mapping[str, object], more: Sequence[tuple[int, int]] = (),
) -> list[str]:
    """Read between the part's withheld ranges and any extra part-relative byte ranges."""
    return [piece for _, piece in readable_pieces(part, more)]


def readable_pieces(
    part: Mapping[str, object], more: Sequence[tuple[int, int]] = (),
) -> Iterator[tuple[int, str]]:
    """Yield readable pieces with their byte offsets in the original message."""
    raw = cast(str, part["text"]).encode("utf-8")
    base = cast(int, part["byte_start"])
    withheld = cast(list[dict[str, object]], part["withheld_spans"])
    cuts = [
        (max(0, cast(int, span["byte_start"]) - base),
         min(len(raw), cast(int, span["byte_end"]) - base))
        for span in withheld
    ]
    at = 0
    for low, high in [*sorted([*cuts, *more]), (len(raw), len(raw))]:
        if at < low:
            piece = raw[at:low].decode("utf-8", "ignore")
            if piece.strip():
                yield base + at, piece
        at = max(at, high)


def quote_pieces(writer: Writer, quotes: Sequence[QuoteSpanV1]) -> list[str]:
    """Read the pieces of active quotes between their part's withheld ranges."""
    pieces: list[str] = []
    with writer.write_scope():
        for span in quotes:
            row = _active_original(writer, span.evidence_id)
            if row is None:
                continue
            pieces.extend(unheld_pieces({
                "text": _said(row, span),
                "byte_start": span.byte_start,
                "withheld_spans": row["withheld_spans"],
            }))
    return pieces


def quote_before(writer: Writer, quotes: Sequence[QuoteSpanV1]) -> list[str]:
    """Read the original text before each quote, with blanks for missing or inactive parts:
    what tells a clause's subject. It is compared in the process and goes to no provider."""
    texts: list[str] = []
    with writer.write_scope():
        for span in quotes:
            row = _active_original(writer, span.evidence_id)
            if row is None:
                texts.append("")
                continue
            raw = row["text"].encode("utf-8")
            end = max(0, span.byte_start - row["byte_start"])
            texts.append(raw[:end].decode("utf-8", "replace"))
    return texts


def _scanned_quotes(
    writer: Writer, quotes: Sequence[QuoteSpanV1], scope: ScopeV1 | None = None,
) -> list[str] | None:
    """Slice exact original bytes already read. A missing id takes the normal path."""
    previous = _SCAN.get()
    if previous is None or (scope is not None and previous.scope != (
            scope.scope_kind, scope.scope_id)):
        return None
    with writer.mutex:
        if not previous.current(writer):
            return None
        texts: list[str] = []
        for span in quotes:
            row = previous.rows.get(span.evidence_id)
            if row is None:
                return None
            texts.append(_quote_text(row, span))
        return texts


def quote_texts(writer: Writer, quotes: Sequence[QuoteSpanV1]) -> list[str]:
    """Read each quote in order, with blanks for missing parts and withheld
    bytes."""
    if (cached := _scanned_quotes(writer, quotes)) is not None:
        return cached
    texts: list[str] = []
    with writer.write_scope():
        for span in quotes:
            row = original_evidence(writer, span.evidence_id)
            texts.append("" if row is None else _quote_text(row, span))
    return texts


def withheld_texts(writer: Writer, spans: Sequence[QuoteSpanV1]) -> list[str]:
    """Read the words a forget itself takes, as they were said, for its own check of what is
    left after it withheld them, with blanks for missing parts. The check compares them in the
    process; they go to no provider and no page."""
    with writer.write_scope():
        rows = [original_evidence(writer, span.evidence_id) for span in spans]
    return ["" if row is None else _said(row, span) for row, span in zip(rows, spans, strict=True)]


def scoped_quote_texts(
    writer: Writer, scope: ScopeV1, quotes: Sequence[QuoteSpanV1],
) -> list[str]:
    """Read quotes in order, skipping missing parts, other scopes and quotes with no readable
    word left; withheld bytes are blank."""
    if (cached := _scanned_quotes(writer, quotes, scope)) is not None:
        return [text for text in cached if text]
    texts: list[str] = []
    with writer.write_scope():
        for span in quotes:
            row = original_evidence(writer, span.evidence_id)
            if row is None or (row["scope_kind"], row["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                continue
            texts.append(_quote_text(row, span))
    return [text for text in texts if text]


def grouped_quotes(
    writer: Writer, groups: Iterable[Sequence[QuoteSpanV1]], scope: ScopeV1 | None = None,
) -> Iterator[list[str]]:
    """Read consecutive quote groups in bounded batches. Yield outside the Writer.

    A scoped read skips missing and foreign parts and quotes with no readable word left, like
    ``scoped_quote_texts``. An unscoped read fills them with blanks, like ``quote_texts``.
    """
    for batch in batched(groups, 128):
        result: list[list[str]] = []
        parts: dict[str, dict[str, Any] | None] = {}
        with writer.write_scope():
            for quotes in batch:
                if (cached := _scanned_quotes(writer, quotes, scope)) is not None:
                    result.append(cached if scope is None else [text for text in cached if text])
                    continue
                texts: list[str] = []
                for span in quotes:
                    key = span.evidence_id
                    if key not in parts:
                        parts[key] = original_evidence(writer, key)
                    part = parts[key]
                    if scope is not None and (part is None or (
                            part["scope_kind"], part["scope_id"]) != (
                                scope.scope_kind, scope.scope_id)):
                        continue
                    texts.append("" if part is None else _quote_text(part, span))
                result.append(texts if scope is None else [text for text in texts if text])
        yield from result
