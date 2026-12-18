"""The stored forget requests, and the only maker of a list a forget may write.

Every function reads the stored record, makes one move of ``forget.request_record`` and writes
it inside one write scope of the Writer, so two turns never both answer one question and a
restart finds the person's words, the numbers and the question as they were. This is the only
module that writes ``forget_request:{scope}:{id}`` and ``forget_open:{scope}:{session}``.

`consent` gives the list of a person's request: numbers every vote called asked, or numbers the
person picked from the question shown or confirmed in a preview, with the request's own words
once the turn is stored. `admin_consent` gives the list of an administration. Its
caller only names candidates; each is kept when rows of this store prove it for that kind, and
the rest is dropped. Both check that every memory still says what the unit was built from.

Words and texts are sealed with the store's own seal (``store.withheld_bytes``), each for its
record and its field. A record that holds one unsealed is never written.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal

from pydantic import ValidationError

from quotemem.core.entities import SEALED_STATEMENT_PREFIX, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import (
    CONSENT_PURPOSE,
    AdminKind,
    ConsentOrigin,
    ConsentV1,
    ItemRef,
    consent_parts,
)
from quotemem.core.forget_receipts import ForgetChangedV1
from quotemem.core.identity import ContentBindingDigest
from quotemem.core.query import ScopeV1
from quotemem.core.statement import statement_digest
from quotemem.forget.request_record import (
    ADMIN,
    BY_VOTES,
    EXPIRED,
    JUDGED,
    KEPT,
    MAX_UNITS,
    OPEN,
    OPEN_FAMILY,
    PERSON,
    QUESTION_TTL_MS,
    READ,
    READ_TTL_MS,
    RECORD_FAMILY,
    WHOLE,
    AdminFacts,
    AnswerV1,
    ConsentRefused,
    EffectAnswer,
    ForgetRequestV1,
    LeftV1,
    OpenQuestionV1,
    ParsedRequest,
    QuestionV1,
    RecordState,
    SaidV1,
    UnitV1,
    about,
    allowed,
    answered,
    confirmed,
    counted,
    ended,
    move,
    with_votes,
)
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import MAX_PAGE_SIZE, EvidenceRows, MemoryTableRows, RevisionRows
from quotemem.store.memory_commit import readability
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.store.writer import RowWrite, Writer

type _Row = dict[str, Any]
type _Proof = Callable[[_Row, _Row], bool]
"""(a memory's row, its head) -> whether rows prove that an administration may take it."""

_SEAL_MESSAGE: Final = "message"
_SEAL_REPLY: Final = "answer"
_SEAL_BEFORE: Final = "now"
_SEAL_AFTER: Final = "after"
_USER: Final = "user"
_ACTIVE: Final = "active"
_CONVERSATION: Final = "conversation"
_ENFORCE: Final = "enforce"
_BOUND: Final[frozenset[AdminKind]] = frozenset({_ENFORCE, "replay"})
"""Kinds whose sentences may come only from the Adds they name."""
_STORE: Final = "store"


def _at(now: int | None) -> int:
    """The caller's clock, else the wall clock, in epoch milliseconds."""
    return time.time_ns() // 1_000_000 if now is None else now


# Rows ----------------------------------------------------------------------------------------


def request_key(scope_id: str, request: str) -> str:
    """``forget_request:{scope}:{id}``."""
    return f"{RECORD_FAMILY}:{scope_id}:{request}"


def open_key(scope_id: str, session: str) -> str:
    """``forget_open:{scope}:{session}``."""
    return f"{OPEN_FAMILY}:{scope_id}:{session}"


def _texts(record: ForgetRequestV1) -> Iterator[str]:
    yield from (text for text in (record.words, None if record.answer is None
                                  else record.answer.words) if text is not None)
    yield from (text for unit in record.units for text in (unit.now, unit.after)
                if text is not None)


def _row(writer: Writer, key: str, value: StrictModel, now: int) -> RowWrite:
    from quotemem.store.writer import RowWrite

    if isinstance(value, ForgetRequestV1) and not all(
            text.startswith(SEALED_STATEMENT_PREFIX) for text in _texts(value)):
        raise QuoteMemError("invalid_write_mode", "A forget request keeps its texts sealed")
    before = writer.get_control(key)
    return RowWrite("control", writer.materialize_control(
        key, value.model_dump(mode="json"), 0 if before is None else int(before["version"]) + 1,
        now))


def _write(writer: Writer, rows: Sequence[tuple[str, StrictModel]], now: int) -> None:
    _, plan = writer.plan_rows([_row(writer, key, value, now) for key, value in rows], None)
    writer.write_plan(plan)


def _put(writer: Writer, record: ForgetRequestV1, now: int) -> ForgetRequestV1:
    _write(writer, [(request_key(record.scope_id, record.id), record)], now)
    return record


def _checked(record: ForgetRequestV1, now: int, **changes: object) -> ForgetRequestV1:
    """``record`` with ``changes`` in the same state, its rules checked again."""
    return ForgetRequestV1.model_validate({
        **{name: getattr(record, name) for name in ForgetRequestV1.model_fields},
        **changes, "updated_at": now})


def stored(value: Mapping[str, Any]) -> ForgetRequestV1:
    """Parse a stored Control value."""
    return ForgetRequestV1.model_validate(dict(value))


def load(writer: Writer, scope: ScopeV1, record_id: str) -> ForgetRequestV1 | None:
    """One record as stored, its texts sealed; None when there is none that can be read."""
    with writer.write_scope():
        row = writer.get_control(request_key(scope.scope_id, record_id))
    if row is None:
        return None
    try:
        return stored(row["value"])
    except ValidationError:
        return None


def _live(writer: Writer, scope: ScopeV1, record_id: str) -> ForgetRequestV1:
    found = load(writer, scope, record_id)
    if found is None or not found.live:
        raise QuoteMemError("operation_conflict", "The forget request has ended")
    return found


def _pages(writer: Writer, family: str, scope_id: str) -> Iterator[dict[str, Any]]:
    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = reader.scope_family_controls(family, scope_id, after=after, limit=MAX_PAGE_SIZE)
        yield from page
        if len(page) < MAX_PAGE_SIZE:
            return
        after = str(page[-1]["key"])


# Texts ---------------------------------------------------------------------------------------


def _place(record_id: str, field: str) -> str:
    return f"forget-request:{record_id}:{field}"


def _seal(writer: Writer, scope_id: str, record_id: str, field: str, text: str) -> str:
    return writer.withheld_seal().seal_words(scope_id, _place(record_id, field), text)


def _unit_field(unit: UnitV1, name: str) -> str:
    return f"unit:{unit.n}:{unit.row}:{name}"


def _with_texts(unit: UnitV1, change: Callable[[str, str], str]) -> UnitV1:
    """``unit`` with each text it holds passed through ``change`` (its field, the text)."""
    texts = dict(
        now=None if unit.now is None else change(_unit_field(unit, _SEAL_BEFORE), unit.now),
        after=None if unit.after is None else change(_unit_field(unit, _SEAL_AFTER), unit.after))
    return unit.model_copy(update=texts)


def _sealed_unit(writer: Writer, scope_id: str, record_id: str, unit: UnitV1) -> UnitV1:
    return _with_texts(unit, partial(_seal, writer, scope_id, record_id))


def opened(writer: Writer, record: ForgetRequestV1) -> ForgetRequestV1:
    """``record`` with its texts readable, for the votes, the lines and the planners. It is
    never written: a record is stored only with its texts sealed."""
    def plain(field: str, text: str) -> str:
        return writer.withheld_seal().open_words(
            record.scope_id, _place(record.id, field), text)

    reply, said = record.answer, record.words
    if reply is not None and reply.words is not None:
        reply = reply.model_copy(update=dict(words=plain(_SEAL_REPLY, reply.words)))
    return record.model_copy(update=dict(
        words=None if said is None else plain(_SEAL_MESSAGE, said), answer=reply,
        units=tuple(_with_texts(unit, plain) for unit in record.units)))


# The record of a request ---------------------------------------------------------------------


def _session(writer: Writer, scope: ScopeV1, session: str) -> str:
    """The conversation a question is shown in. A scope is one person's."""
    return str(writer.bind_content("forget-request-session", [scope.scope_id, session]))


def turn_key(writer: Writer, scope: ScopeV1, turn: str) -> str:
    """A turn, by its binding, its Add and position, or a direct call's id."""
    return str(writer.bind_content("forget-request-turn", [scope.scope_id, turn]))


def request_id(writer: Writer, scope: ScopeV1, session: str, turn: str,
               parse: ParsedRequest) -> ContentBindingDigest:
    """The id of one request of a turn: each resend, second prepare and the Add of the same
    turn give the same, and two requests of one message give two."""
    return writer.bind_content("forget-request", [
        scope.scope_id, session, turn, min((start for start, _ in parse.asked), default=0)])


def open_request(writer: Writer, scope: ScopeV1, said: SaidV1, words: str, parse: ParsedRequest,
                 *, principal: str, session: str, turn: str, now: int | None = None) -> str:
    """The record of a request that was just read: the one stored, or a new one.

    It is written before anything is planned and before the message is stored.

    Args:
        said: Who said it and where. ``received_seq`` is set here.
        words: The person's whole message.
        session: The client's conversation.
        turn: The binding of a tagged turn, the Add's id with the message's position, or a
            direct call's id.

    Raises:
        QuoteMemError: ``operation_conflict`` when the same turn now has other words.
    """
    now = _at(now)
    if said.role == ADMIN:
        raise QuoteMemError("invalid_write_mode", "An administration has no person's words")
    key = request_id(writer, scope, session, turn, parse)
    with writer.write_scope():
        expire_requests(writer, scope, now=now)
        before = load(writer, scope, key)
        if before is not None:
            if before.live and opened(writer, before).words != words:
                raise QuoteMemError("operation_conflict", "The turn repeats with other words")
            return before.id
        received = writer.get_control("commit_seq")
        return _put(writer, ForgetRequestV1(
            id=key, scope_id=scope.scope_id, principal_id=principal,
            session=_session(writer, scope, session), turn=turn_key(writer, scope, turn),
            origin=PERSON, state=READ,
            said=said.model_copy(update={
                "received_seq": 0 if received is None else int(received["value"]["seq"])}),
            words=_seal(writer, scope.scope_id, key, _SEAL_MESSAGE, words),
            asked=parse.asked, limits=parse.limits, selects=parse.selects,
            told=parse.told, named=parse.named, whole=parse.whole,
            created_at=now, updated_at=now, expires_at=now + READ_TTL_MS), now).id


def link(writer: Writer, scope: ScopeV1, turn: str, evidence: tuple[str, str, int], *,
         now: int | None = None) -> None:
    """The turn is stored now: say where, on every record it asked or answered, also an ended
    one. Nothing else changes."""
    link_turns(writer, scope, {turn: evidence}, now=now)


def link_turns(writer: Writer, scope: ScopeV1, turns: Mapping[str, tuple[str, str, int]], *,
               now: int | None = None) -> tuple[ForgetRequestV1, ...]:
    """`link` for every turn of one Add, in one reading of the records: turn to its place.

    Returns:
        The records the turns asked or answered, as they are now. A forget that ran before its
        turn was stored could not withhold the turn's own words: `own_words` gives them.
    """
    now = _at(now)
    asking = {turn_key(writer, scope, turn): place for turn, place in turns.items()}
    found: list[ForgetRequestV1] = []
    with writer.write_scope():
        for record in requests_of(writer, scope):
            asked = asking.get(record.turn or "")
            answered = None if record.answer is None else asking.get(record.answer.turn)
            if asked is None and answered is None:
                continue
            placed = record
            if asked is not None and record.said.evidence is None:
                placed = placed.model_copy(update={
                    "said": record.said.model_copy(update={"evidence": asked})})
            if answered is not None and record.answer is not None and (
                    record.answer.evidence is None):
                placed = placed.model_copy(update={
                    "answer": record.answer.model_copy(update={"evidence": answered})})
            found.append(placed if placed is record else _put(writer, placed, now))
    return tuple(found)


def place_answer(writer: Writer, scope: ScopeV1, record_id: str,
                 evidence: tuple[str, str, int] | None, ranges: Sequence[tuple[int, int]], *,
                 now: int | None = None) -> None:
    """Say where the answer that was just given is stored, None before its turn is (`link`),
    and which bytes of it tell what it picked: every list made from here on holds them.

    Raises:
        QuoteMemError: ``operation_conflict`` when the request ended or has no answer.
    """
    now = _at(now)
    with writer.write_scope():
        found = _live(writer, scope, record_id)
        if found.answer is None:
            raise QuoteMemError("operation_conflict", "The question has no answer yet")
        _put(writer, _checked(found, now, answer=found.answer.model_copy(update={
            "evidence": evidence or found.answer.evidence, "asked": tuple(ranges)})), now)


def keep_reply(writer: Writer, scope: ScopeV1, record_id: str,
               reply: Literal["forgotten", "partly"], left: Sequence[LeftV1], *,
               sentences: int, now: int | None = None) -> None:
    """Keep what the person is told of a carry-out, and by ids what still tells the fact."""
    now = _at(now)
    with writer.write_scope():
        found = _live(writer, scope, record_id)
        _put(writer, _checked(found, now, reply=reply, reply_sentences=sentences,
                              left=tuple(dict.fromkeys((*found.left, *left)))[:MAX_UNITS]), now)


def requests_of(writer: Writer, scope: ScopeV1) -> list[ForgetRequestV1]:
    """The scope's records, texts sealed, in no order that means anything."""
    found: list[ForgetRequestV1] = []
    with writer.write_scope():
        for row in _pages(writer, RECORD_FAMILY, scope.scope_id):
            try:
                found.append(stored(row["value"]))
            except ValidationError:
                continue
    return found


def close_units(writer: Writer, scope: ScopeV1, record_id: str, units: Sequence[UnitV1],
                mentions: Sequence[ItemRef] = (), unread: int = 0,
                unseen: Sequence[QuoteSpanV1] = (), *,
                now: int | None = None) -> None:
    """Close the numbered units, given in plain text; votes are added later.

    Raises:
        QuoteMemError: ``operation_conflict`` once they were judged or shown (`reshow`).
    """
    now = _at(now)
    with writer.write_scope():
        found = _live(writer, scope, record_id)
        if found.state != READ:
            raise QuoteMemError("operation_conflict", "The units of the request are closed")
        _put(writer, _checked(found, now, mentions=tuple(mentions), unread=unread + max(
            0, len(unseen) - MAX_UNITS), unseen=tuple(unseen)[:MAX_UNITS], units=tuple(
            _sealed_unit(writer, scope.scope_id, found.id, unit.model_copy(
                update={"votes": ()})) for unit in units)), now)


def record_votes(writer: Writer, scope: ScopeV1, record_id: str,
                 votes: Mapping[tuple[int, str], Sequence[EffectAnswer]], *,
                 unread_told: bool = False, now: int | None = None) -> None:
    """Store the votes and count an unanswered check of the request's own words once."""
    now = _at(now)
    with writer.write_scope():
        record = with_votes(_live(writer, scope, record_id), votes)
        _put(writer, _checked(record, now, unread=record.unread + int(unread_told)), now)


def ask_told(writer: Writer, scope: ScopeV1, record_id: str, *, now: int | None = None) -> None:
    """What the parse took for something told beside the request was asked for too: its words
    are the request's own from here on (`own_words`)."""
    now = _at(now)
    with writer.write_scope():
        found = _live(writer, scope, record_id)
        if found.told is not None:
            _put(writer, _checked(
                found, now, told=None, asked=tuple(sorted((*found.asked, found.told)))), now)


def own_words(writer: Writer, record: ForgetRequestV1) -> tuple[QuoteSpanV1, ...]:
    """Where the person's stored messages ask for what the request took: the request's ranges
    and those of the answer it got, clipped to their Evidence parts. A message whose turn is
    not stored (`link`) has none yet."""
    answer = record.answer
    return (*_stored_at(writer, record.scope_id, record.said.evidence, record.asked),
            *(() if answer is None else _stored_at(
                writer, record.scope_id, answer.evidence, answer.asked)))


def earlier_words(writer: Writer, scope: ScopeV1, record: ForgetRequestV1,
                  memory_ids: Set[str]) -> tuple[QuoteSpanV1, ...]:
    """The own words of the earlier requests of the same conversation that were about one of
    ``memory_ids``: a person who asks again until it is clear made one request, and what
    finishes it takes the words of every turn."""
    if record.origin != PERSON or not memory_ids:
        return ()
    return tuple(
        span for other in requests_of(writer, scope)
        if other.id != record.id and other.origin == PERSON and other.session == record.session
        and other.created_at <= record.created_at and not memory_ids.isdisjoint(about(other))
        for span in own_words(writer, other))


def _stored_at(writer: Writer, scope_id: str, evidence: tuple[str, str, int] | None,
               ranges: Sequence[tuple[int, int]]) -> tuple[QuoteSpanV1, ...]:
    """The byte ranges of one stored message of the person, by its Evidence parts."""
    if evidence is None or not ranges:
        return ()
    session, add, ordinal = evidence
    query = EvidenceRows(scope_kind="user", scope_id=scope_id, session_id=session,
                         request_id=add)
    return tuple(
        QuoteSpanV1(evidence_id=part["object_id"], byte_start=low, byte_end=high)
        for part in _evidence(writer, query)
        if (part["ordinal"], part["role"], part["state"]) == (ordinal, _USER, _ACTIVE)
        for start, stop in ranges
        if (low := max(start, part["byte_start"])) < (high := min(stop, part["byte_end"])))


# The question and its answer -----------------------------------------------------------------


def question_ref(writer: Writer, record_id: str, turn: str, now: int) -> ContentBindingDigest:
    """The handle of one showing of a question; it says nothing about the record."""
    return writer.bind_content("forget-request-question", [record_id, turn, now])


def ask(writer: Writer, scope: ScopeV1, record_id: str, question: QuestionV1, *,
        now: int | None = None) -> ForgetRequestV1:
    """Show the question. A conversation has one: the one before it ends as ``kept``.

    A preview is confirmed by its record, never by a message, so it stands beside the question
    and beside other previews: two requests of one message are each confirmed.

    A resend of the asking turn gets the question it got, with the same end; an answered or
    ended one is never opened again. Once what an answer picked was carried out, the request
    may ask its next question about numbers it has not taken.

    Raises:
        QuoteMemError: ``operation_conflict`` when the request ended or asks something else.
    """
    now = _at(now)
    with writer.write_scope():
        found = _live(writer, scope, record_id)
        if found.state == OPEN and found.question is not None:
            if found.waits(now) and found.question.shown == question.shown:
                return found
            if not _done_with(found, question):
                raise QuoteMemError("operation_conflict", "The question was already shown")
        rows: list[tuple[str, StrictModel]] = []
        before = None if question.preview else _pointed(writer, scope, found.session)
        if before is not None and before.id != found.id and before.state == OPEN and (
                before.answer is None or before.answer.again or before.answer.other):
            rows.append((request_key(scope.scope_id, before.id), ended(before, KEPT, now=now)))
        question = _bound(writer, scope, question)
        asked = move(found, OPEN, question=question, answer=None, updated_at=now,
                     expires_at=question.expires_at)
        rows.append((request_key(scope.scope_id, found.id), asked))
        if not question.preview:
            rows.append((open_key(scope.scope_id, found.session),
                         OpenQuestionV1(request=ContentBindingDigest(found.id))))
        _write(writer, rows, now)
        return asked


def _bound(writer: Writer, scope: ScopeV1, question: QuestionV1) -> QuestionV1:
    """The question with its turn's digest: a client may name a turn with a person's words."""
    return question.model_copy(update={"turn": turn_key(writer, scope, question.turn)})


def _done_with(found: ForgetRequestV1, question: QuestionV1) -> bool:
    """Whether the answered question was carried out and ``question`` is about the rest."""
    given, taken = found.answer, set(found.taken)
    return (given is not None and bool(given.numbers) and set(given.numbers) <= taken
            and not taken & {n for line in question.shown for n in line})


def reshow(writer: Writer, scope: ScopeV1, record_id: str, units: Sequence[UnitV1],
           question: QuestionV1, *, now: int | None = None) -> ForgetRequestV1:
    """The picked change moved, or needs more than its line showed: show the list again, once,
    with the same end. Nothing was written to a memory, and the earlier pick allows nothing."""
    now = _at(now)
    with writer.write_scope():
        found = _live(writer, scope, record_id)
        if found.state != OPEN or found.reshown or found.question is None:
            raise QuoteMemError("operation_conflict", "The question cannot be shown again")
        asked = move(
            found, OPEN, reshown=True, answer=None, updated_at=now, units=tuple(
                _sealed_unit(writer, scope.scope_id, found.id, unit) for unit in units),
            question=_bound(writer, scope, question).model_copy(update={
                "asked_at": found.question.asked_at, "expires_at": found.question.expires_at}))
        return _put(writer, asked, now)


def _pointed(writer: Writer, scope: ScopeV1, session: str) -> ForgetRequestV1 | None:
    row = writer.get_control(open_key(scope.scope_id, session))
    return None if row is None else load(
        writer, scope, OpenQuestionV1.model_validate(row["value"]).request)


def protected_reply(writer: Writer, scope: ScopeV1, session: str,
                    turn: str, principal: str, *, now: int) -> tuple[str, ...]:
    """Bind a request for clearer words to the next request in this chat.

    An ordinary message cannot choose anything when there are no lines. Once the planner
    finds a request, remember its turn for resends and discard the old text. The answer
    itself grants nothing.
    """
    with writer.write_scope():
        found = _pointed(writer, scope, _session(writer, scope, session))
        if (found is None or found.principal_id != principal or found.question is None
                or not found.question.protected):
            return ()
        question = found.question
        key = turn_key(writer, scope, turn)
        if found.answer is not None:
            return question.protected if found.answer.turn == key else ()
        if (not found.waits(now) or not question.waits_in_chat or question.preview
                or question.shown or question.turn == key):
            return ()
        reply = AnswerV1(turn=key, other=True)
        _put(writer, ended(found.model_copy(update={"answer": reply}), KEPT, now=now), now)
        return question.protected


def open_question(writer: Writer, scope: ScopeV1, session: str, *, chat: bool,
                  turn: str | None = None, now: int | None = None) -> ForgetRequestV1 | None:
    """The request whose question waits in the conversation ``session``; read only.

    With ``chat`` only a question that waits in the chat: one that a batch, an import or a
    preview came to never takes a bare number. A resend of ``turn``, whose answer is stored
    and not yet carried out, finds its request again. The turn that asked answers nothing.
    """
    now = _at(now)
    with writer.write_scope():
        found = _pointed(writer, scope, _session(writer, scope, session))
        turn = None if turn is None else turn_key(writer, scope, turn)
    if (found is not None and found.live and turn is not None and found.answer is not None
            and found.answer.turn == turn):
        return found
    if found is None or not found.waits(now) or found.question is None or (
            chat and not found.question.waits_in_chat) or found.question.turn == turn:
        return None
    return found


def answer(writer: Writer, scope: ScopeV1, record_id: str, turn: str, text: str, *,
           now: int | None = None) -> tuple[int, ...] | None:
    """Give one turn to the question. It is read against the shown lines and nothing else.

    Args:
        turn: The answering turn, named as the asking one was.

    Returns:
        The numbers of the picked lines; the same again for a resend of the same turn. ()
        when nothing was picked: the record says whether it ended (``kept``) or the lines
        exclude each other and still wait (``answer.again``). None when the turn picks no
        line: no line waits any more. The record is still open for this one turn, so that the
        votes may read its words; `end` it when they allow nothing, and it is ordinary talk.
        None as well after the end.
    """
    now = _at(now)
    turn = turn_key(writer, scope, turn)
    with writer.write_scope():
        found = load(writer, scope, record_id)
        if found is None or found.question is None:
            return None
        if found.answer is not None and found.answer.turn == turn:
            sealed = found.answer.words
            if found.live and sealed is not None and writer.withheld_seal().open_words(
                    scope.scope_id, _place(found.id, _SEAL_REPLY), sealed) != text:
                raise QuoteMemError("binding_mismatch", "The answer changed after its read")
            return None if found.answer.other else found.answer.numbers
        if found.question.turn == turn or found.question.preview or not found.waits(now):
            if found.live and now >= found.question.expires_at:
                _put(writer, ended(found, EXPIRED, now=now), now)
            return None
        moved = answered(found, text, turn=turn, now=now,
                         words=_seal(writer, scope.scope_id, found.id, _SEAL_REPLY, text))
        _put(writer, moved, now)
        assert moved.answer is not None
        return None if moved.answer.other else moved.answer.numbers


def confirm(writer: Writer, scope: ScopeV1, record_id: str, turn: str, *,
            until: int | None = None, now: int | None = None) -> tuple[int, ...]:
    """The person confirmed the preview the record shows (``QuestionV1.preview``): the numbers
    it showed, the same again for a resend of the confirmation. ``until``: how long a long
    series may need its list, also after a restart; at least `READ_TTL_MS`.

    Raises:
        QuoteMemError: ``operation_conflict`` when no preview waits, or another confirmation
            was taken.
    """
    now = _at(now)
    turn = turn_key(writer, scope, turn)
    with writer.write_scope():
        found = _live(writer, scope, record_id)
        if found.answer is None or found.answer.turn != turn:
            found = _put(writer, confirmed(
                found, turn=turn, now=now, until=until), now)
        assert found.answer is not None
        return found.answer.numbers


# Consent -------------------------------------------------------------------------------------


def agreed_spans(writer: Writer, record: ForgetRequestV1, units: Sequence[UnitV1],
                 memories: Set[str]) -> tuple[QuoteSpanV1, ...]:
    """The same bytes while the request waits and when the store checks its consent."""
    scope = ScopeV1(scope_kind="user", scope_id=record.scope_id)
    extra = (*record.sources, *own_words(writer, record),
             *earlier_words(writer, scope, record, memories))
    found = {(span.evidence_id, span.byte_start, span.byte_end): span
             for span in (*extra, *(span for unit in units for span in unit.sources))}
    return tuple(found[key] for key in sorted(found))


def _list(writer: Writer, record: ForgetRequestV1, origin: ConsentOrigin,
          units: Sequence[UnitV1]) -> ConsentV1:
    """The list of ``units``, each at its present head, which still says what was judged. A
    memory an earlier forget of this very request took or reworded stays named as it was
    judged: a turn sent again after the process died finds it done."""
    items: dict[str, ItemRef] = {}
    took = frozenset[str]() if record.changed is None else frozenset(record.changed.taken)
    said = frozenset[str]() if record.changed is None else frozenset(record.changed.reworded)
    for unit in units:
        if unit.item is None:
            continue
        memory_id = unit.item.memory_id
        item = writer.get_row("item", memory_id)
        if item is None and memory_id in took:
            items.setdefault(memory_id, unit.item)
            continue
        if item is None or item["scope_id"] != record.scope_id:
            raise ConsentRefused("A memory of the request is gone")
        head = writer.get_row("revision", item["current_revision_id"])
        if head is not None and memory_id in said and (
                head["snapshot"]["statement_digest"] == unit.item.after_digest):
            items.setdefault(memory_id, unit.item)
            continue
        if head is None or (head["object_id"] != unit.item.revision_id and
                            head["snapshot"]["statement_digest"] != unit.statement_digest):
            raise ConsentRefused("A memory changed since it was judged or shown")
        ref = unit.item.model_copy(update={"revision_id": head["object_id"]})
        if items.setdefault(memory_id, ref) != ref:
            raise ConsentRefused("Two of the numbers change one memory differently")
    draft = ConsentV1(
        request=request_key(record.scope_id, record.id), origin=origin,
        admin_kind=record.admin_kind, items=tuple(items[key] for key in sorted(items)),
        sources=agreed_spans(writer, record, units, items.keys()),
        digest=ContentBindingDigest("0" * 43))
    if not draft.items and not draft.sources:
        raise ConsentRefused("The request names nothing this store holds")
    return draft.model_copy(update={"digest": _digest(writer, draft)})


def _digest(writer: Writer, given: ConsentV1) -> ContentBindingDigest:
    return writer.bind_content(CONSENT_PURPOSE, consent_parts(given))


def consent(writer: Writer, scope: ScopeV1, record_id: str, numbers: Sequence[int], *,
            now: int | None = None) -> ConsentV1:
    """The closed list a forget may write for ``numbers`` of a person's request.

    No numbers is lawful for a request nothing in the store is about: its list holds the
    request's own words and changes no memory.

    Raises:
        ConsentRefused: A number was neither called asked by every vote nor picked from the
            question; the request ended or its question ran out; a memory moved.
    """
    now = _at(now)
    with writer.write_scope():
        found = load(writer, scope, record_id)
        if found is None or found.origin != PERSON or not found.live or (
                found.expires_at is not None and now >= found.expires_at):
            raise ConsentRefused("There is no such open request")
        if not numbers and not found.units and found.question is None:
            return _list(writer, found, BY_VOTES, ())
        allowed(found, numbers)
        found = _drawn(writer, scope, found, frozenset(numbers), now)
        origin, units = allowed(found, numbers)
        return _list(writer, found, origin, units)


def _drawn(writer: Writer, scope: ScopeV1, found: ForgetRequestV1, numbers: Set[int],
           now: int) -> ForgetRequestV1:
    """``found`` with the memories an Add drew from its agreed sentences since it was read.

    The sentence was shown as one no memory tells. Its Add can finish between the votes, or
    the question, and the list: a memory that rests on those bytes alone says that sentence
    and nothing else, so it goes under the same number. Every other later memory stays."""
    said = [unit for unit in found.units if unit.item is None and unit.n in numbers]
    if not said or len(found.units) >= MAX_UNITS:
        return found
    named = {unit.row for unit in found.units}
    txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, now, "")
    fresh: list[UnitV1] = []
    for item, head in txn.heads(txn.pages(MemoryTableRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id,
            after_commit_seq=found.said.received_seq))):
        if head is None or item["object_id"] in named or item["lifecycle_state"] != _ACTIVE:
            continue
        quotes = MemorySnapshotV2.model_validate(head["snapshot"]).quote_spans
        unit = next((unit for unit in said if quotes and all(any(
            quote.evidence_id == span.evidence_id and span.byte_start <= quote.byte_start
            and quote.byte_end <= span.byte_end for span in unit.sources)
            for quote in quotes)), None)
        if unit is not None:
            fresh.append(_sealed_unit(writer, scope.scope_id, found.id, UnitV1(
                n=unit.n, change=WHOLE, now=head["snapshot"]["statement"], votes=unit.votes,
                statement_digest=head["snapshot"]["statement_digest"], item=ItemRef(
                    memory_id=item["object_id"], revision_id=head["object_id"], part=WHOLE))))
    if not fresh:
        return found
    return _put(writer, _checked(found, now, units=(
        *found.units, *fresh[:MAX_UNITS - len(found.units)])), now)


