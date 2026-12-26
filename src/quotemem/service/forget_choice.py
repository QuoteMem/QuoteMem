"""Show the numbered lines of a stored request and resolve a displayed reference.

Only the planner makes a question. A read of the question never finds new candidates, changes
their order or extends their lifetime. The plugin reads a pick first and then prepares it.
The console and MCP prepare it directly. Only a confirmation may carry out that preview.
Chat answers go through `forget_answers.answer_turn`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Literal, NamedTuple, cast

from quotemem.api.memory_forget import (
    PART_IS_DONE,
    ChoiceTake,
    ForgetChoiceV1,
    ForgetReadRequestV1,
    ForgetReadSentenceV1,
    MemoryForgetReadRequestV1,
    MemoryForgetReadResponseV1,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetAccountV1, ForgetRemainV1
from quotemem.core.forget_choice import parse_choice
from quotemem.core.forget_left import has_separate_clause, states_fact
from quotemem.core.forget_match import clauses
from quotemem.core.forget_wish import part_question
from quotemem.core.identity import ContentBindingDigest, forget_turn_binding
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.recall_agent import request_sentences
from quotemem.core.statement import token_contained, token_seq
from quotemem.forget.account import NOTHING, Account, asking
from quotemem.forget.request_record import DONE, EXPIRED, KEPT, MAX_LINES, LeftOpen
from quotemem.forget_kernel.api import Surface
from quotemem.service.forget_answers import chat_turn, next_turn
from quotemem.service.forget_core import At, asked_words
from quotemem.service.forget_hooks import AddReadSource, AskedWords
from quotemem.service.forget_lines import question_lines
from quotemem.service.forget_rows import StoreRows
from quotemem.service.forget_sequence import WriterStore
from quotemem.store.add_outcome import read_completed_add
from quotemem.store.forget_request import requests_of, turn_key

if TYPE_CHECKING:
    from quotemem.core.query import ScopeV1
    from quotemem.core.technical_types import ContentDigest
    from quotemem.forget.request_record import ForgetRequestV1
    from quotemem.ingestion.boundary import AddRequestV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_statement import StatementForget, StatementPlanReplay
    from quotemem.store.forget_request import ForgetRequests
    from quotemem.store.writer import Writer


def _nothing(account: Account | None = None) -> MemoryForgetStatementPreparedV1:
    """No line waits for a confirmation. Without an ``account`` no question was open."""
    return MemoryForgetStatementPreparedV1(
        status="nothing_matched", confirmation=None, expires_at=None, candidates=[],
        decision=None, account=(account or Account(NOTHING, EXPIRED)).public)


def _no_request(pick: Literal["none", "expired"]) -> MemoryForgetReadResponseV1:
    return MemoryForgetReadResponseV1(status="no", requests=[], pick=pick)


def _own(alone: Callable[[], MemoryForgetReadResponseV1],
         pick: Literal["other"] | None = None) -> MemoryForgetReadResponseV1:
    """The own reading of a message no question waits for any more; ``pick`` where the message
    ended the question. That the question is over is also told while no model answers about the
    message, or forgets of the user keep crossing its read."""
    try:
        own = alone()
    except QuoteMemError as error:
        if error.code not in ("provider_unavailable", "delivery_busy"):
            raise
        own = MemoryForgetReadResponseV1(status="unread", requests=[])
    return own.model_copy(update={"pick": pick})


def project(record: ForgetRequestV1, rows: StoreRows, scope: ScopeV1) -> list[ForgetChoiceV1]:
    """Project every stored number or none. Never renumber the survivors of a stale question."""
    question = record.question
    if question is None or question.preview or not record.live or not any(question.shown):
        return []
    lines = question_lines(record.units, question, rows, scope)
    return [ForgetChoiceV1(
        n=line.n, memory_id=line.memory_id, takes=ChoiceTake(line.takes), statement=line.text,
        subject_id=line.subject_id) for line in lines] if all(
            line.stands for line in lines) else []


class Asked(NamedTuple):
    """One question as every reply carries it."""

    ref: ContentBindingDigest
    choices: list[ForgetChoiceV1]
    account: ForgetAccountV1
    """What may be meant too and no line takes, each with why."""

    def prepared(self, key: ContentBindingDigest | None) -> MemoryForgetStatementPreparedV1:
        return MemoryForgetStatementPreparedV1(
            status="choose", choices=self.choices, choose_ref=self.ref, request_key=key,
            confirmation=None, expires_at=None, candidates=[], decision=None,
            account=self.account)

    @property
    def read(self) -> MemoryForgetReadResponseV1:
        return MemoryForgetReadResponseV1(
            status="choose", choices=self.choices, choose_ref=self.ref, requests=[],
            account=self.account)

    @property
    def report(self) -> dict[str, object]:
        """Its fields of one of an Add's reports."""
        return {"status": "choose", "choose_ref": self.ref,
                "choices": [line.model_dump(mode="json") for line in self.choices],
                "account": self.account.model_dump(mode="json")}


