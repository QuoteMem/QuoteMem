"""Carry out a completed Add's in-chat forget requests: retire the fact, mark what states it.

A user who writes "Please forget that I ..." in a chat asks the memory to forget a
fact. When the workspace's frozen extraction policy names a ``chat_forget`` rule,
`ChatForget` runs once the Add's owner has released, before the Add answers
(`quotemem.service.forget_statement.StatementForget.chat_forget`): every request's statement
is Searched; the product's judge decides, for all of them at once, which current
memories and which readable Evidence sentences state it or a part of it. Every such
memory, a paraphrase as much as the matched statement, goes through the forget
(tombstone, no relearning); the memory that only records the request ("The user asked
to forget that ...") stays, as does the request sentence. Every such sentence stays
readable and is marked, so Search shows that sentence as something the user later asked
not to use. A summary-only memory (an overview or the assistant's work) that states it, or
states a memory forgotten for it, is withdrawn, so not even a summary read delivers it
again. A request names the fact in the user's own words, so a stored "father has diabetes"
goes with a request to forget "a family history of type 2 diabetes".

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

A workspace whose rule is ``explicit-request-v2`` (the ``agent`` Add mode) forgets
completely (``service/forget_statement.py``): the record of the request and
the request sentence go with the fact, the sentences restating it are withheld rather than
marked, and every Add, with requests or not, is checked for memories and sentences restating
a forgotten fact, so an assistant reply recounting it in a later session is judged against it too;
what the user states again in their own words after the forget, showing no forgotten name,
is not refused by its tombstone and goes to review as a new fact.
A request the plugin's forget by statement already handled is read only for what changed since.
Its requests also take the Chinese forms the ``agent`` plugins' users write
(``forget_requests``'s ``complete``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence, Set
from dataclasses import dataclass
from functools import partial
from typing import Final, Protocol, runtime_checkable

from quotemem.api.memory_forget import SPELLING_HELP
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_policy import CHAT_FORGET_COMPLETE, ChatForgetRule
from quotemem.core.identity import forget_turn_binding, scope_id
from quotemem.core.query import ScopeV1
from quotemem.core.request_budget import RequestBudget
from quotemem.forget.hidden import HIDDEN_TTL_MS
from quotemem.forget_kernel.api import Surface
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.ingestion.forget_requests import forget_requests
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
from quotemem.store.forget_ledger import ForgetTurnRequestsV1, ledger_behind

ATTEMPTS: Final = 3
"""Runs of one Add's requests before the Add answers ``delivery_busy``."""
RETRY_SECONDS: Final = 2.0
"""The pause before the requests run again."""
_ASKER: Final = "user"
"""The role of the messages whose requests an in-chat forget reads."""
CHAT_UNCLEAR: Final = (
    "Nothing was forgotten. I could not tell what to forget. Facts supported by the quoted "
    f"words are hidden from recall for up to {HIDDEN_TTL_MS // 60_000} minutes. "
    "Say plainly what to forget.")
"""The message of a sentence the request parse could not settle (`ChatForget.report`)."""
_RETRYABLE: Final = frozenset({
    "provider_unavailable", "operation_conflict", "intent_expired", "erasure_in_progress",
    "index_rebuilding", "delivery_busy",
})
"""Refusals that running the requests again can get past."""


@runtime_checkable
class ChatForgetOperations(Protocol):
    """The in-chat forget of one Add's requests (``service/forget.ForgetService``)."""

    def forget_in_chat(
        self, *, user_id: str, session_id: str, statements: Sequence[str],
        request_id: str | None = None, whole: Set[str] = ..., names: Set[str] = ...,
        attributes: Set[str] = ...,
    ) -> ChatForgetOutcome: ...


@runtime_checkable
class SharedChatForget(Protocol):
    """The complete Add route backed by the scoped statement operation."""

    def forget_add_request(self, request: AddRequestV1) -> ChatForgetOutcome | None: ...

    def add_request_forgets(self, request: AddRequestV1) -> list[dict[str, object]] | None: ...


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


