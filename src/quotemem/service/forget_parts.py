"""Keep the user's requested parts under the Writer's original prepare binding."""

from __future__ import annotations

import contextvars
import json
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from importlib.resources import files
from itertools import combinations, groupby
from time import monotonic
from typing import Final

from pydantic import TypeAdapter, ValidationError

from quotemem.core import forget_thinking
from quotemem.core.controls import MAX_STATEMENT_RESUME_CHARS, ForgetKeptPlanV1
from quotemem.core.early_check import in_another_script
from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_cut import (
    _CARRIED,  # pyright: ignore[reportPrivateUsage]
    _OWN_WORDS,  # pyright: ignore[reportPrivateUsage]
    denied,
    enumerations,
    introducer,
    itemized,
    list_bounds,
    omitted_interval,
    optional_details,
    parallel_parts,
    quoted_companion,
    repeated_activity,
    repeated_objects,
    retained_support,
    shared_clause_choice,
    shared_objects,
    statement_without,
    strands_member,
    witnessed_remainder,
)
from quotemem.core.forget_detail import detail_question
from quotemem.core.forget_left import has_separate_clause, restates_fact, user_verb, without_ask
from quotemem.core.forget_match import command_body, subject_description
from quotemem.core.forget_parts import (
    BEARER,
    COMPANION,
    MAX_QUOTES,
    MAX_ROWS,
    NAME,
    NUMBER,
    PLACE,
    RELATION,
    SCHEMA_ID,
    TIME,
    VALUE,
    WHOLE,
    ForgetPartsReplyV1,
    Part,
    Parts,
    PhraseV1,
    ReadingV1,
    Source,
    Target,
    Wish,
    ground,
    stated,
    unplaced,
    using_parts,
    whole,
)
from quotemem.core.forget_reword import (
    _REMOVABLE,  # pyright: ignore[reportPrivateUsage]
    _STARTS,  # pyright: ignore[reportPrivateUsage]
    kind_of,
    left_out,
    listed_names,
    listed_values,
    numbered_change,
    reworded_statement,
    shows,
    tie_descriptions,
)
from quotemem.core.forget_wish import complete_assignment
from quotemem.core.forgotten_names import written_form
from quotemem.core.privacy import clause_pieces, clause_words
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import ParsedRange, content_terms, word_stem
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.semantic import SourceTimeExpressionV1
from quotemem.core.statement import own_token, token_contained, token_seq, token_spans
from quotemem.decide.typed_call import Bind, Send, SendReply, SendRequest
from quotemem.forget.request_record import DROP_ASIDE, UnitV1
from quotemem.forget.units import (
    CandidateRow,
    Offer,
    identifying,
    name_group,
    name_offers,
    place_by_kind,
    standing,
    support_left,
)
from quotemem.forget.wish import choose_wish, narrower_parts, readings_for_wish
from quotemem.service.forget_hooks import ReadRequest
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_ledger import WriterControls, kept_key
from quotemem.store.forget_values import part_gates
from quotemem.store.memory_commit import readability
from quotemem.store.writer import Writer

type BoundWish = tuple[Wish, tuple[Parts, ...]]

_BOUND: TypeAdapter[BoundWish] = TypeAdapter(BoundWish)


def _coordinate(writer: Writer, scope: ScopeV1, kept: ForgetKeptPlanV1) -> str:
    return writer.bind_content(
        "forget-plan-parts",
        {
            "scope_kind": scope.scope_kind,
            "plan": kept.plan,
            "read_seq": kept.read_seq,
            "expires_at": kept.expires_at,
        },
    )


def seal_wish(
    writer: Writer,
    scope: ScopeV1,
    kept: ForgetKeptPlanV1,
    reading: BoundWish,
) -> ForgetKeptPlanV1:
    """Stage an authenticated reading with the same lifetime and write as its plan."""
    words = _BOUND.dump_json(reading).decode("utf-8")
    sealed = writer.withheld_seal().seal_words(
        scope.scope_id, _coordinate(writer, scope, kept), words
    )
    if len(sealed) > MAX_STATEMENT_RESUME_CHARS:
        raise QuoteMemError("budget_exceeded", "The forget reading exceeds its size limit")
    return kept.model_copy(update={"sealed_parts": sealed})


def bound_wish(
    writer: Writer,
    scope: ScopeV1,
    plan_ref: str,
    *,
    now: int,
    by_id: bool = False,
) -> BoundWish | None:
    """Read a prepared wish before the apply consumes the kept row.

    The caller has authorized the plan or raw memory intent key. A missing or expired
    row has no reading. An authenticated plan cannot silently change its reading.
    """
    plan = writer.bind_content("forget-memory-plan", plan_ref) if by_id else plan_ref
    with writer.write_scope():
        stored = WriterControls(writer).read(kept_key(scope.scope_id, plan))
        if stored is None:
            return None
        try:
            kept = ForgetKeptPlanV1.model_validate(stored[1])
            if kept.plan != plan:
                raise QuoteMemError("operation_conflict", "Mismatched forget plan")
            if kept.expires_at <= now or kept.sealed_parts is None:
                return None
            raw = writer.withheld_seal().open_words(
                scope.scope_id, _coordinate(writer, scope, kept), kept.sealed_parts
            )
            return _BOUND.validate_json(raw, strict=True)
        except ValidationError:
            raise QuoteMemError("operation_conflict", "Invalid stored forget reading") from None


SYSTEM: Final = (
    (files("quotemem.forget") / "prompts" / "forget-parts-v1.txt")
    .read_text(encoding="utf-8")
    .removesuffix("\n")
)
_DIGEST: Final = "73665d6ab5965229713c9a014706d48e5aba07abb2384909c20e7c2b87edd2ac"
_TIMEOUT_MS: Final = 8_000
_PAGES_AT_ONCE: Final = 4
_MAX_INPUT_BYTES: Final = 16_384


@dataclass(frozen=True, slots=True)
class Split:
    """Bounded attempt and opaque-row counts for evaluating the extra work."""

    rows: tuple[Parts, ...]
    calls: int
    failed: int
    elapsed_ms: int
    # A reading that answered without tiling its statement, by memory. It can
    # settle how much of the row was asked. It can never place a cut.
    unplaced: Mapping[str, Parts] = field(default_factory=lambda: dict[str, Parts]())
    # Grounding fills empty value slots with the full phrase for placement.
    # Keep which parts actually named a value, before that normalization.
    valued: frozenset[str] = frozenset()
    # The statement's own split, by memory, where its quote tells a phrase in other words
    # (`core.forget_parts.stated`): the role of each phrase, never a byte to withhold.
    stated: Mapping[str, Parts] = field(default_factory=lambda: dict[str, Parts]())


def _offered(source: Source) -> bool:
    return bool(
        source.statement
        and source.bearer
        and 0 < len(source.quotes) <= MAX_QUOTES
        and all(
            text and span.byte_end - span.byte_start == len(text.encode())
            for span, text in source.quotes
        )
    )


type _Text = tuple[str, str, str, tuple[tuple[QuoteSpanV1, str], ...]]
_READ: contextvars.ContextVar[dict[_Text, Parts] | None] = contextvars.ContextVar(
    "forget_parts_read", default=None)


def _text_of(source: Source) -> _Text:
    return source.memory_id, source.revision_id, source.statement, source.quotes


@contextmanager
def one_reading() -> Iterator[None]:
    """Of a memory whose parts a reading of this turn told, no other place asks again.

    A second reading of the same text is often poorer and would take the place of the first."""
    token = _READ.set({})
    try:
        yield
    finally:
        _READ.reset(token)


def _page_text(offered: Sequence[tuple[str, Source]]) -> str:
    return json.dumps(
        {"candidates": [dict(id=handle, statement=source.statement,
                             quotes=[q for _, q in source.quotes]) for handle, source in offered]},
        ensure_ascii=False, separators=(",", ":"))


def split(sources: Sequence[Source], *, send: Send | None, vote: int = 1) -> Split:
    """Ask once for one bounded page. Never send internal keys or the request.

    The caller supplies readable sources and a one-attempt judge sender. A None
    sender is local-only. The result is private to this prepare or chat turn.
    ``vote`` is 2 for a page asked a second time.
    """
    started = monotonic()
    pairs = tuple((f"c{i}", source) for i, source in enumerate(sources))
    offered = tuple(pair for pair in pairs if _offered(pair[1]))[:MAX_ROWS]
    if send is None or not offered:
        return Split(tuple(whole(s, h) for h, s in pairs), 0, 0, 0)
    message = _page_text(offered)
    calls = 0
    reading = None
    budget = forget_thinking.budget_ms(_TIMEOUT_MS)
    timeout = budget - int(1000 * (monotonic() - started))
    if len(message.encode()) <= _MAX_INPUT_BYTES and timeout > 0:
        calls = 1
        response = send(
            SendRequest(
                decision="forget_ask",
                schema_id=SCHEMA_ID,
                prompt_version=SCHEMA_ID,
                prompt_digest=_DIGEST,
                system=SYSTEM,
                user=message,
                max_tokens=4096,
                timeout_ms=timeout,
                vote=vote,
                attempt=1,
            )
        )
        if response is not None and isinstance(response.output, ForgetPartsReplyV1):
            reading = response.output
            if [r.id for r in reading.rows] == [h for h, _ in offered]:
                reading = reading.model_copy(update={"rows": [
                    itemized(source, row) for (_, source), row in zip(
                        offered, reading.rows, strict=True)]})
    elapsed = int(1000 * (monotonic() - started))
    if (elapsed > budget or reading is not None
            and [r.id for r in reading.rows] != [h for h, _ in offered]):
        reading = None
    rows = ground(offered, reading)
    if reading is not None:
        rows = tuple(
            (parallel_parts(source, proposal) or retiled(source, proposal) or row)
            if row.parts[0].kind == WHOLE else row
            for (_, source), proposal, row in zip(offered, reading.rows, rows, strict=True)
        )
    failed = sum(row.parts[0].kind == WHOLE for row in rows)
    if (turn := _READ.get()) is not None:
        for (_, source), row in zip(offered, rows, strict=True):
            if row.parts[0].kind != WHOLE:
                turn[_text_of(source)] = row
            elif reading is not None:
                turn.setdefault(_text_of(source), row)
    known = {h: row for (h, _), row in zip(offered, rows, strict=True)}
    result = tuple(known[h] if h in known else whole(s, h) for h, s in pairs)
    loose: dict[str, Parts] = {}
    alone: dict[str, Parts] = {}
    valued: set[str] = set()
    if reading is not None:
        for (handle, source), proposal, row in zip(offered, reading.rows, rows, strict=True):
            if row.parts[0].kind == WHOLE and (offer := unplaced(source, handle, proposal)):
                loose[source.memory_id] = offer
            if row.parts[0].kind == WHOLE and (own := stated(source, proposal)):
                alone[source.memory_id] = own
            for part in loose.get(source.memory_id, row).parts:
                if (part.value in source.statement
                        and any(part.quoted_value in text for _, text in source.quotes)
                        and any(piece.value and piece.quoted_value
                                and (piece.text, piece.quoted, piece.value, piece.quoted_value)
                                == (part.text, part.quoted, part.value, part.quoted_value)
                                for piece in proposal.parts)):
                    valued.add(part.id)
    return Split(result, calls, failed, elapsed, loose, frozenset(valued), alone)


_DETAILS: Final = frozenset({VALUE, PLACE, TIME, COMPANION, NUMBER, NAME})


