"""Quote and Evidence reads for forget decisions, including sealed originals."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.store.withheld_bytes import original_row

if TYPE_CHECKING:
    from quotemem.core.entities import EvidenceState, QuoteSpanV1
    from quotemem.core.query import ScopeV1
    from quotemem.store.writer import Writer


_ACTIVE: Final[EvidenceState] = "active"


def original_evidence(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    """Read an Evidence part as it was received, restoring its sealed bytes."""
    return original_row(writer, writer.get_row("evidence", evidence_id))


def _active_original(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    row = original_evidence(writer, evidence_id)
    return row if row is not None and row["state"] == _ACTIVE else None


def _quote_text(row: Mapping[str, Any], span: QuoteSpanV1) -> str:
    raw = row["text"].encode("utf-8")
    base = row["byte_start"]
    return raw[span.byte_start - base:span.byte_end - base].decode("utf-8", "replace")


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
                "text": _quote_text(row, span),
                "byte_start": span.byte_start,
                "withheld_spans": row["withheld_spans"],
            }))
    return pieces


def quote_before(writer: Writer, quotes: Sequence[QuoteSpanV1]) -> list[str]:
    """Read the original text before each quote, with blanks for missing or inactive parts."""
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


def quote_texts(writer: Writer, quotes: Sequence[QuoteSpanV1]) -> list[str]:
    """Read each original quote in order, with blanks for missing parts."""
    texts: list[str] = []
    with writer.write_scope():
        for span in quotes:
            row = original_evidence(writer, span.evidence_id)
            texts.append("" if row is None else _quote_text(row, span))
    return texts


def scoped_quote_texts(
    writer: Writer, scope: ScopeV1, quotes: Sequence[QuoteSpanV1],
) -> list[str]:
    """Read original quotes in order, skipping missing parts and other scopes."""
    texts: list[str] = []
    with writer.write_scope():
        for span in quotes:
            row = original_evidence(writer, span.evidence_id)
            if row is None or (row["scope_kind"], row["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                continue
            texts.append(_quote_text(row, span))
    return texts