def drawn(record: ForgetRequestV1) -> tuple[ItemRef, ...]:
    """The memories `consent` put beside an agreed sentence."""
    said = {unit.n for unit in record.units if unit.item is None}
    return tuple(unit.item for unit in record.units if unit.item is not None and unit.n in said)


def renewed(writer: Writer, scope: ScopeV1, given: ConsentV1,
            heads: Mapping[str, str]) -> ConsentV1:
    """``given`` with the new heads its own forgets wrote for some of its memories, signed
    again. The record still has to allow the same changes (`verify`); no item, part, wording
    or byte is added.

    Raises:
        ConsentRefused: The list is not its record's, or the record ended.
    """
    verify(writer, scope, given)
    draft = given.model_copy(update={"items": tuple(
        item.model_copy(update={"revision_id": heads[item.memory_id]})
        if item.memory_id in heads else item for item in given.items)})
    return draft.model_copy(update={"digest": _digest(writer, draft)})


def _change(item: ItemRef) -> tuple[str, str, str | None]:
    return item.memory_id, item.part, item.after_digest


def verify(writer: Writer, scope: ScopeV1, given: ConsentV1) -> None:
    """What the admission calls: the record ``given`` names allows exactly this list now.

    It reads the record, never the rows of the memories: an earlier forget of the same list
    may have taken some of them.

    Raises:
        ConsentRefused: The list was not made from its record, or the record ended.
    """
    prefix = request_key(scope.scope_id, "")
    with writer.write_scope():
        found = load(writer, scope, given.request.removeprefix(prefix)) if (
            given.request.startswith(prefix)) else None
        if found is None or not found.live or _digest(writer, given) != given.digest or (
                given.admin_kind != found.admin_kind):
            raise ConsentRefused("The list is not its request's")
        listed = {_change(item) for item in given.items}
        sources = [*found.sources, *own_words(writer, found), *earlier_words(
            writer, scope, found, frozenset(item.memory_id for item in given.items))]
        named: set[tuple[str, str, str | None]] = set()
        for number in dict.fromkeys(unit.n for unit in found.units):
            rows = found.of(number)
            changes = {_change(unit.item) for unit in rows if unit.item is not None}
            if not changes <= listed or not all(
                    span in given.sources for unit in rows for span in unit.sources):
                continue
            try:
                origin, _ = allowed(found, [number])
            except ConsentRefused:
                continue
            if origin == given.origin:
                named |= changes
                sources += [span for unit in rows for span in unit.sources]
        if named != listed:
            raise ConsentRefused("The list is not what was agreed on")
        if not all(span in sources for span in given.sources):
            raise ConsentRefused("The list withholds words nobody agreed on")


