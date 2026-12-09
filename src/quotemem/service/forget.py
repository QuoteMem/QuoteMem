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
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from typing import Literal, cast, get_args

from quotemem.api.bench_search import bench_ranked
from quotemem.api.bench_service import SearchOperation
from quotemem.api.memory_forget import (
    ForgetStatementAffectedV1,
    MemoryForgetPreparedV2,
    MemoryForgetPrepareRequestV1,
    MemoryForgetRequestV1,
    MemoryForgetResponseV2,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
    MemoryForgetStatementRequestV1,
    MemoryForgetStatementResponseV1,
)
from quotemem.core.bootstrap import InitializedWorkspace
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ArtifactId, IntegrityDigest, integrity_digest, scope_id
from quotemem.core.query import ScopeV1
from quotemem.ingestion.early_parts import known_early
from quotemem.providers.auth import AuthRequest, PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.auth import BenchExactUserAuth
from quotemem.service.forget_hooks import (
    VETO_CLEAR,
    LocalInput,
    Refusal,
    RemainRef,
    VerdictInput,
    facts_of,
    local,
    run_of,
    verdict,
)
from quotemem.service.forget_sequence import (
    WriterStore,
    armed_run,
    commit_seq,
    note_user,
    prepare_facts,
)
from quotemem.service.forget_statement import (
    PREPARE_ATTEMPTS,
    ChatForgetOutcome,
    ChatForgetRequest,
    StatementForget,
)
from quotemem.service.request_key import ForgetRemainV1, MemoryForgetResponseV3, RemainKind
from quotemem.store.erasure_gate import hold_generation
from quotemem.store.forget_run import ForgetOwner, workspace_embedding
from quotemem.store.read_model import StoreReadModel
from quotemem.store.writer import Writer