def retiled(source: Source, reading: ReadingV1) -> Parts | None:
    """The statement's own split from a reading that does not tile it, where only words that
    are no part of the statement's phrases stand in the way; None otherwise.

    One sentence often tells several memories, so the quote says more than the statement:
    "I volunteer as a tutor at Maple Library in Leeds" beside "The user volunteers at Maple
    Library in Leeds.". A reading of that statement may then:

    - give a phrase, or a run of words inside one, that only the quote says ("as a tutor",
      "volunteers as a tutor at"): those words are no part of the statement (`_stated`);
    - leave the connector of a detail between two phrases ("volunteers" | "Maple Library", or
      "Maple Library" | "Leeds"): it goes to the detail after it (`_with_connector`).

    Every check of the grounding still applies to the result: each phrase once and in order,
    the whole statement covered, each quoted phrase exact, unique and apart from the others.
    Nothing is inferred from the model's offsets.
    """
    statement = source.statement
    pieces = [said for piece in reading.parts if (said := _stated(source, piece)) is not None]
    fixed: list[PhraseV1] = []
    cursor = 0
    for piece in pieces:
        start = statement.find(piece.text)
        if start < cursor or statement.find(piece.text, start + 1) >= 0:
            return None
        end = start + len(piece.text)
        gap = statement[cursor:start]
        if fixed and token_seq(gap):
            joined = _with_connector(source, piece, gap)
            if joined is None:
                return None
            piece = joined
        fixed.append(piece)
        cursor = end
    if fixed == list(reading.parts):
        return None
    return _grounded(source, reading.model_copy(update={"parts": fixed}))


def _grounded(source: Source, reading: ReadingV1) -> Parts | None:
    """Rebind every phrase after repairing a boundary."""
    row, = ground(((reading.id, source),), ForgetPartsReplyV1(rows=[reading]))
    return None if row.parts[0].kind == WHOLE else row


def _stated(source: Source, piece: PhraseV1) -> PhraseV1 | None:
    """A phrase of a reading as the statement says it: None for an optional one whose content
    words the statement never says; without the one run of words the statement never says
    for a phrase that the statement holds once without them. Those words must stand in the
    phrase's quote. Any other phrase comes back as it is."""
    statement = source.statement
    if (piece.text in statement or piece.kind == BEARER or piece.q >= len(source.quotes)
            or piece.quoted not in source.quotes[piece.q][1]):
        return piece
    shown = content_terms(statement)
    terms = content_terms(piece.text)
    if terms and not terms & shown:
        return piece if piece.required else None
    words = token_spans(piece.text, original=True)
    said = set(token_seq(statement))
    found: set[str] = set()
    for low in range(len(words)):
        for high in range(low + 1, len(words) + 1):
            run = piece.text[words[low][1]:words[high - 1][2]]
            if (high - low == len(words) or not content_terms(run) or run not in piece.quoted
                    or any(token in said for token, _, _ in words[low:high])):
                continue
            text = " ".join(filter(None, (piece.text[:words[low][1]].strip(),
                                          piece.text[words[high - 1][2]:].strip())))
            if statement.count(text) == 1:
                found.add(text)
    if len(found) != 1:
        return piece
    text, = found
    if piece.value in (piece.text, ""):
        value = text if piece.value else ""
    elif piece.value in text:
        value = piece.value
    else:
        return piece
    return piece.model_copy(update={"text": text, "value": value})


def _with_connector(source: Source, piece: PhraseV1, gap: str) -> PhraseV1 | None:
    """A detail with the connector a reading left before it; None where the words before it
    are more than a connector or its quote does not have them right before it.

    A connector is one of the words that lead a value's phrase (`_CARRIED`: "at", "in"), maybe
    with an article after it ("at the"). It joins the detail on the statement and on the
    quote. The detail's value stays its own words."""
    words = token_seq(gap)
    if (piece.kind not in _DETAILS or len(gap.split()) != len(words) or not words
            or words[0] not in _CARRIED or not set(words[1:]) <= _STARTS & _REMOVABLE
            or piece.q >= len(source.quotes)):
        return None
    if not piece.value and not piece.quoted_value:
        piece = piece.model_copy(update={"value": piece.text, "quoted_value": piece.quoted})
    quote = source.quotes[piece.q][1]
    at = quote.find(piece.quoted)
    if at < 0 or quote.find(piece.quoted, at + 1) >= 0:
        return None
    before = token_spans(quote[:at], original=True)[-len(words):]
    if ([token for token, _, _ in before] != words
            or len(quote[before[0][1]:at].split()) != len(words)
            or quote[at - 1:at].strip()):
        return None
    return piece.model_copy(update={"text": gap.lstrip() + piece.text,
                                    "quoted": quote[before[0][1]:at] + piece.quoted})


_JOINED_DETAILS: Final = 4
"""Of at most this many details every combination is one change of its own."""


def cut_offers(
    statements: Sequence[str], rows: Sequence[CandidateRow], *, send: Send, bind: Bind,
) -> tuple[Offer, ...]:
    """Each memory's statement without each of its optional details: ``cut`` offers for the
    unit builder, which the votes then judge (``forget_core.Parts``).

    Every detail is offered, whatever the request says: "forget what I dry the herbs on"
    names no word of "on bamboo racks". Only the votes say which one is meant. A phrase the
    predicate cannot stand without gives no offer: the memory is about it. Two details the
    person names together are one change, so each combination is offered too. A row the reading
    splits no detail off is offered without what it names with a connector (`_smaller`).
    A memory read as one detail is offered whole, with that detail's source span (`told_once`).

    A row that comes back without parts is read once more: that is a poor answer, not a plain
    memory (of 39 recorded rows 35 had their parts in a later reading).
    Where the statement is a translation, a reader rarely lays it over its quotes. The second
    reading then shows the statement alone (`_by_itself`).

    Args:
        statements: The request's words, for a name omitted from a repeated sentence,
            or a place named alone.
        rows: The memories the planner named, in any number: they are read in pages.
        send: The one-attempt judge sender.
        bind: The caller's content binder. Not used.
    """
    del bind
    sources = {row.memory_id: Source(
        row.memory_id, row.revision_id, row.entity_id, row.statement,
        tuple((span, text) for span, text in zip(row.quotes, row.quote_texts, strict=True)
              if text)) for row in rows}
    turn = _READ.get() or {}
    read = {key: turn[text] for key, source in sources.items()
            if (text := _text_of(source)) in turn and turn[text].parts[0].kind != WHOLE}
    pending = [source for key, source in sources.items() if key not in read and _offered(source)]
    mirrors = _other_order(pending, turn)
    read |= _read([*pending, *mirrors.values()], send, 1)
    links = {key: read.pop(source.memory_id) for key, source in mirrors.items()}
    poor = [sources[key] for key, row in read.items() if row.parts[0].kind == WHOLE]
    apart = {source.memory_id for source in poor
             if in_another_script(source.statement, (text for _, text in source.quotes))}
    read |= _read([source for source in poor if source.memory_id not in apart], send, 2)
    for key, row in _read([_by_itself(source) for source in poor
                           if source.memory_id in apart], send, 2).items():
        read[key] = _aligned(sources[key], row, links.get(key)) or _unquoted(row)
    return tuple(offer for row in rows for offer in _smaller(
        row, sources[row.memory_id], read.get(row.memory_id), statements))


def _other_order(pending: Sequence[Source], turn: Mapping[_Text, Parts]) -> dict[str, Source]:
    """Use spare slots on a repeated bilingual page to read in the quote's word order."""
    extra: dict[str, Source] = {}
    for i, source in enumerate(pending):
        if len(pending) + len(extra) >= MAX_ROWS:
            break
        if _text_of(source) not in turn or len(source.quotes) != 1:
            continue
        _, text = source.quotes[0]
        if not in_another_script(source.statement, (text,)):
            continue
        other = replace(_by_itself(source), memory_id=f"quote:{i}", statement=text)
        page = [*pending, *extra.values(), other]
        if (all(s.memory_id != other.memory_id for s in pending)
                and len(_page_text([(f"c{n}", s) for n, s in enumerate(page)]).encode())
                <= _MAX_INPUT_BYTES):
            extra[source.memory_id] = other
    return extra


def _aligned(source: Source, row: Parts, other: Parts | None) -> Parts | None:
    """Bind the independent statement split to a complete reading of the original words."""
    if (other is None or not other.sources or not row.sources
            or other.parts[0].kind == WHOLE or row.parts[0].kind == WHOLE
            or len(row.parts) != len(other.parts)):
        return None
    # Roles can move in translation. Repeated instances of one role must stay in order.
    parts = sorted(row.parts, key=lambda p: p.kind)
    links = sorted(other.parts, key=lambda p: p.kind)
    pieces: list[dict[str, object]] = []
    for part, link in zip(parts, links, strict=True):
        required = part.id in row.required
        if (link.quote is None or (link.kind, link.quoted, link.quoted_value)
                != (part.kind, part.text, part.value) or (link.id in other.required) != required):
            return None
        pieces.append(dict(kind=part.kind, text=part.text, value=part.value, q=0,
                           quoted=link.text, quoted_value=link.value, required=required))
    reading = ReadingV1.model_validate(dict(id=row.parts[0].id.rsplit("p", 1)[0], parts=pieces))
    return _grounded(source, reading)


def _by_itself(source: Source) -> Source:
    """The statement as its own only quote."""
    first = source.quotes[0][0]
    said = first.model_copy(update={
        "byte_start": 0, "byte_end": len(source.statement.encode())})
    return replace(source, quotes=((said, source.statement),))


def _unquoted(row: Parts) -> Parts:
    """The parts of a statement that was read `_by_itself`, as `core.forget_parts.stated` gives
    them: none names a byte of a message."""
    return replace(row, sources=(), parts=tuple(
        replace(part, quote=None) if part.kind != WHOLE else part for part in row.parts))


def _read(sources: Sequence[Source], send: Send, vote: int) -> dict[str, Parts]:
    """The parts of each memory, read in pages side by side."""
    pages = [sources[at:at + MAX_ROWS] for at in range(0, len(sources), MAX_ROWS)]
    if not pages:
        return {}
    with ThreadPoolExecutor(max_workers=min(len(pages), _PAGES_AT_ONCE)) as pool:
        told = [pool.submit(contextvars.copy_context().run, split, page, send=send, vote=vote)
                for page in pages]
        return {row.memory_id: page.result().stated.get(row.memory_id, row)
                for page in told for row in page.result().rows}


@dataclass(frozen=True, slots=True)
class WordCuts:
    """What words a planner would withhold out of a memory's own quote mean for that memory."""

    offers: tuple[Offer, ...] = ()
    """The memory without the words, each with their bytes."""
    doubt: frozenset[str] = frozenset()
    """The memories whose statement may tell the words and has no clean text without them."""
    alone: tuple[tuple[QuoteSpanV1, str], ...] = ()
    """The words no memory tells: they are withheld by themselves or not at all."""


def _within(window: Sequence[str], words: Sequence[str]) -> bool:
    return any(tuple(words[at:at + len(window)]) == tuple(window)
               for at in range(len(words) - len(window) + 1))


