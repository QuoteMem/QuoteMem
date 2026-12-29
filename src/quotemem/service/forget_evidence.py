"""Quote and Evidence reads for forget decisions, including sealed originals."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from itertools import batched, groupby, islice
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.core.forget_outcome import showing
from quotemem.core.forget_remainder import readable_text, stored_remainder
from quotemem.core.recall_agent import request_sentences
from quotemem.core.recall_corpora import evidence_parts
from quotemem.core.vector_score import UnitVector, unit_vector
from quotemem.ingestion.forget_requests import is_request
from quotemem.store.withheld_bytes import original_row, original_rows

if TYPE_CHECKING:
    from quotemem.core.entities import EvidenceState, QuoteSpanV1
    from quotemem.core.query import ScopeV1
    from quotemem.core.recall_snapshot import SourceRowV2
    from quotemem.store.writer import Writer


_ACTIVE: Final[EvidenceState] = "active"
_FEW: Final = 32
"""Up to this many parts are read by themselves; a reader of more has the whole scope read."""
_NO_VECTOR: Final[Mapping[str, Any]] = {"embedding": ()}


def scope_parts(writer: Writer, scope_kind: str, scope_id: str) -> Iterator[dict[str, Any]]:
    """Every message part of a scope as a forget reads them (`original_evidence`), in id order
    and without its vector (``store.scope_messages``), inside the caller's write scope."""
    return original_rows(writer, writer.scope_messages().read(writer, scope_kind, scope_id))


def told_order(part: Mapping[str, Any]) -> tuple[int, str, int, int]:
    """Where a message part stands among all that was said. The ids of one Add are in no order."""
    return (part["ingested_commit_seq"], str(part["request_id"]), part["ordinal"],
            part["part_no"])


def direct_answers(
    parts: Iterable[Mapping[str, object]], sources: set[str],
) -> Iterator[tuple[set[str], Mapping[str, object]]]:
    """Pair a quoted user message with the next message in its session if it is an answer."""
    ordered = sorted(parts, key=lambda part: (str(part["session_id"]), told_order(part)))
    last: set[str] = set()
    previous = None
    for (session, _), group in groupby(
            ordered, key=lambda part: (part["session_id"], told_order(part)[:3])):
        cited: set[str] = set()
        for part in group:
            key = str(part["object_id"])
            if part["role"] == "user" and key in sources:
                cited.add(key)
            elif (last and previous == session and part["role"] == "assistant"
                  and part["state"] == "active"):
                yield last, part
        last, previous = cited, session


def original_parts(
    writer: Writer, evidence_ids: Iterable[str], whole: tuple[str, str] | None = None,
) -> dict[str, dict[str, Any] | None]:
    """Each named Evidence part as it was received, its sealed bytes restored and without its
    vector, for reading only; None for one that is not stored. A reader of the quotes of a
    ``whole`` scope (its kind and id) has the scope read once."""
    wanted, messages = list(dict.fromkeys(evidence_ids)), writer.scope_messages()
    if whole is not None and len(wanted) > _FEW:
        messages.hold(writer, whole)
    return {key: original_row(writer, row) for key, row in zip(
        wanted, messages.rows(writer, wanted), strict=True)}


