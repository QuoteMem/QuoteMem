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

import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import starmap
from typing import Literal, cast

from quotemem.agent.cut_values import clip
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
    unasked_notice,
)
from quotemem.api.memory_many import (
    MemoryManyConfirmV1,
    MemoryManyPreparedV1,
    MemoryManyPrepareV1,
    MemoryManyResponseV1,
    OfferedEditV1,
    SelectedMemoryV1,
)
from quotemem.core import forget_thinking, service_log
from quotemem.core.bootstrap import InitializedWorkspace
from quotemem.core.clock import now_ms as _now_ms
from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetReceiptV3, TopicSearchV1
from quotemem.core.forget_consent import PART_WHOLE, ItemRef
from quotemem.core.forget_outcome import INCOMPLETE, VERIFIED, Finding, Outcome
from quotemem.core.forget_pick import MAX_FORGET_STATEMENT_CHARS
from quotemem.core.forget_receipts import StayV1
from quotemem.core.forget_state import INTENT_TTL_MS, ForgetRewordV1
from quotemem.core.identity import (
    ArtifactId,
    ContentBindingDigest,
    IntegrityDigest,
    forget_turn_binding,
    integrity_digest,
    new_ulid,
    scope_id,
)
from quotemem.core.privacy import clause_pieces, clause_words
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import request_sentences
from quotemem.core.run_inputs import MESSAGE_ROLE_ASSISTANT
from quotemem.decide.typed_call import Send
from quotemem.forget.account import ASKS, NOTHING, Account
from quotemem.forget.effect import judge
from quotemem.forget.footprint import Settled
from quotemem.forget.guard import bound_spans
from quotemem.forget.parse import (
    command_range,
    issued_request,
    read_add_requests,
    read_record,
    request_places,
)
from quotemem.forget.request_record import (
    UNFINISHED,
    AdminFacts,
    ForgetRequestV1,
    IssuedV1,
    LeftOpen,
    ParsedRequest,
    SaidV1,
    Unread,
)
from quotemem.forget.units import CandidateRow, subtract_spans
from quotemem.forget_kernel.api import PublicRemainKind, Surface
from quotemem.forget_kernel.surfaces import one_reading
from quotemem.ingestion.authorization import check_add_grant
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.ingestion.early_parts import known_early
from quotemem.ingestion.forget_requests import requested
from quotemem.providers.auth import AuthRequest, PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.auth import BenchExactUserAuth
from quotemem.service.forget_answers import (
    answer_turn,
    chat_turn,
    dated_away,
    has_forget_turn,
    next_turn,
)
from quotemem.service.forget_choice import ForgetChoices
from quotemem.service.forget_core import At, store_core
from quotemem.service.forget_evidence import (
    original_evidence,
    quote_texts,
    readable_pieces,
)
from quotemem.service.forget_hooks import (
    REQUEST_FOUND,
    REQUEST_NOT_FOUND,
    REQUEST_UNSURE,
    VETO_CLEAR,
    AddReadSource,
    AskedAt,
    AskedWords,
    ReadIdentity,
    ReadRequest,
    Refusal,
    VerdictInput,
    facts_of,
    run_of,
    verdict,
)
from quotemem.service.forget_kept import ClauseReadings
from quotemem.service.forget_many import GroupedForget
from quotemem.service.forget_outcome import (
    NOT_CHECKED,
    Before,
    answer_remains,
    check_outcome,
    from_selection,
    places,
    references,
    refused_outcome,
    told_remains,
)
from quotemem.service.forget_parts import applying_parts, cut_offers
from quotemem.service.forget_preview import (
    Previews,
    ShownRow,
    selected_sources,
    translated_echo,
    voted_clause,
    within_sources,
)
from quotemem.service.forget_reach import shadow_candidates
from quotemem.service.forget_receipt import project_add_forget_receipt, project_statement_replay
from quotemem.service.forget_resume import restore_statement_resume
from quotemem.service.forget_sentences import PickedSentences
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
from quotemem.service.forget_told import Spot
from quotemem.service.forget_until_done import ForgetSeries, preparing
from quotemem.service.request_key import (
    EarlyRead,
    EarlyReads,
    ForgetRemainV1,
    MemoryForgetResponseV3,
    RequestKey,
    RequestSpan,
    mint,
    prepare_binding,
    turn_context,
)
from quotemem.service.typed_words import TypedReads, TypedWords
from quotemem.store.add_outcome import read_admitted_add, waiting_add
from quotemem.store.add_outcome import request_key as add_key
from quotemem.store.candidate_rows import corrected_words
from quotemem.store.consent import PlanExceeds
from quotemem.store.erasure_gate import gate_for, hold_generation
from quotemem.store.forget_admission import names_replaced, names_value, naming_parts
from quotemem.store.forget_ledger import (
    NOTHING_MATCHED,
    TERMINAL,
    WHICH_ONE,
    ForgetPlanV2,
    ForgetTurnCoordinate,
    ForgetTurnRequestsV1,
    LedgerError,
    PreviousWordsV1,
    ledger_of,
)
from quotemem.store.forget_request import (
    ForgetRequests,
    asked_as,
    awaited,
    echo_sources,
    request_id,
    request_key,
    requests_of,
    turn_key,
)
from quotemem.store.forget_run import ForgetOutcome, ForgetOwner, workspace_embedding
from quotemem.store.indexed import MAX_PAGE_SIZE
from quotemem.store.read_model import StoreReadModel
from quotemem.store.records_scrub import queue_queries
from quotemem.store.writer import Writer

type ChatWatch = Callable[[str, str, str], AbstractContextManager[object]]
"""What runs around one in-chat forget run that asks to forget something, given the Add's
user, session and request ids."""
type Shares = tuple[Mapping[str, Sequence[QuoteSpanV1]], Sequence[QuoteSpanV1]]
"""What the words of each selected memory show, and the citations they place only in part."""


def _replaced_source(
    writer: Writer, scope: ScopeV1, statement: str, span: QuoteSpanV1,
) -> bool:
    """Recover the speaker of a nominated contrast from the enclosing sentence."""
    with writer.write_scope():
        row = original_evidence(writer, span.evidence_id)
    if row is None or (row["scope_kind"], row["scope_id"]) != (scope.scope_kind, scope.scope_id):
        return False
    for base, piece in readable_pieces(row):
        if not base <= span.byte_start < span.byte_end <= base + len(piece.encode()):
            continue
        for start, end in request_sentences(piece):
            text = piece[start:end]
            offset = base + len(piece[:start].encode())
            if not offset <= span.byte_start < span.byte_end <= offset + len(text.encode()):
                continue
            if not names_replaced(text, statement, unsure=False):
                return False
            for low, high in clause_pieces(text):
                clause = text.encode()[low:high].decode()
                for a, b in naming_parts(clause, [statement], strict=True):
                    if offset + low + len(clause[:a].encode()) != span.byte_start:
                        continue
                    # A nominated clause can end just before the sentence's final mark.
                    stop = offset + low + len(clause[:b].encode())
                    if stop >= span.byte_end and all(
                            unicodedata.category(c).startswith("P") for c in
                            text.encode()[span.byte_end - offset:stop - offset].decode()):
                        return True
    return False


def _repeat_sources(
    statement: str, text: str, span: QuoteSpanV1, *, voted: bool,
    writer: Writer, scope: ScopeV1,
) -> tuple[QuoteSpanV1, ...]:
    """Bind a nominated echo to the assertion or the unique value it repeats.

    A vote for a mixed sentence cannot select its other clauses. An explicit
    replacement names only the prior value, even when the entire clause was found.
    """
    if not text or len(text.encode()) != span.byte_end - span.byte_start:
        return ()
    if aligned := bound_spans(statement, text, span, told=voted):
        return aligned
    replaced = names_replaced(text, statement, unsure=False) or (
        names_value(text, [statement]) and _replaced_source(writer, scope, statement, span))
    if not voted and not replaced:
        return ()
    if voted and not replaced and len(clause_pieces(text)) == 1:
        return (span,)
    bound = echo_sources(statement, text, span, voted=voted)
    if not bound and voted and not replaced:
        return voted_clause(statement, text, span)
    return bound


def _may_ask(row: ReadRequest) -> bool:
    """Whether a sentence left unsettled may be told as a request: a reader called it one or
    doubted it or, where the provider gave no answer, it begins as a request does."""
    return row.status == REQUEST_UNSURE and (
        not row.unheard or bool(requested(row.sentence.text, complete=True)))


def read_answer[Key: str](
    text: str, found: Sequence[ReadRequest], key: Callable[[RequestSpan], Key],
    *, on_settled: Callable[[Key, ReadRequest], None] | None = None,
) -> MemoryForgetReadResponseV1:
    """Project the settled requests, and whether a sentence stayed unsettled, to the response.
    A sentence nobody could read is not told as a request (`_may_ask`): one that the provider
    refuses to read leaves the answer unsure and names no request.

    Every displayed request carries its sentence's byte range in ``text`` and its issued key.
    When the read is unsure, the shown sentences cannot be used to prepare a forget.
    """
    requests: list[dict[str, object]] = []
    settled = [row for row in found if row.status == REQUEST_FOUND and row.repeats is None]
    unsure = [row for row in found if _may_ask(row)]
    byte_length = len(text.encode("utf-8"))
    for row in (settled or unsure)[:MAX_READ_REQUESTS]:
        span = (row.sentence.byte_start, row.sentence.byte_end)
        if not 0 <= span[0] < span[1] <= byte_length:
            raise QuoteMemError("binding_mismatch", "The read lost its original sentence")
        request_key = key(row.span)
        if row.status == REQUEST_FOUND and on_settled is not None:
            on_settled(request_key, row)
        statement = row.statement
        if row.status == REQUEST_UNSURE:
            statement = text.encode("utf-8")[span[0]:row.hold_end].decode("utf-8")
        requests.append({
            "statement": _shown(statement), "request_key": request_key,
            "kind": row.kind if row.status == REQUEST_FOUND else None,
            "sentence": {"start": span[0], "end": span[1]},
            "refers_back": row.refers_back,
            "keeps_rest": row.keeps_rest if row.settled else row.hold_end < span[1]})
    unsettled = bool(unsure) or any(row.refused for row in found)
    status = REQUEST_FOUND if settled else REQUEST_UNSURE if unsettled else REQUEST_NOT_FOUND
    return MemoryForgetReadResponseV1.model_validate(
        {"status": status, "requests": requests, "unsettled": unsettled})


def _shown(statement: str) -> str:
    """A read statement as a client gets it and prepares it: within the bound, never cut
    inside a value (`clip`). What is cut never comes back empty."""
    return clip(statement, end=MAX_FORGET_STATEMENT_CHARS) or (statement and "…")


def _typed_turn(key: ContentBindingDigest) -> str:
    """The turn of the record that keeps an issued request as typed (``ForgetService._as_typed``),
    beside the record of the same request with its marks."""
    return f"typed:{key}"


@dataclass(frozen=True, slots=True)
class _AddForgetRead:
    """One request in original Add order, with a proved reading or a durable reservation."""

    key: ContentBindingDigest
    statement: str = field(repr=False)
    turn: ForgetTurnCoordinate | None
    ordinal: int
    reading: ReadRequest | None = field(default=None, repr=False)
    plan: ForgetPlanV2 | None = None
    before: int | None = None
    spot: Spot | None = None
    beside: bool = False
    """Its sentence asks for something else too: its own words name it."""