def _other_value(
    row: CandidateRow, span: QuoteSpanV1, text: str, asked: Sequence[CandidateRow],
) -> bool:
    """Two statements of the same bearer differ by one word. Where the quote gives both
    values, a shared word does not make the asked value part of the other statement."""
    words, now = token_seq(text), token_seq(row.statement)
    if len(words) < 2 or _within(words, now):
        return False
    for old in asked:
        if old.entity_id != row.entity_id or set(old.about) != set(row.about):
            continue
        before = token_seq(old.statement)
        if len(before) != len(now) or not _within(words, before):
            continue
        diff = [(a, b) for a, b in zip(before, now, strict=True) if a != b]
        if len(diff) != 1:
            continue
        gone, kept = diff[0]
        if gone in now or kept in before or words.count(gone) != 1:
            continue
        other = [kept if word == gone else word for word in words]
        if any(quote.evidence_id == span.evidence_id and quote.byte_start <= span.byte_start
               and span.byte_end <= quote.byte_end and _within(other, token_seq(said))
               for quote, said in zip(row.quotes, row.quote_texts, strict=False)):
            return True
    return False


def word_cuts(
    rows: Sequence[CandidateRow], offers: Sequence[Offer],
    words: Sequence[tuple[QuoteSpanV1, str]], whole: Set[str] = frozenset(),
) -> WordCuts:
    """Tie the words a planner found to the memories that quote them.

    Withheld by themselves, such words leave the memory stating what its quote no longer
    shows. So they are one change with its statement: the words leave both, or the memory is
    in doubt. An offer that already leaves them out stands for them; one that keeps the
    statement as it is changes nothing and stands for none.

    Args:
        rows: The request's candidates.
        offers: The smaller changes found so far.
        words: The planner's pieces of messages, with their text.
        whole: The memories the pick called the asked fact: what is asked of them is all of
            them, so words of theirs without a clean statement put none of them in doubt. Words
            in a neighbour's quote then put it in doubt only when it has them.
    """
    found: dict[str, list[tuple[str, tuple[int, int] | None, str]]] = {}
    doubt: set[str] = set()
    alone: list[tuple[QuoteSpanV1, str]] = []
    asked = [row for row in rows if row.readable and row.memory_id in whole]
    for span, text in words:
        tied = False
        for row in rows:
            if not row.readable or not any(
                    quote.evidence_id == span.evidence_id and quote.byte_start <= span.byte_start
                    and span.byte_end <= quote.byte_end for quote in row.quotes):
                continue
            if any(offer.memory_id == row.memory_id and offer.after is not None
                   and offer.after != row.statement and (
                    meets(span, offer.sources) or shows(row.statement, text)
                    and not shows(offer.after, text)) for offer in offers):
                tied = True
            elif (cut := _without(row.statement, text)) is not None:
                tied = True
                if cut not in [(after, place) for after, place, _ in found.get(
                        row.memory_id, ())]:
                    found.setdefault(row.memory_id, []).append((*cut, text))
            elif may_tell(row.statement, text, guess=not whole or row.memory_id in whole):
                if row.memory_id not in whole and asked and _other_value(row, span, text, asked):
                    continue
                tied = True
                if row.memory_id not in whole:
                    doubt.add(row.memory_id)
        if not tied:
            alone.append((span, text))
    made: list[Offer] = []
    for row in rows:
        made += _rendered(row, found.get(row.memory_id, ()))
    return WordCuts(tuple(made), frozenset(doubt - found.keys()), tuple(alone))


def _rendered(
    row: CandidateRow, cuts: Sequence[tuple[str, tuple[int, int] | None, str]],
) -> list[Offer]:
    """The offers of one memory without some of its words, alone and several together, as the
    forget's own renderer writes them. ``cuts``: each `_without` with its words."""
    quotes = [(span, text) for span, text in zip(row.quotes, row.quote_texts, strict=False)
              if text]
    made: list[Offer] = []
    for size in range(1, min(len(cuts), _JOINED_DETAILS) + 1):
        for chosen in combinations(cuts, size):
            after: str | None = row.statement
            for _, _, text in chosen:
                after = None if after is None else (_without(after, text) or (None,))[0]
            places = [place for _, place, _ in chosen if place is not None]
            if after is None or size > 1 and len(places) < size:
                continue
            made.append(Offer(row.memory_id, "cut", after, details=tuple(sorted(places)),
                              sources=standing(quotes, [text for _, _, text in chosen])))
    return made


def _last_name(text: str) -> tuple[str, str, str] | None:
    """A final run of capitalized words led by a detachable connector."""
    words = text.split(" ")
    at = len(words)
    while at and words[at - 1].isalpha() and words[at - 1][0].isupper():
        at -= 1
    if at < 2 or at == len(words) or words[at - 1] not in _CARRIED:
        return None
    name = " ".join(words[at:])
    return " ".join(words[:at - 1]), words[at - 1], name


def _paired_details(source: Source, read: Parts) -> Parts | None:
    """Two named complements with distinct connectors on both surfaces.

    A single phrase can include both names. Recover the intervening boundary
    only for a unique parallel suffix and an independently identifiable
    subject and predicate. Never infer an optional argument from a required one.
    """
    if len(source.quotes) != 1:
        return None
    head = source.statement.rstrip(".")
    last = _last_name(head)
    if not last or not (earlier := _last_name(last[0])):
        return None
    prefix, left, first = earlier
    _, right, second = last
    quote = source.quotes[0][1].rstrip(".")
    if any(text.count(name) != 1 for text in (head, quote) for name in (first, second)):
        return None
    if left == right or len(first) < 2 or len(second) < 2:
        return None
    one, two = left + " " + first, right + " " + second
    tail = " " + one + " " + two
    if not head.endswith(tail) or not quote.endswith(tail):
        return None
    told = quote[:-len(tail)]
    if source.bearer == USER:
        stem = user_verb(prefix)
        if not stem or not all(restates_fact(quote, {stem}, (s,)) for s in (first, second)):
            return None
    elif len(clause_pieces(quote)) != 1:
        return None
    if read.parts[0].kind == WHOLE:
        bearer, _, action = prefix.rpartition(" ")
        if not action.isalpha() or not content_terms(action):
            return None
        if prefix == told and bearer.istitle() and bearer.isalpha():
            subject, verb = bearer, action
        elif source.bearer == USER and not user_verb(bearer):
            subject, _, words = told.partition(" ")
            verb = words.partition(" ")[0]
            if user_verb(subject + " " + verb) != user_verb(prefix):
                return None
        else:
            return None
    else:
        if ([p.kind for p in read.parts[:2]] != [BEARER, RELATION]
                or any(p.kind not in (PLACE, NAME, VALUE) or p.id in read.required
                       for p in read.parts[2:])):
            return None
        actor, relation = read.parts[:2]
        bearer, subject = actor.text, actor.quoted
        action = relation.text.removesuffix(" " + left)
        verb = relation.quoted.removesuffix(" " + left)
        spoken = subject + " " + verb
        if (prefix != bearer + " " + action or not content_terms(action)
                or not (told == spoken or told.startswith(spoken + " "))):
            return None
    if denied(head, prefix) or denied(quote, told):
        return None
    reading = ReadingV1.model_validate(dict(id=read.parts[0].id.rsplit("p", 1)[0], parts=[
        dict(kind=k, text=t, quoted=q, value=v, quoted_value=v, q=0, required=not v)
        for k, t, q, v in ((BEARER, bearer, subject, ""), (RELATION, action, verb, ""),
                           (VALUE, one, one, first), (VALUE, two, two, second))]))
    return _grounded(source, reading)


def _joined_details(
    read: Parts, row: CandidateRow, statements: Sequence[str],
) -> Parts:
    """Reassemble an attested name or measure on both original byte tracks."""
    parts: list[Part] = []
    raw = read.statement.encode()
    for part in read.parts:
        prev = parts[-1] if parts else None
        if (prev is None or prev.kind not in _DETAILS or part.kind not in _DETAILS
                or prev.id in read.required or part.id in read.required
                or prev.quote is None or part.quote is None
                or prev.quote.evidence_id != part.quote.evidence_id
                or prev.quoted != prev.text or part.quoted != part.text
                or prev.quote.byte_end > part.quote.byte_start
                or raw[prev.end:part.start].strip()):
            parts.append(part)
            continue
        full = raw[prev.start:part.end].decode()
        lead, space, inner = full.partition(" ")
        value = inner if space and lead.casefold() in _CARRIED else full
        named = any(token_contained(value, name) for name in row.names)
        measure = (prev.kind == NUMBER and part.kind == VALUE and part.text.isalpha()
                   and prev.text[-1].isdecimal() and any(
                       token_contained(value, words) for words in statements))
        if (not (named or measure) or not any(
            q.evidence_id == prev.quote.evidence_id
            and q.byte_start <= prev.quote.byte_start < part.quote.byte_end <= q.byte_end
            and body.encode()[prev.quote.byte_start - q.byte_start:
                              part.quote.byte_end - q.byte_start] == full.encode()
            for q, body in read.sources
        )):
            parts.append(part)
            continue
        parts[-1] = replace(
            prev, text=full, quoted=full, value=value, quoted_value=value, end=part.end,
            quote=prev.quote.model_copy(update={"byte_end": part.quote.byte_end}))
    return replace(read, parts=tuple(parts))


def _smaller(
    row: CandidateRow, source: Source, read: Parts | None, statements: Sequence[str],
) -> list[Offer]:
    """The smaller changes of one row: the companion a request leaves out of the person's own
    sentence when the reading missed it, else the details read, else what the statement names."""
    if read:
        read = repeated_activity(read, statements)
    if read and (row.names or any(p.kind == NUMBER for p in read.parts)):
        read = _joined_details(read, row, statements)
    found = [] if read is None else _cuts(read, source.quotes)
    if read:
        found += _named_runs(row, read, source.quotes, statements)
    if read and (paired := _paired_details(source, read)) is not None:
        precise = [offer for offer in _cuts(paired, source.quotes) if len(offer.details) == 1]
        if len(precise) == 2 and not all(
                any(o.after == p.after and o.sources == p.sources for o in found) for p in precise):
            found = precise
    for words in statements:
        if (told := quoted_companion(source, words)) is not None:
            proven = _cuts(told, source.quotes)
            return found if {offer.after for offer in proven} <= {
                offer.after for offer in found} else proven
    found = found or _named_places(row)
    if row.names:
        found = [item for offer in found for item in undivided(offer, row, statements)]
    if not found and read is not None and len(only := [
            part for part in read.parts if part.kind not in (BEARER, RELATION, WHOLE)]) == 1:
        told = only[0].quote
        return [Offer(row.memory_id, "whole", sources=(told,) if told else (), assignment=read)]
    if read and found and (place := _required_place(row, read, statements)):
        found.append(place)
    return [_said_by_kind(row, offer, statements) or offer for offer in found]


def _required_place(row: CandidateRow, read: Parts, statements: Sequence[str]) -> Offer | None:
    """A required place can keep its kind while its name goes on both tracks."""
    if row.entity_id != USER or row.people or len(read.sources) != 1 or len(row.quotes) != 1:
        return None
    places = [p for p in read.parts if p.kind in (PLACE, NAME) and p.id in read.required]
    if len(places) != 1:
        return None
    place, = places
    name = place.value
    kind = kind_of(name)
    if (not kind or not place.quote or name != place.text or name != place.quoted
            or name != place.quoted_value or row.statement.count(name) != 1
            or read.sources[0][1].count(name) != 1):
        return None
    if not any((ask := detail_question(words)) and ask.aspect == "place"
               and token_contained(kind.partition(" ")[2], words) for words in statements):
        return None
    kept = place_by_kind(row.statement, (name,))
    if not kept or kept != row.statement.replace(name, kind):
        return None
    separate = tuple((p.start, p.end) for p in read.parts
                     if p.id not in read.required and p.quote and p.text == p.quoted
                     and p.text in kept and not meets(p.quote, (place.quote,)))
    return Offer(row.memory_id, "cut", kept, sources=(place.quote,), separate=separate)