def original_evidence(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    """`original_parts` of one Evidence part."""
    return original_parts(writer, (evidence_id,))[evidence_id]


def embedded_original(writer: Writer, evidence_id: str) -> dict[str, Any] | None:
    """`original_evidence` with the part's vector, which compares what it says."""
    return original_row(writer, writer.get_row("evidence", evidence_id))


def part_units(
    writer: Writer, published: Callable[[str], SourceRowV2 | None],
    parts: Sequence[Mapping[str, Any]],
) -> list[UnitVector | None]:
    """The unit vector each active part of a scope is found by, None for one without any: that
    of its words, or of what is left of them where a forget withheld some (`stored_remainder`),
    never that of the withheld ones.

    The ``published`` root holds the parts with their vectors and shares each computed unit
    vector with every Search (`evidence_parts`). A part it does not hold as it is stored is
    read from the store.
    """
    sources = [source if source is not None and source.state == part["state"]
               and source.content_hash == part["content_hash"]
               and source.embedding_space == part["embedding_space"] else None
               for part in parts for source in (published(part["object_id"]),)]
    late = [part["object_id"] for part, source in zip(parts, sources, strict=True)
            if source is None]
    stored: dict[str, dict[str, Any]] = {}
    if late:
        with writer.write_scope():
            stored = {row["object_id"]: row for row in writer.get_rows("evidence", late) if row}
    units: list[UnitVector | None] = []
    for part, source in zip(parts, sources, strict=True):
        vector = source.embedding if source is not None else stored.get(
            part["object_id"], _NO_VECTOR)["embedding"]
        if part["withheld_spans"]:
            vector = stored_remainder({**part, "embedding": vector}) or ()
        if not any(vector):
            units.append(None)
        elif source is not None and not part["withheld_spans"]:
            units.append(evidence_parts(source)[0])
        else:
            units.append(unit_vector(vector))
    return units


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


def shown_spans(
    part: Mapping[str, object], reads: Callable[[str], bool],
    more: Sequence[tuple[int, int]] = (), *, whole: bool = False,
) -> Iterator[QuoteSpanV1]:
    """The bytes of a message part that show what ``reads`` accepts of one of its readable
    sentences, or of a readable piece as a ``whole``."""
    from quotemem.core.entities import QuoteSpanV1

    for at, piece in readable_pieces(part, more):
        for start, end in [(0, len(piece))] if whole else request_sentences(piece):
            text = piece[start:end]
            for low, high in (showing(text, reads) or [(0, len(text))]) if reads(text) else ():
                first = at + len(piece[:start + low].encode())
                yield QuoteSpanV1(evidence_id=str(part["object_id"]), byte_start=first,
                                  byte_end=first + len(text[low:high].encode()))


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


def quote_texts(
    writer: Writer, quotes: Sequence[QuoteSpanV1], *,
    intact: dict[QuoteSpanV1, str] | None = None,
) -> list[str]:
    """Read with blanks for withheld bytes. Record fully readable quotes in ``intact``."""
    if intact is None:
        return _texts(writer, quotes, _quote_text)

    def collect(row: Mapping[str, Any], span: QuoteSpanV1) -> str:
        text = _quote_text(row, span)
        if text and not any(low < span.byte_end and span.byte_start < high
                            for low, high in _withheld(row)):
            intact[span] = text
        return text

    return _texts(writer, quotes, collect)


def withheld_texts(
    writer: Writer, spans: Sequence[QuoteSpanV1], whole: tuple[str, str] | None = None,
) -> list[str]:
    """Read the words a forget itself takes, as they were said, for its own check of what is
    left after it withheld them, with blanks for missing parts. The check compares them in the
    process; they go to no provider and no page."""
    return _texts(writer, spans, _said, whole)


def _quote_parts(
    writer: Writer, spans: Iterable[QuoteSpanV1], whole: tuple[str, str] | None,
) -> Mapping[str, dict[str, Any] | None]:
    """Read a batch from a standing, unsealed reading or take it under the Writer."""
    ids = list(dict.fromkeys(span.evidence_id for span in spans))
    if not ids:
        return {}
    parts = {row["object_id"]: row for row in original_rows(writer, (
        part for part in writer.scope_messages().kept(writer, ids).values()
        if not part["withheld_spans"]))}
    if len(parts) == len(ids):
        return parts
    with writer.write_scope():
        return original_parts(writer, ids, whole)


def _texts(
    writer: Writer, spans: Sequence[QuoteSpanV1],
    read: Callable[[Mapping[str, Any], QuoteSpanV1], str],
    whole: tuple[str, str] | None = None,
) -> list[str]:
    parts = _quote_parts(writer, spans, whole)
    return ["" if (part := parts[span.evidence_id]) is None else read(part, span)
            for span in spans]


def requests_only(
    writer: Writer, groups: Iterable[Sequence[QuoteSpanV1]],
    whole: tuple[str, str] | None = None,
) -> Iterator[bool]:
    """Whether each group of quotes is a memory's record of a forget request: every one of them,
    as it was said, is such a request.

    Such a memory ("The user asked to forget that ...") says what the user asked, not the fact.
    A forget keeps it, as the request sentence itself stays readable.
    """
    for batch in batched(groups, 128):
        texts = iter(withheld_texts(writer, [span for quotes in batch for span in quotes], whole))
        for quotes in batch:
            said = list(islice(texts, len(quotes)))
            yield bool(said) and all(is_request(text, complete=True) for text in said)


def scoped_quote_texts(
    writer: Writer, scope: ScopeV1, quotes: Sequence[QuoteSpanV1],
) -> list[str]:
    """Read quotes in order, skipping missing parts, other scopes and quotes with no readable
    word left; withheld bytes are blank."""
    texts, = grouped_quotes(writer, [quotes], scope)
    return texts


def grouped_quotes(
    writer: Writer, groups: Iterable[Sequence[QuoteSpanV1]], scope: ScopeV1 | None = None, *,
    whole: tuple[str, str] | None = None,
) -> Iterator[list[str]]:
    """Read consecutive quote groups in bounded batches. Yield outside the Writer.

    A scoped read skips missing and foreign parts and quotes with no readable word left, like
    ``scoped_quote_texts``. An unscoped read fills them with blanks, like ``quote_texts``.
    """
    own = None if scope is None else (scope.scope_kind, scope.scope_id)
    for batch in batched(groups, 128):
        parts = _quote_parts(writer, (span for quotes in batch for span in quotes), whole or own)
        for quotes in batch:
            read = [(parts[span.evidence_id], span) for span in quotes]
            texts = ["" if part is None or own is not None and (
                         part["scope_kind"], part["scope_id"]) != own
                     else _quote_text(part, span) for part, span in read]
            yield texts if scope is None else [text for text in texts if text]
