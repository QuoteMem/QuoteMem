"""Show the numbered lines of a stored request and resolve a displayed reference.

Only the planner makes a question. A read of the question never finds new candidates, changes
their order or extends their lifetime. The plugin reads a pick first and then prepares it.
The console and MCP prepare it directly. Only a confirmation may carry out that preview.
Chat answers go through `forget_answers.answer_turn`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence, Set
from types import MappingProxyType
from typing import TYPE_CHECKING, cast

from quotemem.api.memory_forget import (
    PART_IS_DONE,
    PART_WAITS,
    WORDS_WITHHELD,
    ChoiceTake,
    ForgetChoiceV1,
    ForgetReadRequestV1,
    ForgetReadSentenceV1,
    MemoryForgetReadRequestV1,
    MemoryForgetReadResponseV1,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
)
from quotemem.core.entities import USER
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetRemainV1
from quotemem.core.forget_choice import parse_choice
from quotemem.core.forget_left import has_separate_clause, states_fact
from quotemem.core.forget_match import clauses
from quotemem.core.forget_wish import part_question
from quotemem.core.identity import ContentBindingDigest, forget_turn_binding
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.recall_agent import request_sentences
from quotemem.core.statement import token_contained, token_seq
from quotemem.forget.request_record import DONE, KEPT, VERSIONS, WHOLE, displayed
from quotemem.forget_kernel.api import Surface
from quotemem.service.forget_answers import chat_turn, next_turn
from quotemem.service.forget_core import asked_words, question_text, sensitive_rows
from quotemem.service.forget_hooks import AddReadSource
from quotemem.service.forget_rows import StoreRows
from quotemem.service.forget_sequence import WriterStore
from quotemem.store.add_outcome import read_completed_add
from quotemem.store.forget_ledger import NOTHING_MATCHED
from quotemem.store.forget_request import requests_of, turn_key

if TYPE_CHECKING:
    from quotemem.core.query import ScopeV1
    from quotemem.forget.request_record import ForgetRequestV1, UnitV1
    from quotemem.ingestion.boundary import AddRequestV1
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.service.forget_statement import StatementForget, StatementPlanReplay
    from quotemem.store.forget_request import ForgetRequests
    from quotemem.store.writer import Writer


def _nothing() -> MemoryForgetStatementPreparedV1:
    return MemoryForgetStatementPreparedV1(
        status="nothing_matched", confirmation=None, expires_at=None, candidates=[], decision=None)


def _no_request() -> MemoryForgetReadResponseV1:
    return MemoryForgetReadResponseV1(status="no", requests=[])


def _line(n: int, units: Sequence[UnitV1], people: set[str],
          secret: Set[str], asked: str,
          current: Mapping[str, str] = MappingProxyType({})) -> ForgetChoiceV1 | None:
    """The whole group is one line. A cut shows what stays, a whole what goes. The text of a
    memory marked sensitive (``secret``) is left out; alone, it shows the asking words.

    A number that takes only the earlier wordings of a memory leaves what it says now: that is
    the text (``current``, by row), never the old wording, which is what goes."""
    if not units or any(not unit.now or (
            unit.change == VERSIONS and unit.row not in current) for unit in units):
        return None
    plain = [unit for unit in units if unit.row not in secret]
    stays = [current.get(unit.row) if unit.change == VERSIONS else unit.after for unit in plain]
    texts = [text for text in stays if text] or [unit.now or "" for unit in plain]
    first = next((unit for unit in units if unit.item), units[0])
    # An old memory that goes with the words about it is part of that smaller change. Alone, it
    # goes whole, and the line says so.
    whole = all(unit.item is None or unit.change == WHOLE for unit in units)
    action = ChoiceTake.WHOLE if whole else ChoiceTake.PART
    return ForgetChoiceV1(
        n=n, memory_id=first.item.memory_id if first.item else None, takes=action,
        statement=" ".join(texts) or asked,
        subject_id=next(iter(people)) if len(people) == 1 else None)


def project(record: ForgetRequestV1, rows: StoreRows, scope: ScopeV1) -> list[ForgetChoiceV1]:
    """Project every stored number or none. Never renumber the survivors of a stale question."""
    question = record.question
    if question is None or question.preview or not record.live:
        return []
    groups = [[unit for unit in record.units if unit.n in line]
              for line in displayed(question.shown)]
    heads = rows.heads(scope, [
        unit.item.memory_id for group in groups for unit in group if unit.item is not None])
    secret = sensitive_rows(rows, scope, [unit for group in groups for unit in group])
    choices: dict[int, ForgetChoiceV1] = {}
    for index, (line, group) in enumerate(zip(question.shown, groups, strict=True), 1):
        if not line:
            continue
        people: set[str] = set()
        for unit in group:
            if unit.item is None:
                continue
            head = heads.get(unit.item.memory_id)
            if head is None or not head.readable or head.lifecycle == "erased" or (
                    head.revision_id != unit.item.revision_id and (
                        unit.change == VERSIONS or head.statement_digest != unit.statement_digest)):
                return []
            people.update(person for person in (head.entity_id, *head.about)
                          if person and person != USER)
        choice = _line(index, group, people, secret, question_text(record), {
            row: head.statement for row, head in heads.items()})
        if choice is None:
            return []
        choices[index] = choice
    if not choices:
        return []
    first = next(iter(choices.values()))
    # Keeping the first group leaves its current wording, even when line one is a cut.
    kept = " ".join(
        heads[unit.item.memory_id].statement if unit.item else unit.now or ""
        for unit in groups[first.n - 1] if unit.row not in secret)
    return [choices.get(i) or first.model_copy(update={
                "n": i, "takes": ChoiceTake.NOTHING, "statement": kept or question_text(record)})
            for i in range(1, len(groups) + 1)]


class ForgetChoices:
    """Read the question of this grant in this conversation. Keep no list in memory."""

    def __init__(self, writer: Writer, records: ForgetRequests, *, now: Callable[[], int],
                 authorize: Callable[[str], tuple[ScopeV1, PrincipalGrant]],
                 statements: Callable[[], StatementForget]) -> None:
        self.writer = writer
        self.records = records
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
              start: int | None = None) -> tuple[ContentBindingDigest, list[ForgetChoiceV1]] | None:
        """Show only the question the planner asked for this request of this turn."""
        scope, grant = self.authorize(user)
        record = self._find(scope, grant, session, route)
        if record is None or record.question is None or (
                record.turn != turn_key(self.writer, scope, turn)):
            return None
        if start is not None and not any(left == start for left, _ in record.asked):
            return None
        choices = project(record, self.rows, scope)
        return (ContentBindingDigest(record.question.ref), choices) if choices else None

    def read(self, request: MemoryForgetReadRequestV1) -> MemoryForgetReadResponseV1 | None:
        """Read a delayed notice, or bind the user's reply before issuing its prepare key."""
        ref = request.choose_ref
        if ref is None:
            return None
        scope, grant = self.authorize(request.user_id)
        session = request.client_session_id
        turn = self.writer.bind_content("forget-choice-turn", [
            grant.principal_id, scope.scope_id, session, request.turn_key, ref, request.text])
        record = self._find(scope, grant, session, "plugin", ref=ref, turn=turn)
        if record is None:
            return _no_request()
        if request.text:
            numbers = self.records.answer(scope, record.id, turn, request.text)
            record = self.records.load(scope, record.id)
            if record is None or record.answer is None or record.answer.turn != turn_key(
                    self.writer, scope, turn):
                return _no_request()
            if numbers is None:
                return None
            # The turn is stored later, under this binding: it states nothing of its own.
            WriterStore(self.writer, self.now).mark_answer(scope.scope_id, forget_turn_binding(
                self.writer.bind_content, scope.scope_id, session, request.turn_key,
                request.text))
            if numbers:
                return MemoryForgetReadResponseV1(status="yes", requests=[ForgetReadRequestV1(
                    statement=request.text, request_key=turn, choose_ref=ref, kind=None,
                    sentence=ForgetReadSentenceV1(start=0, end=len(request.text.encode("utf-8"))),
                    refers_back=True, keeps_rest=False)])
            if not record.answer.again:
                return _no_request()
        choices = project(record, self.rows, scope)
        if not choices:
            return _no_request()
        return MemoryForgetReadResponseV1(status="choose", choices=choices, choose_ref=ref,
                                          requests=[])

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
                raise QuoteMemError("binding_mismatch", "The answer changed after its read")
        prepared = self.statements().prepare_picked(
            scope, grant, request, record.id, request.statement, answer_turn=turn)
        current = self.records.load(scope, record.id)
        if (current is None or current.answer is None or not current.answer.again
                or not current.waits(self.now())):
            return prepared
        # It picked lines that exclude each other: the same lines still wait.
        choices = project(current, self.rows, scope)
        return _nothing() if not choices else MemoryForgetStatementPreparedV1(
            status="choose", choices=choices, choose_ref=ref, request_key=key,
            confirmation=None, expires_at=None, candidates=[], decision=None)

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

    def _choice(self, request: AddRequestV1) -> tuple[ScopeV1, int, str | None] | None:
        scope, grant = self.authorize(request.user_id)
        _, received = self.stored_add(scope, request)
        said = next_turn(request, received)
        if said is None:
            return None
        ordinal, message = said
        turn = chat_turn(request.request_id, ordinal)
        record = self._find(scope, grant, request.session_id, "chat", turn=turn)
        if not record or not record.question or (
                parse_choice(message.content, len(record.question.shown)) is None
                and (received < record.question.asked_at
                     or not self._detail(scope, record, message.content))):
            return None
        return scope, ordinal, None if record.question.shown else record.question.ref

    def answers(self, request: AddRequestV1) -> bool:
        """Whether this Add only answers a question. Admission may read this without taking it."""
        return self._choice(request) is not None

    def note_answer(self, request: AddRequestV1) -> None:
        """Say that a stored message only answers a question, before its Add is extracted."""
        choice = self._choice(request)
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

    def report(self, request: AddRequestV1) -> tuple[list[dict[str, object]], bool]:
        """A stored answer's receipt and whether its message contained only a pick."""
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
        if answer.again and record.waits(self.now()):
            current = self.records.load(scope, record.id)
            if current and (choices := project(current, self.rows, scope)):
                question = _question_row(message.content, record.question.ref, choices)
                tied = any(unit.basis and unit.basis.tied for unit in current.units)
                return [_with_tie(question, tied=tied)], True
        if not answer.numbers and record.state == KEPT:
            return [], not answer.other
        if not answer.numbers and not record.taken:
            return [], False
        complete = (record.state == DONE and bool(record.taken)
                    and set(answer.numbers) <= set(record.taken) and record.reply == "forgotten")
        # "Forgotten" is said of memories: a picked line can be words of a message alone.
        changed = record.changed
        words = complete and changed is not None and changed.words_only
        forgotten = len(changed.taken) if changed is not None else record.forgotten
        receipt: dict[str, object] = {
            "request": message.content,
            "status": NOTHING_MATCHED if words else "forgotten" if complete else "incomplete",
            "forgotten": forgotten, "withheld_spans": record.reply_sentences,
            "earlier": False, "bundled": 0,
        }
        if words:
            receipt["message"] = WORDS_WITHHELD
        if record.left:
            receipt["remains"] = [ForgetRemainV1(
                surface=(Surface.EVIDENCE if row.evidence_id else Surface.MEMORY_HEAD).value,
                row_ref=str(row.evidence_id or row.memory_id), kind=row.kind,
            ).model_dump(mode="json") for row in record.left]
        return [_with_tie(receipt)], not answer.other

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
        choices = project(record, self.rows, scope)
        if not choices:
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
                **({"message": PART_IS_DONE} if record.taken else
                   {"message": PART_WAITS} if any(
                       line != about for line, about in zip(
                           found.question.shown, displayed(found.question.shown),
                           strict=True)) else {}),
                "status": "choose", "choose_ref": found.question.ref,
                "choices": [line.model_dump(mode="json") for line in choices]},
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


def _question_row(text: str, ref: str, choices: Sequence[ForgetChoiceV1]) -> dict[str, object]:
    return {"request": text, "status": "choose", "forgotten": 0, "withheld_spans": 0,
            "earlier": False, "bundled": 0, "choose_ref": ref,
            "choices": [line.model_dump(mode="json") for line in choices]}