def _said_by_kind(row: CandidateRow, offer: Offer, statements: Sequence[str]) -> Offer | None:
    """The change that keeps the kind of a place where a cut of it leaves nothing: "The user works
    at a hospital.". Only for the whole name the reading gives and no person bears, and only that
    name leaves the quotes: "in the choir at Cedar School" tells of a choir too."""
    if not offer.empty or offer.assignment is None:
        return None
    detail = [part for part in offer.assignment.parts if (part.start, part.end) in offer.details]
    if len(detail) != 1 or detail[0].kind not in (PLACE, NAME):
        return None

    def name_of(words: str) -> list[str]:
        words = command_body(words) or words
        return [word for word in token_seq(words) if word != "the"]

    named = name_of(detail[0].value)
    if any(name_of(name) == named for person in row.people for name in person):
        return None
    kept = place_by_kind(row.statement, [words for words in statements if name_of(words) == named])
    told = standing([(span, text) for span, text in zip(
        row.quotes, row.quote_texts, strict=False) if text], (detail[0].quoted_value,))
    return Offer(row.memory_id, "cut", kept, sources=told) if kept and told else None


def told_once(offers: Iterable[Offer]) -> dict[str, Parts]:
    """The readings of memories with one detail and no smaller change."""
    return {offer.memory_id: offer.assignment for offer in offers
            if offer.change == "whole" and offer.assignment is not None}


def sole_value(row: CandidateRow, offer: Offer) -> bool:
    """Check a parts nomination against the exact stored assertion, revision and quote."""
    read = offer.assignment
    return bool(read and offer.memory_id == row.memory_id and offer.change == "whole"
                and (span := _sole_value(row, read)) and offer.sources == (span,))


def _sole_value(row: CandidateRow, read: Parts) -> QuoteSpanV1 | None:
    """One stored field and its value must account for the complete assertion on both sides."""
    if (row.entity_id != USER or row.about or row.names or row.people or row.earlier
            or read.memory_id != row.memory_id or read.revision_id != row.revision_id
            or read.statement != row.statement or len(row.quotes) != 1 or len(row.quote_texts) != 1
            or read.sources != ((row.quotes[0], row.quote_texts[0]),)
            or tuple(part.kind for part in read.parts) != (BEARER, RELATION, VALUE)):
        return None
    if token_seq(row.statement) != [
            word for part in read.parts for word in token_seq(part.text)]:
        return None
    bearer, relation, value = read.parts
    if clause_words(bearer.text) or clause_words(bearer.quoted):
        return None
    if (value.quote is None or value.text != value.value or value.quoted != value.text
            or value.quoted_value != value.value or value.value not in row.keywords):
        return None
    fields = set(row.keywords) - {value.value}
    if len(fields) != 1:
        return None
    label, = fields
    # No other assertion may be hidden in the subject or the predicate.
    if not all(token_contained(label, text) and not clause_words(text.replace(label, "", 1))
               for text in (relation.text, relation.quoted)):
        return None
    if token_seq(row.quote_texts[0]) != [
            word for part in read.parts for word in token_seq(part.quoted)]:
        return None
    return value.quote


def _named_places(row: CandidateRow) -> list[Offer]:
    """The details a statement names with a connector of their own ("at Cedar Pool", "in
    March"), for a row whose reading gave no split.

    Without them such a row could only go whole, for a request about its place. A name after
    an article is only the start of its phrase ("at the Elmhurst pool").
    """
    cuts: list[tuple[str, tuple[int, int] | None, str]] = []
    raw = row.statement.encode()
    rendered: list[tuple[str, str]] = []
    for value in left_out(row.statement, ""):
        cut = _without(row.statement, value)
        if cut is None or cut[1] is None:
            continue
        rendered.append((value, cut[0]))
        lead = token_seq(raw[cut[1][0]:cut[1][1]].decode().partition(value)[0])
        if lead and not set(lead) & _STARTS:
            cuts.append((*cut, value))
    # Retain what the renderer already computed. A vote on an overlapping
    # span alone cannot establish the wording without just one member.
    results = tuple(rendered)
    return [replace(offer, rendered=results) for offer in _rendered(row, cuts)]


def takes_only_a_name(offer: Offer, row: CandidateRow, said: Sequence[str]) -> bool:
    """Whether a smaller change leaves out nothing but names of those the memory is about.

    "Forget everything about my friend Isolde" asks for what is told of her: without her name
    "The user's friend restores violins" still tells it. "With Isolde" is a detail, not a name.
    A request that does not say the name may ask for just that, so there the cut is offered.
    Of a memory about several people the rest is somebody else's: there the name is all that goes.
    So is what the user does at "a hospital": a tie tells who was meant, a kind tells of nobody.
    """
    if offer.after is None or len({row.entity_id, *row.about} - {USER, ""}) > 1 or (
            row.entity_id == USER and offer.after == place_by_kind(row.statement, said)):
        return False
    names = {token for name in (*row.names, *row.labels, *(
        name for person in row.people for name in person)) for token in token_seq(name)}
    gone = Counter(token_seq(row.statement)) - Counter(token_seq(offer.after))
    return bool(gone) and gone.keys() <= names & {
        token for words in said for token in token_seq(words)}


def selected_by(
    offers: Sequence[Offer], rows: Mapping[str, CandidateRow], words: Sequence[str],
) -> dict[str, frozenset[tuple[int, int]]]:
    """By memory, the places of its details that say what the request selects by (``words``),
    as the memory writes them or as the person's own sentence told them."""
    meant = [terms for text in words if (terms := content_terms(text))]
    found: dict[str, set[tuple[int, int]]] = {}
    for offer in offers:
        if not offer.details or not meant:
            continue
        row = rows[offer.memory_id]
        # A combined offer can have more than one detail but only one list
        # of source spans. Never attribute a sibling's quote to this one.
        quoted = [
            text.encode()[span.byte_start - quote.byte_start:span.byte_end - quote.byte_start]
            .decode(errors="ignore")
            for quote, text in zip(row.quotes, row.quote_texts, strict=False)
            for span in offer.sources if len(offer.details) == 1
            and span.evidence_id == quote.evidence_id
            and quote.byte_start <= span.byte_start and span.byte_end <= quote.byte_end]
        for low, high in offer.details:
            told = [row.statement.encode()[low:high].decode(), *quoted]
            if any(shown and (shown <= terms or terms <= shown)
                   for terms in meant for shown in map(content_terms, told)):
                found.setdefault(offer.memory_id, set()).add((low, high))
    return {memory_id: frozenset(places) for memory_id, places in found.items()}


def all_of(span: QuoteSpanV1, text: str, row: CandidateRow) -> bool:
    """Whether a sentence is all that a memory quotes: no quote of it says more."""
    return bool(row.quotes) and all(
        meets(span, (quote,)) and len(token_seq(told)) <= len(token_seq(text))
        for quote, told in zip(row.quotes, row.quote_texts, strict=False))


def quoted_alone(
    row: CandidateRow, standing_rows: Iterable[CandidateRow] = (),
) -> list[tuple[QuoteSpanV1, str]]:
    """The words a memory's quotes hold and its statement does not say, run by run: "at
    Morland Hall" of "I play chess at Morland Hall each Sunday." and "The user plays chess each
    Sunday.". None of a quote in another script than the statement, none that another standing
    memory quotes too, and never a whole quote: the memory keeps words to rest on."""
    said = {token for token, _, _ in token_spans(row.statement, original=True)}
    written = any(map(own_token, said))
    others = [quote for other in standing_rows if other.memory_id != row.memory_id
              for quote in other.quotes]
    found: list[tuple[QuoteSpanV1, str]] = []
    for quote, text in zip(row.quotes, row.quote_texts, strict=False):
        tokens = token_spans(text, original=True)
        if not tokens or any(own_token(token) for token, _, _ in tokens) != written or (
                all(token not in said for token, _, _ in tokens)):
            continue
        for alone, run in groupby(tokens, key=lambda token: token[0] not in said):
            if not alone:
                continue
            run = list(run)
            start, end = run[0][1], run[-1][2]
            at = quote.byte_start + len(text[:start].encode("utf-8"))
            span = quote.model_copy(update={
                "byte_start": at, "byte_end": at + len(text[start:end].encode("utf-8"))})
            if not meets(span, others):
                found.append((span, text[start:end]))
    return found


def only_names(text: str, phrases: Iterable[str], rows: Iterable[CandidateRow]) -> bool:
    """Whether words that no memory says tell no more of a thing than a request does: "GitHub
    token" for "my GitHub token" beside "Someone signs in with T.". What was asked for is then
    not in them. "Morland Hall" for "where I play chess" may be the answer itself."""
    said = {word_stem(term) for row in rows for term in content_terms(row.statement)}
    alone = identifying(text) - said
    return bool(alone) and any(alone <= identifying(phrase) for phrase in phrases)


def told_with(
    span: QuoteSpanV1, text: str, whole: tuple[QuoteSpanV1, str], rows: Iterable[CandidateRow],
) -> tuple[QuoteSpanV1, str] | None:
    """What a sentence tells of the thing that words of it only name: "My GitHub token is T now"
    around "GitHub token". It is the clause of these words where that also holds a word the
    memories say, and else the sentence; None where it says nothing else."""
    sentence, told = whole
    raw, alone = told.encode(), content_terms(text)
    if len(raw) != sentence.byte_end - sentence.byte_start or content_terms(told) <= alone:
        return None  # Withheld bytes left it in pieces, or it is these words.
    said = frozenset[str]().union(*(content_terms(row.statement) for row in rows))
    for low, high in clause_pieces(told):
        clause = sentence.model_copy(update={
            "byte_start": sentence.byte_start + low, "byte_end": sentence.byte_start + high})
        words = raw[low:high].decode()
        if meets(span, (clause,)) and said & content_terms(words) - alone:
            return clause, words
    return whole


def beside_corrections(
    said: Sequence[tuple[QuoteSpanV1, str]], units: Sequence[UnitV1],
    rows: Mapping[str, CandidateRow],
) -> list[tuple[QuoteSpanV1, str]]:
    """A sentence that reaches into the surviving half of a correction cannot also go
    whole. Its quoted clauses already have a vote on the old value and one on the whole
    memory. Only clauses outside them can go by themselves."""
    if not said:
        return []
    kept = [(rows[unit.row], tuple(span for group in support_left(rows[unit.row], unit)
                                   for span in group))
            for unit in units if unit.change == DROP_ASIDE]
    found: list[tuple[QuoteSpanV1, str]] = []
    for span, text in said:
        shared = [row for row, support in kept if meets(span, support)]
        found.extend(clauses_apart(span, text, shared) if shared else [(span, text)])
    return found


def clauses_apart(
    span: QuoteSpanV1, text: str, rows: Sequence[CandidateRow],
) -> list[tuple[QuoteSpanV1, str]]:
    """The clauses of a sentence that none of the memories quotes: "我每天早上喝绿茶" of
    "我每天早上喝绿茶，我姐姐住在柏林" beside a memory of the sister. Nobody stands for them, so
    they are asked about by themselves, and the memory keeps the words it rests on."""
    raw = text.encode()
    if len(raw) != span.byte_end - span.byte_start:
        return []  # Withheld bytes left it in pieces: no place in it is sure.
    quotes = [quote for row in rows for quote in row.quotes]
    found: list[tuple[QuoteSpanV1, str]] = []
    for low, high in clause_pieces(text):
        piece = span.model_copy(update={
            "byte_start": span.byte_start + low, "byte_end": span.byte_start + high})
        if not meets(piece, quotes):
            found.append((piece, raw[low:high].decode()))
    return found