# An administration's list --------------------------------------------------------------------


def _heads(writer: Writer, scope: ScopeV1,
           memory_ids: Iterable[str]) -> Iterator[tuple[_Row, _Row]]:
    for memory_id in dict.fromkeys(memory_ids):
        item = writer.get_row("item", memory_id)
        if item is None or (item["scope_kind"], item["scope_id"]) != (
                scope.scope_kind, scope.scope_id):
            continue
        head = writer.get_row("revision", item["current_revision_id"])
        if head is not None:
            yield item, head


def _versions(writer: Writer, memory_id: str) -> Iterator[_Row]:
    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = reader.page(RevisionRows(memory_id=memory_id), after=after, limit=MAX_PAGE_SIZE)
        yield from page
        if len(page) < MAX_PAGE_SIZE:
            return
        after = str(page[-1]["object_id"])


class _Parts:
    """The parts of whole messages, read once per Add."""

    def __init__(self, writer: Writer, scope: ScopeV1) -> None:
        self._writer, self._scope = writer, scope
        self._adds: dict[tuple[str, str], list[_Row]] = {}

    def _of(self, session: str, add: str) -> list[_Row]:
        if (session, add) not in self._adds:
            self._adds[session, add] = list(_evidence(self._writer, EvidenceRows(
                scope_kind=self._scope.scope_kind, scope_id=self._scope.scope_id,
                session_id=session, request_id=add)))
        return self._adds[session, add]

    def around(self, quoted: Sequence[_Row]) -> list[_Row]:
        """Every part of every message one of ``quoted`` belongs to."""
        messages = dict.fromkeys((part["session_id"], part["request_id"], part["ordinal"])
                                 for part in quoted)
        return [part for session, add, ordinal in messages for part in self._of(session, add)
                if part["ordinal"] == ordinal]