def _unread() -> str | None:
    """The message before one that another speaker's message precedes: none of the user's."""
    return None


def _is_user_role(role: str) -> bool:
    return role == "user"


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
        self._publisher = publisher
        self._chat_watch = chat_watch
        self._auth = auth
        self._controller = controller
        self.add_replacement: Callable[[AddRequestV1], object] | None = None
        self._clock: Callable[[], int] = clock or _now_ms
        self._owner = ForgetOwner(ready.writer, publisher, clock=self._now)
        # Each tombstone keeps the vectors of what its statement states as its values, embedded
        # before the forget answers, so a later text saying a value in other words is read
        # without sending anything forgotten (``forget_admission.value_near``).
        self._owner.embed_values_with(
            lambda texts: workspace_embedding(ready.writer, ready.providers.embedding, texts))
        # A forget's run embeds the readable rest of each part it withholds bytes of, so
        # Search still finds those bytes (``ForgetRemainderV1``).
        self._owner.embed_remainders_with(
            lambda texts: workspace_embedding(ready.writer, ready.providers.embedding, texts))
        self._ready = ready
        self._statements: StatementForget | None = None
        self.series = ForgetSeries(self)
        self.grouped = GroupedForget(self)
        self._records = ForgetRequests(self._writer, self._now)
        self._early = EarlyReads(self._now, INTENT_TTL_MS)
        self._typed = TypedReads(self._writer.withheld_seal, self._now, INTENT_TTL_MS)
        self._core = store_core(
            self._writer, self._owner, self._records, judge=judge, reach=shadow_candidates,
            clock=self._now, after=lambda act: self._statement_forget().after_steps()(act),
            nearby=lambda scope, targets: self._statement_forget().nearby(scope, targets),
            handled=lambda scope, session, record, result: self._statement_forget().handled_here(
                scope, session, record, result),
            about=lambda scope, ids, asked: self._statement_forget().who_about(
                scope, ids, asked),
            clauses=lambda scope, asked, said: self._statement_forget().own_clauses(
                scope, asked, said),
            before=lambda act: self._statement_forget().look_before(act),
            parts=cut_offers, sentences=self._pick_sentences,
            answer_parts=lambda statements, text: self._statement_forget(
                ).sentence_pick().answer_parts(statements, text),
            stored=lambda scope, statements, message, taken, told: self._statement_forget(
                ).stored_readings(scope, statements, message, taken, told),
            embed=lambda texts: workspace_embedding(
                ready.writer, ready.providers.embedding, texts))
        self._choices = ForgetChoices(
            self._writer, self._records, now=self._now, authorize=self._scope,
            statements=self._statement_forget, answer=self._read_answer)

    def _pick_sentences(
        self, statements: Sequence[str], spans: Sequence[QuoteSpanV1],
        rows: Sequence[CandidateRow], *, picked: Sequence[QuoteSpanV1] = (),
    ) -> PickedSentences:
        """The core's pick over nominated sentences, with the statement planner's judge."""
        return self._statement_forget().sentence_pick()(statements, spans, rows, picked=picked)

    @forget_thinking.explicit_call
    def prepare_many(self, request: MemoryManyPrepareV1) -> MemoryManyPreparedV1:
        """Prepare the ordered direct selection in one authenticated scope."""
        with self._writer.reading_revisions():
            return self.grouped.prepare(request)

    @forget_thinking.explicit_call
    def forget_many(self, request: MemoryManyConfirmV1) -> MemoryManyResponseV1:
        """Check every pinned revision before admitting the series."""
        return self.grouped.confirm(request)

    def _now(self) -> int:
        return self._clock()

    def _statement_forget(self) -> StatementForget:
        """Forget by statement over the controller's Search and the workspace's judge provider.

        Built at its first use. A memory forget in ``agent`` or
        ``full`` mode asks the judge what states the forgotten fact
        (``StatementForget.memory_sentences``) and in agent mode embeds the readable rest of what it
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
                embedder=self._ready.providers.embedding, core=self._core,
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

    @forget_thinking.explicit_call
    def prepare_memory_forget(
        self, request: MemoryForgetPrepareRequestV1,
    ) -> MemoryForgetPreparedV2:
        """Show exactly the selected head. Its stored preview also binds any repetitions
        identified in source messages. Confirmation cannot take another memory by following
        a link, a shared name or a common quote."""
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

    def _draft_memory(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetPrepareRequestV1,
        *, unresolved: list[QuoteSpanV1], stays: list[StayV1],
        searches: list[TopicSearchV1 | None], readings: ClauseReadings,
        selection: Set[str] = frozenset(),
        shares: Callable[[], Shares] | None = None,
    ) -> tuple[MemoryForgetPreparedV2, tuple[QuoteSpanV1, ...], tuple[ItemRef, ...]]:
        """Read one selected head for a single or grouped preview, the sentences that repeat it
        and the other memories that tell it. Issue no write intent.

        ``shares`` are those of the whole selection of a grouped preview (`_shares`).
        ``unresolved`` gets the sentences nobody could settle, ``stays`` those that tell the head
        and that another memory needs, ``searches`` how far its readers got.
        """
        writer = self._writer
        mid, revision = request.memory_id, request.expected_revision_id
        with writer.write_scope():
            check_add_grant(grant, scope, self._now())
            item = writer.get_row("item", mid)
            if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                raise QuoteMemError("scope_denied", "The memory is not in this scope")
            if item["current_revision_id"] != revision:
                raise QuoteMemError("operation_conflict", "The selected memory changed")
            head = writer.get_row("revision", revision)
            if head is None:
                raise QuoteMemError("operation_conflict", "The selected version is gone")
            read_seq = commit_seq(writer)
            key = f"{self._epoch(scope)}:{new_ulid()}"
        # A sentence that repeats the selected fact goes with it. Another memory never does:
        # it stays, and the answer names it.
        sentences, told = ((None, []) if request.local_only
                           else self._statement_forget().memory_repeats(scope, mid))
        edits: list[OfferedEditV1] = []
        affected: list[ForgetStatementAffectedV1] = []
        chosen: list[str] = []
        wordings: tuple[ForgetRewordV1, ...] = ()
        spans: Sequence[QuoteSpanV1] = () if sentences is None else sentences.spans
        if sentences is not None:
            unresolved.extend(sentences.open)
            searches.append(sentences.search)
            # The selection proves one statement. Echo nominations need an occurrence of
            # that assertion or an independent judgment of that sentence against it.
            snapshot = MemorySnapshotV2.model_validate(head["snapshot"])
            statement = snapshot.statement
            repeats = list(sentences.copies)
            originals: list[QuoteSpanV1] = []
            voted = [(entry.span, entry.text.encode()) for entry in sentences.judged
                     if entry.voted and entry.target and entry.asked == frozenset((0,))
                     and entry.excluded is None]
            for span, text in zip(spans, quote_texts(writer, spans), strict=True):
                approved = any(
                    span.evidence_id == vote.evidence_id and vote.byte_start <= span.byte_start
                    and span.byte_end <= vote.byte_end
                    and raw[span.byte_start - vote.byte_start:
                            span.byte_end - vote.byte_start] == text.encode()
                    for vote, raw in voted)
                bound = _repeat_sources(statement, text, span, voted=approved,
                                        writer=writer, scope=scope)
                if not bound:
                    bound = translated_echo(
                        writer, snapshot, span, text, voted=approved,
                        replaced=partial(_replaced_source, writer, scope, span=span))
                    if bound:
                        originals.append(bound[0])
                if not bound and not approved:
                    # The sentence was nominated as an echo. A missing vote
                    # leaves it readable, even if the post-check misses it.
                    with writer.write_scope():
                        source = original_evidence(writer, span.evidence_id)
                    if source and source["role"] == MESSAGE_ROLE_ASSISTANT:
                        unresolved.append(span)
                repeats.extend(bound)
            if told and not originals and len(snapshot.quote_spans) == 1:
                reader = self._statement_forget()
                kept = reader._heads(scope, told)  # pyright: ignore[reportPrivateUsage]
                for survivor in kept.values():
                    if (survivor.anchors != snapshot.anchors or len(survivor.quote_spans) != 1
                            or not names_replaced(survivor.statement, statement, unsure=False)):
                        continue
                    cite, = survivor.quote_spans
                    said, = quote_texts(writer, [cite])
                    aligned = translated_echo(
                        writer, snapshot, cite, said, voted=False,
                        replaced=partial(names_replaced, said, unsure=False))
                    if aligned:
                        # The kept row attests only the first speaker's original
                        # predicate. Never include the survivor's citation here.
                        originals.append(aligned[0])
                        repeats.append(aligned[0])
                        break
            spans = selected_sources(writer, self._owner, scope, {mid}, [*spans, *originals],
                                     repeats=repeats).withheld
            read = self._told_clauses(scope, mid, spans, shares or partial(
                self._shares, scope, request.reword, {mid}), request.reword, readings)
            spans = (*spans, *read.withheld)
            unresolved.extend(read.unread)
            stays.extend(read.stays)
            sentences = replace(sentences, spans=tuple(spans))
            statements = self._statement_forget()
            offers = statements.memory_edits(scope, mid, told, selection)
            edits = [OfferedEditV1(
                memory_id=row.memory_id, revision_id=row.revision_id,
                statement=row.statement, after=cut.statement) for row, cut in offers]
            offered = {row.memory_id for row in edits}
            chosen = [key for key in request.reword if key in offered]
            wordings, spans = statements.approved_edits(scope, mid, offers, chosen, spans)
            affected = [ForgetStatementAffectedV1(
                memory_id=row.memory_id, effect="reworded", statement=row.statement)
                for row in wordings]
            told = sorted((set(told) | offered) - set(chosen))
        if len(set(chosen)) != len(chosen) or not selection and request.reword != chosen:
            raise QuoteMemError("operation_conflict", "Prepare the rewording again")
        with writer.write_scope():
            tells = tuple(ItemRef(memory_id=key, revision_id=str(row["current_revision_id"]),
                                  part=PART_WHOLE)
                          for key in told if (row := writer.get_row("item", key)) is not None)
        mentions: list[SelectedMemoryV1] = []
        if tells and not selection:
            fixed = set(told) - {row.memory_id for row in edits}
            reader = self._statement_forget()
            heads = reader._memories(scope, past=True)  # pyright: ignore[reportPrivateUsage]
            mentions = [SelectedMemoryV1(memory_id=row.memory_id, revision_id=row.revision_id,
                                         statement=row.statement)
                        for row in heads if row.memory_id in fixed]
        restating = tuple(dict.fromkeys(spans))
        expires = self._now() + INTENT_TTL_MS
        if forget_hooks.wants_facts():
            forget_hooks.prepared(prepare_facts(
                writer, scope, clock=self._now, route="by_id", plan_ref=key,
                read_seq=read_seq, take=[(mid, revision)], withheld=restating))
        if sentences is not None:
            statements = self._statement_forget()
            bound, _ = statements.selected_parts(scope, {mid: revision})
            statements.remember_memory_plan(scope, key, expires, sentences, {mid},
                                             read_seq=read_seq, parts=bound, wordings=wordings)
        confirmation = MemoryForgetRequestV1(
            schema_version=1, user_id=request.user_id, client_session_id=request.client_session_id,
            request_id=request.request_id, memory_id=mid, expected_revision_id=revision,
            expected_content_hash=IntegrityDigest(head["content_hash"]), intent_key=key,
            local_only=request.local_only, reword=chosen)
        return (MemoryForgetPreparedV2(confirmation=confirmation, expires_at=expires,
                                       edits=edits, affected=affected, still_mentions=mentions),
                restating, tells)

    @staticmethod
    def _selection_key(grant: PrincipalGrant, request: MemoryForgetRequestV1) -> str:
        """Bind the preview to its exact confirmation and authenticated principal."""
        return integrity_digest([grant.principal_id, request.model_dump(mode="json")])

    def planned_cuts(self, user_id: str, confirmation: Mapping[str, object],
                     ) -> tuple[QuoteSpanV1, ...]:
        """The source bytes the confirmation of chosen memories withholds, planned from the
        ranges its preview stored: what a kept memory's quote loses with them. Empty for a
        confirmation of anything else and for a preview that is gone. Writes nothing."""
        if "memory_ids" in confirmation:
            return tuple(MemoryManyConfirmV1.model_validate(confirmation).spans)
        if "intent_key" not in confirmation:
            return ()
        request = MemoryForgetRequestV1.model_validate(confirmation)
        scope, grant = self._scope(user_id)
        key = self._selection_key(grant, request)
        found = self._records.load(
            scope, request_id(self._writer, scope, key, key, ParsedRequest()))
        if found is None:
            return ()
        return tuple(span for unit in found.units for span in unit.sources)

    def _told_clauses(
        self, scope: ScopeV1, memory_id: str, voted: Sequence[QuoteSpanV1],
        shares: Callable[[], Shares], reworded: Collection[str],
        readings: ClauseReadings,
    ) -> Settled:
        """What readers find of a selected memory in those of its citations of which neither its
        words nor the ``voted`` ones hide anything, or which its words place only in part. The
        memories that go with it need nothing there."""
        statements = self._statement_forget()
        head = statements._heads(scope, [memory_id])[memory_id]  # pyright: ignore[reportPrivateUsage]
        own, partly = shares()
        told = subtract_spans(own[memory_id], partly)
        unknown = [quote for quote in self._untold(scope, memory_id, head.quote_spans, told)
                   if subtract_spans([quote], voted) and (
                       quote in partly or self._untold(scope, memory_id, [quote], voted))]
        if not unknown:
            return Settled()
        heads = self._owner.citing_heads(scope, {quote.evidence_id for quote in unknown})
        return statements.told_clauses(
            scope, memory_id, unknown,
            {key: other for key, other in heads.items() if key not in {*own, *reworded}},
            list(statements._heads(scope, sorted(own)).values()),  # pyright: ignore[reportPrivateUsage]
            [*voted, *(span for spans in own.values() for span in spans)], readings)

    def _untold(
        self, scope: ScopeV1, memory_id: str, quotes: Sequence[QuoteSpanV1],
        told: Sequence[QuoteSpanV1],
    ) -> list[QuoteSpanV1]:
        """Those of a memory's ``quotes`` of which ``told`` holds nothing that tells the memory.
        Words that only call a value wrong do not say what it tells now."""
        told = subtract_spans(told, corrected_words(self._writer, scope, memory_id))
        return [quote for quote in quotes if not within_sources([quote], told)]

    def _shares(
        self, scope: ScopeV1, reworded: Collection[str], selected: Collection[str],
    ) -> Shares:
        """What the words of each of the ``selected`` memories show that its forget hides, and
        the citations those words place only in part."""
        shares: dict[str, tuple[QuoteSpanV1, ...]] = dict.fromkeys(selected, ())
        return shares, self._selection_cuts(scope, reworded, (), selected, shares).unread

    def _selection_cuts(
        self, scope: ScopeV1, reworded: Collection[str], repeats: Sequence[QuoteSpanV1],
        selected: Collection[str], by_item: dict[str, tuple[QuoteSpanV1, ...]] | None = None,
        *, readings: ClauseReadings | None = None,
    ) -> Settled:
        """What the forget of the ``selected`` memories hides and leaves, before it is shown.
        With ``readings``, those made of their clauses, readers are asked about the memories
        that stay as well."""
        ids = sorted(selected)
        _, cuts = self._owner.preview_plan(
            scope, ids, allowed=frozenset(), listed=frozenset(ids), restating=repeats)

        return selected_sources(
            self._writer, self._owner, scope, set(ids), cuts, repeats=repeats, edits=reworded,
            by_item=by_item, review=None if readings is None else partial(
                self._statement_forget().supported, scope, readings=readings))

    def _left_open(
        self, scope: ScopeV1, memory_id: str, unresolved: Sequence[QuoteSpanV1],
        own: Sequence[QuoteSpanV1], settled: Sequence[QuoteSpanV1],
        unread: Sequence[QuoteSpanV1],
    ) -> tuple[QuoteSpanV1, ...]:
        """What the preview of a selected memory leaves readable and the answer names as not
        checked: the ``unresolved`` sentences, and its citations where nothing of them is among
        its ``own``. The consumed head no longer names them on a retry.

        Args:
            scope: The scope of the memory.
            memory_id: The selected memory.
            unresolved: The sentences nobody could say tell it.
            own: The words that go, or stay for another memory, because they tell this one.
            settled: All words that go or are named as staying.
            unread: Citations the selection could only place in part.
        """
        cover = self._statement_forget()._heads(  # pyright: ignore[reportPrivateUsage]
            scope, [memory_id])[memory_id].quote_spans
        untold = self._untold(scope, memory_id, cover, own)
        places = dict.fromkeys((*(cover if len(untold) == len(cover) else ()),
                                *within_sources(cover, unread), *unresolved))
        left = [span for place in places for span in subtract_spans([place], settled)]
        return tuple(dict.fromkeys(
            span for span, text in zip(left, quote_texts(self._writer, left), strict=True)
            if span in places or clause_words(text)))

    def _prepare_memory(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetPrepareRequestV1,
    ) -> MemoryForgetPreparedV2:
        unresolved: list[QuoteSpanV1] = []
        stays: list[StayV1] = []
        searches: list[TopicSearchV1 | None] = []
        readings: ClauseReadings = {}
        prepared, sources, tells = self._draft_memory(
            scope, grant, request, unresolved=unresolved, stays=stays, searches=searches,
            readings=readings)
        # The entire mask is fixed once, before the preview shows it.
        settled = self._selection_cuts(
            scope, request.reword, sources, {request.memory_id},
            readings=None if request.local_only else readings)
        cuts = settled.withheld
        key = self._selection_key(grant, prepared.confirmation)
        with self._writer.write_scope():
            head = self._writer.get_row("revision", request.expected_revision_id)
            if head is None:
                raise QuoteMemError("operation_conflict", "The selected version is gone")
            # What it corrected goes with it: the wrong fact never shows again.
            shown = [ShownRow(request.memory_id, request.expected_revision_id,
                              head["snapshot"]["statement"], sources=subtract_spans(cuts, sources)),
                     *starmap(ShownRow, self._owner.refuted(scope, [request.memory_id]))]
            shown += [ShownRow(row.memory_id, row.revision_id, row.statement, row.after)
                      for row in prepared.edits if row.memory_id in request.reword]
            stays = [*settled.stays, *stays]
            named = (*cuts, *(stay.span for stay in stays))
            unseen = self._left_open(
                scope, request.memory_id, unresolved, named, named, settled.unread)
            Previews(self._writer, self._now).show(
                scope, grant, key=key, rows=shown, sources=within_sources(sources, cuts),
                tells=tells, exact=True, unseen=unseen, stays=stays,
                supported=settled.supported, search=TopicSearchV1.told(searches),
                expires=prepared.expires_at)
        return prepared

    def _prior_intent(self, scope: ScopeV1, grant: PrincipalGrant, record: str) -> str | None:
        """On a resend reuse the original admission, even after the selected head went."""
        reader = self._writer.indexed_reader()
        prefix = f"intent:{scope.scope_id}:{grant.principal_id}:forget:"
        after = prefix
        while True:
            page = reader.forget_intents(after=after, limit=MAX_PAGE_SIZE)
            for row in page:
                after = str(row["key"])
                if not after.startswith(prefix):
                    return None
                value = row["value"]
                consent = value.get("consent")
                if value["state"] != "expired" and consent and consent["request"] == record:
                    return after
            if len(page) < MAX_PAGE_SIZE:
                return None

    def _accept_memory(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetRequestV1,
    ) -> tuple[str | None, ForgetRequestV1]:
        """Only a confirmation can turn this preview into an owner intent: that intent and the
        record of what the preview showed. No intent where the forget has ended on its way."""
        writer = self._writer
        key = self._selection_key(grant, request)
        record = request_id(writer, scope, key, key, ParsedRequest())
        previews = Previews(writer, self._now)
        with self._owner.erasure_turn(scope):
            found = self._records.load(scope, record)
            if found is None:
                raise QuoteMemError("operation_conflict", "Confirmation differs from its preview")
            if found.answer is not None:
                prior = self._prior_intent(scope, grant, request_key(scope.scope_id, record))
                if prior is not None or not found.live and found.changed is not None and (
                        found.changed.anything):
                    return prior, found
            if found.state == "expired" or (
                    found.expires_at is not None and self._now() >= found.expires_at):
                raise QuoteMemError("intent_expired", "The forget confirmation expired")
            if not request.intent_key.startswith(f"{self._epoch(scope)}:"):
                raise QuoteMemError("operation_conflict", "The scope changed since the preview")
            previews.accept(scope, record, key)
            consent = previews.consent(scope, record)
            wordings = self._statement_forget().memory_wordings(
                scope, request.intent_key, request.reword) if request.reword else ()
            prepared = self._owner.prepare(
                scope, grant, session_id=request.client_session_id, memory_id=request.memory_id,
                expected_revision_id=request.expected_revision_id,
                restating=within_sources(consent.sources, (
                    span for unit in found.units if unit.item is None for span in unit.sources)),
                support_only=True, allowed=[], listed=sorted(consent.whole()),
                local_only=request.local_only, consent=consent, rewordings=wordings)
            return prepared.intent_key, found

    def _apply_memory(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetRequestV1,
        before: Before, intent: str, active_parts: ExitStack,
    ) -> tuple[ForgetOutcome, tuple[QuoteSpanV1, ...], set[str]]:
        """Apply one pinned head and retain the support to check after the cut."""
        cover, shared = (), set[str]()
        if not request.local_only:
            cover, shared = self._statement_forget().memory_cover(
                scope, request.memory_id)
        active_parts.enter_context(applying_parts(before.reading))
        outcome = self._owner.forget(
            scope, grant, session_id=request.client_session_id,
            memory_id=request.memory_id,
            expected_revision_id=request.expected_revision_id,
            expected_content_hash=str(request.expected_content_hash),
            intent=intent, local_only=request.local_only,
        )
        return outcome, cover, shared

    def _sweep_memory(
        self, scope: ScopeV1, request: MemoryForgetRequestV1, before: Before, started: int,
        outcome: ForgetOutcome, cover: tuple[QuoteSpanV1, ...], shared: set[str],
        *, asked_at: int, enforces: int | None = None, admitted: str | None = None,
        unread: Unread,
    ) -> tuple[Before, set[str], tuple[forget_hooks.SpanRef, ...], Unread]:
        """Sweep late evidence and read residuals after all selected heads have run.
        ``asked_at``: when the preview the person confirmed was shown. ``unread``: what its
        readers left, returned without what this check read."""
        losses: set[str] = set()
        kept_values: tuple[forget_hooks.SpanRef, ...] = ()
        if request.local_only:
            forget_hooks.applied(
                self._statement_forget().local_memory_remains(scope, outcome))
        else:
            # What was stored after the prepare read the scope is checked against
            # the forget's tombstones while its plan is still kept.
            kept_values, before, unread = self._statement_forget().memory_swept(
                scope, lambda: self._scope(request.user_id)[1],
                session_id=request.client_session_id,
                intent_key=admitted or request.intent_key, preview_key=request.intent_key,
                outcome=outcome, before=before, asked_at=asked_at, enforces=enforces,
                owe=lambda stones, spans: self.series.owe_review(
                    scope, self._scope(request.user_id)[1], request.user_id,
                    request.client_session_id, request.memory_id, stones, spans),
                unread=unread)
            # What the prepare judged and kept stays found under the names this
            # forget stamped.
            losses = self._statement_forget().record_memory_plan(
                scope, request.intent_key, started, cover, shared, accepted_at=enforces)
        return before, losses, kept_values, unread

    def _judge_memory(
        self, scope: ScopeV1, request: MemoryForgetRequestV1, before: Before,
        losses: set[str], kept_values: tuple[forget_hooks.SpanRef, ...],
        corrections: tuple[forget_hooks.RemainRef, ...] = (),
        tells: Sequence[ItemRef] = (), unseen: Sequence[QuoteSpanV1] = (),
    ) -> Outcome:
        """Run the by-ID veto and independent outcome judge on the final readable state.
        Each memory of ``tells`` that can still be read is named as what still tells it."""
        told = self._statement_forget()._heads(  # pyright: ignore[reportPrivateUsage]
            scope, [row.memory_id for row in tells])
        if told and not corrections:
            # A resend no longer has the selected head. Its own tombstone
            # still identifies the correction to check in the listed sources.
            reader = self._statement_forget()
            corrections = tuple(ref for row in before.rows if row.statement
                                for ref in reader.ended_remains(scope, reader.ended_values(
                                    scope, row.statement, mentions=set(told))))
        with one_reading():
            veto = verdict(VerdictInput(
                "by_id", "by_id", scope.scope_id, request.intent_key, (request.memory_id,),
                facts_of(request.intent_key), store=WriterStore(self._writer, self._now),
                kept_values=kept_values),
                True) if forget_hooks.verdict_wanted("by_id") else VETO_CLEAR
            # A listed whole row for the same bearer can go with the
            # selection. Shared source bytes alone never waive a loss for
            # somebody else, even when the preview warned of lost support.
            announced = before.announced - losses
            if shared := losses & before.announced:
                heads = self._statement_forget()._heads(  # pyright: ignore[reportPrivateUsage]
                    scope, sorted(shared))
                bearers = {row.bearer for row in before.rows} - {USER}
                announced |= frozenset(mid for mid, head in heads.items()
                                       if {head.entity_id, *head.about_entity_ids} - {USER}
                                       == bearers and len(bearers) == 1)
            return check_outcome(
                self._writer, scope, before.wish, before.rows, applied=True, clock=self._now,
                remains=(*veto.remains, *corrections,
                         *(forget_hooks.RemainRef(
                             Surface.EVIDENCE.value, q.evidence_id,
                             PublicRemainKind.UNCHECKED.value)
                           for q, text in zip(unseen, quote_texts(self._writer, unseen),
                                              strict=True) if text.strip()),
                         *(forget_hooks.RemainRef(
                    Surface.MEMORY_HEAD.value, key, PublicRemainKind.BUNDLED.value)
                    for key in sorted(losses))),
                announced=announced, blocked=not veto.clear,
                linked=[(key, head.statement) for key, head in told.items()])

    def _memory_account(
        self, scope: ScopeV1, record: str, found: Iterable[Finding | forget_hooks.RemainRef], *,
        failed: bool = False, receipt: str | None = None, unread: Unread | None = None,
    ) -> Account:
        """The account of a selection by ID, closed with what its checks ``found`` and what
        they left ``unread``. They read the store and no words of a request: the same
        confirmation sent again makes them again, and its answer stands."""
        leads = places(self._writer, found)
        return Previews(self._writer, self._now).settle(
            scope, record, self._statement_forget()._candidate_rows,  # pyright: ignore[reportPrivateUsage]
            leads=LeftOpen(leads.left), failed=failed, receipt=receipt, swept=True, unread=unread,
            checking=leads.stop is not None) or Account.found(leads)

    @forget_thinking.explicit_call
    def forget_memory(
        self, request: MemoryForgetRequestV1,
    ) -> MemoryForgetResponseV2 | MemoryForgetResponseV3:
        """Forget one memory; a repeated confirm returns the original verified receipt.

        An ``agent`` or ``full`` forget returns it only once what was stored after its prepare
        read the scope was checked against its tombstones (``StatementForget.memory_swept``);
        when the judge cannot answer it raises ``provider_unavailable`` (its route answers
        the retryable ``service_unhealthy``), and the same confirmation sent again checks
        again. A forget that ended on its way (``store.forget_run.end_refused``) is not run
        again: the answer names what it took, and is incomplete."""
        scope, grant = self._scope(request.user_id)
        started = self._now()
        self._purge_early(scope)
        digest = integrity_digest(request.model_dump(mode="json"))
        intent, accepted = self._accept_memory(scope, grant, request)
        record, tells = accepted.id, accepted.mentions
        if intent is None:
            return self._memory_ended(scope, request, record, (NOT_CHECKED,))
        records = self._records
        try:
            with (self._writer.reading_revisions(), self._owner.refusing(intent),
                  ExitStack() as active_parts, forget_hooks.applying()):
                with armed_run(self._writer, self._owner, scope, route="by_id",
                               plan_ref=request.intent_key, clock=self._now):
                    before = from_selection(
                        self._writer, scope, request.intent_key, (request.memory_id,),
                        clock=self._now, by_id=True)
                    if not request.local_only:
                        before = replace(before, other_people=self.grouped.other_people(
                            scope, request.memory_id))
                    active_parts.enter_context(self._owner.listing(
                        (request.memory_id, *before.announced)))
                    ended = {} if request.local_only else (
                        self._statement_forget().ended_values(scope, direct=request.memory_id))
                    outcome, cover, shared = self._apply_memory(
                        scope, grant, request, before, intent, active_parts)
                    before, losses, kept_values, unread = self._sweep_memory(
                        scope, request, before, started, outcome, cover, shared,
                        asked_at=accepted.created_at, admitted=intent, unread=Unread(
                            accepted.unseen, accepted.topic and accepted.topic.search))
                result = self._judge_memory(
                    scope, request, before, losses, kept_values,
                    self._statement_forget().ended_remains(scope, ended) if ended else (),
                    tells, unread.places)
                account = self._memory_account(scope, record, result.remains,
                                               receipt=outcome.receipt_ref, unread=unread)
        except (Refusal, PlanExceeds) as refused:
            # A hook refused the forget, or the store found it would change more than the
            # person chose: a final incomplete answer of what it refused, with no receipt
            # (it was not carried out); its intent expired (`ForgetOwner.refusing`).
            return self._memory_ended(scope, request, record, references(refused_outcome(
                refused if isinstance(refused, Refusal) else Refusal("bundled"),
                "memory", request.memory_id).remains))
        except QuoteMemError as error:
            kept = records.load(scope, record)
            if error.code != "operation_conflict" or kept is None or kept.changed is None or (
                    not kept.changed.anything):
                raise
            return self._memory_ended(scope, request, record, (NOT_CHECKED,))
        if account.complete:
            self._lift_early(scope, _memory_plan(request.intent_key))
        receipt_ref = ArtifactId(outcome.receipt_ref)
        scope_state: Literal["ready", "maintenance_pending"] = (
            "maintenance_pending" if self._scope_state(scope) else "ready")
        if account.complete:
            return MemoryForgetResponseV2(
                request_digest=digest, controller_run_id=outcome.controller_run_id,
                receipt_ref=receipt_ref, receipt=outcome.receipt, scope_state=scope_state,
                account=account.public)
        # Something of it is left: the next response version says so
        # (``service/request_key.py``).
        remains = answer_remains(told_remains(account, result.remains))
        return MemoryForgetResponseV3(
            status=INCOMPLETE, request_digest=digest,
            controller_run_id=outcome.controller_run_id, receipt_ref=receipt_ref,
            receipt=outcome.receipt, scope_state=scope_state, remains=remains,
            account=account.public.model_copy(update={
                "review_pending": self.series.reviewing(scope, request.memory_id)}))

    def _memory_ended(
        self, scope: ScopeV1, request: MemoryForgetRequestV1, record: str,
        named: Sequence[forget_hooks.RemainRef],
    ) -> MemoryForgetResponseV3:
        """The final answer of a forget by ID that was not carried out to its end."""
        account = self._memory_account(scope, record, named, failed=True)
        return MemoryForgetResponseV3(
            status=INCOMPLETE, request_digest=integrity_digest(request.model_dump(mode="json")),
            scope_state="maintenance_pending" if self._scope_state(scope) else "ready",
            remains=answer_remains(named), account=account.public)

    @forget_thinking.explicit_call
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
        records = self._records
        candidates = AdminFacts(memory_ids=(memory_id, *page))
        with records.administering(scope) as listed:
            consent = listed("user", candidates)
            # The store proves the scope and withdrawal time of every member. A partial
            # page must be split by the deletion loop, never silently counted as complete.
            if consent.whole() != frozenset(candidates.memory_ids):
                raise QuoteMemError("consent_exceeded", "The deletion page changed")
            self._owner.embed_remainders_with(None)
            self._owner.embed_values_with(None)
            prepared = self._owner.prepare(scope, grant, session_id=session_id,
                                           memory_id=memory_id, expected_revision_id=revision_id,
                                           support_only=True, deletes=page, consent=consent)
            result = self._owner.forget(
                scope, grant, session_id=session_id, memory_id=memory_id,
                expected_revision_id=revision_id,
                expected_content_hash=prepared.expected_content_hash, intent=prepared.intent_key)
            records.end(scope, consent.request.removeprefix(request_key(scope.scope_id, "")),
                        "done", (1,), result.receipt_ref)

    @forget_thinking.explicit_call
    def prepare_choice_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1:
        """Bind the exact preview of a stored pick. The number is already the answer."""
        scope, _ = self._scope(request.user_id)
        key = request.request_key
        # The same answer sent again reads what its first prepare came to.
        kept = None if key is None else self._checkpoint(scope, key)
        if kept is None:
            with self._writer.reading_revisions(), preparing(self.series):
                prepared = self._choices.prepare(request)
        else:
            prepared = self._keyed_prepare_reply(scope, request, kept)
        if not isinstance(prepared, MemoryForgetStatementPreparedV1):
            prepared = self._keyed_prepare_reply(scope, request, prepared.plan)
        plan = prepared.confirmation
        if plan is None:
            return prepared
        self._suspend_early(scope, plan.expires_at, _statement_plan(plan.plan_binding))
        return prepared.model_copy(update={"confirmation": self._approved(plan)})

    def _checkpoint(self, scope: ScopeV1, key: ContentBindingDigest) -> ForgetPlanV2 | None:
        """What was kept of the prepare of one request key."""
        try:
            return ledger_of(self._writer, self._now).lookup_request(scope.scope_id, key)
        except LedgerError as error:
            raise QuoteMemError(
                "operation_conflict", "The forget request is unavailable",
            ) from error

    @forget_thinking.explicit_call
    def prepare_statement_forget(
        self, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPreparedV1 | MemoryManyPreparedV1:
        """Prepare one statement and show only the question closed by its planner.

        A request that came without a key gets the one this service made for it: the same
        request replayed over one late Add names it.
        """
        scope, grant = self._scope(request.user_id)
        if request.choose_ref is not None:
            raise QuoteMemError("invalid_request", "Use the choice preparation for a reply")
        turn_id: str | None = request.request_id if request.request_key is None else None
        start: int | None = None
        if request.conversation is not None or request.delete_sources:
            from quotemem.service.forget_conversation import prepare
            return prepare(self, scope, grant, request)
        statements = self._statement_forget()
        key = request.request_key
        original = request.statement
        direct = key is None and not request.shows_preview and request.match_reply is None
        if direct:
            key = mint(self._writer.bind_content, session_id=request.client_session_id,
                       request_id=request.request_id, scope_id=scope.scope_id,
                       received_text=original, span=(0, len(original.encode())))
            request = request.model_copy(update={"request_key": key})
        if (turn_id is not None and not self._writer.add_admission.idle(scope.scope_id)
                and (key is None or self._checkpoint(scope, key) is None)):
            # A new statement must see the result of an earlier save before closing its list.
            raise QuoteMemError("delivery_busy", "An earlier message is still being saved")
        if registered_user(self._writer, scope.scope_id) is None:
            # Nothing was ever stored for this user: no request of theirs has a record, and
            # there is nothing it could match.
            return MemoryForgetStatementPreparedV1(
                status=NOTHING_MATCHED, confirmation=None, expires_at=None, candidates=[],
                decision=None, request_key=key)
        if key is None:
            with self._writer.reading_revisions(), preparing(self.series):
                prepared = statements.prepare(scope, grant, request)
        else:
            checkpoint = self._checkpoint(scope, key)
            if request.replay_add_id is not None:
                if checkpoint is None or checkpoint.state not in (VERIFIED, NOTHING_MATCHED):
                    raise QuoteMemError("operation_conflict", "Replay needs a settled forget")
                self._check_original(scope, request, checkpoint)
                assert request.replay_session_id is not None
                late = statements.within(
                    scope, checkpoint.created_at,
                    (request.replay_session_id, request.replay_add_id))
                with self._writer.reading_revisions():
                    prepared = late.prepare(scope, grant, request.model_copy(
                        update={"request_key": None}))
                return self._admit(scope, request, prepared, limited=late)
            if checkpoint is not None:
                prepared = self._keyed_prepare_reply(scope, request, checkpoint)
            else:
                if direct:
                    with self._writer.reading_revisions(), preparing(self.series):
                        result = statements.prepare_direct(scope, grant, request)
                else:
                    record, turn, read, reading = self._issued(scope, grant, request, key)
                    turn_id, stated = str(turn.binding), request.statement
                    issued = record
                    typed = self._as_typed(scope, grant, request, key, reading, read.previous)
                    if typed is not None:
                        record, turn_id, reading = typed
                        request = request.model_copy(update={
                            "statement": _shown(reading.statement)})
                    start = command_range(reading)[0]
                    with self._writer.reading_revisions(), preparing(self.series):
                        result = statements.prepare_keyed(
                            scope, grant, request, reading=reading, turn=turn, issued=read,
                            record=record, stated=stated)
                    if record != issued and self._checkpoint(scope, key) is not None:
                        # The plan of the typed record answers every resend from here on.
                        self._records.end(scope, issued, "expired", (), None)
                if isinstance(result, MemoryForgetStatementPreparedV1):
                    prepared = result.model_copy(update={"request_key": key})
                else:
                    prepared = self._keyed_prepare_reply(scope, request, result.plan)
        prepared = self._admit(scope, request, prepared)
        if prepared.status == WHICH_ONE and turn_id is None and key is not None:
            found = self._question_turn(scope, grant, request, key)
            if found is not None:
                turn_id, start = found
        if prepared.status in (WHICH_ONE, NOTHING_MATCHED) and turn_id is not None:
            offer = self._choices.offer(
                request.user_id, request.client_session_id,
                "plugin" if key and not direct else "direct", turn_id, start=start)
            if offer is not None:
                return offer.prepared(key)
        if prepared.status == "confirmation_required" and prepared.expires_at is not None:
            self._suspend_early(scope, prepared.expires_at, _statement_plan(
                "" if prepared.confirmation is None else prepared.confirmation.plan_binding))
        return prepared

    def _admit(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1,
        prepared: MemoryForgetStatementPreparedV1, *, limited: StatementForget | None = None,
    ) -> MemoryForgetStatementPreparedV1:
        """Sign the exact preview produced by the planner, preserving an earlier time limit."""
        plan = prepared.confirmation
        if plan is None:
            return prepared
        if limited is not None and not limited.permits_plan(
                scope, plan, request.statement, prepared.affected or ()):
            return MemoryForgetStatementPreparedV1(
                status=WHICH_ONE, confirmation=None, expires_at=None, candidates=[],
                decision=None, message=unasked_notice(request.statement, []),
                request_key=request.request_key)
        before = limited.source_before if limited else None
        confirmation = self._approved(plan, source_before=before)
        return prepared.model_copy(update={"confirmation": confirmation})

    def _approved(self, plan: MemoryForgetStatementRequestV1, *,
                  source_before: int | None = None) -> MemoryForgetStatementRequestV1:
        """Bind the decision to this exact confirmation, including across restarts."""
        if source_before is not None:
            plan = plan.model_copy(update={"source_before": source_before})
        proof = self._writer.bind_content("forget-admission", plan.model_dump(mode="json"))
        return plan.model_copy(update={"admission": proof})

    def _read_record(
        self, scope: ScopeV1, grant: PrincipalGrant, said: SaidV1, text: str,
        places: ParsedRequest, *, session: str, turn: str,
    ) -> str:
        """Keep the full message and the request's own ranges before any proposal.

        A second prepare, the tagged Add of the turn and a resend find the record of the first
        read. It keeps the words of that read: a later reading can hold a blank in their place.
        """
        record_id = request_id(self._writer, scope, session, turn, places)
        stored = self._records.load(scope, record_id)
        if stored is None or stored.lapsed:
            record_id = self._core.read(scope, said, text, places, principal=grant.principal_id,
                                        session=session, turn=turn)
            stored = self._records.load(scope, record_id)
        if (stored is None or stored.principal_id != grant.principal_id
                or stored.said.issued != said.issued or stored.asked != places.asked):
            raise QuoteMemError("binding_mismatch", "The issued request read changed")
        return record_id

    def _keyed_record(
        self, scope: ScopeV1, grant: PrincipalGrant, *, user: str, session: str,
        turn: ContentBindingDigest, text: str, reading: ReadRequest, key: ContentBindingDigest,
        evidence: tuple[str, str, int] | None = None,
    ) -> str:
        """The record of a request the plugin's read issued a key for."""
        issued = IssuedV1(
            request_key=key, turn_binding=turn, prepare_binding=prepare_binding(
                self._writer.bind_content, scope_id=scope.scope_id, user_id=user,
                session_id=session, statement=_shown(reading.statement)))
        return self._read_record(
            scope, grant, SaidV1(route="plugin", role="user", evidence=evidence, issued=issued),
            text, request_places(reading), session=session, turn=turn)

    @forget_thinking.in_chat_call
    def open_chat_requests(
        self, request: AddRequestV1, asked: Sequence[AskedWords],
    ) -> list[AskedWords]:
        """Open the Add's requests. An unsettled sentence goes only to the core's chooser.

        Returns each request with its record. A request no parse placed in its message has
        none, so nothing can be agreed on for it.
        """
        scope, grant = self._scope(request.user_id)
        stored, received = self._choices.stored_add(scope, request)
        answer_turn = self.asking_turn(request) if any(row.unsettled for row in asked) else None
        opened: list[AskedWords] = []
        for row in asked:
            if row.at is None or row.ordinal is None:
                opened.append(row)
                continue
            message = request.messages[row.ordinal]
            said = SaidV1(
                route="chat", role="user", speaker=message.speaker,
                imported=(message.undated_import or dated_away(message, received)
                          or request.source_metadata_version is not None),
                told_at=message.timestamp, evidence=(request.session_id, stored, row.ordinal))
            turn = chat_turn(request.request_id, row.ordinal)
            record = self._read_record(
                scope, grant, said, row.at.message, row.at.places, session=request.session_id,
                turn=turn)
            opened.append(replace(row, record=record))
            if row.unsettled:
                statements = self._statement_forget()
                correction = statements.question_choice(
                    scope, request.session_id, request.request_id, row.words)
                offered = ((correction[0],) if correction else
                           statements.choice_ids(scope, row.words)
                           or statements.ended_choices(scope, row.words))
                self._core.offer(
                    scope, record, offered=offered, bind=self._writer.bind_content,
                    at=At(request.session_id, answer_turn or turn, answer_turn is not None))
        return opened

    def by_record(
        self, request: AddRequestV1, asked: Sequence[AskedWords], *, swept: bool = False,
    ) -> dict[str, ChatForgetRequest]:
        """What each request of an Add came to, as its own record has it (`open_chat_requests`):
        by its words, or by the key of a tagged one. It answers where a forget was stopped
        before its report was kept, and with ``swept`` once the values the requests asked for
        were taken as well (`Account.swept`). The store is read and nothing is carried out."""
        scope, _ = self._scope(request.user_id)
        placed = [(row.words, chat_turn(request.request_id, row.ordinal), row.at.places, False)
                  for row in asked if row.at is not None and row.ordinal is not None]
        if has_forget_turn(request):
            placed += [(str(row.key), chat_turn(request.request_id, row.ordinal)
                        if row.turn is None else str(row.turn.binding),
                        request_places(row.reading), row.turn is not None)
                       for row in self._add_forget_reads(scope, request, include_staged=False)
                       if row.reading is not None]
        found: dict[str, ChatForgetRequest] = {}
        for name, turn, at, tagged in placed:
            outcome = self._core.told(scope, request_id(
                self._writer, scope, request.session_id, turn, at), swept=swept)
            # The question of a tagged request is its client's to show.
            if outcome is not None and not (tagged and outcome.account.state == ASKS):
                found[name] = StatementForget._chat_settled(name, outcome)  # pyright: ignore[reportPrivateUsage]
        return found

    @forget_thinking.in_chat_call
    def asking_turn(self, request: AddRequestV1) -> str | None:
        """The turn of the person who can answer what this Add asks; None: nobody is there."""
        scope, _ = self._scope(request.user_id)
        said = next_turn(request, self._choices.stored_add(scope, request)[1])
        if said is None:
            return None
        return chat_turn(request.request_id, said[0])

    def _issued(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementPrepareRequestV1,
        key: ContentBindingDigest,
    ) -> tuple[str, ForgetTurnCoordinate, ForgetTurnRequestsV1, ReadRequest]:
        """Check the key, caller and exact request words before opening the sealed turn."""
        def mismatch() -> QuoteMemError:
            return QuoteMemError("operation_conflict", "Prepare requires a matching prior read")

        expected = prepare_binding(
            self._writer.bind_content, scope_id=scope.scope_id, user_id=request.user_id,
            session_id=request.client_session_id, statement=request.statement)
        def issued() -> ForgetRequestV1 | None:
            return next((row for row in requests_of(self._writer, scope)
                         if row.said.issued and row.said.issued.request_key == key), None)

        found = issued()
        if found is None and (early := self._early.take(
                key, scope_id=scope.scope_id, session_id=request.client_session_id,
                principal_id=grant.principal_id, prepare_binding=expected)) is not None:
            self._open_early(scope, grant, request, key, early)
            found = issued()
        if (not found or not found.live or found.principal_id != grant.principal_id
                or not found.said.issued or found.said.issued.prepare_binding != expected
                or (found.expires_at is not None and self._now() >= found.expires_at)):
            raise mismatch()
        binding = ContentBindingDigest(found.said.issued.turn_binding)
        read = ledger_of(self._writer, self._now).turn(scope.scope_id, binding)
        if read is None:
            raise mismatch()
        entry = next((row for row in read.requests if row.request_key == key), None)
        if not entry or not entry.reading:
            raise mismatch()
        record = self._records.load(scope, found.id)
        if record is None or not record.words:
            raise mismatch()
        original = record.words.encode()[entry.sentence_start:entry.reading.stop].decode()
        reading = issued_request(read, key, scope.scope_id, binding, request.statement,
                                 self._writer.bind_content, original=original)
        if reading is None or set(request_places(reading).asked).isdisjoint(found.asked):
            raise mismatch()
        turn = ForgetTurnCoordinate(
            binding=binding, context=read.context, sentence_start=entry.sentence_start,
            target=entry.target)
        return record.id, turn, read, reading

    def _as_typed(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementPrepareRequestV1,
        key: ContentBindingDigest, reading: ReadRequest, prior: PreviousWordsV1 | None,
    ) -> tuple[str, str, ReadRequest] | None:
        """The issued request as the person typed it, with a record of its own and its turn;
        None when it names no value the user's stored text still holds (`typed_words`). The
        issued record keeps the places in the marked message, which the turn's Add finds, and
        ends once the typed one has its plan: until then the prepare can be tried again."""
        kept = self._typed.of(scope.scope_id, key)
        if kept is None:
            return None
        words, previous = kept
        if any(quote.source == "previous" for quote in reading.asked):
            previous = self._typed.restore(
                self._writer, self._publisher, scope, prior, previous)
            if not words.names_value(reading, previous):
                return None
        typed, turn = words.reading(reading, previous), _typed_turn(key)
        return self._core.read(
            scope, SaidV1(route="plugin", role="user"), words.typed, request_places(typed),
            principal=grant.principal_id, session=request.client_session_id, turn=turn), turn, typed

    def _open_early(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementPrepareRequestV1,
        key: ContentBindingDigest, early: EarlyRead,
    ) -> None:
        """Write the turn and the record of a request read before its user had a scope."""
        text = self._writer.withheld_seal().open_words(
            scope.scope_id, f"early:{key}", early.sealed_text)
        entry = next(row for row in early.read.requests if row.request_key == key)
        stop = len(text.encode()) if entry.reading is None else entry.reading.stop
        reading = issued_request(
            early.read, key, scope.scope_id, early.turn.binding, request.statement,
            self._writer.bind_content,
            original=text.encode()[entry.sentence_start:stop].decode())
        if reading is None:
            return
        ledger = ledger_of(self._writer, self._now)
        current = ledger.turn(scope.scope_id, early.turn.binding)
        if current is not None and current.context != early.turn.context:
            raise QuoteMemError("operation_conflict", "The turn was stored in another context")
        ledger.keep_turn(scope.scope_id, early.turn.binding, early.read)
        self._keyed_record(
            scope, grant, user=request.user_id, session=request.client_session_id,
            turn=early.turn.binding, text=text, reading=reading, key=key)

    def _link_turns(self, scope: ScopeV1, request: AddRequestV1) -> None:
        """Attach each stored tagged message to its earlier prompt-hook requests."""
        stored, _ = self._choices.stored_add(scope, request)
        for ordinal, message in enumerate(request.messages):
            key = message.forget_turn_key
            if message.may_ask and key is not None:
                binding = forget_turn_binding(
                    self._writer.bind_content, scope.scope_id, request.session_id, key,
                    message.content)
                self._records.link(
                    scope, binding, (request.session_id, stored, ordinal))

    def _question_turn(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementPrepareRequestV1,
        key: ContentBindingDigest,
    ) -> tuple[str, int] | None:
        """A question attached to a replayed prepare belongs to that key alone."""
        pending = self._records.open_question(scope, request.client_session_id, chat=False)
        if (pending is not None and pending.principal_id == grant.principal_id and pending.asked
                and pending.turn == turn_key(self._writer, scope, _typed_turn(key))):
            return _typed_turn(key), pending.asked[0][0]
        if (pending is None or pending.principal_id != grant.principal_id or not pending.asked
                or pending.said.issued is None or pending.said.issued.request_key != key):
            return None
        return pending.said.issued.turn_binding, pending.asked[0][0]

    def _check_original(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1, plan: ForgetPlanV2,
    ) -> None:
        expected = prepare_binding(
            self._writer.bind_content, scope_id=scope.scope_id, user_id=request.user_id,
            session_id=request.client_session_id, statement=request.statement,
        )
        if plan.request_key != request.request_key or plan.request_binding != expected:
            raise QuoteMemError("operation_conflict", "Prepare requires a matching prior request")

    def _keyed_prepare_reply(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1, plan: ForgetPlanV2,
    ) -> MemoryForgetStatementPreparedV1:
        self._check_original(scope, request, plan)
        if plan.state in (NOTHING_MATCHED, WHICH_ONE):
            # The plan says only how it ended. The request's record says why, and what is left.
            record = asked_as(self._writer, scope, plan.request_key,
                              session=request.client_session_id, turn=request.request_id)
            ended = None if record is None else self._core.told(scope, record.id)
            account = None if ended is None or ended.account.state != NOTHING else (
                ended.account.public)
            return MemoryForgetStatementPreparedV1(
                status=plan.state, confirmation=None, expires_at=None, candidates=[],
                decision=None, request_key=plan.request_key,
                account=account,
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

    @forget_thinking.in_chat_call
    def forget_in_chat(
        self, *, user_id: str, session_id: str, statements: Sequence[str],
        request_id: str | None = None, asked: Sequence[AskedWords] = (),
        before: int | None = None, answer_turn: str | None = None,
    ) -> ChatForgetOutcome:
        """Forget what one Add's in-chat requests ask to forget (``StatementForget.chat_forget``).
        ``asked`` holds what was read of each of them, with its record, in the same order, and
        ``answer_turn`` names the turn of the one person who can answer a question here.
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
                # One operation reads unchanged memories once, as a prepare and a confirmation do.
                with self._hiding_queries(scope) if statements else nullcontext(), (
                        self._owner.refusing()), forget_hooks.applying(), (
                        self._writer.reading_revisions()):
                    with run_of(None):
                        planner = self._statement_forget()
                        if before is None and request_id is not None:
                            key = next((row.record for row in asked if row.record), None)
                            if key and (first := self._records.load(scope, key)):
                                before = planner.before_newer(scope, first)
                        if before is not None:
                            planner = planner.within(
                                scope, before, command=(session_id, request_id)
                                if request_id is not None else None)
                        outcome = planner.chat_forget(
                            scope, lambda: self._scope(user_id)[1], user_id=user_id,
                            session_id=session_id, statements=statements,
                            request_id=request_id, asked=asked, answer_turn=answer_turn)
                    if not outcome.requests and (outcome.forgotten or outcome.withheld) and \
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

    @forget_thinking.in_chat_call
    def forget_awaited(self, *, user_id: str, session_id: str, request_id: str,
                       passes: Callable[[Exception], bool]) -> None:
        """Carry out what the user asked to forget after this Add and before anybody had read
        it, on what it told, in the order asked (``store.forget_request.awaited``).

        An error that ``passes`` is raised: the request goes on from its stored votes the next
        time. Any other ends that request as not done.
        """
        scope, _ = self._scope(user_id)
        add = add_key(self._writer, scope, session_id, request_id)
        waiting, watch = waiting_add(self._writer, scope, add), self._chat_watch
        for row in () if waiting is None else awaited(
                self._writer, scope, add, waiting.owner_run_id):
            record = self._records.load(scope, row.id)
            if record is None or not record.live:
                continue
            outcome = None
            try:
                with (watch(user_id, session_id, request_id) if watch is not None
                      else nullcontext()) as ready:
                    if ready is False:
                        raise QuoteMemError("service_unhealthy", "Its values are not hidden yet")
                    with self._hiding_queries(scope), self._owner.refusing(), (
                            forget_hooks.applying()), self._writer.reading_revisions(), (
                            run_of(None)):
                        outcome = self._statement_forget().carry_awaited(
                            scope, self._scope(user_id)[1], record, (session_id, request_id))
                ended = "kept"
            except Exception as error:
                if passes(error):
                    raise
                service_log.fault(service_log.Place.CHAT_FORGET, error)
                ended = "failed"
            self._records.end(scope, record.id, ended, (), None)
            if outcome is not None and (outcome.removed or outcome.changed):
                self._purge_early(scope)

    @property
    def chat_choices(self) -> ForgetChoices:
        return self._choices

    def _answer_send(self, scope: ScopeV1) -> Send:
        """How the readers of an answer in words are asked (``ForgetCore.read_answer``)."""
        sender = WriterStore(self._writer, self._now, scope).judge_send
        return cast(Send, sender) if sender else lambda _: None

    def _read_answer(self, scope: ScopeV1, record_id: str, turn: str, text: str,
                     at: At) -> tuple[int, ...] | None:
        return self._core.read_answer(
            scope, record_id, turn, text, send=self._answer_send(scope),
            bind=self._writer.bind_content, at=at)

    def _forget_answer(self, request: AddRequestV1) -> ChatForgetOutcome | None:
        """Resolve only the question waiting before this Add. Other words may ask more."""
        scope, grant = self._scope(request.user_id)
        _, received = self._choices.stored_add(scope, request)
        said = next_turn(request, received)
        turn = chat_turn(request.request_id, said[0]) if said else None
        found = self._records.open_question(scope, request.session_id, chat=True, turn=turn)
        if (found is None or found.principal_id != grant.principal_id
                or found.said.route != "chat" or not found.question
                or not found.question.waits_in_chat):
            return None
        # Without lines to choose from, only another request can clarify the limit.
        # Wait for the planner to find one before spending the question on this turn.
        if found.question.protected and not found.question.shown:
            return None
        watch = self._chat_watch
        with (watch(request.user_id, request.session_id, request.request_id)
              if watch is not None else nullcontext()) as ready:
            if ready is False:
                return ChatForgetOutcome(0, 0, 0, 0, 0)
            with self._hiding_queries(scope), self._owner.refusing(), forget_hooks.applying():
                answer = answer_turn(
                    self._core, self._records, scope, lambda: self._scope(request.user_id)[1],
                    request, received=received, send=self._answer_send(scope),
                    bind=self._writer.bind_content)
        if answer is None or not answer.whole:
            return None
        done = answer.outcome.done
        return ChatForgetOutcome(
            forgotten=sum(bool(row.memory_id) for row in done), changed=0, marked=0,
            withdrawn=0, calls=0, withheld=sum(not row.memory_id for row in done))

    @forget_thinking.in_chat_call
    def forget_add_request(self, request: AddRequestV1) -> ChatForgetOutcome | None:
        """Carry out the settled requests of a completed Add using its own authorization.

        Args:
            request: The exact Add whose admission proved the user-message readings.

        Returns:
            The keyed Add's effects, or None when the native chat executor owns the Add.

        Raises:
            QuoteMemError: The scope or a prepared operation moved before it could be applied.
        """
        if not has_forget_turn(request):
            return self._forget_answer(request)
        scope, grant = self._scope(request.user_id)
        self._link_turns(scope, request)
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
            stored, _ = self._choices.stored_add(scope, request)
            created: set[str] | None = None
            calls = forgotten = withheld = 0
            ledger = ledger_of(self._writer, self._now)
            # The Add's reads withhold its requests by these ranges from here on.
            statements.keep_request_parts(scope, request.session_id, request.request_id)
            witnesses = statements.add_witnesses(scope, request.session_id, request.request_id)
            # Each request is planned after the one before it was carried out, as two messages
            # would be: a plan made beside it would name what that one takes or rewords.
            for row in reads:
                try:
                    checkpoint = ledger.lookup_request(scope.scope_id, row.key, turn=row.turn)
                except LedgerError as error:
                    raise QuoteMemError("operation_conflict", str(error)) from error
                planner = statements
                if row.before is not None:
                    planner = statements.within(
                        scope, row.before, command=(request.session_id, request.request_id),
                        spot=row.spot)
                asked = row.reading.statement if row.reading else row.statement
                confirmation: MemoryForgetStatementRequestV1 | None = None
                read_point = statements.read_point()
                if checkpoint is None:
                    if row.reading is None:
                        continue
                    asked = _shown(asked)
                    record = self._added_record(scope, grant, request, row, stored)
                    prepared = planner.prepare_keyed(
                        scope, grant, MemoryForgetStatementPrepareRequestV1(
                            schema_version=1, user_id=request.user_id,
                            client_session_id=request.session_id, request_id=row.key,
                            statement=asked, request_key=row.key,
                        ), reading=row.reading, from_add=True, turn=row.turn,
                        add_id=request.request_id, record=record,
                    )
                    if isinstance(prepared, MemoryForgetStatementPreparedV1):
                        if prepared.calls is not None:
                            calls += prepared.calls.judge
                        confirmation = prepared.confirmation
                    else:
                        checkpoint = prepared.plan
                if confirmation is None:
                    if checkpoint is None or checkpoint.state in TERMINAL or (
                            not checkpoint.from_add):
                        continue
                    confirmation = restore_statement_resume(
                        self._writer, scope, ContentBindingDigest(checkpoint.plan_id),
                        user_id=request.user_id, client_session_id=request.session_id,
                        clock=self._now,
                    )
                    if confirmation is None:
                        raise QuoteMemError(
                            "operation_conflict", "The Add forget plan cannot resume")
                if read_point != statements.read_point():
                    raise QuoteMemError(
                        "operation_conflict", "The scope changed during Add forget prepare",
                    )
                if created is None:
                    created = statements._created_by(  # pyright: ignore[reportPrivateUsage]
                        scope, request.request_id)
                with statements.add_turn(scope, confirmation):
                    if planner is not statements and not planner.permits_plan(
                            scope, confirmation, asked, ()):
                        continue
                    result = self.forget_statement(self._approved(
                        confirmation, source_before=planner.source_before))
                    forgotten += result.forgotten or 0
                    withheld += result.withheld_spans or 0
            taken = len(created - statements._created_by(  # pyright: ignore[reportPrivateUsage]
                scope, request.request_id)) if created else 0
        # The normal confirmation sweeps its own tombstones. The Add still checks
        # for restatements of older tombstones, including the zero-statement case.
        swept = self.forget_in_chat(
            user_id=request.user_id, session_id=request.session_id,
            request_id=request.request_id, statements=(),
        )
        unmatched = {(row.ordinal, quote.byte_start) for row in reads if row.reading is not None
                     and (plan := ledger.lookup_request(
                         scope.scope_id, row.key, turn=row.turn)) is not None
                     and plan.state in (NOTHING_MATCHED, WHICH_ONE)
                     for quote in row.reading.asked if quote.source == "message"}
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
                    statement=row.key, status=INCOMPLETE,
                    lost=tuple(lost), forgotten=0,
                    bundled=len(lost), earlier=False, withheld=0) for row in reads if lost],
                swept.taken + taken,
            )
        return replace(swept, forgotten=swept.forgotten + forgotten,
                       withheld=swept.withheld + withheld, calls=swept.calls + calls,
                       taken=max(swept.taken, kept_taken))

    def _added_record(
        self, scope: ScopeV1, grant: PrincipalGrant, request: AddRequestV1, row: _AddForgetRead,
        stored: str,
    ) -> str:
        """The record of one request of an Add with a tagged message, tagged or beside it."""
        assert row.reading is not None
        text = request.messages[row.ordinal].content
        if row.turn is not None:
            return self._keyed_record(
                scope, grant, user=request.user_id, session=request.session_id,
                turn=row.turn.binding, text=text, reading=row.reading, key=row.key,
                evidence=(request.session_id, stored, row.ordinal))
        opened, = self.open_chat_requests(request, [AskedWords(
            row.reading.statement, ordinal=row.ordinal,
            at=AskedAt(text, request_places(row.reading)))])
        return cast(str, opened.record)

    @forget_thinking.in_chat_call
    def add_request_forgets(self, request: AddRequestV1) -> list[dict[str, object]] | None:
        """Report retained effects for the exact Add turn without sending provider inputs.

        Args:
            request: The Add whose requests are being reported.

        Returns:
            Keyed report rows in original message and sentence order, or None when the
            established chat report owns the result.
        """
        if not has_forget_turn(request):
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
            asked = row.reading.statement if row.reading and row.beside else row.statement
            receipt = None if checkpoint is None else project_add_forget_receipt(
                checkpoint, request_key=row.key, plugin_handled=not checkpoint.from_add,
            )
            if checkpoint is None or receipt is None:
                reports.append({
                    "request": asked, "request_key": row.key, "status": "pending",
                    "forgotten": 0, "withheld_spans": 0, "bundled": 0, "earlier": False,
                })
                continue
            remains = list(receipt.remains)
            named = {r.row_ref for r in remains if r.surface == Surface.MEMORY_HEAD.value}
            extra = [ForgetRemainV1(surface=Surface.MEMORY_HEAD.value, row_ref=mid,
                                    kind="bundled") for mid in result.lost if mid not in named]
            stated = receipt.receipt.statement
            reports.append({
                "request": asked, "request_key": receipt.request_key,
                "status": INCOMPLETE if result.lost else receipt.status,
                "forgotten": receipt.forgotten,
                "withheld_spans": receipt.withheld, "earlier": receipt.earlier,
                "bundled": sum(remain.count for remain in (*remains, *extra)
                               if remain.kind == PublicRemainKind.BUNDLED.value),
                "receipt": receipt.receipt.model_dump(mode="json"),
                **({} if stated is None or stated.account is None else {
                    "account": stated.account.model_dump(mode="json")}),
                "remains": [remain.model_dump(mode="json") for remain in (*remains, *extra)],
            })
            unmatched = receipt.status == NOTHING_MATCHED
            if unmatched and row.reading is not None and self._statement_forget().went_beside(
                    scope, request_id(
                        self._writer, scope, request.session_id,
                        row.turn.binding if row.turn else chat_turn(
                            request.request_id, row.ordinal), request_places(row.reading)),
                    row.reading.statement, remembered=True):
                reports[-1]["status"] = "forgotten"
                continue
            if receipt.incomplete is not None or unmatched:
                with self._writer.mutex:
                    matches = self._statement_forget().readable_spellings(
                        scope, row.statement, unmatched=unmatched)
                if matches:
                    reports[-1].update(possible_matches=matches, message=SPELLING_HELP)
        # A request the Add itself could not carry out is asked about by its own words and
        # key. Its siblings keep their receipts, and only the next turn can select anything.
        for row, report in zip(reads, reports, strict=True):
            if row.turn is None or report["status"] not in (NOTHING_MATCHED, WHICH_ONE):
                continue
            offer = self._choices.offer(
                request.user_id, request.session_id, "plugin", row.turn.binding,
                start=command_range(row.reading)[0] if row.reading else row.turn.sentence_start)
            if offer is not None:
                report.update(offer.report)
                break
        # A tagged request with no match has a checkpoint but no statement receipt.
        for report in reports:
            if report["status"] == NOTHING_MATCHED and "account" not in report:
                report["account"] = Account(
                    NOTHING, NOTHING_MATCHED, unplaced=True).public.model_dump(mode="json")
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
            if not message.may_ask:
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
                    sentence_start=row.entry.sentence_start, target=row.entry.target)
                ordered.setdefault(row.request_key, _AddForgetRead(
                    row.request_key, row.sentence, turn, row.message_ordinal, row.reading,
                    ledger.lookup_request(scope.scope_id, row.request_key, turn=turn),
                    request.messages[row.message_ordinal].timestamp,
                    None if (reading := row.entry.reading) is None else Spot(
                        row.message_ordinal, row.entry.request_start, reading.end), row.beside))
        except LedgerError as error:
            raise QuoteMemError("operation_conflict", str(error)) from error
        return list(ordered.values())

    def _words_of(self, scope: ScopeV1, text: str) -> TypedWords:
        """A message of the user, and what a stored message says in place of its values."""
        port = self._writer.forgotten_values
        return TypedWords(text, () if port is None or not text else port.left_marks(
            scope.scope_id, text))

    @forget_thinking.in_chat_call
    def read_forget_requests(
        self, request: MemoryForgetReadRequestV1,
    ) -> MemoryForgetReadResponseV1:
        """What one user message asks to forget, as the request parse reads it
        (`forget_hooks.read_requested`), each request keyed over its sentence's UTF-8 bytes in
        the text (``request_key.mint``). An empty message asks nothing and calls nothing.

        Raises:
            QuoteMemError: ``provider_unavailable`` when no parse can read it, as when the
                provider gives no answer now about a message that does not begin as a
                request does (its Add reads it later), or ``delivery_busy`` if forgets of
                the user keep crossing the read.
        """
        scope, _ = self._scope(request.user_id)
        said = self._words_of(scope, request.text)
        before = self._words_of(scope, request.previous)
        prior = self._typed.previous(
            self._writer, scope, request.client_session_id, said, before,
            request.turn_key, request.previous_turn_key)
        request = request.model_copy(update={"text": said.shown, "previous": before.shown})
        if request.choose_ref is not None:
            if request.progress is not None:
                raise QuoteMemError("invalid_request", "Choose or check progress separately")
            return self._choices.read(
                request, request.choose_ref, lambda: self._read_alone(request, said, before, prior))
        return self._read_alone(request, said, before, prior)

    def _read_alone(
        self, request: MemoryForgetReadRequestV1, said: TypedWords, before: TypedWords,
        prior: PreviousWordsV1 | None,
    ) -> MemoryForgetReadResponseV1:
        """Read a message that answers no question and bind a previous message it quotes."""
        if request.progress is not None and not request.text:
            scope, grant = self._scope(request.user_id)
            progress = self.series.progress(scope, grant, request.progress)
            return MemoryForgetReadResponseV1(status=REQUEST_NOT_FOUND, requests=[],
                                              progress=progress)
        if not request.text.strip():
            return MemoryForgetReadResponseV1(status=REQUEST_NOT_FOUND, requests=[])
        scope, grant = self._scope(request.user_id)
        store = WriterStore(self._writer, self._now)
        read = forget_hooks.read_requested(
            scope.scope_kind, scope.scope_id, request.text, request.previous, store,
            identity=ReadIdentity(
                session_id=request.client_session_id, turn_key=request.turn_key))
        if read is None:
            raise QuoteMemError("provider_unavailable", "The forget requests cannot be read now")
        text, found = read
        if any(row.unheard for row in found) and not any(
                row.status == REQUEST_FOUND or _may_ask(row) or row.refused for row in found):
            raise QuoteMemError("provider_unavailable",
                                "No model answers whether the message asks to forget")
        turn = ContentBindingDigest(forget_turn_binding(
            store.bind_content, scope.scope_id, request.client_session_id, request.turn_key,
            text))
        context = turn_context(store.bind_content, turn, request.previous)

        def key(span: RequestSpan) -> RequestKey:
            return mint(store.bind_content, scope_id=scope.scope_id,
                        session_id=request.client_session_id, turn_key=request.turn_key,
                        received_text=text, previous=request.previous, span=span)

        ledger = ledger_of(self._writer, self._now)
        read = read_record(found, key, context, len(text.encode()), bind=store.bind_content)
        registered = registered_user(self._writer, scope.scope_id) is not None
        if read is not None and registered:
            if prior and any(quote.source == "previous" for row in found for quote in row.asked):
                read = read.model_copy(update={"previous": prior})
            # Kept before the caller can act on it: the turn's Add reads it here. A user
            # nothing was ever stored for has no forget an Add could lose.
            kept = ledger.keep_turn(scope.scope_id, turn, read)
            read = kept if kept.context == context else read
        pinned = read is not None and read.previous is not None
        # A turn its Add read first keeps the keys that reading was kept under.
        first = {} if read is None else {
            (entry.sentence_start, entry.target): ContentBindingDigest(entry.request_key)
            for entry in read.requests}

        def keep(request_key: RequestKey, row: ReadRequest) -> None:
            if registered:
                if said.names_value(row, before) or (
                        pinned and any(quote.source == "previous" for quote in row.asked)):
                    self._typed.keep(scope.scope_id, request_key, said, before)
                self._keyed_record(
                    scope, grant, user=request.user_id, session=request.client_session_id,
                    turn=turn, text=text, reading=row, key=ContentBindingDigest(request_key))
            elif (kept := read) is not None:
                # Nothing is stored for this user yet: it waits for their first Add.
                self._early.keep(request_key, lambda expires_at: EarlyRead(
                    scope_id=scope.scope_id, session_id=request.client_session_id,
                    principal_id=grant.principal_id, prepare_binding=prepare_binding(
                        self._writer.bind_content, scope_id=scope.scope_id,
                        user_id=request.user_id, session_id=request.client_session_id,
                        statement=_shown(row.statement)),
                    turn=ForgetTurnCoordinate(binding=turn, context=context,
                                              sentence_start=row.sentence.byte_start,
                                              target=row.target),
                    read=kept, sealed_text=self._writer.withheld_seal().seal_words(
                        scope.scope_id, f"early:{request_key}", text), expires_at=expires_at))

        response = read_answer(
            text, found, on_settled=keep, key=lambda span: first.get(
                (span[0], span[2] if len(span) == 3 else None)) or key(span))
        if response.status == REQUEST_UNSURE and response.requests and len(found) == 1:
            offer = self._choices.offer(
                request.user_id, request.client_session_id, "plugin", turn,
                start=found[0].sentence.byte_start)
            if offer is not None:
                return offer.read
        return response

    @forget_thinking.in_chat_call
    def chat_requests(self, *, user_id: str, texts: Sequence[str]) -> tuple[str, ...] | None:
        """What an Add's user messages ask to forget, as the request parse reads them (the
        parse its admission read, `forget_hooks.chat_requested`); None without a reading."""
        scope, _ = self._scope(user_id)
        return forget_hooks.chat_requested(scope.scope_id, texts,
                                           WriterStore(self._writer, self._now))

    @forget_thinking.in_chat_call
    def recorded_add_forgets(self, request: AddRequestV1) -> list[ChatForgetRequest] | None:
        """Read a completed native Add's saved results without asking its parser again."""
        scope, _ = self._scope(request.user_id)
        with self._writer.mutex:
            if read_admitted_add(
                self._writer, scope, request.session_id, request.request_id,
            ) is None:
                return None
            return self._statement_forget().recorded_add_forgets(scope, request)

    @forget_thinking.in_chat_call
    def add_forgets(
        self, *, user_id: str, request_id: str, statements: Sequence[str],
    ) -> tuple[list[ChatForgetRequest], int]:
        """What one Add's in-chat forget requests came to (``agent`` mode), read only:
        each request of ``statements`` (the Add's own, ``forget_requests``'s ``complete``) in
        order, ``pending`` until its in-chat forget recorded it, and the memories the Add
        itself made that its forget took."""
        scope, _ = self._scope(user_id)
        return self._statement_forget().add_forgets(scope, request_id, statements)

    @forget_thinking.explicit_call
    def forget_statement(
        self, request: MemoryForgetStatementRequestV1, *, recheck: bool = False,
    ) -> MemoryForgetStatementResponseV1:
        """Forget every target of the confirmed plan; resumable.

        The receipt names the confirmation as it was received, its approval included: a client
        compares that digest with what it sent.
        """
        return self._statement_forgotten(request, recheck=recheck).model_copy(update={
            "request_digest": integrity_digest(request.model_dump(mode="json"))})

    def _statement_forgotten(
        self, request: MemoryForgetStatementRequestV1, *, recheck: bool,
    ) -> MemoryForgetStatementResponseV1:
        source_selection = request.conversation is not None or bool(request.delete_sources)
        if not source_selection:
            plain = request.model_copy(update={"admission": None})
            if not request.admission or request.admission != self._approved(plain).admission:
                raise QuoteMemError("operation_conflict", "Prepare this statement again")
            request = plain
        scope, grant = self._scope(request.user_id)
        statements = self._statement_forget()
        if request.source_before is not None:
            statements = statements.for_fixed_plan(request.source_before)
            request = request.model_copy(update={"source_before": None})
        if not source_selection and request.plan_binding in self.series.known:
            return self.series.accept(scope, grant, request)
        try:
            if source_selection:
                from quotemem.service.forget_conversation import confirm
                return confirm(self, scope, grant, request)
            self._purge_early(scope)
            with (self._writer.reading_revisions(), self._hiding_queries(scope),
                  self._owner.refusing(request.span_intent), forget_hooks.applying()):
                add = self.add_replacement
                correction = (statements.plugin_replacement(scope, request)
                              if add is not None and not recheck else None)
                report = statements.confirm_report(
                    scope, grant, request, recheck=recheck, replacement=correction is not None)
                # What a verdict hook said remains, else what an apply transaction returned.
                left = report.remains or forget_hooks.applied_remains()
        except Refusal as refused:
            # A hook refused the forget's apply: a final incomplete answer of what it said
            # remains, never retried; the intents it prepared expired (`ForgetOwner.refusing`).
            result = refused_outcome(refused, "plan", request.plan_binding)
            left = places(self._writer, result.remains).left
            return MemoryForgetStatementResponseV1(
                status=result.status,
                request_digest=integrity_digest(request.model_dump(mode="json")),
                outcomes=[], scope_state="maintenance_pending" if self._scope_state(scope)
                else "ready", earlier=None, affected=[],
                remains=answer_remains(references(result.remains)),
                account=Account(NOTHING, UNFINISHED, left=left, failed=True).public)
        if add is not None and correction is not None and report.save_replacement:
            from quotemem.service.forget_replacement import originating, replacement_add

            # The erasure turn has ended. Native Add gets its own admission
            # cutoff. The same keyed receipt stays unchecked even on a crash.
            old, quotes, turn = correction
            replacement = replacement_add(
                request, quotes, bind=self._writer.bind_content, scope=scope.scope_id,
                old=old, turn=turn,
                sequence=statements.replacement_sequence(scope, request.plan_binding))
            try:
                with originating(request.plan_binding, replacement):
                    add(replacement)
                if report.status == VERIFIED:
                    with self._writer.write_scope():
                        if statements.replacement_present(scope, replacement, old):
                            ledger_of(self._writer, self._now).record_statement_recheck(
                                scope.scope_id, request.plan_binding, verified=True)
                        else:
                            report = statements.pending_replacement(report)
            except QuoteMemError:
                report = statements.pending_replacement(report)
            left = report.remains or left
        outcomes = report.outcomes
        verified = report.status == VERIFIED
        if verified:
            self._lift_early(scope, _statement_plan(request.plan_binding))
        plan = ledger_of(self._writer, self._now).plan(scope.scope_id, request.plan_binding)
        return MemoryForgetStatementResponseV1(
            status=report.status,
            request_digest=integrity_digest(request.model_dump(mode="json")),
            request_key=None if plan is None else plan.request_key,
            outcomes=self._with_receipts(outcomes),
            scope_state="maintenance_pending" if self._scope_state(scope) else "ready",
            earlier=statements.earlier(scope, request),
            forgotten=report.forgotten, withheld_spans=report.withheld,
            affected=list(report.affected), remains=[] if verified else answer_remains(left),
            account=report.told if report.account is None else report.account.public,
        )


def _memory_plan(intent_key: str) -> str:
    """The early parts' name of a planned forget of one memory (``EarlyParts.suspend``)."""
    return f"memory:{intent_key}"


def _statement_plan(plan_binding: str) -> str:
    """The early parts' name of a planned forget by statement (``EarlyParts.suspend``)."""
    return f"statement:{plan_binding}"