def by_message_part(spans: Iterable[QuoteSpanV1]) -> dict[str, list[QuoteSpanV1]]:
    """Spans by the message part they are cut from, for a reader of many (`meets`)."""
    found: dict[str, list[QuoteSpanV1]] = {}
    for span in spans:
        found.setdefault(span.evidence_id, []).append(span)
    return found


def meets(span: QuoteSpanV1, sources: Sequence[QuoteSpanV1]) -> bool:
    """Whether a span shares bytes with any of the others."""
    return any(span.evidence_id == source.evidence_id and span.byte_start < source.byte_end
               and source.byte_start < span.byte_end for source in sources)


def may_tell(statement: str, text: str, *, guess: bool) -> bool:
    """Whether a statement may say the words in its own way: it has most of them, or with
    ``guess`` is written in another script. One that lacks a number they give says something
    else."""
    words, shown = set(token_seq(text)), set(token_seq(statement))
    if any(any(char.isdecimal() for char in word) for word in words - shown):
        return False
    if statement.isascii() != text.isascii():
        return guess or bool(words & shown)
    return 2 * len(words & shown) >= len(words) > 0


def _without(statement: str, text: str) -> tuple[str, tuple[int, int] | None] | None:
    """A statement without some of its words by the forget's own renderer, and where they
    stood when nothing but one run of words is gone; None without a clean text.

    A connector before the words belongs to them ("at Cedar Pool"), one after them to what
    stays ("Nina and Hugo").
    """
    if not shows(statement, text):
        return None
    for apposed in (False, True):
        left = reworded_statement(statement, names={}, values=[text], apposed=apposed)
        if left is not None:
            place = _run(statement, left[0], token_seq(text))
            if strands_member(statement, left[0]) or place is not None and denied(
                    statement, statement.encode()[:place[0]].decode()):
                return None
            return left[0], place
    return None


def placed(offer: Offer, statement: str) -> Offer:
    """A proposer's cut with the place of the one detail it leaves out, when it is one run of
    words; any other offer as it is."""
    if offer.change != "cut" or offer.details or offer.after is None:
        return offer
    lost = token_seq(statement)
    left = token_seq(offer.after)
    low = next((at for at, (a, b) in enumerate(zip(lost, left, strict=False)) if a != b),
               len(left))
    words = lost[low:low + len(lost) - len(left)]
    place = _run(statement, offer.after, words) if words else None
    return offer if place is None else replace(offer, details=(place,))


def _run(statement: str, after: str, words: Sequence[str]) -> tuple[int, int] | None:
    """The bytes of the one run of words, ``words`` at its end or its start, that a shorter
    text leaves out; None when it changed something else."""
    spans = token_spans(statement, original=True)
    told, left = [token for token, _, _ in spans], list(token_seq(after))
    gone, size = len(told) - len(left), len(words)
    if gone < size:
        return None
    for at in range(len(told) - size + 1):
        if told[at:at + size] != list(words):
            continue
        for low in (at + size - gone, at):
            if low < 0 or told[:low] + told[low + gone:] != left:
                continue
            start, end = spans[low if low < at else at][1], spans[at + size - 1][2]
            return len(statement[:start].encode()), len(statement[:end].encode())
    return None


def _cuts(row: Parts, quotes: Sequence[tuple[QuoteSpanV1, str]]) -> list[Offer]:
    """The offers of one memory: a detail alone, then several together."""
    row, details = optional_details(row)
    sizes = range(1, len(details) + 1) if len(details) <= _JOINED_DETAILS else (1, len(details))
    return [offer for size in sizes for chosen in combinations(details, size)
            if (offer := _cut(row, chosen, quotes)) is not None]


def _cut(row: Parts, gone: Sequence[Part],
         quotes: Sequence[tuple[QuoteSpanV1, str]]) -> Offer | None:
    """The memory without these details, where it still reads."""
    after = statement_without(row, {part.id for part in gone})
    if after is None:
        return None
    return Offer(
        row.memory_id, "cut", after, assignment=row,
        details=tuple((part.start, part.end) for part in gone),
        sources=_withheld(row, gone, quotes),
        empty=len(token_seq(after)) == 1 + sum(
            len(token_seq(part.text)) for part in row.parts if part.kind == BEARER))


def _withheld(row: Parts, gone: Sequence[Part],
              quotes: Sequence[tuple[QuoteSpanV1, str]]) -> tuple[QuoteSpanV1, ...]:
    """The quoted bytes that tell these details. Members of a quoted list leave it as they
    leave the statement's, with the separators that joined them."""
    ids = {part.id for part in gone}
    lists = [listed for listed in enumerations(row) if listed.members(ids)]
    found = [span for listed in lists for span in listed.withheld(ids)]
    places = {part.id: listed.place for listed in lists for part in listed.parts}
    for part in gone:
        others = [other for other in row.parts if other != part]
        place = places.get(part.id)
        if place is None:
            found += _told(part, quotes, others)
            continue
        found += [span for span in _shown(part, quotes, others)
                  if span.evidence_id != place.evidence_id or span.byte_end <= place.byte_start
                  or place.byte_end <= span.byte_start]
    return tuple(found)


def _named_runs(
    row: CandidateRow, read: Parts, quotes: Sequence[tuple[QuoteSpanV1, str]],
    statements: Sequence[str],
) -> Iterator[Offer]:
    """The neighbours in a long list that the request names in one piece, as one change.

    A cut never divides such a piece (`undivided`), and of more than `_JOINED_DETAILS` details
    `_cuts` offers each alone.
    """
    read, details = optional_details(read)
    if len(details) <= _JOINED_DETAILS:
        return
    ids = {part.id for part in details}
    for listed in enumerations(read):
        members = [part for part in listed.parts if part.id in ids]
        for low, high in combinations(range(len(members) + 1), 2):
            offer = _cut(read, members[low:high], quotes) if high - low > 1 else None
            if offer and any(len(piece.details) == 1 for piece in undivided(
                    offer, row, statements)):
                yield offer


def combined(offers: Sequence[Offer], row: CandidateRow) -> Offer | None:
    """Several cuts of one reading as one change. The readers asked for each of them."""
    read = offers[0].assignment if offers else None
    if read is None or any(offer.assignment != read for offer in offers):
        return None
    places = sorted({place for offer in offers for place in offer.details})
    gone = [part for part in read.parts if any(
        low <= part.start and part.end <= high for low, high in places)]
    quotes = [(span, text) for span, text in zip(
        row.quotes, row.quote_texts, strict=False) if text]
    offer = _cut(read, gone, quotes)
    return offer and replace(offer, details=tuple(places))


@dataclass(frozen=True, slots=True)
class ListException:
    """The members named to stay and the exact change taking all the others."""

    kept: frozenset[tuple[int, int]]
    change: Offer


def list_exceptions(
    offers: Sequence[Offer], target: str, limit: str,
) -> dict[str, ListException]:
    """Bind the exception to one enumeration on both tracks before any votes."""
    readings = {o.memory_id: o.assignment for o in offers if o.assignment and o.details}
    return {key: found for key, read in readings.items() if len(read.sources) == 1
            and (found := _exception(read, target, limit))}


def _exception(read: Parts, target: str, limit: str) -> ListException | None:
    named, kept = set(token_seq(target)), set(token_seq(limit))
    for listed in enumerations(read):
        places = [(p.start, p.end) for p in listed.parts]
        words = listed.said.bounds.words
        if (listed.cited is None or words != listed.cited.bounds.words
                or any(word != p.value.casefold() or word != p.quoted_value.casefold()
                       for p, word in zip(listed.parts, words, strict=True))):
            continue
        stays = {place: word for place, word in zip(places, words, strict=True)
                 if token_contained(word, limit)}
        if not stays or len(places) - len(stays) < 2:
            continue
        # Even part of a name can single out one item, as in "basil" for "sweet basil".
        if any((named if place in stays else named | kept).intersection(token_seq(word))
               for place, word in zip(places, words, strict=True)):
            continue
        if not _names_list(limit, set(stays.values())):
            continue
        gone = [p for p in listed.parts if (p.start, p.end) not in stays]
        change = _cut(read, gone, read.sources)
        if (change and change.after and all(
                token_contained(word, change.after) for word in stays.values())
                and change.sources == listed.withheld({p.id for p in gone})):
            return ListException(frozenset(stays), change)
    return None


def _names_list(limit: str, members: set[str]) -> bool:
    """The exception ends in one enumeration of exactly the surviving members."""
    if len(members) == 1:
        return len(clause_pieces(limit)) == 1
    tokens = token_spans(limit, original=True)
    if not tokens:
        return False
    for _, start, _ in tokens[:2]:
        listing = list_bounds(limit[start:tokens[-1][2]])
        if listing and set(listing.words) == members:
            return True
    return False


def lending_lists(offers: Sequence[Offer]) -> frozenset[str]:
    """The memories with a list of which one member cannot leave by itself, because the others
    need the noun in it: "green socks" of "red and green socks"."""
    return frozenset(
        offer.memory_id for offer in offers if offer.assignment and any(
            listed.lends_noun({part.id}) for listed in enumerations(offer.assignment)
            for part in listed.parts))


def list_places(offers: Sequence[Offer]) -> dict[str, frozenset[tuple[int, int]]]:
    """By memory, the byte ranges of its statement that are a list. A detail in one of them is
    an item of that list."""
    found: dict[str, frozenset[tuple[int, int]]] = {}
    for offer in offers:
        if offer.assignment:
            found[offer.memory_id] = found.get(offer.memory_id, frozenset()) | {
                (listed.parts[0].start, listed.parts[-1].end)
                for listed in enumerations(offer.assignment)}
    return found


_LEANING: Final = _OWN_WORDS - {"one", "two", "three"} | {"last", "next"}
"""Words that only say which or whose the next word's thing is ("every" of "every morning"). A
count says something by itself."""


def separate_ends(
    offer: Offer, row: CandidateRow, statements: Sequence[str],
) -> Iterator[tuple[str, str]]:
    """A value, quantity or date can combine two details in one assigned span.

    The words naming a single person or place identify one referent.
    Keep those together, as well as the connector before the value. A member of a list leaves
    it as one thing: "green" of "green tea and coffee" would stand there as another. Nor does a
    time leave the word that says which one it is (`_LEANING`): without its morning, "The user
    drinks tea every." says nothing. The article of a value stays an end: a sentence may not
    stand without the whole value ("gave Ines a spare key"), and then the person is asked.
    """
    read = offer.assignment
    if not read or len(offer.details) != 1:
        return
    listed = {part.id for one in enumerations(read) for part in one.parts}
    for part in read.parts:
        if ((part.start, part.end) != offer.details[0] or part.id in listed
                or part.kind not in (VALUE, TIME, NUMBER)):
            continue
        value = part.value or part.text
        value = value[introducer(part.kind, value):]
        if not part.text.endswith(value) or any(token_contained(value, s) for s in statements):
            continue
        tokens = token_spans(value, original=True)
        offset = len(part.text) - len(value)
        for at, ((_, _, end), (_, start, _)) in enumerate(zip(tokens, tokens[1:], strict=False)):
            gap = value[end:start]
            if gap and not gap.isspace():
                continue
            if part.kind == TIME and all(
                    word.casefold() in _LEANING for word, _, _ in tokens[:at + 1]):
                continue
            if _held(part.text, offset + start, row, statements):
                continue
            yield part.text[:offset + end], value[start:]


