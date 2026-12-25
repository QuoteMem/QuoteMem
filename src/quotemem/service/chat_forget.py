"""Carry out a completed Add's in-chat forget requests, in every Add mode the same way.

A user who writes "Please forget that I ..." in a chat asks the memory to forget a
fact. When the workspace's frozen extraction policy names a ``chat_forget`` rule,
`ChatForget` runs once the Add's owner has released, before the Add answers: each request is
read into the forget core's record (``service/forget_core.py``), what the planner
(`quotemem.service.forget_statement.StatementForget.chat_forget`) finds is its proposal, and
the core's votes and rules decide what goes, what is asked about and what stays. A request
names the fact in the user's own words, so a stored "father has diabetes" goes with a request
to forget "a family history of type 2 diabetes".

A forget that meets another erasure of the scope waits for its turn inside the request
(`quotemem.store.erasure_gate`, at most ``FORGET_WAIT_SECONDS`` and never past the Add's budget).
A retryable refusal, a wait for a turn that passed its bound among them, runs the Add's
requests again, up to ``ATTEMPTS`` times in the Add's own budget (a fact already forgotten
no longer matches); a run that already waited for its turn is not paused before the next
one, whose wait is bounded by what is left of the budget. A run that had withheld its
targets and then failed showed them again, so the Add never runs its requests again in
the same request: it answers ``delivery_busy`` at once and a forget never erases what it
has shown again (`quotemem.store.erasure_gate.noting_holds`). Requests still not
carried out fail the Add with the retryable ``delivery_busy``: the Add's memories are
committed, and its exact replay answers the first result again and then carries out
the requests once more. An Add is never acknowledged while a request is left undone.
A provider that answers nothing at all, the control question included (``ingestion.unread``),
uses up none of these runs: the Add waits for it (``ProviderAway``), and asks that one question
before anything else.

A forget is complete (``service/forget_statement.py``): the record of the request and
the request sentence go with the fact, the sentences restating it are withheld, and every
Add, with requests or not, is checked for memories and sentences restating a forgotten fact,
so an assistant reply recounting it in a later session is judged against it too;
what the user states again in their own words after the forget, showing no forgotten name,
is not refused by its tombstone and goes to review as a new fact.
A request the plugin's forget by statement already handled is read only for what changed since.
Its requests also take the Chinese forms the plugins' users write
(``forget_requests``'s ``complete``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Final, Protocol, TypedDict, cast, runtime_checkable

from quotemem.api.memory_forget import (
    SPELLING_HELP,
    SPELLING_READ,
    WORDS_WITHHELD,
    choice_question,
)
from quotemem.core import service_log
from quotemem.core.errors import ProviderAway, QuoteMemError, RecoveryInProgress
from quotemem.core.extraction_policy import ChatForgetRule
from quotemem.core.forget import ForgetAccountV1
from quotemem.core.forget_outcome import INCOMPLETE
from quotemem.core.identity import ContentBindingDigest, forget_turn_binding, scope_id
from quotemem.core.query import ScopeV1
from quotemem.core.request_budget import RequestBudget
from quotemem.core.storage_faults import STORAGE_CODES, storage_fault
from quotemem.forget.account import NOTHING
from quotemem.forget_kernel.api import PublicRemainKind, Surface
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.ingestion.forget_requests import forget_requests
from quotemem.ingestion.unread import control_vote
from quotemem.service.forget_choice import ForgetChoices
from quotemem.service.forget_hooks import (
    AddReadSource,
    AskedWords,
    HookStore,
    chat_add_requested,
)
from quotemem.service.forget_sequence import WriterStore, told_before
from quotemem.service.forget_statement import ChatForgetOutcome, ChatForgetRequest
from quotemem.service.request_key import ForgetRemainV1
from quotemem.store.erasure_gate import gate_for, noting_holds, waiting_until
from quotemem.store.forget_ledger import (
    NOTHING_MATCHED,
    ForgetLedger,
    ForgetTurnRequestsV1,
    ledger_behind,
)
from quotemem.store.owed_adds import owed_key

ATTEMPTS: Final = 3
"""Runs of one Add's requests before the Add answers ``delivery_busy``."""
RETRY_SECONDS: Final = 2.0
"""The pause before the requests run again."""
AGAIN_SECONDS: Final = 30.0
"""The pause before the one more try of an Add whose requests met a passing obstacle."""
_ASKER: Final = "user"
"""The role of the messages whose requests an in-chat forget reads."""
CHAT_UNCLEAR: Final = (
    "Nothing was forgotten. I could not tell what to forget. "
    "Say plainly what to forget.")
