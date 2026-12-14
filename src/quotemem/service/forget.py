"""The forget operations the runtime mounts on the routes, and forget by statement.

``ForgetService`` matches the ``ForgetFactory`` seam
(``service/runtime.py``): ``(ready, publisher, auth, /, *, controller)``. It
resolves the exact user grant through the runtime's bench authorization and runs
the single Writer's ``ForgetOwner`` (which keys the client session; no raw
external identity enters a Control). Codes pass through unchanged; the forget
routes map ``intent_expired``, ``reception_stale`` and ``budget_exceeded`` to
422 ``operation_conflict``.

Forget by statement (`StatementForget`) runs on the same owner: its prepare
Searches through the controller's Search and asks the workspace's judge, and its
confirm forgets every picked memory through the same forget. An in-chat forget that asks
to forget something runs inside ``chat_watch`` when one is given (the agent layer reads
there what it takes of the kept secrets, ``quotemem.agent.admin``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence, Set
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from typing import Final, Literal, cast, get_args

from quotemem.api.bench_search import bench_ranked
from quotemem.api.bench_service import SearchOperation
from quotemem.api.memory_forget import (
    MAX_READ_REQUESTS,
    SPELLING_HELP,
    ForgetStatementAffectedV1,
    ForgetStatementOutcomeV1,
    MemoryForgetPreparedV2,
    MemoryForgetPrepareRequestV1,
    MemoryForgetReadRequestV1,
    MemoryForgetReadResponseV1,
    MemoryForgetRequestV1,
    MemoryForgetResponseV2,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
    MemoryForgetStatementRequestV1,
    MemoryForgetStatementResponseV1,
)
from quotemem.core import privacy_epoch
from quotemem.core.bootstrap import InitializedWorkspace
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetReceiptV3
from quotemem.core.forget_pick import MAX_FORGET_STATEMENT_CHARS
from quotemem.core.identity import (
    ArtifactId,
    ContentBindingDigest,
    IntegrityDigest,
    forget_turn_binding,
    integrity_digest,
    scope_id,
)
from quotemem.core.query import ScopeV1
from quotemem.forget.parse import (
    HIDDEN_TTL_MS,
    READ_TTL_MS,
    issued_request,
    read_add_requests,
    read_record,
)
from quotemem.forget.plan import VALUE
from quotemem.forget_kernel.api import PublicRemainKind, Surface
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.ingestion.early_parts import known_early
from quotemem.providers.auth import AuthRequest, PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.auth import BenchExactUserAuth
from quotemem.service.forget_hooks import (
    REQUEST_FOUND,
    REQUEST_NOT_FOUND,
    REQUEST_UNSURE,
    VETO_CLEAR,
    AddReadSource,
    LocalInput,
    ReadIdentity,
    ReadRequest,
    Refusal,
    RemainRef,
    VerdictInput,
    facts_of,
    local,
    run_of,
    verdict,
)
from quotemem.service.forget_receipt import project_add_forget_receipt, project_statement_replay
from quotemem.service.forget_resume import restore_statement_resume
from quotemem.service.forget_sequence import (
    WriterStore,
    armed_run,
    commit_seq,
    prepare_facts,
    registered_user,
    told_before,
)
from quotemem.service.forget_statement import (
    PREPARE_ATTEMPTS,
    ChatForgetOutcome,
    ChatForgetRequest,
    StatementForget,
)
from quotemem.service.request_key import (
    MAX_REMAINS,
    ForgetRemainV1,
    IssuedKeys,
    MemoryForgetResponseV3,
    RemainKind,
    RequestKey,
    mint,
    prepare_binding,
    turn_context,
)
from quotemem.store.add_outcome import read_admitted_add
from quotemem.store.erasure_gate import gate_for, hold_generation
from quotemem.store.forget_ledger import (
    NOTHING_MATCHED,
    TERMINAL,
    WHICH_ONE,
    ForgetPlanV2,
    ForgetTurnCoordinate,
    LedgerError,
    ledger_of,
)
from quotemem.store.forget_run import ForgetOwner, workspace_embedding
from quotemem.store.read_model import StoreReadModel
from quotemem.store.records_scrub import queue_queries
from quotemem.store.writer import Writer

type ChatWatch = Callable[[str, str, str], AbstractContextManager[object]]
"""What runs around one in-chat forget run that asks to forget something, given the Add's
user, session and request ids."""


def read_answer[Key: str](
    text: str, found: Sequence[ReadRequest], key: Callable[[tuple[int, int]], Key], now_ms: int,
    *, on_settled: Callable[[Key, ReadRequest], None] | None = None,
) -> MemoryForgetReadResponseV1:
    """Project the settled requests and any unresolved visibility hold to the HTTP response.

    Every displayed request carries its sentence's byte range in ``text`` and its issued key.
    When the read is unsure, the shown sentences cannot be used to prepare a forget.
    """
    requests: list[dict[str, object]] = []
    settled = [row for row in found if row.status == REQUEST_FOUND]
    unsure = [row for row in found if row.status == REQUEST_UNSURE]
    byte_length = len(text.encode("utf-8"))
    for row in (settled or unsure)[:MAX_READ_REQUESTS]:
        span = (row.sentence.byte_start, row.sentence.byte_end)
        if not 0 <= span[0] < span[1] <= byte_length:
            raise QuoteMemError("binding_mismatch", "The read lost its original sentence")
        request_key = key(span)
        if row.status == REQUEST_FOUND and on_settled is not None:
            on_settled(request_key, row)
        statement = row.statement
        if row.status == REQUEST_UNSURE:
            statement = text.encode("utf-8")[span[0]:row.hold_end].decode("utf-8")
        requests.append({
            "statement": statement[:MAX_FORGET_STATEMENT_CHARS], "request_key": request_key,
            "kind": row.kind if row.status == REQUEST_FOUND else None,
            "sentence": {"start": span[0], "end": span[1]},
            "refers_back": row.refers_back,
            "keeps_rest": row.keeps_rest if row.settled else row.hold_end < span[1]})
    status = REQUEST_FOUND if settled else REQUEST_UNSURE if unsure else REQUEST_NOT_FOUND
    until = None if not unsure else datetime.fromtimestamp(
        (now_ms + HIDDEN_TTL_MS) / 1000, UTC).isoformat(timespec="seconds").replace(
        "+00:00", "Z")
    return MemoryForgetReadResponseV1.model_validate(
        {"status": status, "requests": requests, "hide_until": until})


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


_VERIFIED_OUTCOME: Final = "verified"
_EARLIER_OUTCOME: Final = "forgotten_earlier"

@dataclass(frozen=True, slots=True)
class _AddForgetRead:
    """One request in original Add order, with a proved reading or a durable reservation."""

    key: ContentBindingDigest
    statement: str = field(repr=False)
    turn: ForgetTurnCoordinate | None
    reading: ReadRequest | None = field(default=None, repr=False)
    plan: ForgetPlanV2 | None = None


def _unread() -> str | None:
    """The message before one that another speaker's message precedes: none of the user's."""
    return None


def _is_user_role(role: str) -> bool:
    return role == "user"


def _has_forget_turn(request: AddRequestV1) -> bool:
    """Check whether the Add can resolve its user's message turn."""
    return any(
        _is_user_role(message.role)
        and message.forget_turn_key is not None
        and message.speaker is None
        and message.source_participant is None
        for message in request.messages
    )