def name_alone(rows: Sequence[CandidateRow], offers: Sequence[Offer]) -> list[Offer]:
    """The offers of a request for a name, where a cut that takes the name with other words
    gives way to the name alone: "Elio" for "with the user's colleague Elio".

    Only for a memory that shows one name the store holds for it, that no offer rewords yet,
    and that can be said without the name. Who bears it was not asked for.
    """
    worded = {offer.memory_id for offer in offers if offer.change == "reword"}
    alone: dict[str, tuple[str, Offer]] = {}
    for row in rows:
        names = {name for name in row.names if shows(row.statement, name)}
        names -= {name for name in names for other in names
                  if name != other and token_contained(name, other)}
        if not row.readable or row.memory_id in worded or len(names) != 1:
            continue
        name, = names
        wider = any(offer.memory_id == row.memory_id and offer.change == "cut" and offer.after
                    and not shows(offer.after, name) for offer in offers)
        left = _without(row.statement, name) if wider else None
        told = standing([(span, text) for span, text in zip(
            row.quotes, row.quote_texts, strict=False) if text], (name,))
        if left is not None and left[1] is not None and told:
            alone[row.memory_id] = name, Offer(
                row.memory_id, "reword", left[0], name_group(row), sources=told)
    return [*(offer for offer in offers if offer.memory_id not in alone or offer.change != "cut"
              or offer.after is None or shows(offer.after, alone[offer.memory_id][0])),
            *(offer for _, offer in alone.values())]


def nameless(rows: Sequence[CandidateRow], entity_id: str) -> tuple[Offer, ...]:
    """What ``rows``, all told of one bearer, say without the name (`name_offers`), by the
    spellings and the tie to the user they give; nothing where one that shows the name cannot be
    said without it, as the name would stay readable there."""
    told = [row for row in rows if row.readable]
    names = sorted({name for row in told for name in (*row.names, *row.labels)})
    ties = {tie for name, tie in tie_descriptions([row.statement for row in told]).items()
            if name in names}
    ties |= {tie for row in told for name in names
             if (tie := subject_description(row.statement, name))}
    offers = name_offers(told, entity_id, ties.pop() if len(ties) == 1 else None, names)
    worded = {offer.memory_id for offer in offers}
    return offers if all(row.memory_id in worded for row in told if any(
        shows(row.statement, name) for name in names)) else ()


def one_end(row: CandidateRow, offer: Offer, ends: Sequence[str]) -> Offer | None:
    """``offer``, the cut of one detail, with only the shortest of its ``ends`` left out
    (`separate_ends`). None where two of them are no part of each other, or where the
    statement or a quote can't lose that end alone."""
    read = offer.assignment
    if len(offer.details) != 1 or not ends or read is None:
        return None
    text = min(ends, key=len).strip()
    if not all(token_contained(text, end) for end in ends):
        return None
    (low, high), = offer.details
    told = standing([(span, words) for span, words in zip(
        row.quotes, row.quote_texts, strict=False) if words], (text,))
    for part in read.parts if told else ():
        first = part.text.strip().startswith(text)
        if (part.start, part.end) != (low, high) or not first and not part.text.endswith(text):
            continue
        raw = part.text.encode()
        size = len(text.encode())
        start = low + (len(raw) - len(part.text.lstrip().encode()) if first else len(raw) - size)
        end = start + size
        # "on" of "on Monday afternoons" introduces the first value and is none of it.
        lead = part.text[:len(part.text) - len(part.value)] if part.text.endswith(
            part.value) else ""
        bare = text.removeprefix(lead.lstrip()) if first else text
        gone = replace(part, id=f"{part.id}-gone", text=text, start=start, end=end, quoted=text,
                       value=bare, quoted_value=bare)
        words = (raw[end - low:] if first else raw[:start - low]).decode()
        begin = (end if first else low) + len(words.encode()) - len(words.lstrip().encode())
        words = words.strip()
        stays = replace(part, id=f"{part.id}-left", text=words, start=begin,
                        end=begin + len(words.encode()), quoted=words, value=words,
                        quoted_value=words)
        after = statement_without(replace(read, parts=tuple(
            half for one in read.parts for half in (
                ((gone, stays) if first else (stays, gone)) if one is part else (one,)))),
            {gone.id})
        if after is not None and token_contained(words, after):
            return Offer(row.memory_id, "cut", after, details=((start, end),), sources=told)
    return None


def undivided(offer: Offer, row: CandidateRow, said: Sequence[str]) -> list[Offer]:
    """A smaller change whose details leave no half of something one name or the request holds
    together: neighbours that are one thing become one detail, and a half alone is no change.

    "Forget that I cycle on the Ann and Roy Butler Trail" names one trail, and "... that I
    budget for groceries, transit, and gifts" all that the memory lists.
    """
    if not offer.details:
        return [offer]
    if _repeats_list(offer, said):
        return []
    text, raw = row.statement, row.statement.encode()
    places = [(len(raw[:low].decode()), len(raw[:high].decode()))
              for low, high in sorted(offer.details)]
    runs: list[tuple[int, int]] = []
    for low, high in places:
        if runs and not token_seq(text[runs[-1][1]:low]) and _held(text, low, row, said):
            runs[-1] = (runs[-1][0], high)
        else:
            runs.append((low, high))
    if any(_held(text, at, row, said) for run in runs for at in run):
        runs = [place for place in (_same_loss(text, *runs[0]) if len(runs) == 1 else ())
                if not any(_held(text, at, row, said) for at in place)][:1]
        if not runs:
            return []
    return [offer if runs == places else replace(offer, details=tuple(
        (len(text[:low].encode()), len(text[:high].encode())) for low, high in runs))]


def _repeats_list(offer: Offer, said: Sequence[str]) -> bool:
    """Whether the request holds together a list the change would divide, as the person told
    it: "苹果和梨" of a memory that says "apples and pears"."""
    read = offer.assignment
    for listed in enumerations(read) if read else ():
        spans = [part.quote for part in listed.parts if part.quote is not None]
        if len(spans) < len(listed.parts) or not any(
                low < part.end and part.start < high
                for low, high in offer.details for part in listed.parts):
            continue
        low, high = min(s.byte_start for s in spans), max(s.byte_end for s in spans)
        for source, text in read.sources if read else ():
            if all(span.evidence_id == source.evidence_id for span in spans) and (
                    source.byte_start <= low and high <= source.byte_end):
                phrase = text.encode()[low - source.byte_start:high - source.byte_start]
                if any(token_contained(phrase.decode(errors="ignore"), words) for words in said):
                    return True
    return False


def _same_loss(text: str, low: int, high: int) -> Iterator[tuple[int, int]]:
    """The other places whose words, left out, leave the very same text: of "with Mary Ann and
    Mary Lou" without "Ann and Mary" also "Mary Ann and"."""
    spans = token_spans(text, original=True)
    inside = [at for at, (_, start, end) in enumerate(spans) if low <= start and end <= high]
    for step in (-1, 1) if inside else ():
        first, last = inside[0], inside[-1]
        while 0 <= first + min(step, 0) and last + max(step, 0) < len(spans) and (
                spans[first - 1][0] == spans[last][0] if step < 0
                else spans[first][0] == spans[last + 1][0]):
            first, last = first + step, last + step
            yield spans[first][1], spans[last][2]


def _held(text: str, at: int, row: CandidateRow, said: Sequence[str]) -> bool:
    """A cut cannot divide a stored name, a delimited span or a phrase repeated in the request."""
    spans = token_spans(text, original=True)
    if any(start < at < end for _, start, end in spans):
        return True
    before = [span for span in spans if span[2] <= at]
    after = [span for span in spans if span[1] >= at]
    if not before or not after:
        return False
    left, right = before[-1], after[0]
    phrase = text[left[1]:right[2]]
    if any(token_contained(phrase, name) for name in row.names):
        return True
    gap = text[left[2]:right[1]]
    if gap and not gap.isspace() and any(token_contained(phrase, words) for words in said):
        return True
    if gap.isspace() and any(token_contained(phrase, form) for form in left_out(text, "")):
        return True
    # The list reader identifies which adjacent words belong to different members.
    for first, last in ((before[-2], right) if len(before) > 1 else (left, right),
                        (left, after[1]) if len(after) > 1 else (left, right)):
        joint = text[first[1]:last[2]]
        if listed_values(joint, require_personal_label=False) is None:
            continue
        if any(token_contained(joint, words) for words in said):
            return True
        # A compound title crossing the join has no independently identified member.
        for members in listed_names(text):
            if (any(token_contained(joint, name) for name in row.names)
                    or any(name in row.names for name in members)):
                continue
            if any(token_contained(first[0], name) for name in members) and any(
                    token_contained(last[0], name) and last[0] != name.casefold()
                    for name in members):
                return True
    return _enclosed(text, at)


def _enclosed(text: str, at: int) -> bool:
    """A boundary inside paired punctuation belongs to the enclosed text."""
    opened: dict[str, list[int]] = {}
    for i, char in enumerate(text):
        kind = unicodedata.category(char)
        if kind not in ("Ps", "Pi", "Pe", "Pf") and char != '"':
            continue
        pair = unicodedata.name(char, char).replace("RIGHT", "LEFT").replace(
            "CLOSING", "OPENING")
        starts = opened.setdefault(pair, [])
        if kind in ("Ps", "Pi") or char == '"' and not starts:
            starts.append(i)
        elif starts:
            # A second closer before the next opener can end a quote containing a possessive.
            if kind == "Pf" and i and text[i - 1].isalnum() and text[i + 1:i + 2].isalnum():
                later = text.find(char, i + 1)
                if later >= 0 and text[starts[-1]] not in text[i + 1:later]:
                    continue
            if starts.pop() < at <= i:
                return True
    return False


def _told(
    part: Part, quotes: Sequence[tuple[QuoteSpanV1, str]], others: Sequence[Part],
) -> tuple[QuoteSpanV1, ...]:
    """The quoted bytes that tell a detail, wherever it stands. When no quote shows it in the
    words of the reading, they cannot be told apart from the rest: every quote goes whole, and
    the memory keeps its statement without the detail."""
    return _shown(part, quotes, others) or tuple(span for span, _ in quotes)


def _shown(
    part: Part, quotes: Sequence[tuple[QuoteSpanV1, str]], others: Sequence[Part],
) -> tuple[QuoteSpanV1, ...]:
    """Where the quotes show a detail in the words of the reading. Words the reading gives for
    it that say one of the ``others`` of the memory too place it only where its own words stand
    nowhere. A name stands where it is written as one (`written_form`): "a rose garden" beside
    "a dog named Rose" does not say it."""
    forms = dict.fromkeys(form for form in (
        part.quoted, part.quoted_value, part.text, part.value) if token_seq(form))
    own = tuple(form for form in forms if not any(
        token_contained(other.value or other.text, form) for other in others))
    found = standing(quotes, own) or standing(quotes, tuple(forms))
    if part.kind != NAME:
        return found
    names = [(span.evidence_id, span.byte_start + len(text[:low].encode()),
              span.byte_start + len(text[:high].encode())) for span, text in quotes
             for low, high in written_form(part.quoted_value or part.value, text)]
    return tuple(span for span in found if any(
        span.evidence_id == evidence and span.byte_start < end and start < span.byte_end
        for evidence, start, end in names)) or found