@dataclass(frozen=True, slots=True)
class _AddChat:
    """An Add's user messages and where each keeps the reading it was admitted with."""

    scope: str
    store: HookStore
    texts: tuple[str, ...]
    sources: tuple[AddReadSource, ...]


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

    def _admitted(self, request: AddRequestV1) -> _AddChat | None:
        if self._store_for is None:
            return None
        store = self._store_for(request.user_id)
        scope = ScopeV1(scope_kind="user", scope_id=scope_id("user", request.user_id))
        texts: list[str] = []
        sources: list[AddReadSource] = []
        for ordinal, message in enumerate(request.messages):
            if message.role != _ASKER:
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
                return [asked for asked in read if not asked.unsettled]
        messages = tuple(message for message in request.messages if message.forget_turn_key is None)
        operations = self._operations
        if messages and isinstance(operations, ChatRequestReader):
            read = operations.chat_requests(user_id=request.user_id, texts=[
                message.content for message in messages if message.role == _ASKER])
            if read is not None:
                return [AskedWords(words) for words in read]
        return [AskedWords(found.statement) for found in forget_requests(
            messages, complete=self.rule == CHAT_FORGET_COMPLETE)]

    def carry_out(self, request: AddRequestV1, budget: RequestBudget) -> ChatForgetOutcome | None:
        """Forget what the requests of a completed Add ask to forget.

        Args:
            request: The completed Add.
            budget: The Add's own request budget.

        Returns:
            ChatForgetOutcome | None: What the requests did; None when the Add holds none
                and the rule is not the complete one (a complete rule checks every Add).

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
        slot = writer.bind_content("forget-add-settled", [
            admitted.scope, self.rule, request.model_dump(mode="json")])
        context = writer.bind_content("forget-add-screen", [
            slot, parse.SCREEN_PROMPT_VERSION, parse.SCREEN_PROMPT_DIGEST])
        with gate_for(writer).operation(admitted.scope, [slot], deadline=budget.deadline):
            saved = ledger.turn(admitted.scope, slot)
            if saved is not None:
                if saved.context != context:
                    # Refresh missing readings under the new screen. The original
                    # Add cannot authorize another erasure of facts taught since.
                    self._statements(request, admitted)
                    ledger.keep_turn(admitted.scope, slot, saved.model_copy(
                        update={"context": context}))
                # Reports read the original per-request receipts. Only the count
                # taken from this Add adjusts the owner's frozen result.
                if self.rule != CHAT_FORGET_COMPLETE and not saved.add_taken:
                    return None
                return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0,
                                         calls=0, taken=saved.add_taken)
            outcome = self._carry_out(request, budget, admitted)
            ledger.keep_turn(admitted.scope, slot, ForgetTurnRequestsV1(
                context=context, requests=[], add_taken=0 if outcome is None else outcome.taken))
            return outcome

    def _carry_out(self, request: AddRequestV1, budget: RequestBudget,
                   admitted: _AddChat | None) -> ChatForgetOutcome | None:
        complete = self.rule == CHAT_FORGET_COMPLETE
        shared = self._operations if (complete and isinstance(
            self._operations, SharedChatForget)) else None
        statements = self._statements(request, admitted) if shared is None else None
        if not statements and not complete:
            return None
        waited = False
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
                        whole = frozenset(asked.words for asked in statements if asked.whole)
                        names = frozenset(asked.words for asked in statements if asked.name)
                        attributes = frozenset(row.words for row in statements if row.attribute)
                        if complete and (whole or names or attributes):
                            return self._operations.forget_in_chat(
                                user_id=request.user_id, session_id=request.session_id,
                                statements=words, request_id=request.request_id, whole=whole,
                                names=names, attributes=attributes)
                        if complete:
                            return self._operations.forget_in_chat(
                                user_id=request.user_id, session_id=request.session_id,
                                statements=words, request_id=request.request_id)
                        return self._operations.forget_in_chat(
                            user_id=request.user_id, session_id=request.session_id,
                            statements=words)
                except QuoteMemError as error:
                    if error.code not in _RETRYABLE:
                        raise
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
                            "An in-chat forget request is not carried out yet; retry")

    def report(self, request: AddRequestV1) -> list[dict[str, object]]:
        """What each in-chat forget request of a completed Add did.

        Only a complete rule (``explicit-request-v2``, the ``agent`` mode) records outcomes
        (``forget_add:{s}``, ``StatementForget.add_forgets``); the request words come from the
        Add itself (``forget_requests``), as the record keeps only their keyed digests.

        Returns:
            One entry per request, in message order: ``request`` (its words), ``status``
            (``forgotten``, ``nothing_matched``, or ``pending`` while no outcome is recorded
            or the plugin's forget by statement holds a plan for it not yet confirmed),
            ``forgotten``, ``withheld_spans`` (the sentences restating the fact withheld
            besides the forgotten memories' own quotes), ``bundled`` and ``earlier`` (the
            plugin's forget by statement of the same request had forgotten it before the Add
            read it). A sentence that may be a request and could not be read for sure follows
            as ``not_done`` with a ``message``: nothing was forgotten for it. Empty when the Add
            holds no request or the rule is not the complete one.
        """
        if self.rule != CHAT_FORGET_COMPLETE:
            return []
        return [*self._reports(request), *({
            "request": words, "status": "not_done", "forgotten": 0, "withheld_spans": 0,
            "bundled": 0, "earlier": False, "message": CHAT_UNCLEAR}
            for words in self._unsettled(request))]

    def _unsettled(self, request: AddRequestV1) -> list[str]:
        """The sentences of an Add its reading could not settle (`AskedWords.unsettled`)."""
        admitted = self._admitted(request)
        read = None if admitted is None else chat_add_requested(
            admitted.scope, admitted.texts, admitted.store, admitted.sources, ask=False)
        return [asked.words for asked in read or () if asked.unsettled]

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
                return [{"request": statement, "status": "pending", "forgotten": 0,
                         "withheld_spans": 0, "bundled": 0, "earlier": False}
                        for statement in statements]
            found, _ = operations.add_forgets(
                user_id=request.user_id, request_id=request.request_id, statements=statements)
        reports: list[dict[str, object]] = []
        for row in found:
            report: dict[str, object] = {
                "request": row.statement, "status": row.status, "forgotten": row.forgotten,
                "withheld_spans": row.withheld, "bundled": row.bundled, "earlier": row.earlier,
            }
            remains = [ForgetRemainV1(surface=Surface.MEMORY_HEAD.value, row_ref=mid,
                                      kind="bundled") for mid in row.lost]
            if row.possible_matches:
                report.update(possible_matches=list(row.possible_matches), message=SPELLING_HELP)
            if row.unchecked_evidence:
                surface = Surface.EVIDENCE.value
                remains.append(ForgetRemainV1(surface=surface, row_ref=surface, kind="unchecked",
                                              count=row.unchecked_evidence))
            if remains:
                report["remains"] = [item.model_dump(mode="json") for item in remains]
            reports.append(report)
        return reports