class ForgetService:
    """The single Writer's forget owner behind the prepare/confirm routes.

    Args:
        ready: The runtime's initialized workspace (its sole Writer and providers).
        publisher: The runtime's one read-model publisher.
        auth: The runtime's exact-user authorization.
        controller: The runtime's Add controller. Accepted for the seam; the
            erasure fence itself refuses its owners' writes in the fenced scope
            (``erasure_in_progress``), and forget admission refuses while a
            finalize lease is preparing or held there (the Add owner handles cancellation).
            Its ``search`` is the Search forget by statement runs.
        clock: The trusted millisecond clock.
        chat_watch: Runs around each in-chat forget run of an Add that asks to forget
            something, before it reads or changes anything and after it ends.
    """

    def __init__(
        self, ready: InitializedWorkspace, publisher: StoreReadModel,
        auth: BenchExactUserAuth, /, *, controller: object = None,
        clock: Callable[[], int] | None = None, chat_watch: ChatWatch | None = None,
    ) -> None:
        self._writer: Writer = ready.writer
        self._chat_watch = chat_watch
        self._auth = auth
        self._controller = controller
        self._clock: Callable[[], int] = clock or _now_ms
        self._issued_keys = IssuedKeys(
            lambda purpose, value: WriterStore(self._writer, self._now).bind_content(
                purpose, value), self._now, READ_TTL_MS)
        self._owner = ForgetOwner(ready.writer, publisher, clock=self._now)
        # Each tombstone keeps the vectors of what its statement states as its values, embedded
        # before the forget answers, so a later text saying a value in other words is read
        # without sending anything forgotten (``forget_admission.value_near``).
        self._owner.embed_values_with(
            lambda texts: workspace_embedding(ready.writer, ready.providers.embedding, texts))
        if self._owner.forgets_completely():
            embedder = ready.providers.embedding
            # A complete forget's run embeds the readable rest of each part it withholds
            # bytes of, so Search still finds those bytes (``ForgetRemainderV1``).
            self._owner.embed_remainders_with(
                lambda texts: workspace_embedding(ready.writer, embedder, texts))
        self._ready = ready
        self._statements: StatementForget | None = None

    def _now(self) -> int:
        return self._clock()

    def _statement_forget(self) -> StatementForget:
        """Forget by statement over the controller's Search and the workspace's judge provider.

        Built at its first use. A memory forget touches the providers only in a complete
        (``agent``) workspace: its prepare asks the judge what states the forgotten fact
        (``StatementForget.memory_plan``) and its run embeds the readable rest of what it
        withholds (``ForgetRemainderV1``).
        """
        if self._statements is None:
            search = getattr(self._controller, "search", None)
            # The interactive Search withholds what forget requests name; a forget must
            # find it, so it searches with the bench ranking (``bench_ranked``).
            self._statements = StatementForget(
                self._writer, self._owner,
                search=None if search is None else bench_ranked(cast(SearchOperation, search)),
                provider=self._ready.providers.inference, clock=self._now,
                embedder=self._ready.providers.embedding,
            )
        return self._statements

    def _scope(self, user_id: str) -> tuple[ScopeV1, PrincipalGrant]:
        scope = ScopeV1(scope_kind="user", scope_id=scope_id("user", user_id))
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._now()))
        return scope, grant

    def _scope_state(self, scope: ScopeV1) -> bool:
        """Whether a maintenance successor holds the scope after the forget."""
        return any(
            str(row["key"]).startswith(f"maintenance:{scope.scope_id}:")
            for row in self._writer.indexed_reader().scope_fences(scope.scope_id)
        )

    def prepare_memory_forget(
        self, request: MemoryForgetPrepareRequestV1,
    ) -> MemoryForgetPreparedV2:
        """Bind an intent to the selected head and disclose the retention, and in a
        complete (``agent``) workspace every other memory the forget takes or may leave
        unreadable (``ForgetOwner.affected``). A complete forget also withholds the sentences
        that state or name what it forgets and the assistant's echoes of it
        (``StatementForget.memory_sentences``), as a forget by statement does, and refuses
        with the retryable ``provider_unavailable`` when the judge cannot settle what else
        tells the fact (``StatementForget.memory_plan``)."""
        scope, grant = self._scope(request.user_id)
        # Never a preview of what an accepted forget of the scope is taking: the prepare
        # waits for it, and builds again when another is accepted or finishes meanwhile.
        for _ in range(PREPARE_ATTEMPTS):
            # The generation is the one read when nothing was withheld (`wait_unheld`).
            noted = (self._owner.wait_unheld(scope), self._epoch(scope))
            with self._writer.reading_revisions():
                prepared = self._prepare_memory(scope, grant, request)
            if self._marks(scope) == noted:
                self._suspend_early(scope, prepared.expires_at,
                                    _memory_plan(prepared.confirmation.intent_key))
                return prepared
        raise QuoteMemError("erasure_in_progress", "Forgets of the scope kept changing the plan")

    def _epoch(self, scope: ScopeV1) -> int:
        """The scope's ``erase_epoch``; -1 for a scope nothing was received in yet."""
        key = f"erase_epoch:{scope.scope_id}"
        with self._writer.write_scope():
            return -1 if self._writer.get_control(key) is None else self._writer.get_counter(key)

    def _marks(self, scope: ScopeV1) -> tuple[int, int]:
        """The scope's hold generation and ``erase_epoch`` (`prepare_memory_forget`)."""
        return hold_generation(self._writer, scope.scope_id), self._epoch(scope)

    def _prepare_memory(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetPrepareRequestV1,
    ) -> MemoryForgetPreparedV2:
        """One build of `prepare_memory_forget`'s answer."""
        complete = self._owner.forgets_completely()
        # The commit read before the scope is: the confirmation checks what was stored after
        # it (``StatementForget.memory_swept``).
        read_seq = self._statement_forget().read_point() if complete else None
        plan = (self._statement_forget().memory_plan(scope, request.memory_id)
                if complete and not request.local_only else None)
        allowed = frozenset[str]() if plan is None else plan.allowed
        restating: list[QuoteSpanV1] = [] if plan is None else list(plan.sentences.spans)
        # A complete prepare names everything its forget takes before the user confirms,
        # and the forget refuses to take anything else (``ForgetOwner.prepare``'s ``listed``).
        found = [] if not complete else self._owner.affected(
            scope, [request.memory_id], restating=restating, allowed=allowed)
        prepared = self._owner.prepare(
            scope, grant, session_id=request.client_session_id,
            memory_id=request.memory_id, expected_revision_id=request.expected_revision_id,
            restating=restating,
            local_only=request.local_only, allowed=sorted(allowed) if complete else None,
            listed=[request.memory_id, *(row[0] for row in found)] if complete else None,
        )
        if forget_hooks.wants_facts():
            forget_hooks.prepared(prepare_facts(
                self._writer, scope, clock=self._now, route="by_id", plan_ref=prepared.intent_key,
                read_seq=commit_seq(self._writer) if read_seq is None else read_seq,
                take=[(request.memory_id, request.expected_revision_id)],
                withheld=restating))
        if plan is not None:
            self._statement_forget().remember_memory_plan(
                scope, prepared.intent_key, prepared.expires_at, plan.sentences,
                {request.memory_id, *plan.chain}, read_seq=read_seq)
        confirmation = MemoryForgetRequestV1(
            schema_version=1, user_id=request.user_id,
            client_session_id=request.client_session_id, request_id=request.request_id,
            memory_id=prepared.memory_id, expected_revision_id=prepared.expected_revision_id,
            expected_content_hash=IntegrityDigest(prepared.expected_content_hash),
            intent_key=prepared.intent_key, local_only=request.local_only,
        )
        affected = [ForgetStatementAffectedV1(memory_id=memory_id, effect=effect,
                                              statement=statement)
                    for memory_id, effect, statement in found]
        return MemoryForgetPreparedV2(confirmation=confirmation, expires_at=prepared.expires_at,
                                      affected=affected)

    def forget_memory(
        self, request: MemoryForgetRequestV1,
    ) -> MemoryForgetResponseV2 | MemoryForgetResponseV3:
        """Forget one memory; a repeated confirm returns the original verified receipt.

        A complete (``agent``) forget returns it only once what was stored after its prepare
        read the scope was checked against its tombstones (``StatementForget.memory_swept``);
        when the judge cannot answer it raises ``provider_unavailable`` (its route answers
        the retryable ``service_unhealthy``), and the same confirmation sent again checks
        again."""
        scope, grant = self._scope(request.user_id)
        started = self._now()
        self._purge_early(scope)
        digest = integrity_digest(request.model_dump(mode="json"))
        try:
            with (self._writer.reading_revisions(), self._owner.refusing(request.intent_key),
                  forget_hooks.applying()):
                with armed_run(self._writer, self._owner, scope, route="by_id",
                               plan_ref=request.intent_key, clock=self._now):
                    outcome = self._owner.forget(
                        scope, grant, session_id=request.client_session_id,
                        memory_id=request.memory_id,
                        expected_revision_id=request.expected_revision_id,
                        expected_content_hash=str(request.expected_content_hash),
                        intent=request.intent_key, local_only=request.local_only,
                    )
                    kept_values: tuple[forget_hooks.SpanRef, ...] = ()
                    if request.local_only:
                        forget_hooks.applied(self._statement_forget().local_memory_remains(
                            scope, request.memory_id, outcome))
                    elif self._owner.forgets_completely():
                        # What was stored after the prepare read the scope is checked against
                        # the forget's tombstones while its plan is still kept.
                        kept_values = self._statement_forget().memory_swept(
                            scope, lambda: self._scope(request.user_id)[1],
                            user_id=request.user_id, session_id=request.client_session_id,
                            intent_key=request.intent_key, outcome=outcome)
                        # What the prepare judged and kept stays found under the names this
                        # forget stamped.
                        self._statement_forget().record_memory_plan(
                            scope, request.intent_key, started)
                veto = verdict(VerdictInput(
                    "by_id", "by_id", scope.scope_id, request.intent_key, (request.memory_id,),
                    facts_of(request.intent_key), store=WriterStore(self._writer, self._now),
                    kept_values=kept_values),
                    True) if forget_hooks.verdict_wanted("by_id") else VETO_CLEAR
        except Refusal as refused:
            # A hook refused the forget: a final incomplete answer of what it refused, with no
            # receipt (nothing was erased); its intent expired (`ForgetOwner.refusing`).
            return MemoryForgetResponseV3(
                status="incomplete", request_digest=digest,
                scope_state="maintenance_pending" if self._scope_state(scope) else "ready",
                remains=_refused_remains(refused, request.memory_id),
                local=local(LocalInput("by_id", scope.scope_id, request.intent_key)))
        state = local(LocalInput("by_id", scope.scope_id, request.intent_key))
        if veto.clear:
            self._lift_early(scope, _memory_plan(request.intent_key))
        receipt_ref = ArtifactId(outcome.receipt_ref)
        scope_state: Literal["ready", "maintenance_pending"] = (
            "maintenance_pending" if self._scope_state(scope) else "ready")
        if veto.clear and state is None:
            return MemoryForgetResponseV2(
                request_digest=digest, controller_run_id=outcome.controller_run_id,
                receipt_ref=receipt_ref, receipt=outcome.receipt, scope_state=scope_state)
        # A hook found something of it left, or gave the answer its local check: the next
        # response version says so (``service/request_key.py``).
        remains = [ForgetRemainV1(surface=remain.surface, row_ref=remain.row_ref,
                                  kind=_remain_kind(remain.kind), count=remain.count)
                   for remain in veto.remains[:MAX_REMAINS]]
        if not veto.clear and not remains:
            remains = [ForgetRemainV1(surface="memory", row_ref=request.memory_id,
                                      kind="unchecked")]
        return MemoryForgetResponseV3(
            status="verified" if veto.clear else "incomplete", request_digest=digest,
            controller_run_id=outcome.controller_run_id, receipt_ref=receipt_ref,
            receipt=outcome.receipt, scope_state=scope_state, remains=remains, local=state)

    def forget_deleted(self, user_id: str, memory_id: str, revision_id: str,
                       session_id: str, *, page: Sequence[str] = ()) -> None:
        """Forget one memory of a user being deleted (``agent.admin``'s ``delete_user``) by the
        store's forget alone.

        A deletion forgets every memory of the user and then erases every source, so nothing
        of the user stays for a forget's other steps to judge or keep: no plan of the sentences
        that restate the memory (the erase removes every sentence), no replacer (each memory
        goes in its own turn: ``support_only``), no remainder of a part it withholds embedded
        for Search (the erase removes the part), no value of a tombstone, no check of what was
        stored after the prepare (consent is withdrawn first, so nothing was), no kept record
        and no verdict over the scope's surfaces (the deletion's report counts what remains).
        Each of those reads the whole scope, which made a deletion quadratic in the user's
        history. Only a service a deletion made for itself calls this: it stops embedding
        remainders and values.

        Raises:
            QuoteMemError: As ``ForgetOwner.prepare`` and ``ForgetOwner.forget``.
        """
        scope, grant = self._scope(user_id)
        self._owner.embed_remainders_with(None)
        self._owner.embed_values_with(None)
        prepared = self._owner.prepare(scope, grant, session_id=session_id,
                                       memory_id=memory_id, expected_revision_id=revision_id,
                                       support_only=True, deletes=page)
        self._owner.forget(scope, grant, session_id=session_id, memory_id=memory_id,
                           expected_revision_id=revision_id,
                           expected_content_hash=prepared.expected_content_hash,
                           intent=prepared.intent_key)

    def prepare_statement_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1:
        """Search the statement, let the judge pick, and return the plan to confirm."""
        scope, grant = self._scope(request.user_id)
        statements = self._statement_forget()
        key = request.request_key
        if key is None:
            with self._writer.reading_revisions():
                prepared = statements.prepare(scope, grant, request)
        else:
            ledger = ledger_of(self._writer, self._now)
            try:
                checkpoint = ledger.lookup_request(scope.scope_id, key)
            except LedgerError as error:
                raise QuoteMemError(
                    "operation_conflict", "The forget request is unavailable",
                ) from error
            if checkpoint is None:
                turn, read = self._issued_keys.resolve(
                    key, scope_id=scope.scope_id, session_id=request.client_session_id,
                    statement=request.statement)
                reading = issued_request(
                    read, key, scope.scope_id, turn.binding, request.statement,
                    WriterStore(self._writer, self._now).bind_content)
                if reading is None:
                    raise QuoteMemError(
                        "binding_mismatch",
                        "Prepare requires a matching read of the original message")
                with self._writer.reading_revisions():
                    result = statements.prepare_keyed(
                        scope, grant, request, reading=reading, turn=turn, issued=read)
                if isinstance(result, MemoryForgetStatementPreparedV1):
                    prepared = result.model_copy(update={"request_key": key})
                else:
                    prepared = self._keyed_prepare_reply(scope, request, result.plan)
            else:
                prepared = self._keyed_prepare_reply(scope, request, checkpoint)
        if prepared.status == "confirmation_required" and prepared.expires_at is not None:
            self._suspend_early(scope, prepared.expires_at, _statement_plan(
                "" if prepared.confirmation is None else prepared.confirmation.plan_binding))
        return prepared

    def _keyed_prepare_reply(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1, plan: ForgetPlanV2,
    ) -> MemoryForgetStatementPreparedV1:
        expected = prepare_binding(
            self._writer.bind_content, scope_id=scope.scope_id, user_id=request.user_id,
            session_id=request.client_session_id, statement=request.statement,
        )
        if plan.request_key != request.request_key or plan.request_binding != expected:
            raise QuoteMemError("binding_mismatch", "Prepare requires a matching prior request")
        if plan.state in (NOTHING_MATCHED, WHICH_ONE):
            return MemoryForgetStatementPreparedV1(
                status=plan.state, confirmation=None, expires_at=None, candidates=[],
                decision=None, request_key=plan.request_key,
            )
        confirmation = restore_statement_resume(
            self._writer, scope, ContentBindingDigest(plan.plan_id), user_id=request.user_id,
            client_session_id=request.client_session_id, clock=self._now,
        )
        if confirmation is not None:
            return MemoryForgetStatementPreparedV1(
                status="confirmation_required", confirmation=confirmation,
                expires_at=confirmation.expires_at, candidates=[], decision=None,
                request_key=plan.request_key,
            )
        ledger = ledger_of(self._writer, self._now)
        retained = ledger.plan(scope.scope_id, plan.plan_id)
        if retained is not None:
            scope_state = "maintenance_pending" if self._scope_state(scope) else "ready"
            receipt = project_statement_replay(retained, scope_state=scope_state)
            if receipt is not None:
                receipt = receipt.model_copy(update={
                    "outcomes": self._with_receipts(receipt.outcomes)})
                return MemoryForgetStatementPreparedV1(
                    status="completed", confirmation=None, expires_at=None, candidates=[],
                    decision=None, request_key=plan.request_key, receipt=receipt,
                )
        raise QuoteMemError("intent_expired", "The keyed statement confirmation is unavailable")

    def _with_receipts(self, rows: Sequence[ForgetStatementOutcomeV1],
                       ) -> list[ForgetStatementOutcomeV1]:
        """Restore the original receipts from the references held by a replay."""
        outcomes: list[ForgetStatementOutcomeV1] = []
        for outcome in rows:
            ref = outcome.receipt_ref
            if outcome.receipt is None and ref is not None and (
                    self._writer.get_row("artifact", ref) is not None):
                original = self._writer.read_logical(ref, "receipt")
                if isinstance(original, ForgetReceiptV3):
                    outcome = outcome.model_copy(update={"receipt": original})
            outcomes.append(outcome)
        return outcomes

    def _suspend_early(self, scope: ScopeV1, until: int, plan: str) -> None:
        """A planned forget hides the scope's unstored parts until it is carried out
        (`_lift_early`) or its plan expires."""
        if (early := known_early(self._writer)) is not None:
            early.suspend(scope.scope_id, until, plan)

    def _lift_early(self, scope: ScopeV1, plan: str) -> None:
        """A planned forget was carried out: it hides the scope's unstored parts no more."""
        if (early := known_early(self._writer)) is not None:
            early.lift(scope.scope_id, plan)

    def _purge_early(self, scope: ScopeV1) -> None:
        """A forget that runs hides the scope's present unstored parts for good."""
        if (early := known_early(self._writer)) is not None:
            early.purge(scope.scope_id)

    @contextmanager
    def _hiding_queries(self, scope: ScopeV1) -> Iterator[None]:
        """However the forget inside ends, also with nothing or not all forgotten, queue the
        words of the scope's earlier Search queries to leave the store (`queue_queries`): the
        plugins searched with the message that asks to forget before this forget."""
        try:
            yield
        finally:
            queue_queries(self._writer, scope.scope_id, now=self._now())

    def forget_in_chat(
        self, *, user_id: str, session_id: str, statements: Sequence[str],
        request_id: str | None = None, whole: Set[str] = frozenset(),
        names: Set[str] = frozenset(), attributes: Set[str] = frozenset(),
    ) -> ChatForgetOutcome:
        """Forget what one Add's in-chat requests ask to forget (``StatementForget.chat_forget``);
        those of ``whole`` ask for all of who or what they name, those of ``names`` for a name.
        """
        # Its erasure takes the scope's erasure turn and changes its forget state, and either
        # hides the scope's unstored parts (``ingestion/early_parts.py``); a check that
        # forgets nothing leaves them.
        scope, _ = self._scope(user_id)
        watch = self._chat_watch
        with (watch(user_id, session_id, request_id)
              if watch is not None and statements and request_id is not None
              else nullcontext()) as ready:
            if ready is False:
                # Its values could not be hidden first: the forget does not run (the agent
                # layer answers its requests ``not_done``).
                return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0, calls=0)
            try:
                with self._hiding_queries(scope) if statements else nullcontext(), (
                        self._owner.refusing()), forget_hooks.applying():
                    with run_of(None):
                        outcome = self._statement_forget().chat_forget(
                            scope, lambda: self._scope(user_id)[1], user_id=user_id,
                            session_id=session_id, statements=statements,
                            request_id=request_id, whole=whole, names=names, attributes=attributes)
                    if (outcome.forgotten or outcome.withheld) and \
                            forget_hooks.verdict_wanted("in_chat"):
                        plan_ref = f"chat:{session_id}:{request_id}"
                        veto = verdict(VerdictInput(
                            "in_chat", "in_chat", scope.scope_id, plan_ref, (),
                            facts_of(plan_ref), store=WriterStore(self._writer, self._now)),
                            True)
                        if not veto.clear:
                            return replace(outcome, veto=veto)
            except Refusal:
                # A hook refused the forget's apply: it ends here and forgets nothing more;
                # the intents it prepared expired (`ForgetOwner.refusing`).
                return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0, calls=0)
        return outcome

    def forget_add_request(self, request: AddRequestV1) -> ChatForgetOutcome | None:
        """Carry out the settled requests of a completed Add using its own authorization.

        Args:
            request: The exact Add whose admission proved the user-message readings.

        Returns:
            The keyed Add's effects, or None when the native chat executor owns the Add.

        Raises:
            QuoteMemError: The scope or a prepared operation moved before it could be applied.
        """
        if not _has_forget_turn(request):
            return None
        scope, grant = self._scope(request.user_id)
        reads = self._add_forget_reads(scope, request, include_staged=True)
        if not any(row.turn is not None for row in reads):
            return None
        watch = self._chat_watch
        with (watch(request.user_id, request.session_id, request.request_id)
              if watch is not None else nullcontext()) as ready, (
                  self._hiding_queries(scope) if ready is not False else nullcontext()), (
                  gate_for(self._writer).operation(scope.scope_id, [row.key for row in reads])
                  if ready is not False else nullcontext()):
            if ready is False:
                return ChatForgetOutcome(forgotten=0, changed=0, marked=0, withdrawn=0, calls=0)
            statements = self._statement_forget()
            read_point = statements.read_point()
            confirmations: list[MemoryForgetStatementRequestV1] = []
            pending_parts: list[tuple[ForgetTurnCoordinate, ContentBindingDigest, str]] = []
            calls = 0
            ledger = ledger_of(self._writer, self._now)
            # The Add's reads withhold its requests by these ranges from here on.
            statements.keep_request_parts(scope, request.session_id, request.request_id)
            witnesses = statements.add_witnesses(scope, request.session_id, request.request_id)
            for row in reads:
                try:
                    checkpoint = ledger.lookup_request(scope.scope_id, row.key, turn=row.turn)
                except LedgerError as error:
                    raise QuoteMemError("operation_conflict", str(error)) from error
                if checkpoint is None:
                    if row.reading is None:
                        continue
                    statement = row.reading.statement[:MAX_FORGET_STATEMENT_CHARS]
                    prepared = statements.prepare_keyed(
                        scope, grant, MemoryForgetStatementPrepareRequestV1(
                            schema_version=1, user_id=request.user_id,
                            client_session_id=request.session_id, request_id=row.key,
                            statement=statement, request_key=row.key,
                        ), reading=row.reading, from_add=True, turn=row.turn,
                        add_id=request.request_id,
                    )
                    if isinstance(prepared, MemoryForgetStatementPreparedV1):
                        if prepared.calls is not None:
                            calls += prepared.calls.judge
                        if prepared.confirmation is not None:
                            confirmations.append(prepared.confirmation)
                        continue
                    checkpoint = prepared.plan
                if (checkpoint.state == NOTHING_MATCHED and not checkpoint.from_add
                        and row.turn is not None and row.reading is not None
                        and row.reading.kind == VALUE and not row.reading.refers_back
                        and row.reading.replacement is not None
                        and row.reading.replacement.byte_start == row.turn.sentence_start):
                    pending_parts.append((row.turn, row.key, row.reading.statement))
                if checkpoint.state in TERMINAL or not checkpoint.from_add:
                    continue
                confirmation = restore_statement_resume(
                    self._writer, scope, ContentBindingDigest(checkpoint.plan_id),
                    user_id=request.user_id, client_session_id=request.session_id, clock=self._now,
                )
                if confirmation is None:
                    raise QuoteMemError("operation_conflict", "The Add forget plan cannot resume")
                confirmations.append(confirmation)
            if confirmations and read_point != statements.read_point():
                raise QuoteMemError(
                    "operation_conflict", "The scope changed during Add forget prepare",
                )

            created = (statements._created_by(  # pyright: ignore[reportPrivateUsage]
                scope, request.request_id) if confirmations else set[str]())
            forgotten = withheld = 0
            erasing = bool(confirmations or pending_parts)
            with self._owner.erasure_turn(scope, patient=True) if erasing else nullcontext():
                for confirmation in confirmations:
                    result = self.forget_statement(confirmation)
                    forgotten += result.forgotten or 0
                    withheld += result.withheld_spans or 0
                for turn, key, statement in pending_parts:
                    withheld += statements.withhold_added_request(
                        scope, grant, request, turn, key, statement)
            taken = len(created - statements._created_by(  # pyright: ignore[reportPrivateUsage]
                scope, request.request_id)) if created else 0
        # The normal confirmation sweeps its own tombstones. The Add still checks
        # for restatements of older tombstones, including the zero-statement case.
        swept = self.forget_in_chat(
            user_id=request.user_id, session_id=request.session_id,
            request_id=request.request_id, statements=(),
        )
        unmatched = {row.reading.statement for row in reads if row.reading is not None and (
            plan := ledger.lookup_request(scope.scope_id, row.key, turn=row.turn)) is not None
            and plan.state in (NOTHING_MATCHED, WHICH_ONE)}
        if unmatched:
            statements.keep_request_parts(
                scope, request.session_id, request.request_id, unmatched)
        # The plugin may already have confirmed its plan before the Add.
        # A later sweep cannot turn loss of the new assertion into success.
        lost = statements.lost_assertions(scope, witnesses)
        _, kept_taken = statements.add_forgets(scope, request.request_id, ())
        if taken or lost:
            _, kept_taken = statements._record_add(  # pyright: ignore[reportPrivateUsage]
                scope, request.request_id, [ChatForgetRequest(
                    statement=row.key, status="incomplete", lost=tuple(lost), forgotten=0,
                    bundled=len(lost), earlier=False, withheld=0) for row in reads if lost],
                swept.taken + taken,
            )
        return replace(swept, forgotten=swept.forgotten + forgotten,
                       withheld=swept.withheld + withheld, calls=swept.calls + calls,
                       taken=max(swept.taken, kept_taken))

    def add_request_forgets(self, request: AddRequestV1) -> list[dict[str, object]] | None:
        """Report retained effects for the exact Add turn without sending provider inputs.

        Args:
            request: The Add whose requests are being reported.

        Returns:
            Keyed report rows in original message and sentence order, or None when the
            established chat report owns the result.
        """
        if not _has_forget_turn(request):
            return None
        scope, _ = self._scope(request.user_id)
        reads = self._add_forget_reads(scope, request, include_staged=False)
        if not any(row.turn is not None for row in reads):
            return None
        reports: list[dict[str, object]] = []
        saved, _ = self._statement_forget().add_forgets(
            scope, request.request_id, [row.key for row in reads])
        for row, result in zip(reads, saved, strict=True):
            checkpoint = row.plan
            receipt = None if checkpoint is None else project_add_forget_receipt(
                checkpoint, request_key=row.key, plugin_handled=not checkpoint.from_add,
            )
            if receipt is None:
                reports.append({
                    "request": row.statement, "request_key": row.key, "status": "pending",
                    "forgotten": 0, "withheld_spans": 0, "bundled": 0, "earlier": False,
                })
                continue
            remains = list(receipt.remains)
            named = {r.row_ref for r in remains if r.surface == Surface.MEMORY_HEAD.value}
            extra = [ForgetRemainV1(surface=Surface.MEMORY_HEAD.value, row_ref=mid,
                                    kind="bundled") for mid in result.lost if mid not in named]
            reports.append({
                "request": row.statement, "request_key": receipt.request_key,
                "status": "incomplete" if result.lost else receipt.status,
                "forgotten": receipt.forgotten,
                "withheld_spans": receipt.withheld, "earlier": receipt.earlier,
                "bundled": sum(remain.count for remain in (*remains, *extra)
                               if remain.kind == PublicRemainKind.BUNDLED.value),
                "receipt": receipt.receipt.model_dump(mode="json"),
                "remains": [remain.model_dump(mode="json") for remain in (*remains, *extra)],
            })
            unmatched = receipt.status == NOTHING_MATCHED
            if receipt.incomplete is not None or unmatched:
                with self._writer.mutex:
                    matches = self._statement_forget().readable_spellings(
                        scope, row.statement, unmatched=unmatched)
                if matches:
                    reports[-1].update(possible_matches=matches, message=SPELLING_HELP)
        return reports

    def _add_forget_reads(
        self, scope: ScopeV1, request: AddRequestV1, *, include_staged: bool,
    ) -> list[_AddForgetRead]:
        """Join the kept readings of the Add's messages to the plans reserved for them."""
        store = WriterStore(self._writer, self._now)
        ledger = ledger_of(self._writer, self._now)
        messages: list[tuple[str, AddReadSource]] = []
        before: Callable[[], str | None] = partial(
            told_before, store, scope, request.session_id, request.request_id)
        for ordinal, message in enumerate(request.messages):
            if not _is_user_role(message.role):
                continue
            if message.speaker is not None or message.source_participant is not None:
                before = _unread
                continue
            tag = message.forget_turn_key
            messages.append((message.content, AddReadSource(
                None if tag is None else forget_turn_binding(
                    store.bind_content, scope.scope_id, request.session_id, tag,
                    message.content),
                request.session_id, request.request_id, ordinal, before)))
            before = partial(str, message.content)
        sources = {source.ordinal: source for _, source in messages}
        try:
            ordered: dict[ContentBindingDigest, _AddForgetRead] = {}
            for row in read_add_requests(scope.scope_id, messages, store, ask=include_staged):
                binding = sources[row.message_ordinal].turn_binding
                turn = None if binding is None else ForgetTurnCoordinate(
                    binding=ContentBindingDigest(binding), context=row.context,
                    sentence_start=row.entry.sentence_start)
                ordered.setdefault(row.request_key, _AddForgetRead(
                    row.request_key, row.sentence, turn, row.reading,
                    ledger.lookup_request(scope.scope_id, row.request_key, turn=turn)))
        except LedgerError as error:
            raise QuoteMemError("operation_conflict", str(error)) from error
        return list(ordered.values())

    def read_forget_requests(
        self, request: MemoryForgetReadRequestV1,
    ) -> MemoryForgetReadResponseV1:
        """What one user message asks to forget, as the request parse reads it
        (`forget_hooks.read_requested`), each request keyed over its sentence's UTF-8 bytes in
        the text (``request_key.mint``). An empty message asks nothing and calls nothing.

        Raises:
            QuoteMemError: ``provider_unavailable`` when no parse can read it,
                or ``binding_mismatch`` if the privacy epoch changed before issuing a key.
        """
        if not request.text.strip():
            return MemoryForgetReadResponseV1(status=REQUEST_NOT_FOUND, requests=[],
                                              hide_until=None)
        epoch = privacy_epoch.current()
        scope, _ = self._scope(request.user_id)
        store = WriterStore(self._writer, self._now)
        read = forget_hooks.read_requested(scope.scope_kind, scope.scope_id, request.text,
                                           request.previous, store, identity=ReadIdentity(
                                               session_id=request.client_session_id,
                                               turn_key=request.turn_key))
        if read is None:
            raise QuoteMemError("provider_unavailable", "The forget requests cannot be read now")
        text, found = read

        def key(span: tuple[int, int]) -> RequestKey:
            return mint(store.bind_content, scope_id=scope.scope_id,
                        session_id=request.client_session_id, turn_key=request.turn_key,
                        received_text=text, previous=request.previous, span=span)

        turn = ContentBindingDigest(forget_turn_binding(
            store.bind_content, scope.scope_id, request.client_session_id, request.turn_key, text))
        context = turn_context(store.bind_content, turn, request.previous)
        if epoch != privacy_epoch.current():
            raise QuoteMemError("binding_mismatch", "The request read crossed a privacy epoch")
        ledger = ledger_of(self._writer, self._now)
        read = read_record(found, key, context, len(text.encode("utf-8")))
        if read is not None and registered_user(self._writer, scope.scope_id) is not None:
            # Kept before the caller can act on it: the turn's Add reads it here. A user
            # nothing was ever stored for has no forget an Add could lose.
            kept = ledger.keep_turn(scope.scope_id, turn, read)
            read = kept if kept.context == context else read
        # A turn its Add read first keeps the keys that reading was kept under.
        first = {} if read is None else {
            entry.sentence_start: ContentBindingDigest(entry.request_key)
            for entry in read.requests}

        def keep(request_key: RequestKey, row: ReadRequest) -> None:
            assert read is not None
            self._issued_keys.keep(
                request_key, scope_id=scope.scope_id, session_id=request.client_session_id,
                statement=row.statement[:MAX_FORGET_STATEMENT_CHARS],
                turn=ForgetTurnCoordinate(binding=turn, context=context,
                                          sentence_start=row.sentence.byte_start), read=read)

        return read_answer(text, found, lambda span: first.get(span[0]) or key(span),
                           self._now(), on_settled=keep)

    def chat_requests(self, *, user_id: str, texts: Sequence[str]) -> tuple[str, ...] | None:
        """What an Add's user messages ask to forget, as the request parse reads them (the
        parse its admission read, `forget_hooks.chat_requested`); None without a reading."""
        scope, _ = self._scope(user_id)
        return forget_hooks.chat_requested(scope.scope_id, texts,
                                           WriterStore(self._writer, self._now))

    def recorded_add_forgets(self, request: AddRequestV1) -> list[ChatForgetRequest] | None:
        """Read a completed native Add's saved results without asking its parser again."""
        scope, _ = self._scope(request.user_id)
        with self._writer.mutex:
            if read_admitted_add(
                self._writer, scope, request.session_id, request.request_id,
            ) is None:
                return None
            return self._statement_forget().recorded_add_forgets(scope, request)

    def add_forgets(
        self, *, user_id: str, request_id: str, statements: Sequence[str],
    ) -> tuple[list[ChatForgetRequest], int]:
        """What one Add's in-chat forget requests came to (``agent`` mode), read only:
        each request of ``statements`` (the Add's own, ``forget_requests``'s ``complete``) in
        order, ``pending`` until its in-chat forget recorded it, and the memories the Add
        itself made that its forget took."""
        scope, _ = self._scope(user_id)
        return self._statement_forget().add_forgets(scope, request_id, statements)

    def forget_statement(
        self, request: MemoryForgetStatementRequestV1, *, recheck: bool = False,
    ) -> MemoryForgetStatementResponseV1:
        """Forget every target of the confirmed plan; resumable."""
        scope, grant = self._scope(request.user_id)
        statements = self._statement_forget()
        self._purge_early(scope)
        try:
            with (self._writer.reading_revisions(), self._hiding_queries(scope),
                  self._owner.refusing(request.span_intent), forget_hooks.applying()):
                report = (statements.confirm_report(scope, grant, request, recheck=True)
                          if recheck else statements.confirm_report(scope, grant, request))
                # What a verdict hook said remains, else what an apply transaction returned.
                left = report.remains or forget_hooks.applied_remains()
        except Refusal as refused:
            # A hook refused the forget's apply: a final incomplete answer of what it said
            # remains, never retried; the intents it prepared expired (`ForgetOwner.refusing`).
            return MemoryForgetStatementResponseV1(
                status="incomplete",
                request_digest=integrity_digest(request.model_dump(mode="json")),
                outcomes=[], scope_state="maintenance_pending" if self._scope_state(scope)
                else "ready", earlier=None, affected=[],
                remains=_refused_remains(refused, request.plan_binding, surface="plan"))
        outcomes = report.outcomes
        # The confirmation already passed the verdict hooks (``statement_confirm``).
        verified = all(row.outcome in (_VERIFIED_OUTCOME, _EARLIER_OUTCOME) for row in outcomes)
        if verified:
            # Lift the prepare's early hold when the forget verifies.
            self._lift_early(scope, _statement_plan(request.plan_binding))
        plan = ledger_of(self._writer, self._now).plan(scope.scope_id, request.plan_binding)
        return MemoryForgetStatementResponseV1(
            status="verified" if verified else "incomplete",
            request_digest=integrity_digest(request.model_dump(mode="json")),
            request_key=None if plan is None else plan.request_key,
            outcomes=self._with_receipts(outcomes),
            scope_state="maintenance_pending" if self._scope_state(scope) else "ready",
            earlier=statements.earlier(scope, request),
            forgotten=report.forgotten, withheld_spans=report.withheld,
            affected=list(report.affected), remains=[] if verified else _answer_remains(left),
        )