def read_sources(
    writer: Writer,
    scope: ScopeV1,
    ids: Sequence[str],
    *,
    now: int,
) -> tuple[Source, ...]:
    """Resolve only current, readable revisions and their in-scope user evidence."""
    sources: list[Source] = []
    with writer.write_scope():
        read = readability(TxnRows(writer, scope.scope_kind, scope.scope_id, 0, now, ""))
        for memory_id in dict.fromkeys(ids):
            item = writer.get_row("item", memory_id)
            identity = scope.scope_kind, scope.scope_id
            if item is None or (item["scope_kind"], item["scope_id"]) != identity:
                continue
            revision = writer.get_row("revision", item["current_revision_id"])
            if revision is None:
                continue
            snapshot = MemorySnapshotV2.model_validate(revision["snapshot"])
            if not read.p_mem(item["lifecycle_state"], snapshot):
                continue
            quotes: list[tuple[QuoteSpanV1, str]] = []
            for span in snapshot.quote_spans:
                if not read.p_span(span):
                    continue
                part = writer.get_row("evidence", span.evidence_id)
                if part is None or part["withheld_spans"]:
                    continue
                if part["role"] != MESSAGE_ROLE_USER:
                    continue
                if (part["scope_kind"], part["scope_id"]) != identity:
                    continue
                start = span.byte_start - part["byte_start"]
                end = span.byte_end - part["byte_start"]
                data = part["text"].encode("utf-8")
                if 0 <= start < end <= len(data):
                    quotes.append((span, data[start:end].decode("utf-8")))
            sources.append(
                Source(
                    memory_id,
                    revision["object_id"],
                    snapshot.entity_id,
                    snapshot.statement,
                    tuple(quotes),
                    time_text=(snapshot.time_expr.text if isinstance(
                        snapshot.time_expr, SourceTimeExpressionV1) else None),
                )
            )
    return tuple(sources)


def missing_detail(request: str, quote: str) -> bool:
    """Does the request quote both sides of one omitted detail?

    This is a disclosure test only. It cannot select or cut a memory. Require
    both boundaries in the request exactly once, in order, and the complete
    intervening text to match the quote minus one nonempty interior range.
    """
    return omitted_interval(request, quote) is not None


def exact_own_sentence(
    row: Mapping[str, object], statements: Sequence[str], ranges: Sequence[ParsedRange],
) -> bool:
    """Recognize a single unquoted user command with no extracted subranges.

    Only the caller can establish that this evidence belongs to the current Add.
    Require the entire message, including its punctuation, to match the request.
    Exclude quoted speech, speaker labels, clauses and replacement tails.
    """
    text = row["text"]
    if (row["role"] != MESSAGE_ROLE_USER or row["speaker_entity"] not in (None, USER)
            or row["byte_start"] != 0 or not isinstance(text, str)
            or len(statements) != 1 or text != statements[0] or len(ranges) != 1):
        return False
    size = len(text.encode())
    if ranges[0] != (0, size, size, ()) or len(text.splitlines()) != 1:
        return False
    words = text.rstrip(".。").split()
    return bool(words) and all(word.isalnum() for word in words)


def _detail_options(row: Parts, asked: str, attribute: bool) -> set[str]:
    """Recognise scopes that need a ballot even when a parser found an entity.

    A named adjunct and a member of a coordinated pair can be narrower
    than the selected memory. Never infer a deletion from this test.
    """
    if len(row.sources) != 1 or any(token_contained(text, asked)
                                    for text in (row.statement, row.sources[0][1])):
        return set()
    values = [p for p in row.parts if p.kind == VALUE and p.id not in row.required]
    if len(values) == 2 and len(row.parts) == 4:
        named = {p.id for p in values if token_contained(p.value, asked)}
        if len(named) == 1:
            return named
        if not named:
            return {p.id for p in values}
    return {p.id for p in row.parts if p.kind in (PLACE, TIME, COMPANION)
            and (attribute or token_contained(p.value, asked)
                 or token_contained(p.quoted_value, asked))}


def _place_value(row: Parts, wish: Wish) -> Parts:
    """Separate the voted place name from its connector without moving either span."""
    if (len(row.sources) != 1 or len(wish.targets) != 1
            or [p.kind for p in row.parts] != [BEARER, RELATION, PLACE]):
        return row
    subject, action, place = row.parts
    target = wish.targets[0]
    if (target.whole or target.bearer != row.bearer or target.part_ids != (place.id,)
            or len(target.values) != 1 or place.id in row.required
            or set(wish.keep) != {subject.id, action.id}
            or not (place.text == place.value == place.quoted == place.quoted_value)):
        return row
    value = target.values[0]
    if not value.strip() or not place.text.endswith(" " + value):
        return row
    # A name suffix alone is insufficient. The existing renderer must remove
    # exactly this phrase on both tracks and accept the remaining predicate.
    for text in (row.statement, row.sources[0][1]):
        before, sep, after = text.partition(place.text)
        if (not sep or text.count(value) != 1 or not token_contained(value, text)
                or reworded_statement(text, names={}, values=[value])
                != (before.rstrip() + after, None)):
            return row
    return replace(row, parts=(subject, action, replace(place, value=value, quoted_value=value)))


def keep_labels(bound: BoundWish | None) -> list[str]:
    """Name the alternatives only from the current person's own evidence."""
    if bound is None:
        return []
    wish, rows = bound
    targets = {key for target in wish.targets for key in target.part_ids}
    parts = [p for row in rows for p in row.parts if p.id in targets]
    kept = [ob.part for ob in wish.obligations if ob.part.kind != BEARER]
    if not parts or not kept:
        return []
    return conflict_labels([parts[0].quoted_value, kept[-1].quoted_value])


def conflict_labels(values: list[str]) -> list[str]:
    if len(set(values)) != 2 or any(not v or not v.isprintable() or len(v) > 80 for v in values):
        return []
    return values


def _unresolved_time(source: Source, asked: str) -> list[str] | None:
    """Recognise separate evidence for a time and an activity, never infer an edit.

    A time stored by Add can establish that a quote says two things even
    when Split cannot align the time to the wording of the statement.
    """
    if not source.time_text or len(source.quotes) != 1:
        return None
    quote = source.quotes[0][1]
    if quote.count(source.time_text) != 1 or any(
        token_contained(text, asked) for text in (source.statement, quote)
    ):
        return None
    left, _, right = quote.partition(source.time_text)
    other = max((left.strip(), right.strip()), key=len)
    if not set(token_seq(other)).intersection(token_seq(asked)):
        return None
    return conflict_labels([source.time_text, other])


def protects_detail(asked: str, original: str) -> bool:
    """Whether the read leaves a separate instruction outside the requested phrase."""
    before, found, after = original.partition(asked)
    return bool(found and (has_separate_clause(before) or has_separate_clause(after)))


def _partial_values(
    row: Parts, reading: ReadRequest, valued: frozenset[str],
) -> list[str] | None:
    """A named value can match a head without naming all its details.

    Use the split before whole-row inference or a refused wish can discard
    this distinction. An unplaced part can block a take but never place a cut.
    """
    details = [p for p in row.parts if p.id in valued and p.kind not in (BEARER, RELATION, WHOLE)]
    for vote in readings_for_wish(reading):
        named = [p for p in details if any(
            token_contained(value, asked.text)
            and (vote.kind == VALUE or token_contained(asked.text, value))
            for asked in vote.asked for value in (p.value, p.quoted_value))]
        if named and len(named) < len(details):
            return conflict_labels([p.quoted_value for p in details])
    return None


def _literal_part(rows: tuple[Parts, ...], reading: ReadRequest) -> BoundWish | None:
    """Bind a confirmed part-only request to one literal leaf and its readable complement."""
    if len(rows) != 1 or reading.replacement is not None or len(reading.asked) != 1:
        return None
    row, = rows
    asked, = reading.asked
    sentence = reading.sentence
    if (asked.source != sentence.source or asked.source_digest != sentence.source_digest
            or not sentence.byte_start <= asked.byte_start < asked.byte_end <= sentence.byte_end
            or (asked.byte_start, asked.byte_end) == (sentence.byte_start, sentence.byte_end)):
        return None
    if any(limit.source != asked.source or limit.source_digest != asked.source_digest
           or not limit.byte_start <= asked.byte_start < asked.byte_end <= limit.byte_end
           for limit in reading.scope):
        return None
    leaves = [p for p in row.parts if p.kind not in (BEARER, RELATION) and p.quote is not None]
    matches = [part for part in leaves if token_contained(part.quoted_value, asked.text)]
    if len(matches) != 1:
        return None
    target, = matches
    if any(part != target and token_contained(part.quoted_value, limit.text)
           for part in leaves for limit in reading.scope):
        return None
    keep = tuple(part.id for part in row.parts if part != target)
    if not any(p.id in keep and p.kind != BEARER for p in row.parts):
        return None
    wish = Wish((Target(row.bearer, (target.id,), (target.value,)),), keep)
    ids = {target.id}
    row = witnessed_remainder(row, ids, sentence.text)
    row = retained_support(_place_value(row, wish), ids)
    return wish.protecting((row,), set(keep)), (row,)


def _scope_conflict(row: Parts, chosen: set[str], reading: ReadRequest | None) -> bool:
    """A literal restriction locates the assertion and cannot replace its object."""
    details = [p for p in row.parts if p.kind in _DETAILS]
    taken = {p.id for p in details if p.id in chosen}
    if not taken or all(p.id in chosen for p in row.parts):
        return False
    for vote in readings_for_wish(reading):
        if not vote.scope:
            continue
        limited = {p.id for p in details for q in vote.scope
                   if any(token_contained(value, q.text) for value in (p.value, p.quoted_value))}
        named = {p.id for p in details for q in vote.asked
                 if any(token_contained(value, q.text) for value in (p.value, p.quoted_value))}
        if (taken & limited or taken != named - limited
                or statement_without(row, taken) is None
                or not any(p.id not in taken and p.quote for p in details)):
            return True
    return False