def asked(record: ForgetRequestV1, rows: StoreRows, scope: ScopeV1) -> Asked | None:
    """The question of a stored record; None once a line of it no longer stands."""
    choices = project(record, rows, scope)
    if not choices or record.question is None:
        return None
    return Asked(ContentBindingDigest(record.question.ref), choices, asking(record).public)


type ReadAnswer = Callable[[ScopeV1, str, str, str, At], tuple[int, ...] | None]
"""(scope, record id, turn, text, where) -> what the turn takes (``ForgetCore.read_answer``)."""


def _answer_fragment(text: str) -> bool:
    """A reply with no statement of its own can only select a line or leave it in doubt."""
    return len(request_sentences(text)) == 1 and not states_fact(text) and not has_separate_clause(
        text)


class ForgetChoices:
    """Read the question of this grant in this conversation. Keep no list in memory."""

    def __init__(self, writer: Writer, records: ForgetRequests, *, now: Callable[[], int],
                 authorize: Callable[[str], tuple[ScopeV1, PrincipalGrant]],
                 statements: Callable[[], StatementForget], answer: ReadAnswer) -> None:
        self.writer = writer
        self.records = records
        self.answer = answer
        self.now = now
        self.rows = StoreRows(writer, now)
        self.authorize = authorize
        self.statements = statements

    def _find(
        self, scope: ScopeV1, grant: PrincipalGrant, session: str, route: str, *,
        ref: str | None = None, turn: str | None = None,
    ) -> ForgetRequestV1 | None:
        found = self.records.open_question(scope, session, chat=route == "chat", turn=turn)
        if found is None or found.principal_id != grant.principal_id:
            return None
        if not (found.said.route == route or (
                route == "direct" and found.said.route in ("console", "mcp"))):
            return None
        record = self.records.load(scope, found.id)
        if record is None or not record.live:
            return None
        question = record.question
        if question is None or question.preview or (ref is not None and question.ref != ref):
            return None
        if self.now() >= question.expires_at or (route == "chat" and not question.waits_in_chat):
            return None
        if not record.waits(self.now()) and (not record.answer or turn is None or (
                record.answer.turn != turn_key(self.writer, scope, turn))):
            return None
        return record

    def offer(self, user: str, session: str, route: str, turn: str, *,
              start: int | None = None) -> Asked | None:
        """Show only the question the planner asked for this request of this turn."""
        scope, grant = self.authorize(user)
        record = self._find(scope, grant, session, route)
        if record is None or record.question is None or (
                record.turn != turn_key(self.writer, scope, turn)):
            return None
        if start is not None and not any(left == start for left, _ in record.asked):
            return None
        return asked(record, self.rows, scope)

    def _over(self, scope: ScopeV1, grant: PrincipalGrant, ref: str, turn: str, text: str,
              alone: Callable[[], MemoryForgetReadResponseV1]) -> MemoryForgetReadResponseV1:
        """What a list that no longer waits says to a message. The turn that ended it and took
        nothing hears the same again. Any other was meant for it only when it is wholly a pick."""
        key = turn_key(self.writer, scope, turn)
        ended = next((row.answer for row in requests_of(self.writer, scope) if (
            row.question is not None and row.question.ref == ref and row.state in (DONE, KEPT)
            and row.principal_id == grant.principal_id and row.answer is not None
            and row.answer.turn == key and not row.answer.numbers)), None)
        if ended is not None:
            return _own(alone, "other") if ended.other else _no_request("none")
        return _own(alone) if parse_choice(text, MAX_LINES) is None else _no_request("expired")

    def read(self, request: MemoryForgetReadRequestV1, ref: ContentDigest,
             alone: Callable[[], MemoryForgetReadResponseV1]) -> MemoryForgetReadResponseV1:
        """Read a delayed notice, or bind the user's reply before issuing its prepare key.

        Args:
            ref: The question the message came after.
            alone: The reading of the message as one of its own, for one that is no reply.
        """
        scope, grant = self.authorize(request.user_id)
        session = request.client_session_id
        # The turn is stored later, under this binding: the answer finds its message by it.
        turn = forget_turn_binding(
            self.writer.bind_content, scope.scope_id, session, request.turn_key, request.text)
        record = self._find(scope, grant, session, "plugin", ref=ref, turn=turn)
        if record is None:
            return self._over(scope, grant, ref, turn, request.text, alone)
        if request.text:
            numbers = self.answer(
                scope, record.id, turn, request.text, At(session, turn, person=True))
            record = self.records.load(scope, record.id)
            if record is None or record.answer is None or record.answer.turn != turn_key(
                    self.writer, scope, turn):
                return self._over(scope, grant, ref, turn, request.text, alone)
            if numbers is None:
                return _own(alone, "other")
            if not record.answer.other or _answer_fragment(request.text):
                WriterStore(self.writer, self.now).mark_answer(scope.scope_id, turn)
            if numbers:
                return MemoryForgetReadResponseV1(status="yes", requests=[ForgetReadRequestV1(
                    statement=request.text, request_key=ContentBindingDigest(turn),
                    choose_ref=ref, kind=None,
                    sentence=ForgetReadSentenceV1(start=0, end=len(request.text.encode("utf-8"))),
                    refers_back=True, keeps_rest=False)])
            if not record.answer.again:
                return _no_request("none")
        found = asked(record, self.rows, scope)
        if found is not None:
            return found.read
        return _no_request("expired") if request.text else alone()

    def prepare(self, request: MemoryForgetStatementPrepareRequestV1,
                ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        """Resolve the exact issued reply or a direct pick. Never search on stale text."""
        scope, grant = self.authorize(request.user_id)
        ref, key = request.choose_ref, request.request_key
        if ref is None:
            raise QuoteMemError("invalid_request", "A numbered answer needs a question")
        session = request.client_session_id
        turn = key or self.writer.bind_content("forget-choice-direct", [
            grant.principal_id, scope.scope_id, session, request.request_id, ref])
        record = self._find(
            scope, grant, session, "plugin" if key else "direct", ref=ref, turn=turn)
        if record is None:
            return _nothing()
        if key is not None:
            if record.answer is None or record.answer.turn != turn_key(
                    self.writer, scope, key) or not record.answer.numbers:
                return _nothing()
            if record.answer.words != request.statement:
                raise QuoteMemError("operation_conflict", "The answer changed after its read")
        elif not self.answer(scope, record.id, turn, request.statement,
                             At(session, turn, person=True)):
            current = self.records.load(scope, record.id)
            # It does not say for sure which lines: the same ones still wait.
            again = None if current is None else asked(current, self.rows, scope)
            return again.prepared(key) if again is not None else _nothing(
                None if current is None else Account.of(current))
        return self.statements().prepare_picked(scope, grant, request, record.id)

    def stored_add(self, scope: ScopeV1, request: AddRequestV1) -> tuple[str, int]:
        """The id the Add's messages are stored under (its own, or a re-admission's), and when
        the store took it: a resend after a restart finds the same time."""
        with self.writer.mutex:
            for admitted in admitted_request_ids(request.request_id):
                found = read_completed_add(self.writer, scope, request.session_id, admitted)
                if found is not None:
                    run = self.writer.get_row("run", found.completed_by_run_id)
                    return admitted, self.now() if run is None else run["created_at"]
        return request.request_id, self.now()

    def _detail(self, scope: ScopeV1, record: ForgetRequestV1, reply: str) -> bool:
        """An exact detail given in reply to a clarification asserts no new fact.

        Only the current revision behind the question can supply the person's
        words. A new statement that includes the detail still goes through Add.
        """
        question = record.question
        if not question or question.shown or not question.protected:
            return False
        words = reply.strip().rstrip(".\u3002").strip()
        if not words or states_fact(words) or has_separate_clause(words):
            return False
        store = WriterStore(self.writer, self.now)
        if not store.is_answer(scope.scope_id, question.ref):
            return False
        heads = self.rows.heads(scope, question.protected)
        for unit in record.units:
            if not unit.item or unit.row not in question.protected:
                continue
            row = heads.get(unit.row)
            if not row or not row.readable or row.revision_id != unit.item.revision_id:
                continue
            for text in row.quote_texts:
                for start, end in request_sentences(text):
                    for part in clauses(text[start:end], min_terms=0):
                        before, found, _ = part.partition(words)
                        if found and token_seq(before) and token_contained(words, part):
                            return True
        return False

    def _choice(self, request: AddRequestV1, *, read: bool = False,
                ) -> tuple[ScopeV1, int, str | None] | None:
        scope, grant = self.authorize(request.user_id)
        _, received = self.stored_add(scope, request)
        said = next_turn(request, received)
        if said is None:
            return None
        ordinal, message = said
        turn = chat_turn(request.request_id, ordinal)
        record = self._find(scope, grant, request.session_id, "chat", turn=turn)
        if not record or not record.question:
            return None
        text = message.content
        if parse_choice(text, len(record.question.shown)) is None:
            if received < record.question.asked_at:
                return None
            if record.question.shown:
                # Read a fragment against the open question before extraction. The chat
                # executor uses the same stored pick, including an inconclusive one.
                if not read or not _answer_fragment(text):
                    return None
                at = At(request.session_id, turn, person=True,
                        evidence=(request.session_id, request.request_id, ordinal))
                if self.answer(scope, record.id, turn, text, at) is None:
                    return None
            elif not self._detail(scope, record, text):
                return None
        return scope, ordinal, None if record.question.shown else record.question.ref

    def answers(self, request: AddRequestV1) -> bool:
        """Whether this Add only answers a question. Admission may read this without taking it."""
        return self._choice(request) is not None

    def note_answer(self, request: AddRequestV1) -> None:
        """Say that a stored message only answers a question, before its Add is extracted."""
        choice = self._choice(request, read=True)
        if choice is None:
            return
        scope, ordinal, detail = choice
        store = WriterStore(self.writer, self.now)
        source = AddReadSource(None, request.session_id, request.request_id, ordinal, lambda: None)
        if detail:
            turn = chat_turn(request.request_id, ordinal)
            store.mark_answer(scope.scope_id, store.bind_content("forget-detail-reply",
                                                                 [detail, turn]))
        store.mark_answer(scope.scope_id, source.record(store.bind_content))

    def report(self, request: AddRequestV1, *,
               swept: bool = False) -> tuple[list[dict[str, object]], bool]:
        """A stored answer's receipt and whether its message contained only a pick. With
        ``swept`` the values it asked for were taken since (`Account.swept`)."""
        scope, grant = self.authorize(request.user_id)
        said = next_turn(request, self.stored_add(scope, request)[1])
        if said is None:
            return [], False
        ordinal, message = said
        turn = turn_key(self.writer, scope, chat_turn(request.request_id, ordinal))
        session = self.writer.bind_content(
            "forget-request-session", [scope.scope_id, request.session_id])
        records = requests_of(self.writer, scope)
        record = next((row for row in records
                       if row.session == session and row.answer and row.answer.turn == turn), None)
        if record is None:
            # Only this reply's clarification can supply a receipt on replay.
            store = WriterStore(self.writer, self.now)
            for row in records:
                if (row.session != session or row.principal_id != grant.principal_id
                        or row.said.route != "chat" or not row.question or row.question.shown
                        or not row.question.protected):
                    continue
                binding = store.bind_content("forget-detail-reply", [
                    row.question.ref, chat_turn(request.request_id, ordinal)])
                if store.is_answer(scope.scope_id, binding):
                    held = row.question.protected
                    return [{"request": message.content, "status": "incomplete",
                             "forgotten": 0, "withheld_spans": 0, "earlier": False, "bundled": 0,
                             "message": part_question(message.content, [], part_only=True,
                                                      answered=True),
                             "remains": [ForgetRemainV1(
                                 surface=Surface.MEMORY_HEAD.value, row_ref=mid, kind="protected",
                             ).model_dump(mode="json") for mid in held]}], True
            return [], False
        if (record.principal_id != grant.principal_id or record.said.route != "chat"
                or not record.answer or record.answer.turn != turn or not record.question):
            return [], False
        answer = record.answer
        if answer.again and record.live:
            current = self.records.load(scope, record.id)
            if current and current.waits(self.now()) and (
                    again := asked(current, self.rows, scope)):
                question: dict[str, object] = {
                    "request": message.content, "forgotten": 0, "withheld_spans": 0,
                    "earlier": False, "bundled": 0, **again.report}
                tied = any(unit.basis and unit.basis.tied for unit in current.units)
                return [_with_tie(question, tied=tied)], not answer.other
            # The lines can no longer be shown: the question is over, and the reply says so.
            self.records.end(scope, record.id, EXPIRED, record.taken, record.receipt)
            record = self.records.load(scope, record.id) or record
        if not answer.numbers and (record.live or any(row.turn == turn for row in records)):
            # Its readers have not answered yet, or it asks for something itself and is
            # answered by what that did.
            return [], False
        account = Account.of(record)
        if swept:
            account = account.swept(LeftOpen(), self.rows, scope, checking=account.checking)
        told = account.public.model_dump(mode="json")
        changed = account.changed
        receipt: dict[str, object] = {
            "request": message.content, "status": account.status(),
            "forgotten": len(changed.taken) if changed is not None else record.forgotten,
            "withheld_spans": account.sentences, "earlier": False, "bundled": 0, "account": told,
        }
        if account.left:
            receipt["remains"] = told["left"]
        return [_with_tie(receipt)], not answer.other

    def itself(self, request: AddRequestV1, asked: Sequence[AskedWords]) -> str | None:
        """The words of the request that is the answer this Add gave: the only one read where
        the answer tells what it took (``AnswerV1.asked``), and of one thing."""
        scope, _ = self.authorize(request.user_id)
        stored, _ = self.stored_add(scope, request)
        told = {answer.evidence[2]: answer.asked for record in requests_of(self.writer, scope)
                if (answer := record.answer) is not None and answer.numbers
                and answer.evidence is not None and answer.evidence[0] == request.session_id
                and answer.evidence[1] in (request.request_id, stored)}
        inside = [row for row in asked if row.at is not None and row.ordinal in told and all(
            any(low <= start and end <= high for low, high in told[row.ordinal])
            for start, end in row.at.places.asked)]
        return inside[0].words if len(inside) == 1 and inside[0].at is not None and (
            len(inside[0].at.places.named) < 2) else None

    def ask_chat(self, request: AddRequestV1, rows: list[dict[str, object]],
                 ) -> list[dict[str, object]]:
        """Put the stored question beside the other receipts, including for batch messages.

        A request stopped for a detail no line offers says in words what is needed: the reply
        is all the person reads.
        """
        said = [message.content for message in request.messages if message.may_ask]
        rows = [_with_tie(row if row.get("status") != "which_one" or row.get("message") else {
            **row, "message": part_question(
                said[0] if len(said) == 1 else str(row.get("request") or ""), [],
                part_only=True)}) for row in rows]
        if not rows or any(row.get("choose_ref") for row in rows):
            return rows
        scope, grant = self.authorize(request.user_id)
        found = self.records.open_question(scope, request.session_id, chat=False)
        if (found is None or found.principal_id != grant.principal_id or not found.question
                or found.question.preview or found.said.route != "chat"):
            return rows
        turns = {turn_key(self.writer, scope, chat_turn(request.request_id, i))
                 for i, message in enumerate(request.messages)
                 if message.may_ask and message.forget_turn_key is None}
        if found.turn not in turns:
            return rows
        record = self.records.load(scope, found.id)
        if not record or not record.waits(self.now()) or record.question != found.question:
            return rows
        if (found.question.protected and not found.question.shown and found.question.waits_in_chat
                and len(rows) == 1 and rows[0].get("status") == "which_one"):
            # Save the position of the clarification actually returned to the chat.
            WriterStore(self.writer, self.now).mark_answer(scope.scope_id, found.question.ref)
            return rows
        question = asked(record, self.rows, scope)
        if question is None:
            return rows
        words = asked_words(record)
        for index, row in enumerate(rows):
            if row.get("status") not in ("which_one", "nothing_matched", "not_done", "incomplete"):
                continue
            if len(rows) > 1 and not any(str(row.get("request")) in asked for asked in words):
                continue
            # The lines are the question: no sentence beside them asks for something else. One
            # says what the request has changed before it: "nothing" doesn't bring that back.
            rows[index] = _with_tie({
                **{key: value for key, value in row.items() if key != "message"},
                **({"message": PART_IS_DONE} if record.taken else {}),
                **question.report},
                tied=any(unit.basis and unit.basis.tied for unit in record.units))
            break
        return rows


def _with_tie(row: dict[str, object], *, tied: bool = False) -> dict[str, object]:
    """Explain the disputed portion without exposing the memory's text."""
    remains = cast(Sequence[Mapping[str, object]], row.get("remains") or ())
    if not tied and not any(item.get("kind") == "tied" for item in remains):
        return row
    notice = "The votes were tied. I kept the disputed details."
    if prior := row.get("message"):
        if str(prior).startswith(notice):
            return row
        notice = f"{notice} {prior}"
    return {**row, "message": notice}