"""The message of a sentence the request parse could not settle (`ChatForget.report`)."""
CHAT_WAITS: Final = ("Message saved. The forget request is not done yet: the service could not "
                     "finish it. Ask again and it goes on.")
"""What a report says of a request that met a passing obstacle twice."""
CHAT_FAILED: Final = "Message saved. I could not verify the forget request."
"""What a report says of a request whose forget ended in a fault."""
_RETRYABLE: Final = frozenset({
    "provider_unavailable", "operation_conflict", "intent_expired", "erasure_in_progress",
    "index_rebuilding", "delivery_busy",
})
"""Refusals that running the requests again can get past."""
_PASSING: Final = _RETRYABLE | {
    "authorization_expired", "authorization_unavailable", "budget_exceeded",
    "deadline_exceeded", "extraction_busy", "finalize_pending", "lease_lost", "reader_busy",
    "reception_stale", "service_unhealthy", *STORAGE_CODES,
}
"""Obstacles of the moment: the Add answers "busy" once and finishes when it comes again."""
_OF_THE_ADD: Final = frozenset({
    "authentication_failed", "consent_fenced", "erase_fenced", "incomplete_coverage",
    "repair_required", "run_terminal", "scope_denied", "scope_quarantined",
})
"""Refusals of the Add itself or of its whole scope. Any other code is a fault of the forget
alone, which no resend gets past."""


@runtime_checkable
class ChatForgetOperations(Protocol):
    """The in-chat forget of one Add's requests (``service/forget.ForgetService``)."""

    def forget_in_chat(
        self, *, user_id: str, session_id: str, statements: Sequence[str],
        request_id: str | None = None, asked: Sequence[AskedWords] = ...,
        before: int | None = ..., answer_turn: str | None = ...,
    ) -> ChatForgetOutcome: ...


@runtime_checkable
class ChatChoiceOperations(Protocol):
    """The same service binds displayed choices and consumes answers."""

    @property
    def chat_choices(self) -> ForgetChoices: ...


@runtime_checkable
class SharedChatForget(Protocol):
    """The complete Add route backed by the scoped statement operation."""

    def forget_add_request(self, request: AddRequestV1) -> ChatForgetOutcome | None: ...

    def add_request_forgets(self, request: AddRequestV1) -> list[dict[str, object]] | None: ...


class _ChatAsk(TypedDict, total=False):
    """What an Add says about its requests beside their words."""

    request_id: str
    asked: Sequence[AskedWords]
    before: int
    answer_turn: str | None


@runtime_checkable
class RecordedChatForget(Protocol):
    """Opens the record of each in-chat request before any forget of it runs."""

    def open_chat_requests(self, request: AddRequestV1, asked: Sequence[AskedWords],
                           ) -> Sequence[AskedWords]: ...

    def asking_turn(self, request: AddRequestV1) -> str | None: ...

    def by_record(self, request: AddRequestV1, asked: Sequence[AskedWords], *,
                  swept: bool = ...) -> Mapping[str, ChatForgetRequest]: ...


@runtime_checkable
class ChatForgetReports(Protocol):
    """What one Add's in-chat forget requests did (``service/forget.ForgetService``)."""

    def add_forgets(
        self, *, user_id: str, request_id: str, statements: Sequence[str],
    ) -> tuple[list[ChatForgetRequest], int]: ...