def selected(
    writer: Writer, scope: ScopeV1, expected: Mapping[str, str], *, now: int,
    send: Send | None, request: str | None = None, reading: ReadRequest | None = None,
    declined: set[str] | None = None, focus: tuple[str, str, bool] | None = None,
    conflicts: list[list[str]] | None = None, part_context: str | None = None,
    sole: set[str] | None = None, undivided: dict[str, list[str]] | None = None,
    message: str | None = None,
) -> tuple[BoundWish | None, int]:
    """Narrow a settled selection. A model may never add an identity to a forget.

    A whole selection (ID or already settled whole ask) needs no second vote.
    Detail votes must partition exactly the heads the caller already authorized.
    None retains the original selection and its independently judged outcome.
    ``sole`` receives a memory whose wish targets a part the split holds the predicate
    incomplete without, while no reader protected anything: a fact for the caller's own
    decision, never a wider selection made here.
    ``undivided`` receives a sole memory whose request is for a part while no cut
    could be placed here, with the names for a question. It declines nothing:
    the caller asks only if its plan still takes that whole memory.
    """
    if part_context is not None:
        # Do not let the fragment cast its own corroborating ballot.
        # Only a vote on the entire message can settle this partition.
        if len(expected) != 1:
            return None, 0
        request, reading, focus = part_context, None, None
    if not expected or send is None or len(expected) > MAX_ROWS:
        return None, 0
    sources = read_sources(writer, scope, list(expected), now=now)
    if len(sources) != len(expected) or any(
            s.revision_id != expected[s.memory_id] for s in sources):
        return None, 0
    if request is not None and not all(map(_offered, sources)):
        return None, 0
    started = monotonic()
    budget = forget_thinking.budget_ms(_TIMEOUT_MS)
    calls = 0

    def timed(message: SendRequest) -> SendReply | None:
        nonlocal calls
        left = budget - int(1000 * (monotonic() - started))
        if left <= 0:
            return None
        calls += 1
        return send(replace(message, timeout_ms=min(left, message.timeout_ms)))

    reading_of_rows = split(sources, send=timed)
    rows = reading_of_rows.rows
    if reading is not None and undivided is not None:
        for row in rows:
            evidence = reading_of_rows.unplaced.get(row.memory_id, row)
            labels = _partial_values(evidence, reading, reading_of_rows.valued)
            if labels is not None:
                undivided[row.memory_id] = labels
    usable = tuple(row for row in rows if row.parts[0].kind != WHOLE)
    if reading is not None and reading.part_only:
        return (_literal_part(usable, reading) if len(usable) == len(rows) else None), calls
    options: set[str] = set()
    listed: frozenset[str] = frozenset()
    # Only constrain a new ballot inferred from an otherwise whole selection.
    # In a scoped request a named place may identify the trip whose companion
    # is being forgotten. A contextual mention cannot overrule that ballot.
    inferred = request is None
    if focus is not None and len(rows) == 1:
        asked, original, attribute = focus
        if not usable and (aligned := repeated_objects(sources[0], "c0", asked)):
            rows = usable = (aligned,)
        # A leading instruction may protect the action while the reader
        # names a detail by description alone. Ask about the whole sentence.
        before, found, _ = original.partition(asked)
        qualified = bool(found and before and has_separate_clause(before))
        options = _detail_options(rows[0], asked, attribute or qualified)
        named = without_ask(asked).strip(" .。")
        pair = shared_clause_choice(sources[0], named)
        if (pair and not qualified and not protects_detail(asked, original)
                and not any(v.scope or v.replacement or len(v.asked) != 1
                            for v in readings_for_wish(reading))
                and (shared := shared_objects(sources[0], pair, named))):
            # This can only narrow the single settled head. Require a
            # unique literal selection in the request and the settled ask.
            values = shared.parts[-2:]
            matches = [p for p in values if token_contained(p.value, named)
                       or token_contained(named, p.value)]
            if len(matches) == 1 and token_contained(named, original) and not any(
                    token_contained(p.value, original) for p in values if p not in matches):
                part, = matches
                target = Target(shared.bearer, (part.id,), (part.value,))
                kept = tuple(p.id for p in shared.parts if p.id != part.id)
                wish = Wish((target,), kept).protecting((shared,), set(kept))
                return (wish, (shared,)), calls
        if not options and declined is not None:
            if pair := shared_clause_choice(sources[0], asked):
                declined.add(sources[0].memory_id)
                if conflicts is not None:
                    conflicts.append(conflict_labels(pair))
                return None, calls
        if options:
            # A field with examples may need votes on two names even when
            # the classifier returned just the field. The shape of a list
            # alone is never evidence that both members should go.
            listing = listed_values(original)
            if listing is None and found and all(
                    token_contained(p.value, original[len(before):])
                    and not token_contained(p.value, before)
                    for p in rows[0].parts if p.id in options):
                listing = listed_values(original[len(before):])
            paired = {p.id for p in rows[0].parts if p.kind == VALUE}
            if (listing and listing.inclusive and len(listing.values) == len(paired) == 2
                    and paired == options and len(rows[0].parts) == 4
                    and (not reading or not reading.scope and not reading.replacement)
                    and not protects_detail(asked, original)
                    and (token_contained(asked, listing.label) or asked == original
                         or listed_values(asked) == listing)):
                listed = listing.values
            request = original
    attribute_read = reading is not None and reading.kind == "attribute"
    if not usable and len(sources) == 1 and declined is not None:
        attribute_ask = focus[0] if focus and focus[2] else (
            reading.statement if reading and attribute_read else None)
        if attribute_ask:
            alternatives = _unresolved_time(sources[0], attribute_ask)
            if alternatives is not None:
                declined.add(sources[0].memory_id)
                if conflicts is not None:
                    conflicts.append(alternatives)
                return None, calls
    def scope_of(asked: str) -> None:
        # The cut failed, the question of scope did not. A request for
        # one detail of this sole memory may not take the rest with it.
        if (undivided is None or len(sources) != 1
                or (declined is not None and sources[0].memory_id in declined)
                or (offer := reading_of_rows.unplaced.get(sources[0].memory_id)) is None):
            return
        labels = _narrower(asked, offer, sources[0], reading, timed, writer)
        if labels is not None:
            undivided[offer.memory_id] = labels

    if request is None:
        # The IDs already name whole memories. Opaque neighbours retain their
        # original proof without discarding the other rows' grounded gates.
        if not usable and focus is not None:
            # A sentence is not an ID. Its own words can still be narrower.
            scope_of(focus[1])
        elif not usable and reading is not None and readings_for_wish(reading):
            scope_of(reading.sentence.text)
        return (take_all(usable) if usable else None), calls
    def fallback() -> tuple[BoundWish | None, int]:
        if (len(sources) == 1 and not options and focus and not protects_detail(*focus[:2])
                and not any(v.scope or v.replacement or len(v.asked) != 1
                            for v in readings_for_wish(reading))
                and (aligned := quoted_companion(sources[0], focus[0]))):
            part, = (p for p in aligned.parts if p.kind == COMPANION)
            target = Target(aligned.bearer, (part.id,), (part.value,))
            keep = aligned.required
            wish = Wish((target,), keep).protecting((aligned,), set(keep))
            return (wish, (aligned,)), calls
        # A refusal grants no edit. Reuse only the statements and readable
        # quotes already offered on this exact prepare. Never solicit a retry.
        if declined is not None:
            if options:
                declined.add(rows[0].memory_id)
                if conflicts is not None:
                    # The alternative may be a place versus the activity, or
                    # two values of the same field. Never offer the whole ID.
                    labels = [p.quoted_value for p in rows[0].parts if p.id in options]
                    if len(labels) == 1:
                        rest = [p.quoted_value for p in rows[0].parts
                                if p.id not in options and p.kind != BEARER]
                        labels += rest[-1:]
                    conflicts.append(conflict_labels(labels))
                return None, calls
            readings = readings_for_wish(reading)
            for source in sources:
                # A parser can call the requested assertion an attribute. When
                # every reading asks for its entire sole quote, the target
                # itself is not collateral. Other losses are still checked.
                if len(source.quotes) == 1 and readings and all(
                    not vote.scope and vote.replacement is None and len(vote.asked) == 1
                    and vote.asked[0].text == source.quotes[0][1] for vote in readings
                ):
                    continue
                if attribute_read or (
                        len(source.quotes) == 1 and missing_detail(request, source.quotes[0][1])):
                    declined.add(source.memory_id)
        return None, calls

    if len(usable) != len(rows):
        # A detail vote must see the entire choice, including possible ties.
        result = fallback()
        if result[0] is None:
            scope_of(request)
        return result[0], calls
    try:
        wish = choose_wish(request, rows, send=timed, bind=writer.bind_content,
                           readings=readings_for_wish(reading), message=message, listed=listed)
    except QuoteMemError as exc:
        if exc.code != "provider_unavailable":
            raise
        return fallback()
    if wish.unclear or not wish.targets or monotonic() - started > budget / 1000:
        return fallback()
    if listed and len(wish.targets) == 1 and wish.targets[0].whole and not wish.keep:
        if frozenset(map(str.casefold, wish.targets[0].values)) == listed:
            return (wish, rows), calls
        return fallback()
    selected_ids = {pid for target in wish.targets for pid in target.part_ids}
    if any(_scope_conflict(row, selected_ids, reading) for row in rows):
        if declined is not None:
            declined.update(row.memory_id for row in rows)
        return None, calls
    if (len(rows) == len(wish.targets) == 1 and not wish.obligations
            and complete_assignment(rows[0], wish.targets[0])
            and (len(selected_ids) > 1 or reading and reading.replacement
                 or (reading and reading.corrected_earlier
                     and rows[0].bearer == wish.targets[0].bearer == USER
                     and all(token_contained(value, reading.statement)
                             for value in wish.targets[0].values))
                 or numbered_change(rows[0].statement, request))):
        # Only required syntax is left. Both routes must see the same
        # complete assertion, including the named values for Check.
        target = replace(wish.targets[0], whole=True,
                         part_ids=tuple(part.id for part in rows[0].parts))
        return (Wish((target,), ()), rows), calls
    if (sole is not None and len(rows) == len(wish.targets) == 1 and not wish.obligations
            and not wish.targets[0].whole and selected_ids & set(rows[0].required)):
        sole.add(rows[0].memory_id)
    if options and (not wish.keep or (inferred and (len(selected_ids) != 1
                                                    or not selected_ids <= options))):
        return fallback()
    if any(not any(part.id in selected_ids for part in row.parts) for row in rows):
        return fallback()
    if len(rows) == 1 and wish.keep:
        row = witnessed_remainder(rows[0], selected_ids, request)
        rows = (retained_support(_place_value(row, wish), selected_ids),)
    # A repeated subject can move to the surviving source sentence. Resolve
    # its exact occurrence here, before preview, and never move it at apply.
    required = {ob.part.id for ob in wish.obligations}
    if part_context is not None or options or (focus and protects_detail(*focus[:2])):
        required.update(wish.keep)
    return (wish.protecting(rows, required), rows), calls


def _narrower(
    request: str, offer: Parts, source: Source, reading: ReadRequest | None, send: Send,
    writer: Writer,
) -> list[str] | None:
    """Do all readers ask for parts of this row and none for the whole row?

    The offer has no offsets, so the answer can only withhold a deletion.
    An unavailable, whole, other or empty vote leaves the caller's path.
    The question names a part only in words found in the speaker's own quote.
    """
    try:
        chosen = narrower_parts(request, offer, send=send, bind=writer.bind_content,
                                readings=readings_for_wish(reading))
    except QuoteMemError as exc:
        if exc.code not in ("provider_unavailable", "binding_mismatch"):
            raise
        return None
    # A request that names every detail leaves a bearer and a verb with nothing
    # to say: readers list a whole assertion this way. Only a detail that would
    # be left over makes the request narrower than the memory.
    rest = [p for p in offer.parts
            if p.id not in (chosen or ()) and p.kind not in (BEARER, RELATION)]
    if not chosen or not rest:
        return None
    if any(p.id in chosen and p.id in offer.required and p.kind not in (BEARER, RELATION)
           for p in offer.parts):
        # A detail the predicate is incomplete without is not a part to keep
        # the rest for. The caller's own rule for such a target applies.
        return None
    if any(p.id in chosen and p.kind in (BEARER, RELATION) for p in offer.parts):
        # The asked words lie inside a phrase the fact cannot stand without.
        # Naming that phrase would offer the whole subject as if it were a detail.
        return []
    said = [text for _, text in source.quotes]
    # The asked part comes first, as in every other question of this kind.
    labels = [p.quoted_value for p in (*(p for p in offer.parts if p.id in chosen), rest[-1])
              if any(p.quoted_value in text for text in said)]
    return conflict_labels(labels)


def take_all(rows: tuple[Parts, ...]) -> BoundWish:
    """Bind exactly the selected versions when the route takes whole memories."""
    targets = tuple(Target(bearer=row.bearer, part_ids=tuple(p.id for p in row.parts),
                           whole=True) for row in rows)
    return Wish(targets=targets, keep=()), rows


@contextmanager
def applying_parts(bound: BoundWish | None) -> Iterator[None]:
    """Carry the plan's own cuts and fingerprints only during its Writer turn."""
    if bound is None:
        yield
    else:
        with using_parts(bound), part_gates(*bound):
            yield