def _evidence(writer: Writer, query: EvidenceRows) -> Iterator[_Row]:
    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
        yield from page
        if len(page) < MAX_PAGE_SIZE:
            return
        after = str(page[-1]["object_id"])


def _cited(writer: Writer, memory_id: str) -> Iterator[_Row]:
    """Every Evidence part any version of a memory cites."""
    for version in _versions(writer, memory_id):
        for evidence_id in version["evidence_ids"]:
            part = writer.get_row("evidence", evidence_id)
            if part is not None:
                yield part


def _user(writer: Writer, scope: ScopeV1, facts: AdminFacts, now: int) -> _Proof:
    """The user withdrew consent after this memory was learned: every such memory goes.

    The store's own order says so, never a clock: the Run that wrote one of its versions was
    admitted under an earlier consent epoch, or is so old that its row has gone. What the user
    tells after the withdrawal is admitted under the new epoch."""
    row = writer.get_control(f"consent_epoch:{scope.scope_id}")
    epoch = 0 if row is None else int(row["value"]["seq"])

    def before(version: _Row) -> bool:
        run = writer.get_row("run", version["origin_run_id"])
        return run is None or int(run["admitted_consent_epoch"] or 0) < epoch

    def proved(item: _Row, head: _Row) -> bool:
        return epoch > 0 and any(map(before, _versions(writer, item["object_id"])))

    return proved