@runtime_checkable
class RecordedChatForgetReports(Protocol):
    """Read a completed native Add's recorded effects using its submitted messages."""

    def recorded_add_forgets(self, request: AddRequestV1) -> list[ChatForgetRequest] | None: ...


@runtime_checkable
class ChatRequestReader(Protocol):
    """The request parse's reading of an Add's user messages (``service/forget.ForgetService``).
    """

    def chat_requests(self, *, user_id: str, texts: Sequence[str]) -> tuple[str, ...] | None: ...


@runtime_checkable
class AwaitedForgets(Protocol):
    """Carries out what was asked before anybody had read an Add
    (``service/forget.ForgetService``)."""

    def forget_awaited(self, *, user_id: str, session_id: str, request_id: str,
                       passes: Callable[[Exception], bool]) -> None: ...


def _passes(error: Exception) -> bool:
    """Whether what an error stopped can be done later."""
    return storage_fault(error) is not None or isinstance(error, QuoteMemError) and (
        error.code in _PASSING | _OF_THE_ADD)


def _unanswered(error: QuoteMemError) -> bool:
    """Whether a run ended for want of an answer, the last of several runs included."""
    if error.code == "delivery_busy" and isinstance(error.__cause__, QuoteMemError):
        error = error.__cause__
    return error.code == "provider_unavailable"


def carry_awaited(operations: object, user_id: str, session_id: str, request_id: str) -> None:
    """Carry out what waited for an Add that was read again (``AwaitedForgets``)."""
    if isinstance(operations, AwaitedForgets):
        operations.forget_awaited(user_id=user_id, session_id=session_id, request_id=request_id,
                                  passes=_passes)


@dataclass(frozen=True, slots=True)
class _AddChat:
    """An Add's user messages and where each keeps the reading it was admitted with."""

    scope: str
    store: HookStore
    texts: tuple[str, ...]
    sources: tuple[AddReadSource, ...]

    def settlement(self, request: AddRequestV1, rule: str) -> ContentBindingDigest:
        """Bind the one post-commit result, including a failure, to this exact Add."""
        return self.store.bind_content("forget-add-settled", [
            self.scope, rule, request.model_dump(mode="json")])