type ChatWatch = Callable[[str, str, str], AbstractContextManager[object]]
"""What runs around one in-chat forget run that asks to forget something, given the Add's
user, session and request ids."""


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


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
        self._owner = ForgetOwner(ready.writer, publisher, clock=self._now)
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
        note_user(scope.scope_id, user_id)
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
                if complete else None)
        restating: list[QuoteSpanV1] = [] if plan is None else list(plan.sentences.spans)
        # A complete prepare names everything its forget takes before the user confirms,
        # and the forget refuses to take anything else (``ForgetOwner.prepare``'s ``listed``).
        found = [] if plan is None else self._owner.affected(
            scope, [request.memory_id], restating=restating, allowed=plan.allowed)
        prepared = self._owner.prepare(
            scope, grant, session_id=request.client_session_id,
            memory_id=request.memory_id, expected_revision_id=request.expected_revision_id,
            restating=restating,
            allowed=None if plan is None else sorted(plan.allowed),
            listed=None if plan is None else [request.memory_id,
                                              *(memory_id for memory_id, *_ in found)],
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
            intent_key=prepared.intent_key,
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
            with self._owner.refusing(request.intent_key), forget_hooks.applying():
                with armed_run(self._writer, self._owner, scope, route="by_id",
                               plan_ref=request.intent_key, clock=self._now):
                    outcome = self._owner.forget(
                        scope, grant, session_id=request.client_session_id,
                        memory_id=request.memory_id,
                        expected_revision_id=request.expected_revision_id,
                        expected_content_hash=str(request.expected_content_hash),
                        intent=request.intent_key,
                    )
                    if self._owner.forgets_completely():
                        # What was stored after the prepare read the scope is checked against
                        # the forget's tombstones while its plan is still kept.
                        self._statement_forget().memory_swept(
                            scope, lambda: self._scope(request.user_id)[1],
                            user_id=request.user_id, session_id=request.client_session_id,
                            intent_key=request.intent_key, outcome=outcome)
                        # What the prepare judged and kept stays found under the names this
                        # forget stamped.
                        self._statement_forget().record_memory_plan(
                            scope, request.intent_key, started)
                veto = verdict(VerdictInput(
                    "by_id", "by_id", scope.scope_id, request.intent_key, (request.memory_id,),
                    facts_of(request.intent_key), store=WriterStore(self._writer, self._now)),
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
                   for remain in veto.remains]
        if not veto.clear and not remains:
            remains = [ForgetRemainV1(surface="memory", row_ref=request.memory_id,
                                      kind="unchecked")]
        return MemoryForgetResponseV3(
            status="verified" if veto.clear else "incomplete", request_digest=digest,
            controller_run_id=outcome.controller_run_id, receipt_ref=receipt_ref,
            receipt=outcome.receipt, scope_state=scope_state, remains=remains, local=state)

    def forget_deleted(self, user_id: str, memory_id: str, revision_id: str,
                       session_id: str) -> None:
        """Forget one memory of a user being deleted (``agent.admin``'s ``delete_user``) by the
        store's forget alone.

        A deletion forgets every memory of the user and then erases every source, so nothing
        of the user stays for a forget's other steps to judge or keep: no plan of the sentences
        that restate the memory (the erase removes every sentence), no replacer (each memory
        goes in its own turn: ``support_only``), no remainder of a part it withholds embedded
        for Search (the erase removes the part), no check of what was stored after the
        prepare (consent is withdrawn first, so nothing was), no kept record and no verdict
        over the scope's surfaces (the deletion's report counts what remains). Each of those
        reads the whole scope, which made a deletion quadratic in the user's history. Only
        a service a deletion made for itself calls this: it stops embedding remainders.

        Raises:
            QuoteMemError: As ``ForgetOwner.prepare`` and ``ForgetOwner.forget``.
        """
        scope, grant = self._scope(user_id)
        self._owner.embed_remainders_with(None)
        prepared = self._owner.prepare(scope, grant, session_id=session_id,
                                       memory_id=memory_id, expected_revision_id=revision_id,
                                       support_only=True)
        self._owner.forget(scope, grant, session_id=session_id, memory_id=memory_id,
                           expected_revision_id=revision_id,
                           expected_content_hash=prepared.expected_content_hash,
                           intent=prepared.intent_key)

    def prepare_statement_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1:
        """Search the statement, let the judge pick, and return the plan to confirm."""
        scope, grant = self._scope(request.user_id)
        prepared = self._statement_forget().prepare(scope, grant, request)
        if prepared.status == "confirmation_required" and prepared.expires_at is not None:
            self._suspend_early(scope, prepared.expires_at, _statement_plan(
                "" if prepared.confirmation is None else prepared.confirmation.plan_binding))
        return prepared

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

    def forget_in_chat(
        self, *, user_id: str, session_id: str, statements: Sequence[str],
        request_id: str | None = None,
    ) -> ChatForgetOutcome:
        """Forget what one Add's in-chat requests ask to forget (``StatementForget.chat_forget``).
        """
        # Its erasure takes the scope's erasure turn and changes its forget state, and either
        # hides the scope's unstored parts (``ingestion/early_parts.py``); a check that
        # forgets nothing leaves them.
        scope, _ = self._scope(user_id)
        watch = self._chat_watch
        with (watch(user_id, session_id, request_id)
              if watch is not None and statements and request_id is not None
              else nullcontext()):
            try:
                with self._owner.refusing(), forget_hooks.applying():
                    with run_of(None):
                        outcome = self._statement_forget().chat_forget(
                            scope, lambda: self._scope(user_id)[1], user_id=user_id,
                            session_id=session_id, statements=statements,
                            request_id=request_id)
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
        self, request: MemoryForgetStatementRequestV1,
    ) -> MemoryForgetStatementResponseV1:
        """Forget every target of the confirmed plan; resumable."""
        scope, grant = self._scope(request.user_id)
        statements = self._statement_forget()
        self._purge_early(scope)
        try:
            with self._owner.refusing(request.span_intent), forget_hooks.applying():
                report = statements.confirm_report(scope, grant, request)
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
        verified = all(row.outcome in ("verified", "forgotten_earlier") for row in outcomes)
        if verified:
            # An incomplete one is confirmed again: its plan stays open until then.
            self._lift_early(scope, _statement_plan(request.plan_binding))
        return MemoryForgetStatementResponseV1(
            status="verified" if verified else "incomplete",
            request_digest=integrity_digest(request.model_dump(mode="json")),
            outcomes=list(outcomes),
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