def _conversation(writer: Writer, scope: ScopeV1, facts: AdminFacts, now: int) -> _Proof:
    """No readable group of its quotes lies wholly outside the conversation."""
    read = readability(TxnRows(writer, scope.scope_kind, scope.scope_id, 0, now, ""))

    def proved(item: _Row, head: _Row) -> bool:
        snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
        inside = [_in_conversation(writer, scope, span.evidence_id, facts.conversation)
                  for span in snapshot.quote_spans]
        return any(inside) and not any(
            not any(inside[i] for i in group) and read.p_group(snapshot.quote_spans, group)
            for group in snapshot.support_groups)

    return proved


def _since_asked(writer: Writer, scope: ScopeV1, facts: AdminFacts, *, at: str, seq: str,
                 ) -> Callable[[Sequence[_Row]], bool]:
    """Whether every one of some rows was written after the person asked for one of the named
    tombstones, or for the named request itself: ``at`` and ``seq`` name the rows' time and
    commit. A tombstone whose request is gone counts from its own time."""
    stones = [stone for stone in (writer.get_row("tombstone", key) for key in facts.tombstone_ids)
              if stone is not None and stone["scope_id"] == scope.scope_id]
    read = {run: record.said.received_seq for record in requests_of(writer, scope)
            for run in record.runs if record.origin == PERSON}

    def later(stone: _Row, row: _Row) -> bool:
        asked = read.get(stone["forget_run_id"])
        return int(row[at]) > int(stone["created_at"]) if asked is None else int(row[seq]) > asked

    named = None if facts.request is None else load(writer, scope, facts.request)
    own = 0 if named is None or named.origin != PERSON else named.said.received_seq

    return lambda rows: bool(rows) and (own > 0 and all(int(row[seq]) > own for row in rows)
                                        or any(all(later(stone, row) for row in rows)
                                               for stone in stones))