class ChatForget:
    """Carry out the in-chat forget requests of completed Adds in one workspace.

    Args:
        operations: The runtime's forget operations (``service/forget.ForgetService``).
        rule: The frozen policy's in-chat forget rule.
        sleep: Waits between runs (injected by tests).
        store_for: Resolves the authenticated workspace and scope of an Add's readings.
    """

    def __init__(
        self, operations: ChatForgetOperations, rule: ChatForgetRule, *,
        sleep: Callable[[float], None] = time.sleep,
        store_for: Callable[[str], HookStore] | None = None,
    ) -> None:
        self._operations, self.rule, self._sleep = operations, rule, sleep
        self._store_for = store_for
        self._away = False
        """The provider left the last question without an answer, so the control question comes
        before the next try."""

    def _admitted(self, request: AddRequestV1) -> _AddChat | None:
        if self._store_for is None:
            return None
        store = self._store_for(request.user_id)
        scope = ScopeV1(scope_kind="user", scope_id=scope_id("user", request.user_id))
        texts: list[str] = []
        sources: list[AddReadSource] = []
        for ordinal, message in enumerate(request.messages):
            if not message.may_ask:
                continue
            previous: Callable[[], str | None] = partial(str, texts[-1]) if texts \
                else partial(told_before, store, scope, request.session_id, request.request_id)
            key = message.forget_turn_key
            sources.append(AddReadSource(None if key is None else forget_turn_binding(
                store.bind_content, scope.scope_id, request.session_id, key, message.content,
            ), request.session_id, request.request_id, ordinal, previous))
            texts.append(message.content)
        return _AddChat(scope.scope_id, store, tuple(texts), tuple(sources))

    def statements(self, request: AddRequestV1) -> list[str]:
        """What the user messages of an Add asked to forget, in message order: as the request
        parse read them (the parse the Add's admission read), or, without a parse, as the
        request reader does (``forget_requests``)."""
        return [asked.words for asked in self._statements(
            request, self._admitted(request), ask=False)]

    def _statements(self, request: AddRequestV1, admitted: _AddChat | None, *,
                    ask: bool = True) -> list[AskedWords]:
        if admitted is not None:
            read = chat_add_requested(
                admitted.scope, admitted.texts, admitted.store, admitted.sources,
                ask=ask)
            if read is not None:
                if ask and any(asked.waits and not asked.refused for asked in read):
                    # An outage uses no request up: the same Add sent again reads it anew.
                    raise QuoteMemError("provider_unavailable",
                                        "A message could not be read for a forget request yet")
                return [asked for asked in read if not asked.unsettled]
        # A failed admission hook must not retry on the original words.
        # The legacy reader and the local rules see the same bytes as the screen.
        safe: dict[int, str] = {}
        if admitted is not None and admitted.texts and ledger_behind(admitted.store) is not None:
            from quotemem.forget.parse import screen_texts

            pairs = list(zip(admitted.texts, admitted.sources, strict=True))
            texts = screen_texts(admitted.scope, pairs, admitted.store)
            safe = {src.ordinal: text for src, text in zip(admitted.sources, texts, strict=True)}
        messages = tuple(
            message.model_copy(update={"content": safe[i]}) if i in safe else message
            for i, message in enumerate(request.messages)
            if message.may_ask and message.forget_turn_key is None)
        operations = self._operations
        if messages and isinstance(operations, ChatRequestReader):
            read = operations.chat_requests(user_id=request.user_id, texts=[
                message.content for message in messages if message.role == _ASKER])
            if read is not None:
                return [AskedWords(words) for words in read]
        return [AskedWords(found.statement) for found in forget_requests(
            messages, complete=True)]

    def carry_out(self, request: AddRequestV1, budget: RequestBudget) -> ChatForgetOutcome | None:
        """Forget what the requests of a completed Add ask to forget.

        Args:
            request: The completed Add.
            budget: The Add's own request budget.

        Returns:
            ChatForgetOutcome | None: What the requests did. An Add without one is checked
                against what was forgotten before.

        Raises:
            QuoteMemError: ``delivery_busy`` when the requests are still not carried out after
                ``ATTEMPTS`` runs or the budget runs out; any error that running them again
                cannot get past.
        """
        admitted = self._admitted(request)
        # A runtime can expose its hooks through WriterStore without a backing
        # ledger. It still runs the requests, including the usual retry loop.
        if (admitted is None or not isinstance(admitted.store, WriterStore)
                or (ledger := ledger_behind(admitted.store)) is None):
            return self._carry_out(request, budget, admitted)

        from quotemem.forget import parse

        # A released owner proves extraction finished, not that chat work returned.
        # Join concurrent resends before looking for that second completion.
        writer = admitted.store.writer
        slot = admitted.settlement(request, self.rule)
        context = writer.bind_content("forget-add-screen", [
            slot, parse.SCREEN_PROMPT_VERSION, parse.SCREEN_PROMPT_DIGEST])
        owed = owed_key(writer, ScopeV1(scope_kind="user", scope_id=admitted.scope),
                        request.session_id, request.request_id)
        with gate_for(writer).operation(admitted.scope, [slot], deadline=budget.deadline):
            saved = ledger.turn(admitted.scope, slot)
            # A try before this one met a passing obstacle: the requests still wait.
            waited = saved is not None and saved.unanswered
            away = "The provider does not answer the questions of a forget"
            if saved is not None and not waited:
                if saved.context != context:
                    # Refresh missing readings under the new screen. The original
                    # Add cannot authorize another erasure of facts taught since.
                    self._statements(request, admitted)
                    ledger.keep_turn(admitted.scope, slot, saved.model_copy(
                        update={"context": context}))
                # Reports read the original per-request receipts. Only the count
                # taken from this Add adjusts the owner's frozen result.
                return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0,
                                         calls=0, taken=saved.add_taken)
            if self._away and not self._answers(admitted.store, budget):
                raise ProviderAway(away)
            try:
                outcome = self._carry_out(request, budget, admitted)
                if isinstance(self._operations, RecordedChatForget):
                    # An unsettled sentence may ask a question, never join a sibling's plan.
                    pending = [row for row in self._asked(admitted)
                               if row.unsettled and row.at and not row.waits and not row.refused]
                    if pending:
                        self._operations.open_chat_requests(request, pending)
            except QuoteMemError as error:
                if budget.until_deadline() == 0:
                    self._away = True  # Which of the two was slow is asked before the next try.
                elif _unanswered(error) and not self._answers(admitted.store, budget):
                    raise ProviderAway(away) from error
                # An Add that asks nothing waits for its check against what was forgotten before.
                asks = bool(self._asked(admitted))
                if error.code in _OF_THE_ADD or error.code in _PASSING and not asks:
                    raise
                if error.code not in _PASSING and (asks or waited):
                    return self._failed(ledger, admitted.scope, slot, context, error, owed)
                # The first time the Add is answered "busy" and tried again, by its background
                # run or by the client. The requests never hold it up twice: what else it says
                # is stored, its report names them as not done, and they wait where they stand
                # for the same Add or the person.
                ledger.keep_turn(admitted.scope, slot, ForgetTurnRequestsV1(
                    context=context, requests=[], unanswered=True), gone=[owed] if waited else [])
                if not waited:
                    raise RecoveryInProgress("An in-chat forget request is not carried out yet",
                                             pause=AGAIN_SECONDS) from error
                return None
            except Exception as error:
                if storage_fault(error) is not None:
                    raise  # Nothing is decided: the Add sent again goes on.
                return self._failed(ledger, admitted.scope, slot, context, error, owed)
            # What the provider refused to read is told as not done, and read again if this
            # Add comes again. The Add itself is over.
            ledger.keep_turn(admitted.scope, slot, ForgetTurnRequestsV1(
                context=context, requests=[], add_taken=0 if outcome is None else outcome.taken,
                unanswered=any(asked.waits for asked in self._asked(admitted))), gone=[owed])
            return outcome

    def _answers(self, store: HookStore, budget: RequestBudget) -> bool:
        """Whether the provider answers the control question: a forget that got no answer then
        failed for what it asks. The end of the request's own time is no silence."""
        send = store.judge_send
        self._away = send is not None and send(control_vote()) is None
        return not self._away or budget.until_deadline() == 0

    def check(self, user_id: str, session_id: str, request_id: str) -> None:
        """Check a completed Add that was read again later (``store.set_aside``) against what
        its user forgot meanwhile, as every Add is checked. Its requests were carried out
        when it was set aside.

        Raises:
            Exception: What a later try can get past. Any other fault is logged and ends the
                check, as it ends the requests of an Add."""
        try:
            self._operations.forget_in_chat(user_id=user_id, session_id=session_id,
                                            statements=(), request_id=request_id)
        except Exception as error:
            if _passes(error):
                raise
            service_log.fault(service_log.Place.CHAT_FORGET, error)
        carry_awaited(self._operations, user_id, session_id, request_id)

    @staticmethod
    def _failed(ledger: ForgetLedger, scope: str, slot: ContentBindingDigest,
                context: ContentBindingDigest, error: Exception, owed: str) -> None:
        """End the Add's forget as not done. The Add has already committed: never repeat an
        uncertain forget against a later revision on resend or restart."""
        service_log.fault(service_log.Place.CHAT_FORGET, error)
        ledger.keep_turn(scope, slot, ForgetTurnRequestsV1(
            context=context, requests=[], add_failed=True), gone=[owed])

    def _carry_out(self, request: AddRequestV1, budget: RequestBudget,
                   admitted: _AddChat | None) -> ChatForgetOutcome | None:
        shared = self._operations if isinstance(self._operations, SharedChatForget) else None
        statements = self._statements(request, admitted) if shared is None else None
        waited = False
        refusal: QuoteMemError | None = None
        for attempt in range(ATTEMPTS):
            if attempt and not waited:
                self._sleep(min(RETRY_SECONDS, budget.remaining()))
            budget.check()
            started = time.monotonic()
            with noting_holds() as held:
                try:
                    # Every wait for the scope's erasure turn ends within the Add's own budget.
                    with waiting_until(time.monotonic() + budget.remaining()):
                        if shared is not None:
                            outcome = shared.forget_add_request(request)
                            if outcome is not None:
                                return outcome
                        if statements is None:
                            statements = self._statements(request, admitted)
                        words = [asked.words for asked in statements]
                        # A joint plan can reach only the common past of its requests.
                        positions = {asked.ordinal for asked in statements}
                        dates = [m.timestamp for i, m in enumerate(request.messages)
                                 if m.may_ask and m.timestamp is not None
                                 and (i in positions or None in positions)]
                        ask: _ChatAsk = {"request_id": request.request_id}
                        if any(asked.at is not None for asked in statements):
                            ask["asked"] = statements
                        if dates:
                            ask["before"] = min(dates)
                        if statements and isinstance(
                                self._operations, RecordedChatForget):
                            ask.update(
                                asked=self._operations.open_chat_requests(request, statements),
                                answer_turn=self._operations.asking_turn(request))
                        return self._operations.forget_in_chat(
                            user_id=request.user_id, session_id=request.session_id,
                            statements=words, **ask)
                except QuoteMemError as error:
                    if error.code not in _RETRYABLE:
                        raise
                    if refusal is None or error.code != "delivery_busy":
                        refusal = error
                    if held():
                        # The run withheld its targets and showed them again: they are never
                        # erased later in this request.
                        raise QuoteMemError(
                            "delivery_busy",
                            "An in-chat forget request is not carried out yet; retry",
                        ) from error
                    # A run that waited for its turn until the bound passed has paused already.
                    waited = error.code == "erasure_in_progress" and (
                        time.monotonic() - started >= RETRY_SECONDS)
        raise QuoteMemError("delivery_busy",
                            "An in-chat forget request is not carried out yet; retry") from refusal

    def report(self, request: AddRequestV1, *, swept: bool = False) -> list[dict[str, object]]:
        """What each in-chat forget request of a completed Add did. With ``swept`` the values
        they asked for were taken since, wherever they stood (`_after_sweep`).

        The outcomes are recorded (``forget_add:{s}``, ``StatementForget.add_forgets``); the
        request words come from the Add itself (``forget_requests``), as the record keeps only
        their keyed digests.

        Returns:
            One entry per request, in message order: ``request`` (its words), ``status``
            (``forgotten``, ``nothing_matched``, or ``pending`` while no outcome is recorded
            or the plugin's forget by statement holds a plan for it not yet confirmed),
            ``forgotten``, ``withheld_spans`` (the sentences in which words are hidden, those
            the forgotten memories quote included and the request's own not, nor the fact's in
            the request's own message, `add_spans`), ``bundled`` and ``earlier`` (the
            plugin's forget by statement of the same request had forgotten it before the Add
            read it). ``part_only`` is true on a ``which_one`` that asked for only a part of
            what a memory says. A sentence that may be a request and could not be read for
            sure follows as ``not_done`` with a ``message``: nothing was forgotten for it.
            Empty when the Add holds no request.
        """
        admitted = self._admitted(request)
        stopped = self._stopped(request, admitted)
        choices = self._operations.chat_choices if isinstance(
            self._operations, ChatChoiceOperations) else None
        receipt, whole = choices.report(
            request, swept=swept) if choices is not None else ([], False)
        if whole:
            return receipt
        rows = self._reports(request)
        asked = [] if admitted is None else [
            row for row in self._asked(admitted) if not row.unheard]
        if stopped is not None or any(map(_silent, rows)):
            rows = self._by_record(request, rows, asked, stopped)
        if swept:
            rows = self._after_sweep(request, rows, asked)
        if choices is not None and any(map(_took_nothing, rows)):
            # An answer in words can be read as a request, too. That one finds nothing where the
            # answer took it, and the answer's own receipt says so.
            itself = choices.itself(request, asked)
            rows = [row for row in rows if row["request"] != itself or not _took_nothing(row)]
        rows += [_not_done(row.words, stopped if stopped is not None and row.waits
                           and not row.refused else CHAT_UNCLEAR)
                 for row in asked if row.unsettled]
        if stopped == CHAT_FAILED and not (rows or receipt):
            return [_not_done("", CHAT_FAILED)]
        return rows if choices is None else [*receipt, *choices.ask_chat(request, rows)]

    def _stopped(self, request: AddRequestV1, admitted: _AddChat | None) -> str | None:
        """What to say of a request nothing is known of, when a fault or a passing obstacle
        ended the forgets of this Add; None when they were carried out."""
        ledger = ledger_behind(admitted.store) if admitted is not None and isinstance(
            admitted.store, WriterStore) else None
        if admitted is None or ledger is None:
            return None
        saved = ledger.turn(admitted.scope, admitted.settlement(request, self.rule))
        return None if saved is None else CHAT_FAILED if saved.add_failed else (
            CHAT_WAITS if saved.unanswered else None)

    def _by_record(self, request: AddRequestV1, rows: list[dict[str, object]],
                   asked: Sequence[AskedWords], stopped: str | None) -> list[dict[str, object]]:
        """The rows of an Add whose forgets were stopped, or whose plan ended with no answer
        kept. A request that was under way has no report of its own: its record says what went,
        and one that did nothing in a stopped Add is not done."""
        operations = self._operations
        told: Mapping[str, ChatForgetRequest] = {}
        if isinstance(operations, RecordedChatForget):
            told = operations.by_record(request, asked)
        named = {row["request"] for row in rows}
        if stopped is not None and not any("request_key" in row for row in rows):
            rows = [*rows, *(_pending(words) for words in dict.fromkeys(
                row.words for row in asked if not row.unsettled) if words not in named)]
        done: list[dict[str, object]] = []
        for row in rows:
            waits = stopped is not None and row["status"] == "pending"
            line = told.get(str(row.get("request_key") or row["request"])) if (
                waits or _silent(row)) else None
            if line is not None:
                row = {**_reported(line), **{
                    name: row[name] for name in ("request", "request_key") if name in row}}
            elif waits:
                row = {**row, "status": "not_done", "message": stopped}
            done.append(row)
        return done

    def _after_sweep(self, request: AddRequestV1, rows: Sequence[dict[str, object]],
                     asked: Sequence[AskedWords]) -> list[dict[str, object]]:
        """The rows once the values their requests asked for were taken too. The report of an
        Add was kept before that, so each request's record says what is left of its places. A
        row whose account says the same stands, and so does a loss nobody asked for."""
        operations = self._operations
        if not isinstance(operations, RecordedChatForget):
            return list(rows)
        told = operations.by_record(request, asked, swept=True)
        found: list[dict[str, object]] = []
        for row in rows:
            line = told.get(str(row.get("request_key") or row["request"]))
            if line is None or line.account is None or "account" not in row:
                found.append(row)
                continue
            before = ForgetAccountV1.model_validate(row["account"])
            if line.account == before:
                found.append(row)
                continue
            now = _reported(line)
            lost = [item for item in cast(list[dict[str, object]], row.get("remains", []))
                    if item["kind"] == PublicRemainKind.BUNDLED.value]
            remains = [*lost, *cast(list[dict[str, object]], now.get("remains", []))]
            found.append({
                **{name: value for name, value in row.items() if name not in (
                    "remains", "message", "possible_matches")},
                "account": now["account"], "status": row["status"] if lost else now["status"],
                "forgotten": cast(int, row["forgotten"]) + len(
                    line.account.gone) - len(before.gone),
                "withheld_spans": cast(int, row["withheld_spans"]) + (
                    line.account.sentences - before.sentences),
                **({"remains": remains} if remains else {})})
        return found

    @staticmethod
    def _asked(admitted: _AddChat) -> Sequence[AskedWords]:
        """What the Add asks to forget, or may ask, as it was read. Nothing is sent."""
        return chat_add_requested(admitted.scope, admitted.texts, admitted.store,
                                  admitted.sources, ask=False) or ()

    def _reports(self, request: AddRequestV1) -> list[dict[str, object]]:
        """What each request the Add's reading settled did (`report`)."""
        operations = self._operations
        if isinstance(operations, SharedChatForget):
            keyed_reports = operations.add_request_forgets(request)
            if keyed_reports is not None:
                return keyed_reports
        found = (operations.recorded_add_forgets(request)
                 if isinstance(operations, RecordedChatForgetReports) else None)
        if found is None:
            statements = self.statements(request)
            if not statements:
                return []
            if not isinstance(operations, ChatForgetReports):
                return [_pending(statement) for statement in statements]
            found, _ = operations.add_forgets(
                user_id=request.user_id, request_id=request.request_id, statements=statements)
        return [_reported(row) for row in found]