def _memory_plan(intent_key: str) -> str:
    """The early parts' name of a planned forget of one memory (``EarlyParts.suspend``)."""
    return f"memory:{intent_key}"


def _statement_plan(plan_binding: str) -> str:
    """The early parts' name of a planned forget by statement (``EarlyParts.suspend``)."""
    return f"statement:{plan_binding}"


def _refused_remains(refused: Refusal, row_ref: str, *,
                     surface: str = "memory") -> list[ForgetRemainV1]:
    """What a refused forget answers remains: the refusal's remains, else ``row_ref`` (the
    memory of a forget by id, the plan of a forget by statement) under the refusal's kind."""
    return _answer_remains(refused.remains) or [
        ForgetRemainV1(surface=surface, row_ref=row_ref, kind=_remain_kind(refused.kind))]


def _answer_remains(remains: Sequence[RemainRef]) -> list[ForgetRemainV1]:
    """Hook remains as a forget answer names them."""
    return [ForgetRemainV1(surface=remain.surface, row_ref=remain.row_ref,
                           kind=_remain_kind(remain.kind), count=remain.count)
            for remain in remains]


def _remain_kind(kind: str) -> RemainKind:
    """A hook's remain kind as the answer names it; one the answer does not name is
    ``unchecked``."""
    return cast(RemainKind, kind) if kind in get_args(RemainKind) else "unchecked"