def _told_again(writer: Writer, scope: ScopeV1, facts: AdminFacts,
                ) -> Callable[[Sequence[_Row]], bool]:
    """Whether every one of some Evidence parts was received after the person asked."""
    return _since_asked(writer, scope, facts, at="ingested_at", seq="ingested_commit_seq")


def _enforce(writer: Writer, scope: ScopeV1, facts: AdminFacts, now: int) -> _Proof:
    """It restates a forgotten fact after the person asked to forget it, and cannot have been
    there when they asked: every part any of its versions cites was received later, or it was
    first written later, from nothing but the named Adds (one that was still being read)."""
    again = _told_again(writer, scope, facts)
    written = _since_asked(writer, scope, facts, at="recorded_at", seq="commit_seq")
    adds = frozenset(facts.adds)

    def proved(item: _Row, head: _Row) -> bool:
        cited = list(_cited(writer, item["object_id"]))
        return again(cited) or bool(cited) and written(
            [version for version in _versions(writer, item["object_id"])
             if version["version"] == 1]) and all(
                (part["session_id"], part["request_id"]) in adds for part in cited)

    return proved


def _taken_back(writer: Writer, scope: ScopeV1, facts: AdminFacts, item: _Row,
                head: _Row) -> UnitV1 | None:
    """A memory that stood before the person asked, and that an Add received later changed into
    telling the fact again: it says once more what it said before that Add. Its last wording
    drawn only from what was received before the request is the one; the later Adds' quotes go.

    None when every wording rests on something later, or the memory was not changed since.
    """
    again = _told_again(writer, scope, facts)

    def later(version: _Row) -> list[QuoteSpanV1]:
        return [span for span in MemorySnapshotV2.model_validate(version["snapshot"]).quote_spans
                if (part := writer.get_row("evidence", span.evidence_id)) is not None
                and again([part])]

    new = later(head)
    before = [version for version in _versions(writer, item["object_id"])
              if version["version"] < head["version"] and not later(version)]
    if not new or not before:
        return None
    stood = MemorySnapshotV2.model_validate(
        max(before, key=lambda version: version["version"])["snapshot"])
    if stood.erased or not stood.statement or (
            statement_digest(stood.statement) == head["snapshot"]["statement_digest"]):
        return None
    return UnitV1(
        n=1, change="reword", now=None, after=stood.statement,
        item=ItemRef(memory_id=item["object_id"], revision_id=item["current_revision_id"],
                     part="reword", after_digest=statement_digest(stood.statement)),
        statement_digest=head["snapshot"]["statement_digest"], sources=tuple(new))


def _replay(writer: Writer, scope: ScopeV1, facts: AdminFacts, now: int) -> _Proof:
    """A rebuild repeats an old forget: its tombstone stands here, and the memory says the
    forgotten statement or is drawn only from Adds the old store took before that forget."""
    digests = {stone["statement_digest"] for stone in (
        writer.get_row("tombstone", key) for key in facts.tombstone_ids)
        if stone is not None and stone["scope_id"] == scope.scope_id}
    adds = frozenset(facts.adds)

    def proved(item: _Row, head: _Row) -> bool:
        if not digests and not facts.seeded:
            return False
        cited = list(_cited(writer, item["object_id"]))
        return item["statement_digest"] in digests or bool(cited) and all(
            (part["session_id"], part["request_id"]) in adds for part in cited)

    return proved


def _value(writer: Writer, scope: ScopeV1, facts: AdminFacts, now: int) -> _Proof:
    """One of its versions, also an earlier one, quotes a place that holds the kept value, or
    the store's own check of marked values (``core.forgotten_values``) finds one in it."""
    port = writer.forgotten_values
    parts = _Parts(writer, scope)

    def holds(version: _Row) -> bool:
        snapshot = MemorySnapshotV2.model_validate(version["snapshot"])
        if port is None or not port.active(scope.scope_id) or not snapshot.statement:
            return False
        quotes = [(part, span.byte_start, span.byte_end) for span in snapshot.quote_spans
                  if (part := writer.get_row("evidence", span.evidence_id)) is not None
                  and part["state"] == _ACTIVE]
        return port.fact(scope.scope_id, [
            snapshot.statement, *snapshot.keywords, *(entry.name for entry in snapshot.naming)],
            quotes, parts.around([part for part, _, _ in quotes]))[0]

    def proved(item: _Row, head: _Row) -> bool:
        return holds(head) or any(
            span.evidence_id == place.evidence_id and span.byte_start < place.byte_end
            and place.byte_start < span.byte_end
            for version in _versions(writer, item["object_id"])
            for span in MemorySnapshotV2.model_validate(version["snapshot"]).quote_spans
            for place in facts.spans)

    return proved