def _silent(row: Mapping[str, object]) -> bool:
    """Whether the plan of a tagged request ended with no answer kept (it expired, say)."""
    return row["status"] == INCOMPLETE and "receipt" in row and "account" not in row


def _took_nothing(row: Mapping[str, object]) -> bool:
    """Whether nothing that can be read was read as what the request asks for."""
    account = cast(Mapping[str, object], row.get("account") or {})
    return row["status"] == NOTHING_MATCHED and account.get("state") == NOTHING


def _pending(words: str) -> dict[str, object]:
    return {"request": words, "status": "pending", "forgotten": 0, "withheld_spans": 0,
            "bundled": 0, "earlier": False}


def _not_done(words: str, message: str) -> dict[str, object]:
    return {**_pending(words), "status": "not_done", "message": message}


def _reported(row: ChatForgetRequest) -> dict[str, object]:
    """One request's line, as an Add's answer carries it."""
    report: dict[str, object] = {
        "request": row.statement, "status": row.status, "forgotten": row.forgotten,
        "withheld_spans": (row.withheld if row.withheld_spans is None
                           else row.withheld_spans),
        "bundled": row.bundled, "earlier": row.earlier,
    }
    if row.account is not None:
        report["account"] = row.account.model_dump(mode="json")
    if row.status == "which_one" and row.detail:
        report["part_only"] = True
    remains = list(row.remains)
    named = {item.row_ref for item in remains
             if item.kind == PublicRemainKind.BUNDLED.value}
    remains.extend(ForgetRemainV1(surface=Surface.MEMORY_HEAD.value, row_ref=mid,
                                  kind="bundled") for mid in row.lost if mid not in named)
    if row.possible_matches:
        labels = list(row.possible_matches)
        report.update(possible_matches=labels, message=choice_question(labels)
                      if row.status == "which_one" else SPELLING_READ
                      if row.status == "forgotten" else SPELLING_HELP)
    elif row.status == NOTHING_MATCHED and row.withheld:
        report["message"] = WORDS_WITHHELD
    if row.unchecked_evidence:
        surface = Surface.EVIDENCE.value
        remains.append(ForgetRemainV1(surface=surface, row_ref=surface, kind="unchecked",
                                      count=row.unchecked_evidence))
    if remains:
        report["remains"] = [item.model_dump(mode="json") for item in remains]
    return report