_PROOFS: Final[Mapping[AdminKind, Callable[[Writer, ScopeV1, AdminFacts, int], _Proof]]] = {
    "user": _user, "conversation": _conversation, "enforce": _enforce, "replay": _replay,
    "value": _value}


def _in_conversation(writer: Writer, scope: ScopeV1, evidence_id: str,
                     conversation: str | None) -> bool:
    from quotemem.core.forget_state import CONVERSATION_PURPOSE

    part = writer.get_row("evidence", evidence_id)
    return part is not None and conversation is not None and str(writer.bind_content(
        CONVERSATION_PURPOSE, [scope.scope_id, part["session_id"]])) == conversation


def _asking(writer: Writer, scope: ScopeV1, facts: AdminFacts) -> tuple[QuoteSpanV1, ...]:
    """The stored words of the persons' requests whose own forgets made the named tombstones."""
    runs = {stone["forget_run_id"] for stone in (
        writer.get_row("tombstone", key) for key in facts.tombstone_ids)
        if stone is not None and stone["scope_id"] == scope.scope_id}
    return tuple(span for record in requests_of(writer, scope)
                 if record.origin == PERSON and not runs.isdisjoint(record.runs)
                 for span in own_words(writer, record))


def _places(writer: Writer, scope: ScopeV1, kind: AdminKind,
            facts: AdminFacts) -> tuple[QuoteSpanV1, ...]:
    """The named ranges that lie in the scope's own Evidence: in the conversation named, or in
    the Adds an enforcement or a replay is bound to. An enforcement's were told again since the
    person asked, or they are the person's own words of the request whose forget made a named
    tombstone: a turn nobody read before it was stored is older than its own request."""
    kept: list[QuoteSpanV1] = []
    again = _told_again(writer, scope, facts)
    asking = _asking(writer, scope, facts) if kind == _ENFORCE else ()
    for span in facts.spans:
        part = writer.get_row("evidence", span.evidence_id)
        if (part is None or (part["scope_kind"], part["scope_id"]) != (
                scope.scope_kind, scope.scope_id)
                or not part["byte_start"] <= span.byte_start < span.byte_end <= part["byte_end"]):
            continue
        if kind == _CONVERSATION and not _in_conversation(
                writer, scope, span.evidence_id, facts.conversation):
            continue
        if kind in _BOUND and (part["session_id"], part["request_id"]) not in facts.adds:
            continue
        if kind == _ENFORCE and not again([part]) and not any(
                own.evidence_id == span.evidence_id and own.byte_start <= span.byte_start
                and span.byte_end <= own.byte_end for own in asking):
            continue
        kept.append(span)
    return tuple(kept)


def admin_consent(writer: Writer, scope: ScopeV1, kind: AdminKind, facts: AdminFacts, *,
                  now: int | None = None) -> ConsentV1:
    """The list of the store's own administration: of the named candidates, those that rows
    prove for ``kind``. It is stored as a record of its own, so every list has one.

    Raises:
        ConsentRefused: Rows prove nothing of what was named.
    """
    now = _at(now)
    with writer.write_scope():
        proved = _PROOFS[kind](writer, scope, facts, now)
        units = tuple(
            UnitV1(n=1, item=ItemRef(memory_id=item["object_id"],
                                     revision_id=item["current_revision_id"], part=WHOLE),
                   statement_digest=head["snapshot"]["statement_digest"],
                   sources=tuple(MemorySnapshotV2.model_validate(head["snapshot"]).quote_spans))
            for item, head in _heads(writer, scope, facts.memory_ids) if proved(item, head))
        if kind == "enforce":
            whole = {unit.row for unit in units}
            units += tuple(
                unit for item, head in _heads(writer, scope, facts.memory_ids)
                if item["object_id"] not in whole
                and (unit := _taken_back(writer, scope, facts, item, head)) is not None)
        sources = _places(writer, scope, kind, facts)
        if not units and not sources:
            raise ConsentRefused("No row of the store proves what was named")
        key = str(writer.bind_content("forget-request-admin", [
            scope.scope_id, kind, now, [unit.model_dump(mode="json", include={"item"})
                                        for unit in units],
            [span.model_dump(mode="json") for span in sources]]))
        before = load(writer, scope, key)
        record = before if before is not None and before.live else _put(
            writer, ForgetRequestV1(
                id=key, scope_id=scope.scope_id, principal_id=_STORE, session=key,
                origin=ADMIN, admin_kind=kind, words=None, sources=sources,
                units=tuple(_sealed_unit(writer, scope.scope_id, key, unit) for unit in units),
                said=SaidV1(route=ADMIN, role=ADMIN, received_seq=0), state=JUDGED,
                created_at=now, updated_at=now, expires_at=now + READ_TTL_MS), now)
        return _list(writer, record, ADMIN, record.units)


# Ends ----------------------------------------------------------------------------------------


def admitted(writer: Writer, scope: ScopeV1, given: ConsentV1, run_id: str, *,
             now: int | None = None) -> RowWrite:
    """The row that ties the Run of a forget to the request it is for, for the admission that
    creates the Run. The tombstones name the Run, so `admin_consent` finds when it was asked."""
    now = _at(now)
    found = _live(writer, scope, given.request.removeprefix(request_key(scope.scope_id, "")))
    return _row(writer, request_key(scope.scope_id, found.id), _checked(
        found, now, runs=tuple(dict.fromkeys((*found.runs, run_id)))), now)


def carried(writer: Writer, scope: ScopeV1, given: ConsentV1, changed: ForgetChangedV1, *,
            now: int) -> tuple[RowWrite, ...]:
    """The row that adds what a finished forget changed to its request's record, for the
    transaction that releases the forget; none when the record is gone."""
    found = load(writer, scope, given.request.removeprefix(request_key(scope.scope_id, "")))
    if found is None:
        return ()
    return (_row(writer, request_key(scope.scope_id, found.id), found.model_copy(update={
        "changed": changed if found.changed is None else found.changed.joined(changed),
        "updated_at": now}), now),)


def finish(txn: TxnRows, record_id: str, state: RecordState, taken: Sequence[int],
           receipt: str | None) -> RowWrite:
    """The row that says what was carried out, for the commit that carries it out.

    ``open`` keeps the record for what was not clear and became its question. Every other
    state ends it: in that same commit its words, texts, units, votes and ranges go.
    """
    writer = txn.writer
    scope = ScopeV1(scope_kind=txn.scope_kind, scope_id=txn.scope_id)
    found = _live(writer, scope, record_id)
    return _row(writer, request_key(txn.scope_id, found.id),
                _finished(found, state, taken, receipt, txn.now), txn.now)


def _finished(found: ForgetRequestV1, state: RecordState, taken: Sequence[int],
              receipt: str | None, now: int) -> ForgetRequestV1:
    if state == OPEN:
        return _checked(found, now, taken=tuple(dict.fromkeys((*found.taken, *taken))),
                        forgotten=found.forgotten + counted(found, taken),
                        receipt=receipt or found.receipt)
    return ended(found, state, now=now, taken=taken, receipt=receipt)


def end(writer: Writer, scope: ScopeV1, record_id: str, state: RecordState,
        taken: Sequence[int] = (), receipt: str | None = None, *, now: int | None = None) -> None:
    """`finish` in a commit of its own, for a request no forget was committed for, or one whose
    forgets were committed one by one. Ending it twice changes nothing."""
    now = _at(now)
    with writer.write_scope():
        found = load(writer, scope, record_id)
        if found is not None and found.live:
            _put(writer, _finished(found, state, taken, receipt, now), now)


def expire_requests(writer: Writer, scope: ScopeV1, *, now: int | None = None,
                    starting: bool = False) -> int:
    """End what nobody answered or carried out in time, and delete what no resend can ask for
    any more. How many records were ended or deleted.

    The store's own administration waits for nobody: its forget ends its list, however long it
    runs. Only a ``starting`` service, where none can run, ends one a stop left behind."""
    now = _at(now)
    changed = 0
    with writer.write_scope():
        gone: list[str] = []
        for record in requests_of(writer, scope):
            if record.expires_at is None or now < record.expires_at or (
                    record.live and record.origin == ADMIN and not starting):
                continue
            changed += 1
            if record.live:
                _put(writer, ended(record, EXPIRED, now=now), now)
                continue
            gone.append(request_key(scope.scope_id, record.id))
            pointer = open_key(scope.scope_id, record.session)
            row = writer.get_control(pointer)
            if row is not None and row["value"]["request"] == record.id:
                gone.append(pointer)
        if gone:
            writer.delete_controls(gone)
    return changed


def expire_all(writer: Writer, *, now: int | None = None, starting: bool = False) -> int:
    """`expire_requests` for every scope that has a request past its time: the periodic sweep, so
    words never wait for the person's next request to go."""
    now = _at(now)
    scopes: dict[str, None] = {}
    after: str | None = None
    while True:
        page = writer.indexed_reader().forget_requests(after=after, limit=MAX_PAGE_SIZE)
        scopes.update((str(row["value"]["scope_id"]), None) for row in page
                      if now >= int(row["value"].get("expires_at") or now + 1))
        if len(page) < MAX_PAGE_SIZE:
            break
        after = str(page[-1]["key"])
    return sum(expire_requests(writer, ScopeV1(scope_kind="user", scope_id=scope), now=now,
                               starting=starting) for scope in scopes)


def new_question(writer: Writer, record: ForgetRequestV1, turn: str,
                 shown: Sequence[Sequence[int]], *, waits_in_chat: bool, preview: bool = False,
                 now: int | None = None) -> QuestionV1:
    """A question of ``record`` with its handle and its end."""
    now = _at(now)
    return QuestionV1(
        ref=question_ref(writer, record.id, turn, now), turn=turn,
        shown=tuple(tuple(line) for line in shown), asked_at=now,
        expires_at=now + QUESTION_TTL_MS, waits_in_chat=waits_in_chat, preview=preview)


def statement_units(rows: Iterable[tuple[int, str, str, str]]) -> tuple[UnitV1, ...]:
    """Whole-memory units of (number, memory id, revision id, statement)."""
    return tuple(UnitV1(n=n, item=ItemRef(
        memory_id=memory_id, revision_id=revision_id, part=WHOLE),
                        now=statement, statement_digest=statement_digest(statement))
                 for n, memory_id, revision_id, statement in rows)


class ForgetRequests:
    """These functions for one Writer at one clock (``forget.seams.Records``)."""

    def __init__(self, writer: Writer, clock: Callable[[], int]) -> None:
        self._writer, self._clock = writer, clock

    def open_request(self, scope: ScopeV1, said: SaidV1, words: str, parse: ParsedRequest, *,
                     principal: str, session: str, turn: str) -> str:
        return open_request(self._writer, scope, said, words, parse, principal=principal,
                            session=session, turn=turn, now=self._clock())

    def load(self, scope: ScopeV1, record_id: str) -> ForgetRequestV1 | None:
        """The record with its texts readable (`opened`)."""
        found = load(self._writer, scope, record_id)
        return None if found is None else opened(self._writer, found)

    def open_question(self, scope: ScopeV1, session: str, *, chat: bool,
                      turn: str | None = None) -> ForgetRequestV1 | None:
        return open_question(self._writer, scope, session, chat=chat, turn=turn,
                             now=self._clock())

    def link(self, scope: ScopeV1, turn: str, evidence: tuple[str, str, int]) -> None:
        link(self._writer, scope, turn, evidence, now=self._clock())

    def link_turns(self, scope: ScopeV1, turns: Mapping[str, tuple[str, str, int]],
                   ) -> tuple[tuple[ForgetRequestV1, tuple[QuoteSpanV1, ...]], ...]:
        return tuple((record, own_words(self._writer, record)) for record in link_turns(
            self._writer, scope, turns, now=self._clock()))

    def close_units(self, scope: ScopeV1, record_id: str, units: Sequence[UnitV1],
                    mentions: Sequence[ItemRef], unread: int = 0,
                    unseen: Sequence[QuoteSpanV1] = ()) -> None:
        close_units(self._writer, scope, record_id, units, mentions, unread, unseen,
                    now=self._clock())

    def record_votes(self, scope: ScopeV1, record_id: str,
                     votes: Mapping[tuple[int, str], Sequence[EffectAnswer]], *,
                     unread_told: bool = False) -> None:
        record_votes(self._writer, scope, record_id, votes, unread_told=unread_told,
                     now=self._clock())

    def ask_told(self, scope: ScopeV1, record_id: str) -> None:
        ask_told(self._writer, scope, record_id, now=self._clock())

    def ask(self, scope: ScopeV1, record_id: str, question: QuestionV1) -> None:
        ask(self._writer, scope, record_id, question, now=self._clock())

    def reshow(self, scope: ScopeV1, record_id: str, units: Sequence[UnitV1],
               question: QuestionV1) -> None:
        reshow(self._writer, scope, record_id, units, question, now=self._clock())

    def answer(self, scope: ScopeV1, record_id: str, turn: str,
               text: str) -> tuple[int, ...] | None:
        return answer(self._writer, scope, record_id, turn, text, now=self._clock())

    def place_answer(self, scope: ScopeV1, record_id: str,
                     evidence: tuple[str, str, int] | None,
                     ranges: Sequence[tuple[int, int]]) -> None:
        place_answer(self._writer, scope, record_id, evidence, ranges, now=self._clock())

    def keep_reply(self, scope: ScopeV1, record_id: str, reply: Literal["forgotten", "partly"],
                   left: Sequence[LeftV1], *, sentences: int) -> None:
        keep_reply(self._writer, scope, record_id, reply, left, sentences=sentences,
                   now=self._clock())

    def confirm(self, scope: ScopeV1, record_id: str, turn: str, *,
                until: int | None = None) -> tuple[int, ...]:
        return confirm(self._writer, scope, record_id, turn, until=until, now=self._clock())

    def consent(self, scope: ScopeV1, record_id: str, numbers: Sequence[int]) -> ConsentV1:
        return consent(self._writer, scope, record_id, numbers, now=self._clock())

    def admin_consent(self, scope: ScopeV1, kind: AdminKind, facts: AdminFacts) -> ConsentV1:
        return admin_consent(self._writer, scope, kind, facts, now=self._clock())

    def end(self, scope: ScopeV1, record_id: str, state: RecordState, taken: Sequence[int],
            receipt: str | None) -> None:
        end(self._writer, scope, record_id, state, taken, receipt, now=self._clock())
