"""Forget by statement: the plan of a prepared request, and the forget of its sentences."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final, cast

from quotemem.api.memory_forget import (
    MAX_FORGET_TARGETS,
    ForgetStatementAffectedV1,
    ForgetStatementCallsV1,
    ForgetStatementCandidateRefV1,
    ForgetStatementCandidateV1,
    ForgetStatementDecisionV1,
    ForgetStatementEarlierV1,
    ForgetStatementOutcomeV1,
    ForgetStatementSpanV1,
    ForgetStatementTargetV1,
    ForgetStatementVoteV1,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
    MemoryForgetStatementRequestV1,
    PickPromptVersion,
)
from quotemem.core.controls import (
    ForgetHandledEntryV1,
    ForgetKeptPlanV1,
    ForgetPlanWordsV1,
    ForgetRewordPlanV1,
)
from quotemem.core.ended_parts import (
    _ended_parts,  # pyright: ignore[reportPrivateUsage]
    _subject_split,  # pyright: ignore[reportPrivateUsage]
)
from quotemem.core.entities import USER, QuoteSpanV1, given_naming
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import PART_WHOLE, VOTE_NOT_ASKED, VOTE_UNSURE
from quotemem.core.forget_detail import (
    DetailRequest,
    attribute,
    detail_request,
    owned,
    with_thing,
    workplace_values,
)
from quotemem.core.forget_detail import (
    detail_values as detail_request_values,
)
from quotemem.core.forget_left import (
    ASKED_VALUE_PURPOSE,
    FACT_NAME_PURPOSE,
    FACT_VERB_PURPOSE,
    ask_clause,
    asked_fact,
    bare_fact,
    fact_names,
    fact_verbs,
    reads_kept,
    request_values,
    value_key,
)
from quotemem.core.forget_match import (
    Exclusion,
    asks_name,
    exclusion,
    nickname_request,
    probe,
)
from quotemem.core.forget_outcome import VERIFIED
from quotemem.core.forget_pick import (
    IDENTITY,
    MAX_FORGET_CANDIDATES,
    PART,
    UNRELATED,
    ForgetPickV1,
    Role,
    Send,
    forget_prompt,
    named_by_one,
    pick_targets,
)
from quotemem.core.forget_reword import (
    CODE_RUN,
    MAX_REWORDINGS,
    asked_sources,
    code_forms,
    contrasted_values,
    detail_values,
    forgotten_values,
    is_code,
    listed_values,
    quoted_projections,
    replaced_values,
    reworded_statement,
    selected_value,
    shows,
)
from quotemem.core.forget_state import (
    INTENT_TTL_MS,
    MAX_RESTATING_SPANS,
    ForgetRewordV1,
    ForgetSeedV1,
)
from quotemem.core.forget_wish import part_question
from quotemem.core.identity import ArtifactId, ContentBindingDigest, IntegrityDigest, control_id
from quotemem.core.privacy import english, support_words
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import (
    SHADOW_PURPOSE,
    content_terms,
    shadow_terms,
)
from quotemem.core.statement import name_norm, token_contained, token_seq
from quotemem.decide.transport import provider_sender
from quotemem.forget.past import PastSupport, PastValue, project_past_support
from quotemem.forget.plan import VALUE
from quotemem.forget.request_record import CUT, REWORD, ParsedRequest, SaidV1
from quotemem.forget.rules import asks_topic, limits_apart, limits_within
from quotemem.forget.seams import Classification, Outcome, Proposal
from quotemem.forget.units import Offer, name_group, rested_no_more
from quotemem.forget_kernel.protect import kept_name_protection
from quotemem.ingestion.boundary import AddRequestV1
from quotemem.ingestion.forget_requests import (
    asked_part,
    asks_all_of,
    asks_email,
    declines_forget,
    lived_value,
    old_value,
    points_back,
    requested,
    tells_new,
    whole_statement,
    whole_words,
)
from quotemem.providers.auth import PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.forget_answers import somebody_there
from quotemem.service.forget_base import StatementForgetBase, plain
from quotemem.service.forget_core import PASSED_OVER, At
from quotemem.service.forget_evidence import original_evidence
from quotemem.service.forget_hooks import (
    HOOKS,
    NAME_READ_KIND,
    PlanInput,
    PrepareFacts,
    ReadQuote,
    ReadRequest,
    VerdictInput,
    parsed,
    verdict,
)
from quotemem.service.forget_parts import (
    separate_limit,
)
from quotemem.service.forget_resume import restore_statement_resume, seal_statement_resume
from quotemem.service.forget_sequence import WriterStore, prepare_facts
from quotemem.service.forget_spans import merge_sentences
from quotemem.service.forget_time import time_choices
from quotemem.service.request_key import prepare_binding
from quotemem.store.consent import REFUSALS
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import gate_for
from quotemem.store.forget_admission import (
    forgotten_keywords,
    names_another,
    names_apart,
    names_replaced,
    names_value,
)
from quotemem.store.forget_ledger import (
    NOTHING_MATCHED,
    WHICH_ONE,
    ForgetPlanV2,
    ForgetTurnCoordinate,
    ForgetTurnRequestsV1,
    LedgerError,
    PlanItemV1,
    PlanReceiptV1,
    counter,
    ledger_of,
)
from quotemem.store.forget_run import (
    ForgottenFact,
    asks_everything,
    bare_name_stays,
    names_tied,
    naming_only,
)
from quotemem.store.memory_commit import readability

if TYPE_CHECKING:
    from quotemem.service.forget_statement import StatementForget

MAX_REPEATS: Final = 32
"""How often one direct request id starts over within the day its ended records are kept."""


class StatementPrepare(StatementForgetBase):
    """The prepare of a forget by statement."""

    # Prepare ---------------------------------------------------------------------------
    def asked_words(self, request: MemoryForgetStatementPrepareRequestV1,
                    scope: ScopeV1 | None = None) -> tuple[str, ...]:
        """What a forget by statement asks to forget: its words as they are when a read of the
        user's turn (``POST /memory/forget/read``) settled them (``request_key``), else the
        parse's reading of its sentences, or the request reader's when the parse gives none."""
        if request.request_key is not None:
            return (request.statement,)
        return parsed(request.statement, requested(request.statement, complete=True),
                      store=WriterStore(self._writer, self._clock, scope))

    def prepare(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, *, reading: ReadRequest | None = None,
        record: str | None = None,
    ) -> MemoryForgetStatementPreparedV1:
        """Search, pick and return the plan to confirm, or ``nothing_matched``.

        With a forget core the plan is only a proposal (`_settled`): the request's ``record``,
        or one opened here, holds the units, their votes and the preview to confirm.

        Raises:
            QuoteMemError: Search's own errors (``index_rebuilding`` under a fence,
                ``delivery_busy``); ``provider_unavailable`` when a pick decision got
                fewer than two answered votes; ``service_unhealthy`` without a
                Search or provider.
        """
        prepared = self._prepare(scope, grant, request, reading=reading, record=record)
        assert isinstance(prepared, MemoryForgetStatementPreparedV1)
        return prepared

    def prepare_keyed(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, *, reading: ReadRequest,
        from_add: bool = False, turn: ForgetTurnCoordinate | None = None,
        issued: ForgetTurnRequestsV1 | None = None, add_id: str | None = None,
        record: str | None = None,
    ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        """Prepare or join the authoritative plan for an authorized request key.

        Args:
            scope: The authenticated scope.
            grant: The caller's grant for that scope.
            request: The prepare request with its service-issued and verified key.
            reading: The verified reading bound to that same request.
            issued: The plugin reading, including a turn read before first registration.
            add_id: The Add whose evidence the request belongs to.
            from_add: The workspace's automatic Add operation will apply the draft.
            turn: The authenticated source coordinate, when provided by the caller.
            record: The request's record, when the route that read the message opened it.

        Returns:
            The new prepare answer, or the existing plan and any live sealed confirmation.

        Raises:
            QuoteMemError: The request has no key, the plan could not be prepared, or the
                ledger could not resolve its reservation.
        """
        if request.request_key is None:
            raise QuoteMemError("binding_mismatch", "Keyed prepare requires a request key")
        return self._prepare(scope, grant, request, reading=reading, record=record,
                             reservation=_RequestReservation(
                                 from_add, turn, issued, add_id, reading.sentence.text))

    def _answer_match(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1,
    ) -> MemoryForgetStatementPrepareRequestV1 | None:
        """An affirmative reply starts a separate ordinary plan for the surviving bearer."""
        reply = request.match_reply
        assert reply is not None
        invalid = QuoteMemError("operation_conflict", "The identity question is no longer open")
        if request.request_key is not None or not self._complete():
            raise invalid
        heads = self._current_heads(scope)
        head = heads.get(reply.memory_id)
        if head is None or reply.match_key != self.match_key(
                scope, request.client_session_id, reply.plan_binding, reply.memory_id):
            raise invalid
        if not ledger_of(self._writer, self._clock).match_answer(
                scope.scope_id, reply.plan_binding, reply.memory_id, reply.match_key,
                reject=not reply.same):
            raise invalid
        if not reply.same:
            return None
        entities = set(head.anchors) - {USER}
        if len(entities) != 1:
            raise invalid
        (person,) = entities
        names = {entry.name for snapshot in heads.values() for entry in snapshot.naming
                 if entry.entity_id == person}
        names.update(self._written_match(person))
        for name in sorted(names):
            words = f"everything about {name}"
            rows, resolved = self._whole_of(scope, [words])
            due, direct = self._held_due(scope, [words], resolved)
            if entities == set(resolved | due) and any(
                    row.memory_id == reply.memory_id for row in (*rows, *direct)):
                return request.model_copy(update={"statement": words, "match_reply": None})
        raise invalid

    def _prepare(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, *, reading: ReadRequest | None,
        reservation: _RequestReservation | None = None, record: str | None = None,
    ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        complete = self._complete()
        if not complete and reading and (reading.part_only or separate_limit(reading)):
            return MemoryForgetStatementPreparedV1(
                status=WHICH_ONE, confirmation=None, expires_at=None, candidates=[], decision=None)
        keys: list[str] = []
        if request.match_reply is not None:
            answered = self._answer_match(scope, request)
            if answered is None:
                return MemoryForgetStatementPreparedV1(
                    status=NOTHING_MATCHED, confirmation=None, expires_at=None,
                    candidates=[], decision=None)
            request = answered
        if reservation is not None and request.request_key is not None:
            keys.append(request.request_key)
        statement = request.statement
        told_then: tuple[str, ...] | None = None
        if complete:
            asked = self.asked_words(request if reading else request.model_copy(
                update={"request_key": None}), scope)
            if reading is None and declines_forget(request.statement, asked):
                return _not_requested()
            original = reading.sentence.text if reading is not None else request.statement
            told_then = time_choices(self._writer, scope, original, now=self._clock())
            if told_then == () or told_then is not None and self._core is None:
                return MemoryForgetStatementPreparedV1(
                    status=NOTHING_MATCHED, confirmation=None, expires_at=None,
                    candidates=[], decision=None)
            statement = asked[0] if len(asked) == 1 else request.statement
            if reading is None:
                keys.append(self._handled_key(scope, request.client_session_id, statement))
                if self._core is not None:
                    from quotemem.forget.parse import statement_reading

                    reading = statement_reading(request.statement, WriterStore(
                        self._writer, self._clock, scope))
        with gate_for(self._writer).operation(scope.scope_id, keys) as joined:
            replay = None if reservation is None else (
                lambda: self._lookup_statement_plan(scope, request))
            if replay is not None and (existing := replay()) is not None:
                return existing
            if self._search is None or self._provider is None:
                raise QuoteMemError("service_unhealthy",
                                    "Forget by statement has no Search or judge")
            if request.request_key is not None and reservation is None:
                raise QuoteMemError("binding_mismatch", "Prepare requires the issued reading")
            if record is None:
                record = self._opened_record(scope, grant, request, reading, reservation)
            if complete and told_then and record is not None:
                opened = record
                # Only its time says what is meant: the memories told then are the question.
                return self._unraced(scope, lambda: self._settled(
                    scope, grant, request, opened, _Proposed(
                        rows=(), same_fact=(), statement=request.statement, handled=None,
                        read_seq=self._commit_seq(), erase_epoch=0, calls=0, decision=None,
                        offered=told_then), reading=reading, reservation=reservation),
                    replay=replay, request=request, reservation=reservation)
            if complete:
                return self._unraced(scope, lambda: self._prepare_complete(
                    scope, grant, request, joined=joined, reading=reading, reservation=reservation,
                    record=record),
                    replay=replay, request=request, reservation=reservation)
            return self._unraced(scope, lambda: self._prepare_plain(
                scope, grant, request, reading=reading, reservation=reservation, record=record),
                replay=replay, request=request, reservation=reservation)

    def _lookup_statement_plan(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1,
    ) -> StatementPlanReplay | None:
        assert request.request_key is not None
        with self._writer.write_scope():
            try:
                plan = ledger_of(self._writer, self._clock).lookup_request(
                    scope.scope_id, request.request_key)
            except LedgerError as error:
                raise QuoteMemError("operation_conflict", str(error)) from error
            return None if plan is None else self._replay_statement(scope, request, plan)

    def _replay_statement(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1, plan: ForgetPlanV2,
    ) -> StatementPlanReplay:
        confirmation = restore_statement_resume(
            self._writer, scope, ContentBindingDigest(plan.plan_id), user_id=request.user_id,
            client_session_id=request.client_session_id, clock=self._clock,
        ) if plan.route == "statement" else None
        return StatementPlanReplay(plan, confirmation)

    def _unraced(
        self, scope: ScopeV1, build: Callable[[], _StatementDraft], *,
        replay: Callable[[], StatementPlanReplay | None] | None,
        request: MemoryForgetStatementPrepareRequestV1,
        reservation: _RequestReservation | None,
    ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        """Accept a draft only while its read generation, epoch and heads still stand.

        Wait for the scope to be unheld before building. Retry if a forget changed the
        scope or a candidate moved, unless the request already has a winning plan.
        """
        for attempt in range(PREPARE_ATTEMPTS):
            if attempt and replay is not None and (existing := replay()) is not None:
                return existing
            noted = (self._owner.wait_unheld(scope), self._epoch(scope))
            read_seq = self._commit_seq() if reservation is not None else 0
            with _read_once():
                draft = build()

            def accept(
                draft: _StatementDraft = draft, noted: tuple[int, int] = noted,
                read_seq: int = read_seq,
            ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay | None:
                with self._writer.write_scope():
                    if replay is not None and (winner := replay()) is not None:
                        return winner
                    if self._marks(scope) != noted or not self._at_heads(scope, draft.candidates):
                        return None
                    # Even an empty result writes a handled marker. Reject a
                    # competing turn before that write, under the same lock
                    # as the reservation, so an ordinary conflict stays local.
                    if reservation is not None and reservation.turn is not None:
                        assert request.request_key is not None
                        try:
                            ledger = ledger_of(self._writer, self._clock)
                            turn = reservation.turn
                            ledger.check_turn(scope.scope_id, turn, request.request_key)
                            # Read cannot write before registration. Keep its offsets
                            # before either plan reserves a key-only entry that would
                            # leave Add unable to identify the request.
                            if (reservation.issued is not None
                                    and ledger.turn(scope.scope_id, turn.binding) is None):
                                ledger.keep_turn(scope.scope_id, turn.binding, reservation.issued)
                        except LedgerError as error:
                            raise QuoteMemError("operation_conflict", str(error)) from error
                    answer = draft.publish()
                    if (reservation is not None and self._epoch(scope) >= 0
                            and isinstance(answer, MemoryForgetStatementPreparedV1)
                            and answer.status in (NOTHING_MATCHED, WHICH_ONE)):
                        return self._reserve_unmatched(
                            scope, request, reservation, read_seq, answer)
                    return answer

            # The span intent acquires the erasure turn before taking the Writer mutex.
            if draft.needs_span_intent:
                prepared = self._owner._in_turn(  # pyright: ignore[reportPrivateUsage]
                    scope, True, accept)
            else:
                prepared = accept()
            if prepared is not None:
                return prepared
        raise QuoteMemError("erasure_in_progress", "Forgets of the scope kept changing the plan")

    def _reserve_unmatched(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1,
        reservation: _RequestReservation, read_seq: int,
        prepared: MemoryForgetStatementPreparedV1,
    ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        """Record the keyed read without arming any erasure or storing any candidate text."""
        key = request.request_key
        assert key is not None
        writer = self._writer
        now = self._clock()
        plan = ForgetPlanV2(
            plan_id=writer.bind_content("forget-unmatched-plan", [scope.scope_id, key]),
            route="statement", request_key=key, from_add=reservation.from_add,
            request_binding=prepare_binding(
                writer.bind_content, scope_id=scope.scope_id, user_id=request.user_id,
                session_id=request.client_session_id, statement=request.statement,
            ), read_seq=read_seq,
            state=WHICH_ONE if prepared.status == WHICH_ONE else NOTHING_MATCHED,
            created_at=now,
            expires_at=now + INTENT_TTL_MS, ended_at=now, receipt=PlanReceiptV1(),
        )
        try:
            ledger = ledger_of(writer, self._clock)
            winner, created = ledger.reserve_request(scope.scope_id, plan, turn=reservation.turn)
        except LedgerError as error:
            raise QuoteMemError("operation_conflict", str(error)) from error
        return prepared if created else self._replay_statement(scope, request, winner)

    def _publish_statement(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1,
        prepared: MemoryForgetStatementPreparedV1, kept: ForgetKeptPlanV1, *,
        read_seq: int, handled: str, facts: PrepareFacts | None,
        reservation: _RequestReservation | None,
    ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        confirmation = prepared.confirmation
        assert confirmation is not None
        # Seal the request separately from the planner's words. A confirmation
        # may run after restart, without the process-local prepare facts.
        original = request.statement if reservation is None else reservation.original
        if kept.words is not None and original:
            sealed_request = self._writer.withheld_seal().seal_words(
                scope.scope_id, f"request:{confirmation.plan_binding}", original)
            words = kept.words.model_copy(update={"original": sealed_request})
            kept = kept.model_copy(update={"words": words})
        if reservation is not None:
            assert facts is not None and request.request_key is not None
            now = self._clock()
            if now >= confirmation.expires_at:
                raise QuoteMemError("intent_expired", "The preview ended before it was stored")
            writer = self._writer
            sealed = seal_statement_resume(writer, scope, kept, confirmation)
            plan = ForgetPlanV2(
                plan_id=confirmation.plan_binding, route="statement",
                request_key=request.request_key, read_seq=read_seq,
                request_binding=prepare_binding(
                    writer.bind_content, scope_id=scope.scope_id, user_id=request.user_id,
                    session_id=request.client_session_id, statement=request.statement,
                ), from_add=reservation.from_add,
                read_epoch=counter(writer, f"erase_epoch:{scope.scope_id}"),
                read_tombstone_seq=counter(writer, f"tombstone_seq:{scope.scope_id}"),
                state="prepared", created_at=now, expires_at=confirmation.expires_at,
            )
            items = [*(PlanItemV1(kind="memory", ref=take.memory_id, at_seq=read_seq)
                       for take in facts.take),
                     *(PlanItemV1(kind="span", ref=span.evidence_id, at_seq=read_seq,
                                  byte_start=span.byte_start, byte_end=span.byte_end)
                       for span in facts.withheld)]
            try:
                winner, created = ledger_of(writer, self._clock).reserve_request(
                    scope.scope_id, plan, items, kept=sealed, turn=reservation.turn)
            except LedgerError as error:
                raise QuoteMemError("operation_conflict", str(error)) from error
            if not created:
                return self._replay_statement(scope, request, winner)
        else:
            self._keep_plan(scope, kept)
        self._record_handled(
            scope, handled, statement="prepared", statement_seq=read_seq,
            asked=(request.client_session_id, request.request_id, confirmation.plan_binding),
            request_key=request.request_key, open_plan=reservation is None)
        if facts is not None:
            forget_hooks.prepared(facts)
        return prepared

    def _at_heads(
        self, scope: ScopeV1, candidates: Sequence[ForgetStatementCandidateV1 | _Candidate],
    ) -> bool:
        """Whether every candidate a plan read is still at the head it read."""
        writer = self._writer
        with writer.write_scope():
            for row in candidates:
                item = writer.get_row("item", row.memory_id)
                if item is None or item["scope_id"] != scope.scope_id or (
                        item["current_revision_id"] != row.revision_id):
                    return False
        return True

    def _part_question(
        self, scope: ScopeV1, request: MemoryForgetStatementPrepareRequestV1,
        candidates: Sequence[_Candidate], held: Sequence[_Candidate], *texts: str,
        named: Iterable[_Candidate] = (), detail: bool = False,
    ) -> _StatementDraft:
        """Publish a choice only after checking the heads and read epoch. The list holds
        every memory the declined plan took (``named``, its targets) before the ones it
        held back: a question about the rest never leaves out what was asked for."""
        asked = list({row.memory_id: row for row in (*named, *held)}.values())

        def publish() -> MemoryForgetStatementPreparedV1:
            self._ask_parts(scope, request.client_session_id, (request.statement, *texts),
                            asked, detail=detail)
            labels = self.part_labels(scope, request.client_session_id, request.statement)
            return MemoryForgetStatementPreparedV1(
                status=WHICH_ONE, confirmation=None, expires_at=None, candidates=[], decision=None,
                possible_matches=labels, part_only=detail)

        return _StatementDraft(candidates, publish)

    def _initial_picks(
        self, statement: str, candidates: Sequence[_Candidate], pick: ForgetPickV1 | None,
        corrections: set[str],
    ) -> tuple[dict[int, _Candidate], dict[int, Exclusion], set[str]]:
        """Apply exclusions to the vote, but honor an explicit list on the same field."""
        chosen: set[int] = set()
        if pick is not None:
            chosen = {*pick.targets, *(i for i, role in enumerate(pick.roles)
                                       if role in _PARTS)} - _spared(candidates, pick.roles)
        listed = self._listed_targets(statement, candidates)
        included = {i for i, row in enumerate(candidates)
                    if row.memory_id in listed or row.memory_id in corrections}
        excluded: dict[int, Exclusion] = {i: why for i in chosen - included
                    if (why := exclusion(statement, candidates[i].statement)) is not None}
        picked = {i: candidates[i] for i in sorted(chosen | included) if i not in excluded}
        return picked, excluded, listed

    def _named_constituents(
        self, statement: str, rows: Sequence[_Candidate], roles: Sequence[Role],
        members: Sequence[int],
    ) -> set[str]:
        """Check a minimal statement confirmation's itemized, whole claims.

        In this route a part can be a complete assertion in a joint request.
        Every such assertion must be present in full, in order. Each intervening
        word must itself belong to another named constituent or its identity.
        The confirmation lists every full head and binds its exact revision.
        This proof never authorizes an automatic chat removal.
        """
        asked = token_seq(statement)
        if not asked:
            return set()
        covered: set[int] = set()
        for index, role in enumerate(roles):
            if role == IDENTITY:
                words = set(token_seq(rows[index].statement))
                covered.update(i for i, word in enumerate(asked) if word in words)
        named: set[str] = set()
        for index in members:
            row = rows[index]
            claims = [row.statement]
            if len(row.quotes) == 1:
                quote, = self._quote_texts(row.quotes)
                subject, end = _subject_split(row.statement)
                told, start = _subject_split(quote)
                head = token_seq(row.statement[end:])
                source = token_seq(quote[start:])
                if (subject and subject == told and head and source
                        and _stem(head[0]) == _stem(source[0]) and head[1:] == source[1:]):
                    claims.append(quote)
            for claim in claims:
                words = token_seq(claim)
                if not words:
                    continue
                positions: list[int] = []
                remaining = enumerate(asked)
                for word in words:
                    found = next((i for i, token in remaining if token == word), None)
                    if found is None:
                        break
                    positions.append(found)
                else:
                    covered.update(positions)
                    named.add(row.memory_id)
                    break
        return named if len(covered) == len(asked) else set()

    def _prepare_plain(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, *, reading: ReadRequest | None = None,
        reservation: _RequestReservation | None, record: str | None = None,
    ) -> _StatementDraft:
        """A prepare that is not complete: Search, one pick, the plan. What an ``agent`` Add
        held apart from someone the request names joins the pick in its free places, the rest
        in one more pick (`_held_offered`)."""
        read_seq = None if reservation is None else self._commit_seq()
        hits = self._hits(scope, request.user_id, request.statement, MAX_FORGET_CANDIDATES)
        candidates, erase_epoch = self._candidates(scope, hits)
        offered = self._held_offered(scope, [request.statement], frozenset(),
                                     [row.memory_id for row in candidates])
        free = max(0, MAX_FORGET_CANDIDATES - len(candidates))
        candidates = [*candidates, *offered[:free]]
        extra = offered[free:]
        if not candidates:
            return _StatementDraft((), lambda: MemoryForgetStatementPreparedV1(
                status="nothing_matched", confirmation=None, expires_at=None,
                candidates=[], decision=None))
        pick = pick_targets(request.statement, self._pick_statements(scope, candidates),
                            self._sender(), rounds=_rounds)
        evidence = classifications(pick, candidates)
        roles = list(pick.roles)
        doubted = not_the_fact(pick, candidates)
        itself = the_fact_itself(pick, candidates)
        partial_rows = _part_scope(pick, candidates)
        original = reading.sentence.text if reading else request.statement
        listed = self._listed_targets(_listed_request(original, request.statement), candidates)
        chosen = sorted({*pick.targets,
                         *(i for i, row in enumerate(candidates) if row.memory_id in listed)})
        if extra:
            extra_pick = pick_targets(request.statement, self._pick_statements(scope, extra),
                                      self._sender(), rounds=_rounds)
            partial_rows.update(_part_scope(extra_pick, extra))
            evidence += classifications(extra_pick, extra)
            roles += extra_pick.roles
            doubted |= not_the_fact(extra_pick, extra)
            itself |= the_fact_itself(extra_pick, extra)
            chosen += [len(candidates) + index for index in sorted(extra_pick.targets)]
            candidates = [*candidates, *extra]
        rows = [ForgetStatementCandidateV1(
            memory_id=row.memory_id, revision_id=row.revision_id, statement=row.statement,
            role=roles[index], target=index in chosen,
            bundled=index in chosen and row.memory_id in partial_rows,
        ) for index, row in enumerate(candidates)]
        decision = _decision(pick, request.statement)
        if record is not None:
            linked = [*_linked(pick, candidates), *(candidates[i].memory_id for i in chosen)]
            return self._settled(scope, grant, request, record, _Proposed(
                rows=tuple(dict.fromkeys(linked)), same_fact=tuple(dict.fromkeys(linked)),
                classifications=evidence,
                doubted=frozenset(doubted), itself=frozenset(itself),
                statement=original, handled=request.request_key,
                read_seq=self._commit_seq() if read_seq is None else read_seq,
                erase_epoch=erase_epoch, calls=pick.calls, decision=decision,
                read=tuple(row.model_copy(update={"target": False, "bundled": False})
                           for row in rows)),
                reading=reading, reservation=reservation)
        held = [candidates[i] for i in chosen if candidates[i].memory_id in partial_rows
                and candidates[i].memory_id not in listed]
        if held and pick.method == "minimal" and not extra:
            named = self._named_constituents(request.statement, candidates, roles, chosen)
            held = [row for row in held if row.memory_id not in named]
        if held:
            return self._part_question(scope, request, candidates, held, original,
                                       named=[candidates[i] for i in chosen])
        if not chosen:
            return _StatementDraft(rows, lambda: MemoryForgetStatementPreparedV1(
                status="nothing_matched", confirmation=None, expires_at=None,
                candidates=rows, decision=decision))
        expires_at = self._clock() + INTENT_TTL_MS
        targets = tuple(ForgetStatementTargetV1(
            memory_id=candidates[index].memory_id,
            expected_revision_id=candidates[index].revision_id,
            expected_content_hash=IntegrityDigest(candidates[index].content_hash),
        ) for index in chosen)
        read = tuple(ForgetStatementCandidateRefV1(memory_id=row.memory_id,
                                                   revision_id=row.revision_id)
                     for row in candidates)
        binding = self._binding(scope, grant, request.client_session_id, request.request_id,
                                targets, read, erase_epoch, expires_at)
        confirmation = MemoryForgetStatementRequestV1(
            schema_version=1, user_id=request.user_id,
            client_session_id=request.client_session_id, request_id=request.request_id,
            targets=list(targets), candidates=list(read), erase_epoch=erase_epoch,
            expires_at=expires_at,
            plan_binding=binding,
        )
        prepared = MemoryForgetStatementPreparedV1(
            status="confirmation_required", confirmation=confirmation, expires_at=expires_at,
            candidates=rows, decision=decision)
        request_key = request.request_key
        words = ForgetPlanWordsV1(statement=self._writer.withheld_seal().seal_words(
            scope.scope_id, str(binding), original))
        if read_seq is None or request_key is None:
            def publish() -> MemoryForgetStatementPreparedV1:
                self._remember_kept(scope, binding, expires_at, frozenset(), (), words=words)
                return prepared
            return _StatementDraft(rows, publish)
        facts = prepare_facts(
            self._writer, scope, clock=self._clock, route="statement",
            plan_ref=str(binding), read_seq=read_seq,
            take=[(target.memory_id, target.expected_revision_id) for target in targets],
            requests=[request.statement], request_key=request.request_key, reading=reading)
        bound, _ = self.selected_parts(
            scope, {t.memory_id: t.expected_revision_id for t in targets})
        kept = self._remember_kept(
            scope, binding, expires_at, frozenset(), (), parts=bound,
            name_protection=kept_name_protection(facts), words=words, write=False)
        return _StatementDraft(rows, lambda: self._publish_statement(
            scope, request, prepared, kept, read_seq=read_seq, handled=request_key,
            facts=facts, reservation=reservation))

    def withhold_added_request(
        self, scope: ScopeV1, grant: PrincipalGrant, request: AddRequestV1,
        turn: ForgetTurnCoordinate, key: str, statement: str,
    ) -> int:
        """Hide the trailing request of a tagged correction that matched nothing.

        The no-match result stays final. Only the new Evidence of this very
        Add can be withheld, never a fresh search or a later matching memory.
        """
        if self._core is not None:
            # A request that took nothing leaves no trace: its own words stay as they were.
            return 0
        spans = self._own_request_spans(scope, request.session_id, key, turn,
                                        request_id=request.request_id)
        if not spans or self._withheld_now(spans) == spans:
            return 0
        # A no-match supplies no authority to detach a stored assertion.
        if any(_overlaps(span, row.quotes) for row in self._memories(scope, past=True)
               for span in spans):
            return 0
        result = self._forget_spans(scope, grant, request.session_id, spans, statement=statement)
        if result.outcome != VERIFIED:
            raise QuoteMemError("operation_conflict", "The added request could not be withheld")
        return len(spans)

    def _held_ranges(self, scope: ScopeV1, statement: str) -> list[QuoteSpanV1]:
        """Find exact, already withheld sources without sending them to a pick provider."""
        from quotemem.service.forget_rows import StoreRows

        if self._epoch(scope) <= 0:
            return []
        return StoreRows(self._writer, self._clock).review(scope, statement)

    def _prepare_complete(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, *, joined: str | None = None,
        reading: ReadRequest | None = None, reservation: _RequestReservation | None,
        record: str | None = None,
    ) -> _StatementDraft:
        """A complete prepare (``explicit-request-v2``; module docstring): memories and
        sentences, by words and by vector, the judge's picks less what states another fact.

        The statement's Search and its embedding run together; the memory pick,
        the clause pick of every candidate that splits into clauses and the sentence picks
        of the statement's own words run together; only the picks that need the targets
        (the other memories sharing a target's words, the sentences a target's words or
        quotes find that were not judged yet) follow. The picks are the in-chat forget's
        (`_matched`, `_pick_sender`), so both paths of one request decide alike;
        after an in-chat forget of the same request of the session, only what
        changed since it read the scope is read, and ``earlier`` reports what it did.
        """
        if record is None:
            # An empty scope cannot hold a request record. A populated one needs
            # the core before a preview can name anything for confirmation.
            if self._writer.get_row("control", control_id(f"scope:{scope.scope_id}")) is not None:
                raise QuoteMemError("service_unhealthy", "A forget requires a request record")
            return _StatementDraft((), lambda: MemoryForgetStatementPreparedV1(
                status=NOTHING_MATCHED, confirmation=None, expires_at=None,
                candidates=[], decision=None))
        # Locals declared up front (annotation only) so strict Pyright need not re-infer them
        # through the rewording loop; condition subjects stay inferred, as declaring them is slower.
        statement: str
        target: tuple[str, bool, bool] | _Candidate
        embedded: int
        people_rows: list[_Candidate]
        calls: int
        row: _Candidate
        used: int
        placement: PastSupport
        judged: list[_Judged]
        past_rows: list[_Candidate]
        forgotten: list[str]
        used_embedded: int
        promoted: list[str]
        kept_names: list[str]
        asked_rest: list[QuoteSpanV1]
        held_keys: set[tuple[str, int, int]]
        room: int
        namers: list[str]
        taken: list[str]
        chained: list[str] | set[str]
        stated: list[str]
        expanded_context: list[str]
        rest: list[str]
        found_forms: dict[str, list[QuoteSpanV1]]
        holders: list[_Candidate]
        # A request sentence sent as it was said ("Forget my old address, I live at 27 Birch
        # Lane now.") is read as the in-chat forget reads it: its words of the
        # fact, without the asking words or a clear replacement after them.
        asked = ((reading.statement,) if reading is not None else self.asked_words(
            request.model_copy(update={"request_key": None}), scope))
        if reading is None and declines_forget(request.statement, asked):
            return _StatementDraft((), _not_requested)
        statement = asked[0] if len(asked) == 1 else request.statement
        # Taken with the words it is said of: no later step asks the reader for it again.
        part_context = (_part_context(reading.sentence.text, bool(reading.scope))
                        if reading is not None and reading.part_only else None)
        target = _statement_target(part_context or statement, reading)
        override = (not (reading is not None and reading.part_only)
                    and bool(HOOKS.plan_override and HOOKS.plan_executor))
        if plain(override) and reservation is None:
            # A planner's plan is kept for the confirmation (`forget_hooks.plan_for`); the
            # answer listed here stays the old path's.
            forget_hooks.planned(PlanInput(scope.scope_id, "statement",
                              f"{request.client_session_id}:{request.request_id}",
                              self._commit_seq(), (request.statement,)))
        sender = self._pick_sender()
        handled = (request.request_key if reading is not None and reading.mode == "turn"
                   and request.request_key
                   else self._handled_key(scope, request.client_session_id, statement))
        # Only unkeyed requests can join an earlier result by the words of the request.
        earlier = self._earlier(scope, handled) or (
            None if joined is None else self._earlier(scope, joined))
        entry = self._entry(scope, key=handled)
        # The plugin's whole statement keys the request; the judge and the
        # matching read only what it asks to forget, never the new value told after it
        # ("my old address" of "my old address since I moved to 27 Birch Lane"); the first pick
        # sees the whole words beside it, which tell which stored value is the old one.
        words = part_context or statement
        statement, asks, whole = target
        # The direct endpoint can receive a name alone without a parsed
        # request. Check for two current bearers before asking for a pick.
        previous, successors = self._alternatives(
            scope, statement, reading, whole=whole) if (
            earlier is None and not tells_new(request.statement)
            and (len(asked) == 1 or (not plain(asked) and (
                asks_email(statement) or _bare_bearer(statement))))) else ([], [])
        if earlier is None and not tells_new(request.statement) and (
                namesakes := self.people_apart(scope, statement, whole=whole)):
            # The record's own question asks which person: no pick, no plan and no vote.
            return self._settled(scope, grant, request, record, _Proposed(
                rows=(), same_fact=(), statement=statement, handled=None,
                read_seq=self._commit_seq(), erase_epoch=0, calls=0, decision=None,
                people=namesakes),
                reading=reading, reservation=reservation)
        # A request for a nickname forgets another name, never the name (`_names`).
        nick = nickname_request(statement)
        # An in-chat forget of the same request already judged the scope: only what changed
        # after it is read, so the two paths never contradict each other. It
        # read the whole scope itself unless a forget by statement had settled it first. A
        # forget that matched nothing settles nothing: the user asking again is read whole.
        after = _handled_read_after(entry)
        # The commit read before the scope is: its confirmation checks what was stored after
        # it (`_confirm_swept`), and a later in-chat forget reads what changed after it.
        read_seq = self._commit_seq()
        discovery = statement
        if (reading is not None and reading.about == "user" and not reading.scope
                and reading.replacement is None):
            listing = listed_values(statement, require_personal_label=False)
            original_words = reading.sentence.text
            if (listing and listing.inclusive and original_words.count(statement) == 1
                    and ask_clause(original_words) == original_words):
                discovery = original_words
        query = probe(discovery)
        hits, (phrases, embedded) = _together(
            lambda: self._hits(scope, request.user_id, query, CHAT_SEARCH_TOP_K),
            lambda: self._phrases([query]))
        phrase = phrases[0] if plain(phrases) else None
        # A request for a whole thing: the votes decide on every row one vote of any reader
        # names, and the readers see all that the Search found, as in a chat.
        topic = (reading is not None and not reading.part_only
                 and asks_topic(reading.kind, reading.whole or reading.split)
                 and not _kept_apart(reading))
        unread_words = reading is None
        beyond: list[_Candidate] = []
        candidates, erase_epoch, _ = self._matched(
            scope, hits, phrase, self._memories(scope) if phrase is not None else [],
            words=query, after=after, beyond=beyond if plain(topic) or unread_words else None)
        changed = None if after is None else {
            row.memory_id for row in self._memories(scope, after=after)}
        # A person asked as a whole, and what an ``agent`` Add held apart from them or under
        # the name the request writes, by the link it recorded (`_whole_of`, `_held_due`);
        # what it held apart from someone else the request names joins the pick's candidates
        # in its free places, the rest in one more pick (`_held_offered`).
        typed_name = reading is not None and plain(asks)
        subject = whole_words(whole_statement(statement), whole)
        people_rows, resolved = (list[_Candidate](), frozenset[str]()) if plain(typed_name) else (
            self._whole_of(scope, [subject]))
        people_rows, resolved, whole_people = self._with_records(
            scope, [] if plain(typed_name) else [subject], people_rows, resolved)
        person: _AskedPerson = _AskedPerson(_people_asked([statement]), resolved)
        due, due_rows = (frozenset[str](),
                list[_Candidate]()) if plain(typed_name) else self._held_due(
            scope, [statement], resolved)
        offered = [row for row in self._held_offered(
            scope, [statement], due, [row.memory_id for row in candidates])
            if changed is None or row.memory_id in changed]
        free = max(0, MAX_FORGET_CANDIDATES - len(candidates))
        candidates = [*candidates, *offered[:free]]
        extra = offered[free:]
        pages = topic_pages(beyond, (*candidates, *extra)) if plain(topic) else []
        summaries = {row.memory_id for row in self._summaries(scope)}
        indexed = dict(enumerate(candidates))

        all_of = statement if asks_all_of(statement, whole) and not plain(asks) else None

        def first_pick() -> ForgetPickV1 | None:
            return (pick_targets(_in_context(statement, words, whole=whole),
                                 self._pick_statements(scope, candidates, all_of=all_of),
                                 self._whole_sender(sender, whole),
                                 rounds=_rounds, minimal=False, whole=whole, widely=True)
                    if candidates else None)

        def further_picks() -> list[tuple[ForgetPickV1, Sequence[_Candidate]]]:
            return [(pick_targets(_in_context(statement, words, whole=whole),
                                  self._pick_statements(scope, page),
                                  self._whole_sender(sender, whole),
                                  rounds=_rounds, minimal=False, whole=whole, widely=True), page)
                    for page in pages]

        (pick, read_on), (early_roles, early_calls), first = _together(
            lambda: _together(first_pick, further_picks),
            lambda: self._clause_roles(statement, indexed, sender),
            lambda: self._complete_picks(scope, [statement], {}, summaries, sender,
                                         phrases=phrases, veto=exclusion, after=after))
        if unread_words and _all_named(pick, candidates):
            # Nobody read the words of a request from MCP, the console or a direct prepare.
            # A full page that tells it to the last memory shows that the next may too.
            topic, pages = True, topic_pages(beyond, (*candidates, *extra))
            read_on = further_picks()
        calls = early_calls + first[2]
        calls += pick.calls if pick is not None else 0
        calls += sum(further.calls for further, _ in read_on)
        if pick is not None and plain(asks):
            pick, _ = self._with_whose_name(scope, statement, pick, candidates)
        doubted = not_the_fact(pick, candidates).union(
            *(not_the_fact(further, page) for further, page in read_on))
        itself = the_fact_itself(pick, candidates).union(
            *(the_fact_itself(further, page) for further, page in read_on))
        if pick is not None:
            read_on.append((pick, candidates))
        bundled: set[int] = set()
        # The reader may have returned the field and the two values as
        # three disjoint quotes. Preserve the original list for every cut.
        original = reading.sentence.text if reading else request.statement
        statement = _listed_request(original, statement)
        corrections = _correction_targets(original, candidates)
        picked, excluded, enumerated = self._initial_picks(statement, candidates, pick, corrections)
        partial_rows = _part_scope(pick, candidates)
        attribute_request = (reading.kind == "attribute" if reading is not None
                             else forget_hooks.asks_attribute(statement))
        detail_only = plain(attribute_request) or (reading is not None and reading.part_only)
        limited_rows = _tells_scope(pick, candidates, detail=detail_only)
        unrelated_heads = _unrelated_heads(pick, candidates)
        targets: dict[str, _Candidate] = {row.memory_id: row for row in picked.values()}
        extra_rows: list[_Candidate] = []
        if plain(extra):
            extra_pick = pick_targets(_in_context(statement, words, whole=whole),
                                      self._pick_statements(scope, extra, all_of=all_of),
                                      self._whole_sender(sender, whole),
                                      rounds=_rounds, minimal=False, whole=whole, widely=True)
            calls += extra_pick.calls
            read_on.append((extra_pick, extra))
            doubted |= not_the_fact(extra_pick, extra)
            itself |= the_fact_itself(extra_pick, extra)
            partial_rows.update(_part_scope(extra_pick, extra))
            limited_rows.update(_tells_scope(extra_pick, extra, detail=detail_only))
            unrelated_heads.update(_unrelated_heads(extra_pick, extra))
            extra_rows = [extra[i] for i in sorted(
                {*extra_pick.targets,
                 *(i for i, role in enumerate(extra_pick.roles) if role in _PARTS)}
                - _spared(extra, extra_pick.roles))
                if exclusion(statement, extra[i].statement) is None]
            targets.update((row.memory_id, row) for row in extra_rows)
        records = self._request_records(scope, [statement])
        for row in records:
            if changed is None or row.memory_id in changed:
                targets.setdefault(row.memory_id, row)
        # A request to forget a person's or an animal's name takes every memory giving that
        # name, whatever the judge picked (`_referent_namers`).
        grounded_name = statement if (
            reading is not None and plain(typed_name) and reading.about == "other"
            and len(reading.asked) == 1) else None
        named_rows, given_names, uncertain, within = self._referent_namers(
            scope, [statement], grounded_name=grounded_name)
        for row in named_rows:
            targets.setdefault(row.memory_id, row)
        # A request for a detail of a thing (its colour, its breed, the place the user works
        # or which place of a kind) forgets the value, never the thing. One for an age whose
        # picks or rule give a name that another memory still shows is read as any other
        # forget: the name goes with the age, and so do the memories showing it (`_detail`).
        detail = self._detail(scope, statement, words, targets, given_names,
                              uncertain=uncertain, within=within)
        # A request for an old value takes the values a later one replaced, and one for a
        # person as a whole every memory of that one person (`_old_values`, `_whole_people`).
        old_rows, old_calls, holding = (previous, 0, []) if plain(previous) else self._old_values(
            scope, [(statement, candidates, words if tells_new(words) else request.statement)],
            sender)
        if old_value(statement):
            old_rows = self._specific_home(targets, old_rows)
        # An old value no memory states, told beside the new one in the sentence the one pick
        # quotes, goes by its own clauses (`_old_clauses`).
        old_spans, old_judged, used = self._old_clauses(scope, holding, statement, sender)
        calls += old_calls + used
        retained, used = self._bound_past(scope, statement, targets, candidates, sender)
        calls += used
        corrected = (self._corrected_code(scope, statement, candidates)
                     if not plain(retained) and not old_rows and not targets else None)
        if corrected is not None:
            changed_row, prior_quote, correction, new_wording = corrected
            old_rows = [changed_row]
            old_spans.append(prior_quote)
            retained = [(correction, changed_row.quotes[0], new_wording)]
        for placement, _, _ in retained:
            old_spans.append(placement.predecessor)
        # A value that holds now, taken for the old one its contrast names, tells the old value
        # only in that contrast (`_old_tails`).
        old_tails = self._old_tails(old_rows)
        ruled_rows = [row for row in (*old_rows, *people_rows, *due_rows,
                                      *self._detail_rows(scope, detail))
                      if changed is None or row.memory_id in changed]
        for row in ruled_rows:
            targets.setdefault(row.memory_id, row)
        # Nor does it take a pick the request does not ask for: a fact not showing the name,
        # or the user's having the one named (`_unnamed_picks`).
        ruled_ids = enumerated | corrections | {
            row.memory_id for row in (*named_rows, *records, *ruled_rows)}
        for memory_id in self._unnamed_picks(
                scope, targets, {row.memory_id for row in (*picked.values(), *extra_rows)}
                - ruled_ids, given_names, [statement], name_read=typed_name):
            del targets[memory_id]
        later_roles: dict[int, list[str]] = {}
        later: _Picked = ([], [], 0, [], set(), [])
        if targets:
            missing = {i: row for i, row in picked.items() if i not in early_roles}
            judged_keys = frozenset(
                (entry.span.evidence_id, entry.span.byte_start, entry.span.byte_end)
                for entry in first[3])
            pick_later: Callable[[], _Picked] = functools.partial(
                self._complete_picks, scope, [statement], targets, summaries, sender,
                phrases=phrases, veto=exclusion, skip=judged_keys, after=after,
                against_request=detail is not None, partial=partial_rows,
                dependent=_dependent_identities(pick, candidates))
            (later_roles, later_calls), later = _together(
                lambda: (self._clause_roles(statement, missing, sender) if plain(missing)
                         else ({}, 0)),
                pick_later)
            calls += later_calls + later[2]
        roles = {**early_roles, **later_roles}
        bundled = {index for index in picked if index in roles
                   and any(role in _PARTS for role in roles[index])
                   and UNRELATED in roles[index]}
        # The memories the judge found holding another fact beside the asked one (part and
        # unrelated), before nominated, past and residual rows join the bundles: the plan's
        # part-marked memories (`PrepareFacts.part_marked`).
        judged_parts = {candidates[index].memory_id for index in bundled}
        for row in later[0]:
            targets.setdefault(row.memory_id, row)
        spans, judged = merge_sentences(
            (*first[1], *later[1]), (*first[3], *later[3]),
            [span for row in targets.values() for span in row.quotes],
        )
        spans = list({_key(span): span for span in (*spans, *old_spans)}.values())[
            :MAX_RESTATING_SPANS]
        judged = [*judged, *old_judged]
        # A pick wave and the merged plan both cap their spans. The
        # uncapped votes still identify each selected sentence we missed.
        capped = len(spans) == MAX_RESTATING_SPANS and any(
            entry.target and not _within(entry.span, spans) for entry in judged)
        if plain(old_spans):
            # A sentence a current value quotes goes by its old value's own clauses, not whole:
            # withheld whole, the current value would hang on the keepers to stay readable.
            spans, judged = _by_old_clauses(
                spans, judged, [*(span for row in holding for span in row.quotes),
                                *(quote for _, quote, _ in retained)], old_spans)
        spans, judged, source_wordings = self._source_wordings(
            scope, detail, candidates, spans, judged, retained, effect_only=not targets)
        if lived_value(statement) is not None:
            # Where the user lived withholds no sentence a current home's memory quotes, so
            # that memory stays readable (fail closed).
            held = self._home_quotes(scope)
            homes = {_key(entry.span) for entry in judged
                     if entry.target and _overlaps(entry.span, held)}
            spans = [span for span in spans if _key(span) not in homes]
            judged = [replace(entry, target=False) if _key(entry.span) in homes else entry
                      for entry in judged]
        # A memory naming the asked value as one it replaced or ended ("... instead of playing
        # badminton"), about whom the fact is (``_naming_subjects``) and about no other person
        # (``names_replaced``), may still tell it whatever the pick decided: a word rule only
        # nominates it, and it is taken, as a bundle of the request's fact (its
        # other value told again), once the forget judge confirms it states or presupposes the
        # fact (``_confirmed``); the prepare names each among its targets. So may a past
        # memory, which is no candidate (``_naming``).
        replacing = self._owner.forgets_completely()
        subjects = self._naming_subjects(scope, targets) if plain(replacing) else frozenset[str]()
        about = self._subjects(scope, [row.memory_id for row in candidates]) if plain(replacing) \
            else {}
        nominated = {index: row for index, row in enumerate(candidates if plain(replacing) else [])
                     if row.memory_id not in targets and index not in excluded
                     and about.get(row.memory_id) in subjects
                     and names_replaced(row.statement, statement, unsure=False)}
        past_rows = self._naming(scope, [statement], targets, subjects) if plain(replacing) else []
        # What the targets forget: a clause telling what a value changed to names it ahead of
        # its verb (`_naming_clauses`).
        forgotten = self._target_texts(targets)
        named = {_key(entry.span): parts for entry in (judged if plain(replacing) else [])
                 if not entry.target and entry.excluded is None
                 and (parts := _naming_clauses(entry.span, entry.text, [statement],
                                               forgotten=forgotten))}
        changed_only: set[tuple[str, int, int]] = set()
        if (named and not targets and not spans and reading is not None
                and reading.kind == "value" and reading.about == "user"
                and _OLD_ASKED.search(statement)):
            # A change clause alone says the number changed. Withholding it
            # cannot verify erasure of the number in the preceding revision.
            changed_quotes = [entry.span for entry in judged if _key(entry.span) in named]
            current = [row for row in candidates if self._now(row)
                       and any(_overlaps(span, changed_quotes) for span in row.quotes)]
            if len(current) == 1:
                old = self._former_number(scope, statement, current[0])
                if old is not None and (changed is None or old.memory_id in changed):
                    targets[old.memory_id] = old
                    changed_only = {_key(piece) for pieces in named.values() for piece in pieces
                                    if _overlaps(piece, current[0].quotes)
                                    and not any(CODE_RUN.search(t)
                                                for t in self._quote_texts([piece]))}
                    named = {}
                    forgotten = self._target_texts(targets)
        if named:
            judged = [replace(entry, target=True) if _key(entry.span) in named else entry
                      for entry in judged]
            spans = list({_key(span): span for span in (
                *spans, *(part for parts in named.values() for part in parts))}.values())[
                    :MAX_RESTATING_SPANS]
        if plain(replacing):
            # A sentence the judge never read (one sharing only the value word) still tells
            # the asked value when it names it as replaced (``_naming_sentences``).
            spans = list({_key(span): span for span in (
                *spans, *self._naming_sentences(scope, [statement], forgotten=forgotten))
                if _key(span) not in changed_only
            }.values())[:MAX_RESTATING_SPANS]
            # A request naming a value no pick read as stated, which a memory names as ended
            # or not the case ("forget Halvorsen Shipping" beside "The user's dad is no longer
            # with Halvorsen Shipping."), asks the forget judge about the memories showing it
            # (`_asked_namers`): those it confirms go as a past memory naming it would.
            past_rows = self._asked_namers(scope, statement, past_rows,
                                           found=len(targets) + len(spans) + len(nominated))
        allowed, declined, judge_calls = self._confirm_nominations(
            scope, statement, phrase, candidates, targets, spans, bundled, nominated, past_rows,
            sender, replacing=replacing)
        calls += judge_calls
        # The later nomination ballot also asks only about presence.
        if plain(detail_only) and (additional := allowed - targets.keys()):
            limited_rows.update((r.memory_id, r) for r in self._rows(scope, sorted(additional)))
        for index, row in nominated.items():
            if row.memory_id in allowed:
                targets[row.memory_id] = row
                bundled.add(index)
        named_past = [row.memory_id for row in past_rows if row.memory_id in allowed]
        targets.update((row.memory_id, row) for row in past_rows if row.memory_id in allowed)
        # A whole-referent vote or the name rule can take a replacement
        # that classification independently found unrelated. Resolve the
        # literal old value on the bound Add before expanding its aliases.
        renamed = False
        if (reservation and reservation.from_add and reservation.turn and pick and reading
                and not plain(uncertain) and len(reading.asked) == 1):
            replacements, former = self._bound_changes(
                scope, statement, reading, reservation.turn, pick, candidates, targets)
            successors.extend(replacements)
            if former is not None:
                targets[former.memory_id] = former
                if former not in ruled_rows:
                    ruled_rows.append(former)
                # A whole-entity reading can already have nominated both
                # names. Restrict its record spans to the requested one.
                resolved = whole_people = frozenset[str]()
                renamed = True
                given_names = frozenset[tuple[str, str]]()
        before_rules = set(targets)
        # A judge's pick naming another entity than the one a name request resolved to goes
        # back to the judge's kept memories: neither it nor its name goes; so
        # does a later pick the request does not ask for (`_unnamed_picks`). A request taking
        # what an Add held apart by the spelling it writes, and nobody else, resolved to that
        # ("forget Jhon", "Jhon"): the naming memory of the one it was held apart from stays
        # ("The user's brother is named John.").
        spelled_only = frozenset((entity, "") for entity in resolved | due)
        for memory_id in {*self._other_namers(scope, targets, given_names | spelled_only),
                          *self._unnamed_picks(
                              scope, targets, {row.memory_id for row in later[0]} - ruled_ids,
                              given_names, [statement])}:
            del targets[memory_id]
        # Where the user lived takes no current home, and no request takes the new value it
        # told (`_kept_homes`, `_states_new`).
        kept_homes = self._kept_homes(scope, targets, [statement], [words, request.statement])
        kept_homes.update(row.memory_id for row in successors)
        if plain(successors):
            protected = [quote for row in successors for quote in row.quotes]
            spans = [span for span in spans if not _overlaps(span, protected)]
            judged = [replace(entry, target=False) if _overlaps(entry.span, protected)
                      else entry for entry in judged]
        for memory_id in {*kept_homes, *self._current_values(
                scope, [statement], targets, {row.memory_id for row in old_rows})}:
            targets.pop(memory_id, None)
        # A memory every quote of which lies in the sentences the plan withholds, which no pick
        # read (a crowded scope leaves it out of the first pick's candidates), would stay
        # active without a readable word (``forget_dependent``): it joins a follow-up pick of
        # its own, at most one pick's candidates, as the memories sharing a target's words
        # do; what the judge finds stating the request is a target. A memory a pick read keeps
        # that judgement, and what a rule above kept stays.
        if plain(replacing) and spans:
            quoted_rows, used = self._quoting_targets(
                scope, statement, words, spans, targets,
                read_ids={row.memory_id for row in (*candidates, *extra)},
                ruled_out={*kept_homes, *(before_rules - set(targets))}, sender=sender,
                whole=whole)
            calls += used
            for row in quoted_rows:
                targets.setdefault(row.memory_id, row)
        # A request for the name of a place or organisation of someone's ("the name of my
        # daughter's school") asks that one's names alone: the name rules take no name of
        # its owner ("Ruby"), whatever the targets give besides (`_kind_names`).
        if plain(asks) and not plain(nick) and not given_names:
            given_names = self._kind_names(scope, [statement], list(targets))
        # What a target forgets must not stay readable beside it: a memory the plan leaves
        # that the forget judge finds still states or presupposes a target's statement ("The
        # user lives at 27 Pine Lane now, not 14 Oak Street." beside a forgotten "The user used
        # to live at 14 Oak Street.") is a target too, reworded below without the value when it
        # can be and taken whole when not, as a bundle tombstoned by the user's words; such a
        # sentence no memory quotes is withheld (`_residuals`). A kept home stays (fail
        # closed), unless it names the forgotten value as what is not the case. A detail
        # request is read by its forms alone, but an age, which other words may tell.
        residual_ids: set[str] = set()
        residual_texts: list[str] = []
        residual_held: set[tuple[str, int, int]] = set()
        if plain(replacing) and (targets or spans) and _residual_detail(detail):
            residual_ids, spans, used, residual_texts, residual_held = self._plan_residuals(
                scope, targets, spans, judged, sender, kept=kept_homes, names=asks,
                bundles={*(candidates[index].memory_id for index in bundled),
                         *self._shared(scope, list(targets), person)})
            calls += used
            limited_rows.update((mid, targets[mid]) for mid in residual_ids & unrelated_heads)
            bundled |= {index for index, row in enumerate(candidates)
                        if row.memory_id in residual_ids}
        # A bundle goes for the user's words, not for its own value (``ForgetOwner.chains``).
        bundle_ids = {*(candidates[index].memory_id for index in bundled), *named_past,
                      *residual_ids}
        # An old value's own clause of the sentence telling the change goes with it.
        spans = list({_key(span): span for span in (*spans, *self._given_up_clauses(
            scope, [statement], targets, spans))}.values())[:MAX_RESTATING_SPANS]
        if plain(replacing) and (targets or spans):
            # The assistant's echoes of what is forgotten state it too.
            spans = list({_key(span): span for span in (*spans, *self._echoes(
                scope, [*(span for row in targets.values() for span in row.quotes), *spans],
                self._echoed(scope, [statement], targets, bundle_ids),
                sources=(row for key, row in targets.items()
                         if key not in bundle_ids)))}.values())[
                    :MAX_RESTATING_SPANS]
        # What tells the request's referent: the request, what the forget
        # takes and the memories the judge found to name or state it.
        context = [*targets, *(row.memory_id for index, row in enumerate(candidates)
                               if pick is not None and pick.roles[index] in _TELLING)]
        # A memory taken for still telling a forgotten fact is reworded against that fact,
        # which may be a sentence the judge took and no target states (`_plan_residuals`).
        # The judge may take a mixed head without selecting its predecessor.
        # Ground its denied value in the contrast of its own quote. Rewording
        # and withholding must agree about which part of that quote stays.
        if old_value(statement) is not None:
            for row in targets.values():
                if _contrast_parts(row.statement):
                    old_tails.extend(contrasted_values(row.statement, [
                        part for quote in self._quote_texts(row.quotes)
                        for part in _contrast_parts(quote)]))
        # The judge saw the complete instruction. Only the value requested for
        # deletion should now drive the cuts, rewrite and tombstone.
        statement = selected_value(original if plain(corrections) else statement,
                                   [row.statement for row in candidates])
        sources: list[str] = [statement, *(row.statement for row in self._rows(scope, context)),
                              *old_tails, *(text for text in residual_texts if residual_ids)]
        # A colour or a breed is a value of the thing itself: the names its memories give
        # are not what the request forgets. Nor are an age's, unless the request's later picks
        # give a name that another memory still shows: it is then read as any other forget
        # (`_age_read`), and a rewording keeping the names is not planned (`_detail_plans`).
        own_names: bool = not renamed and not attribute(self._age_read(
            scope, detail, list(targets), targets, given_names, uncertain=uncertain, within=within))
        if (plain(own_names) and not plain(asks) and not given_names and not plain(resolved)
                and len(targets) == 1):
            # A grounded value can be omitted while every companion stays
            # in the sentence. Its naming annotations grant no wider scope.
            companions = self._names(scope, list(targets))
            if plain(companions) and not self._names_person(scope, statement):
                sources_by_id = {
                    r.memory_id: (r.statement, r.quotes, self._quote_texts(r.quotes))
                    for r in self._rows(scope, list(targets)) if len(r.groups) == 1}
                cuts = quoted_projections(statement, sources_by_id, colour=False, literal=True)
                if plain(cuts) and all(token_contained(name, cut.statement)
                                for _, name in companions for cut in cuts.values()):
                    own_names = False
        # Only a request to forget a name lets a tie stand for it (`_reword_plans`): "forget
        # my wife's name", "forget Marcus's name", never "forget that Sofia is my wife".
        tie_names = asks
        wordings: dict[str, ForgetRewordV1]
        wordings, used_embedded = self._embedded(scope, source_wordings)
        embedded += used_embedded
        shared: dict[str, frozenset[str]] = (
            self._shared(scope, list(targets), person) if plain(replacing) else {})
        rewording_parts = _RewordingParts(bundled={}, forms={}, hidden={
            memory_id: self._name_parts(targets[memory_id], names)
            for memory_id, names in shared.items()})
        if plain(replacing) and targets:
            # A target that tells the forgotten detail beside a fact of its own ("The user plays
            # badminton at 星河体育馆 on weekends." for "which sports hall I play at") is reworded
            # without it; only the detail's words are withheld, as sentences of the request.
            # A memory taken for still telling a target's fact gives no name of its own.
            target_names = self._forgotten_names(
                scope, given_names, self._names(scope, [
                    memory_id for memory_id in targets if memory_id not in residual_ids],
                    ties=asks, aliases=nick, person=person)
                if plain(own_names) else frozenset(), uncertain=uncertain, within=within)
            found_bundles, found_parts, used, used_embedded = self._target_wordings(
                scope, statement, targets, target_names, sources, context, sender,
                ties=tie_names, detail=detail, own_names=own_names, sentences=bool(spans))
            calls += used
            embedded += used_embedded
            # What only names an old value as replaced keeps its current one, and each clause
            # of its sentence telling the old one goes, as in a chat.
            replaced_wordings, beside_cuts, used_embedded = self._beside_wordings(
                scope, [row for key, row in targets.items() if key not in residual_ids],
                [targets[key] for key in sorted(residual_ids)])
            embedded += used_embedded
            if plain(replaced_wordings):
                kept_parts = [part for w in replaced_wordings for group in w.support
                              for part in group]
                spans = [span for span in spans if not _overlaps(span, kept_parts)]
            wordings.update((wording.memory_id, wording) for wording in replaced_wordings)
            wordings.update((memory_id, wording) for memory_id, wording in found_bundles.items()
                            if memory_id not in wordings)
            rewording_parts.bundled.update(found_parts)
            rewording_parts.bundled.update(
                (wording.memory_id, [span for span in beside_cuts if any(
                    _within(span, [quote]) for quote in targets[wording.memory_id].quotes)])
                for wording in replaced_wordings)
            rewording_parts.bundled.update((wording.memory_id, [placement.predecessor])
                                           for placement, _, wording in retained
                                           if wording.memory_id in targets
                                           and wording.memory_id in wordings)
        # A value the request asks of a target ("青柠科技" of "The user works at 青柠科技." for
        # "忘掉我在青柠科技工作过") goes from every readable sentence of the scope showing it,
        # whatever forgets the target, reworded or whole; a name request's
        # names go by the name rules instead.
        # Only the value an English target states, an employer or a thing, never a place or
        # time it holds at ("Xuhui" of "... at a club in Xuhui.", `names_value`), a place it
        # is in, goes to or comes from ("lives in Shanghai": a sentence sharing only the
        # place tells another fact), nor a name a naming verb gives.
        # A request asking a detail ("forget where I work") asks a target's own value too,
        # where the target holds at it ("a designer at Bluefin Labs").
        # A request for an old value asks no name of its kind ("PIN" of "my old locker PIN"):
        # the value that holds now keeps it.
        kind = old_value(statement)
        # The list selects assignments to this bearer, not every occurrence of
        # the values. Only their own quotes and judged restatements go with them.
        scoped = any((asks, enumerated, not replacing))
        asked_spans = [] if plain(scoped) else self._value_token_spans(scope, [
            run for row in targets.values() if english(row.statement)
            for run in dict.fromkeys([
                *(run for run in asked_sources(statement, [row.statement])[1:]
                  if names_value(run, [row.statement])),
                *detail_values(row.statement, statement)])
            if run != row.statement and not re.search(
                rf"\b(?:in|to|from|near|around|named|called)\s+(?:the\s+)?{re.escape(run)}",
                row.statement, re.IGNORECASE)
            and not (kind is not None and token_contained(run, kind))])
        # The values asked of a target naming another too: the forget shadow and the rewording
        # keep the other (`_asked_shadow`, ``ForgetOwner._kept_names``).
        asked_names = self._change_shadow(
            statement, targets, candidates, reading, reservation, uncertain=uncertain)
        # Every name the store records of them goes by its own bytes, and so does a name asked
        # that is in the messages alone (`StatementPerson`).
        recorded_names = self._asked_records(scope, whole_people, (
            frozenset[str]() if plain(nick) or plain(uncertain) else {entity for entity,
                _ in given_names}))
        if plain(asks) and not (given_names or plain(nick) or plain(uncertain) or renamed):
            recorded_names.extend(self._naming_source(scope, targets.values(), [statement]))
        raw_names = [] if targets or plain(nick) else self._unrecorded_spans(scope, statement)
        raw_names, requoted = self._requoted_names(
            scope, raw_names, targets, requote=True, apply=not (plain(whole) or plain(asks)))
        wordings.update(requoted)
        leading = (reading is not None and reading.replacement is not None
                   and reading.replacement.source == reading.sentence.source
                   and reading.replacement.byte_start == reading.sentence.byte_start)
        # Of a person asked as a whole, what their own sentences say besides goes too, once the
        # plan tells which memories stay to quote it (`_told_rest`).
        told_sentences = self._told_sentences(
            scope, self._person_records(scope) if plain(whole_people) else {}, whole_people,
            self._unrecorded_name(scope, statement) if raw_names and not plain(asks) else None)
        # A sentence vote can cover other people too. The name and its own
        # clauses replace that vote in both the preview and the write.
        if raw_names:
            local = [*raw_names, *(part.span for part in told_sentences)]
            spans = [span for span in spans if not _overlaps(span, local)]
            judged = [replace(entry, target=False) if _overlaps(entry.span, local)
                      else entry for entry in judged]
        review = self._held_ranges(scope, statement)
        spans = _with_names(spans, [*recorded_names, *raw_names, *review])
        told_rest: list[QuoteSpanV1] | None = None
        base_targets, base_spans = dict(targets), list(spans)
        base_bundled, base_bundle_ids = set(bundled), set(bundle_ids)
        # What an ``agent`` Add held apart from someone the plan takes as a whole, with the
        # memories its forgets take besides its targets ("The user's friend is named Bella."
        # resting on a forgotten sentence), goes with them whatever the request's words
        # (`_held_into`); a target the plan rewords is not taken. A name request takes none of
        # it: the spelling goes as the name does (`_held_spellings`).
        if not plain(asks):
            ruled_rows.extend(self._held_into(
                scope, base_targets, base_spans, words=[statement], allowed=frozenset(allowed),
                bundled=base_bundle_ids, rewordings=tuple(wordings.values())))
        fresh, used = self._add_wordings(
            scope, request.client_session_id, reservation.add_id if reservation else None,
            base_targets.keys(), wordings)
        embedded += used
        # Either the plugin or Add can reserve the plan after Add stores the turn.
        # A request need not state the fact it names. Once there is a match,
        # take the settled request bytes before either path verifies the plan.
        request_spans: list[QuoteSpanV1] = []
        matched = plain(replacing) and bool(plain(base_targets) or base_spans)
        if (reservation and reservation.turn
                and (plain(fresh) or plain(matched) or (plain(replacing) and plain(leading)
                    and reservation.from_add))):
            request_spans = self._own_request_spans(
                scope, request.client_session_id, request.request_key, reservation.turn,
                request_id=reservation.add_id, issued=reservation.issued,
                defer_shared=reservation.from_add)
            base_spans = _with_names(base_spans, request_spans)
        for mid in fresh:
            # Request bytes and literal occurrences are still withheld. A
            # speculative contrast cut cannot extend into the kept quote.
            base_spans = _with_names(base_spans, rewording_parts.bundled.pop(mid, []))
        wordings.update(fresh)
        # The sentences the judge took, and those the contrast rule holds for still telling a
        # forgotten fact (`_residuals`): what a reworded memory keeps of its quote stays of each.
        taken_sentences = {_key(entry.span) for entry in judged if entry.target} | residual_held
        rounds_left: int = MAX_REWORDINGS + 2
        read_coordinated = plain(replacing) and reservation is not None and not plain(asks)
        planned_more = False
        left: list[str] = []
        taken_left = False
        seed: ForgetSeedV1 | None = None
        planned: tuple[ForgetStatementTargetV1, ...] = ()
        planned_ids: set[str] = set()
        bundles: list[str] = []
        names = frozenset[tuple[str, str]]()
        affected: list[ForgetStatementAffectedV1] = []
        admitted: list[ForgetRewordV1] = []
        cut = False
        while True:
            # The plan with its reworded targets kept and their details withheld. Read again until
            # every rewording it plans is one its forgets write (``ForgetOwner.admit_rewordings``),
            # so the confirmation does what the prepare says.
            targets, spans = dict(base_targets), list(base_spans)
            bundled, bundle_ids = set(base_bundled), set(base_bundle_ids)
            current_wordings = wordings
            cut_residuals = residual_ids
            spans = rewording_parts.withheld_spans(
                spans, current_wordings, targets, candidates,
                bundled=bundled, bundle_ids=bundle_ids)
            # A sentence the judge took, or the contrast rule held, that a memory reworded
            # without its contrast tail quotes is withheld but for what the memory keeps of its
            # quote, so the new wording rests on it ("I joined Pellucid Robotics" of "I joined
            # Pellucid Robotics instead of Harrowgate Labs."; "my sister lives in Ostrava" of
            # "Sorry, my sister lives in Ostrava, not in Varnholm."): the tail's value, and the
            # contrast its quote tells, are withheld all the same. Such a memory states the
            # value that holds now, never the forgotten one.
            spans = self._sparing(
                scope, spans, current_wordings, cast(Sequence[str], sources),
                [rewording_parts.bundled, rewording_parts.forms], taken_sentences)
            # A memory taken whole for still telling a forgotten fact goes with all its quotes,
            # as sentences of the plan: a target's forget taking it as a replacer withholds
            # only the parts it reads as naming the value (`_residuals`).
            spans = self._whole_quotes(scope, spans, cut_residuals & set(targets))
            # A past memory the plan leaves unreadable is taken whole when a later memory that
            # replaced it still names its value, so its forget takes that memory too
            # (``promoted``).
            listed_ids = {row.memory_id for row in candidates}
            promoted = [*named_past, *(row.memory_id for row in (*named_rows, *ruled_rows)
                                       if row.memory_id not in listed_ids
                                       and row.memory_id in targets), *self._promoted(
                scope, targets, spans, None if targets or not spans
                else self._seed(scope, statement, spans, phrase), about=[statement],
                bundled=bundle_ids, allowed=allowed)]
            # A memory the plan rewords names the value no more: it is not taken.
            for memory_id in [memory_id for memory_id in promoted if memory_id in current_wordings]:
                targets.pop(memory_id, None)
            promoted = [memory_id for memory_id in promoted if memory_id not in current_wordings]
            protected = {mid: fresh[mid] for mid in fresh if mid in current_wordings}
            for mid in protected:
                targets.pop(mid, None)
                bundle_ids.discard(mid)
            bundled -= {i for i, row in enumerate(candidates) if row.memory_id in protected}
            spans = self._outside_kept(spans, protected)
            if not targets and not spans:
                break
            # Only sentences state the fact: its forget is prepared below, while the
            # statement's vector is at hand for its tombstone.
            seed = None if targets else self._seed(scope, statement, spans, phrase)
            planned = tuple(ForgetStatementTargetV1(
                memory_id=row.memory_id, expected_revision_id=row.revision_id,
                expected_content_hash=IntegrityDigest(row.content_hash),
            ) for row in list(targets.values())[:MAX_FORGET_TARGETS])
            reworded_targets = [memory_id for memory_id in rewording_parts.bundled
                                if memory_id in current_wordings]
            if targets or plain(reworded_targets):
                # Every other sentence showing a name the forget takes loses that name alone
                # (`_name_token_spans`), a reworded target's too.
                kept_names = [*(target.memory_id for target in planned
                                if target.memory_id not in bundle_ids), *reworded_targets]
                spans = _with_names(spans, self._name_token_spans(
                    scope, kept_names, self._forgotten_names(
                        scope, given_names, self._names(scope, kept_names, ties=asks,
                                                        aliases=nick,
                                                        every=plain(asks) and not plain(nick),
                                                        person=person)
                        if plain(own_names) else frozenset[tuple[str, str]](), uncertain=uncertain,
                        within=within),
                    self._sessions(scope, [*targets.values(), *self._rows(
                        scope, reworded_targets)], request.client_session_id), within))
            # The asked values' every occurrence too, but where the plan withholds it already.
            # Past the plan's bound (``MAX_RESTATING_SPANS``) the plan withholds the first
            # occurrences only and is cut: its confirmation answers incomplete, never
            # verified, and the request's next round takes the rest (a value shared by
            # hundreds of memories is forgotten in pages, not refused on every round).
            asked_rest = [span for span in asked_spans if not any(
                span.evidence_id == other.evidence_id and other.byte_start <= span.byte_start
                and span.byte_end <= other.byte_end for other in spans)]
            held_keys = {_key(span) for span in spans}
            room = max(0, MAX_RESTATING_SPANS - len(held_keys))
            cut = len({_key(span) for span in asked_rest} - held_keys) > room
            spans = self._outside_kept(_with_names(spans, asked_rest[:room]), protected)
            planned_ids = {target.memory_id for target in planned}
            # A bundled target's forget tombstones the user's words.
            bundles = [candidates[index].memory_id for index in sorted(bundled)
                       if candidates[index].memory_id in planned_ids]
            # A past memory naming the asked value bundles it with its own new value: it is
            # tombstoned by the user's words, so its new value may be told again.
            bundles += [memory_id for memory_id in named_past
                        if memory_id in planned_ids and memory_id not in bundles]
            # So does a memory taken whole for still telling a target's fact (`_residuals`).
            bundles += [memory_id for memory_id in sorted(cut_residuals)
                        if memory_id in planned_ids and memory_id not in bundles]
            namers = [memory_id for memory_id in planned_ids if memory_id not in bundles]
            names = self._forgotten_names(
                scope, given_names, self._names(
                    scope, namers, ties=asks, aliases=nick, every=plain(asks) and not plain(nick),
                    person=person)
                if plain(own_names) else frozenset(), uncertain=uncertain, within=within)
            # A reworded target whose left-out words the plan could not withhold everywhere
            # goes whole (fail closed), and the plan is read again.
            unheld = rewording_parts.unheld_targets(spans, current_wordings)
            if plain(unheld):
                # Each pass drops one wording at least, so the loop ends.
                _keep_wordings(current_wordings, [
                    memory_id for memory_id in current_wordings if memory_id not in unheld])
                continue
            affected, taken, admitted, _ = self._affected(
                scope, [target.memory_id for target in planned], spans, seed, promoted,
                bundled=set(bundles), words=[statement], allowed=allowed, names=given_names,
                uncertain=uncertain, tie_names=bool(asks), aliases=nick, within=within,
                rewordings=list(current_wordings.values()), asked=asked_names,
                own_names=own_names)
            listed = {entry.memory_id for entry in affected}
            if plain(replacing) and (affected or plain(declined)) and not planned_more:
                # A memory the plan leaves unreadable or forgets for still showing a forgotten
                # name or value, and a later one it takes for naming the forgotten value, is
                # reworded without the forgotten detail when it tells another fact too;
                # a current one taken only for its link to what is
                # forgotten, which shows none of it, stays as it is.
                planned_more = True
                current = {row.memory_id for row in self._memories(scope)}
                chained = [memory_id for memory_id in taken if memory_id in current]
                # A nomination the judge declined that still names a value of the request or
                # of a target as the one it replaced or left ("The user moved from 上海 to 杭州
                # last month." beside a forgotten "The user lives in 上海."), and that the plan
                # would leave readable and unlisted, is reworded without the value, or taken
                # when it cannot be.
                stated = [statement, *(row.statement for row in targets.values())]
                asked = asked_sources(statement, stated[1:])
                left = [row.memory_id for row in self._rows(scope, declined)
                        if row.memory_id in current and row.memory_id not in listed
                        and row.memory_id not in targets and any(
                            names_replaced(row.statement, value, unsure=False)
                            for value in stated) and forgotten_values(row.statement, asked)]
                # The targets the plan promoted tell the forgotten values too ("The user
                # lives in Shanghai." behind "The user moved from Shanghai to Hangzhou last
                # month."), and so does a past memory it takes ("The user's son attends Qiming
                # Kindergarten." behind "The user's son no longer attends Qiming Kindergarten
                # and has transferred to Lanwan Kindergarten.").
                expanded_context = list(dict.fromkeys([*targets, *context]))
                sources = [statement,
                           *(row.statement for row in self._rows(scope, expanded_context)),
                           *old_tails, *(text for text in residual_texts if plain(cut_residuals)),
                           *_older_statements(affected, current)]
                rest = [*(entry.memory_id for entry in affected
                          if entry.memory_id in current
                          and entry.memory_id not in current_wordings),
                        *left]
                found_more, found_forms, used, used_embedded = self._left_wordings(
                    scope, statement, rest, names, sources, expanded_context, sender,
                    ties=tie_names,
                    keep=frozenset(chained), detail=detail, own_names=own_names,
                    quoted=[span for row in targets.values() for span in row.quotes])
                calls += used
                embedded += used_embedded
                rewording_parts.forms.update(found_forms)
                if plain(found_more):
                    current_wordings.update(found_more)
                    continue
            # What the plan's forgets do not write is not planned, and the plan is read again
            # without it.
            admitted_ids = {wording.memory_id for wording in admitted}
            if admitted_ids == set(current_wordings):
                current_wordings.clear()
                current_wordings.update((wording.memory_id, wording) for wording in admitted)
                unworded = {memory_id for memory_id in left if memory_id not in current_wordings}
                if plain(unworded) and not plain(taken_left):
                    # Read again with them taken: the forget judge's no settles only that
                    # they do not state the fact whole.
                    taken_left = True
                    allowed |= unworded
                    continue
                if (read_coordinated and plain(names) and planned
                        and len(current_wordings) < MAX_REWORDINGS):
                    # The ordinary plan has settled. Use its remaining wording slots for
                    # source-backed coordinated remainders and admit them with the full plan.
                    read_coordinated = False
                    holders, _ = self._name_readers(
                        scope, names, ties=self._tie_words(scope, namers),
                        skip=targets.keys() | current_wordings.keys(), within=within)
                    coordinated = self._coordinated_plans(
                        scope, statement, names, [row.memory_id for row in holders],
                        limit=MAX_REWORDINGS - len(current_wordings))
                    if plain(coordinated):
                        found, used = self._embedded(scope, coordinated)
                        embedded += used
                        if plain(found):
                            current_wordings.update(found)
                            planned_more = True
                            continue
                if told_rest is None:
                    told_rest, _ = self._told_rest(told_sentences, {
                        *planned_ids, *(entry.memory_id for entry in _forgotten_rows(affected))})
                    if told_rest:
                        base_spans = _with_names(
                            [span for span in base_spans if not _within(span, told_rest)],
                            told_rest)
                        continue
                break
            rounds_left -= 1
            _keep_wordings(current_wordings, admitted_ids if rounds_left > 0 else ())
        if corrected is not None and corrected[0].memory_id not in wordings:
            # The current head is never a fallback target for its own past.
            raise QuoteMemError("operation_conflict", "The correction cannot be preserved")
        # Everything above only finds and suggests. Which rows go, in which wording, what
        # is asked and what stays is the core's to settle from the votes of every row.
        linked = [*_linked(pick, candidates), *(row.memory_id for row in extra_rows)]
        named = [row.memory_id for row in (
            *previous, *targets.values(), *base_targets.values(), *people_rows, *due_rows,
            *named_rows, *partial_rows.values(), *limited_rows.values(), *past_rows)]
        current = self._memories(scope) if plain(topic) else []
        asked_rows = [row.memory_id for row in topic_rows(
            read_on, (*first[3], *later[3]), current)
            if changed is None or row.memory_id in changed] if plain(topic) else []
        told_places = tuple(
            entry.span for entry in judged
            if _within(entry.span, spans) and not _within(entry.span, request_spans))
        return self._settled(scope, grant, request, record, _Proposed(
            rows=tuple(dict.fromkeys((
                *named, *linked, *wordings, *(entry.memory_id for entry in affected),
                *asked_rows))),
            doubted=frozenset(doubted), itself=frozenset(itself),
            wordings=tuple(wordings.values()),
            sentences=told_places, review=tuple(review), words=tuple(
                span for span in spans if span not in told_places and span not in review
                and not _within(span, request_spans)),
            same_fact=tuple(dict.fromkeys((*linked, *targets))),
            classifications=tuple(slot for ballot, page in read_on
                                  for slot in classifications(ballot, page)) + (
                sentence_classifications((*first[3], *later[3]), current, 0)),
            naming=bool(asks), whole=whole, statement=statement, phrase=phrase,
            query=query, after=after,
            handled=handled, read_seq=read_seq, erase_epoch=erase_epoch, calls=calls,
            embedded=embedded, earlier=earlier, asked=frozenset(asked_names),
            bound_people=frozenset(resolved), held_due=frozenset(due), nickname=nick,
            cut=plain(cut) or plain(capped), unseen=tuple(dict.fromkeys((
                *_past_the_pages(read_on[:len(pages)], candidates, self._memories(scope)),
                *first[5], *later[5]))),
            read=() if pick is None else tuple(ForgetStatementCandidateV1(
                memory_id=row.memory_id, revision_id=row.revision_id,
                statement=row.statement, role=pick.roles[index], target=False,
                bundled=row.memory_id in judged_parts,
                excluded=excluded.get(index)) for index, row in enumerate(candidates)),
            judged=tuple(ForgetStatementSpanV1(
                evidence_id=entry.span.evidence_id, byte_start=entry.span.byte_start,
                byte_end=entry.span.byte_end, text=entry.text, role=entry.role,
                target=False, excluded=entry.excluded) for entry in judged),
            decision=None if pick is None else _decision(pick, statement)),
            reading=reading, reservation=reservation)

    def _opened_record(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, reading: ReadRequest | None,
        reservation: _RequestReservation | None,
    ) -> str | None:
        """The record of a request no route opened one for; None without a forget core.

        A resend, a second prepare and the tagged Add of one turn find the same record. Its
        words are the request's own sentence here: a route that holds the whole message opens
        the record with it and passes its id.
        """
        core = self._core
        if core is None or self._writer.get_row(
                "control", control_id(f"scope:{scope.scope_id}")) is None:
            # Nothing was ever told here: no record can stand, and nothing can be forgotten.
            return None
        turn = None if reservation is None else reservation.turn
        if reading is None:
            words = (reservation and reservation.original) or request.statement
            # A direct prepare can have a cached reading without a request key.
            parse = ParsedRequest(whole=forget_hooks.asks_whole(asked_part(request.statement)))
        else:
            words, whole = reading.sentence.text, reading.sentence

            def places(quotes: Iterable[ReadQuote]) -> tuple[tuple[int, int], ...]:
                return tuple((quote.byte_start - whole.byte_start,
                              quote.byte_end - whole.byte_start) for quote in quotes
                             if quote.source == whole.source
                             and whole.byte_start <= quote.byte_start
                             and quote.byte_end <= whole.byte_end)

            told = () if reading.replacement is None else places([reading.replacement])
            parse = ParsedRequest(asked=places(reading.asked), limits=limits_apart(
                                      places(reading.asked), places(reading.scope)),
                                  selects=limits_within(
                                      places(reading.asked), places(reading.scope)),
                                  told=told[0] if told else None,
                                  named=places(reading.asked) if all(
                                      quote.source == whole.source for quote in reading.asked)
                                  else (),
                                  whole=reading.whole or reading.kind == NAME_READ_KIND)
        read = functools.partial(core.read, scope, words=words, parse=parse,
                                 principal=grant.principal_id, session=request.client_session_id)
        if turn is not None:
            return read(SaidV1(route="plugin", role="user"), turn=str(turn.binding))
        # A direct call may use its id again: a preview nobody confirmed is shown again, and
        # one that was carried out, declined or outrun by the store is prepared anew.
        for time in range(MAX_REPEATS):
            record = read(SaidV1(route="mcp", role="direct"),
                          turn=f"{request.request_id}:{time}" if time else request.request_id)
            if core.stands(scope, record):
                return record
        raise QuoteMemError("operation_conflict", "Use a new request id for this request")

    def people_apart(self, scope: ScopeV1, statement: str, *, whole: bool) -> tuple[str, ...]:
        """The people one asked name belongs to when the request does not say which
        (`_alternatives`), by entity id; nothing for a request that means one of them. What a
        memory calls somebody no fact names counts like a given name."""
        person = _bare_bearer(statement)
        if not (whole or person) or asks_name(statement):
            return ()
        heads = self._current_heads(scope)
        if person:
            called = dict.fromkeys(
                entry.entity_id for _, head in sorted(heads.items()) for entry in head.naming
                if entry.entity_id != USER and name_norm(entry.name) == name_norm(person)
                and self._person(entry.entity_id))
            if len(called) > 1:
                return tuple(called)
        people = dict.fromkeys(
            entity for row in self._alternatives(scope, statement, None, whole=whole)[0]
            if (head := heads.get(row.memory_id)) is not None
            and len(owners := {head.entity_id, *head.about_entity_ids} - {USER}) == 1
            for entity in owners)
        return tuple(people) if len(people) > 1 else ()

    def _settled(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, record: str, plan: _Proposed, *,
        reading: ReadRequest | None, reservation: _RequestReservation | None,
    ) -> _StatementDraft:
        """Hand a prepare's plan to the forget core and show what the votes allow.

        Nothing is forgotten or withheld here, and no forget is armed: the answer is the
        record's preview, and its confirmation takes the list that record makes. A row in
        doubt beside it stays and is shown as read, never as taken. When the votes allow
        nothing, the record's numbered question is the answer, or nothing matched.
        """
        core, provider = self._core, self._provider
        if core is None or provider is None:
            raise QuoteMemError("service_unhealthy", "The forget core has no judge")
        bind = self._writer.bind_content
        # A question belongs to the turn the person asked in, so its answer finds it.
        turn = None if reservation is None else reservation.turn
        rows = self._candidate_rows.heads(scope, plan.rows)
        listed = self.listed_memories(
            scope, request.statement if reading is None else reading.sentence.text,
            request.statement)
        there = somebody_there(request, self._clock())
        known = {plan.query: plan.phrase} if plan.phrase and plan.query else {}
        reviewed = tuple(map(_judged_span, plan.judged))
        owner = cast("StatementForget", self)
        core = core.continuing(plan.after, lambda scope, targets: owner.nearby(
            scope, targets, known=known, after=plan.after, reviewed=reviewed))
        outcome = core.settle(
            scope, grant, record, Proposal(
                rows=tuple(rows.values()),
                offers=tuple(Offer(
                    wording.memory_id, REWORD if plan.naming else CUT, after=wording.statement,
                    sources=rested_no_more(rows[wording.memory_id], wording.support,
                                           (*plan.sentences, *plan.words)),
                    group=name_group(rows[wording.memory_id]) if plan.naming else None)
                    for wording in plan.wordings
                    if wording.memory_id in rows),
                sentences=plan.sentences, picked=plan.sentences, words=plan.words,
                review=bool(plan.review),
                people=plan.people, offered=plan.offered,
                unseen=plan.unseen,
                named_people=self.choice_named(scope, plan.statement) if plan.people else {},
                all_of=asks_all_of(whole_statement(plan.statement), plan.whole)
                and not plan.naming,
                refers=_refers(request, reading, plan.statement),
                listed=listed,
                same_fact=tuple(mid for mid in plan.same_fact if mid in rows),
                naming=plan.naming or reading is not None and reading.kind == NAME_READ_KIND,
                part=tuple(sorted(plan.doubted)), classifications=plan.classifications,
                split=reading is not None and reading.split,
                itself=tuple(sorted(plan.itself - plan.doubted)),
                kind=None if reading is None or reading.split else reading.kind,
                selects=reading is not None and reading.whole and bool(reading.scope)
                and not _kept_apart(reading),
                keeps=reading is not None and _kept_apart(reading),
                mostly_whole=reading is not None and reading.mostly_whole),
            send=provider_sender(provider, self._judge_binding(), bind, once=True), bind=bind,
            at=At(request.client_session_id, request.request_id if turn is None else
                  str(turn.binding), person=there), preview=True)
        calls = ForgetStatementCallsV1(judge=plan.calls, embedding=plan.embedded)
        if outcome.question is not None and outcome.question.preview:
            return self._previewed(scope, grant, request, outcome, plan, calls,
                                   reading=reading, reservation=reservation, told_whole=listed)
        doubted = [row for row in outcome.left if row.reason in (VOTE_UNSURE, PART)]
        # With nobody there what stays in doubt is named as well, beside the plain answer.
        labels = list(dict.fromkeys(row.statement for row in (
            [line[0] for line in outcome.lines if line] if there else doubted)
            if row.statement is not None))
        # Nothing can be offered where several memories in doubt are marked sensitive.
        asks = there and bool(labels or doubted)
        answer = MemoryForgetStatementPreparedV1(
            status=WHICH_ONE if asks else NOTHING_MATCHED, confirmation=None,
            expires_at=None, candidates=[] if asks else list(plan.read),
            spans=[] if asks else list(plan.judged),
            decision=None if asks else plan.decision, calls=calls, earlier=plan.earlier,
            possible_matches=labels,
            message=part_question(request.statement, labels, matches=len(dict.fromkeys(
                row.memory_id for row in doubted)) if there else 0) if asks else None)

        def publish_open() -> MemoryForgetStatementPreparedV1:
            if not asks and plan.handled is not None:
                self._record_handled(scope, plan.handled, statement=NOTHING_MATCHED,
                                     statement_seq=plan.read_seq)
            return answer

        return _StatementDraft((), publish_open)

    def prepare_picked(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, record: str, text: str, *,
        reading: ReadRequest | None = None, turn: ForgetTurnCoordinate | None = None,
        issued: ForgetTurnRequestsV1 | None = None, add_id: str | None = None,
        from_add: bool = False, answer_turn: str | None = None,
    ) -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
        """Prepare exactly what an answer in numbers picked from a request's stored question.

        It searches nothing and votes on nothing: the units, their texts and their bytes are
        the record's. The answer to confirm shows the picked lines and no other change.

        Raises:
            QuoteMemError: ``operation_conflict`` when the text answers no open question.
        """
        core = self._core
        if core is None:
            raise QuoteMemError("service_unhealthy", "The forget core is not set up")
        words = core.asked(scope, record)
        outcome = core.pick(scope, record, answer_turn or request.request_id, text)
        if not outcome.consumed:
            raise QuoteMemError("operation_conflict", "No question is open for this answer")
        if outcome.state != "asked":
            return MemoryForgetStatementPreparedV1(
                status=NOTHING_MATCHED, confirmation=None, expires_at=None, candidates=[],
                decision=None)
        picked = list(outcome.lines[0])
        statement = words[0] if len(words) == 1 else request.statement
        phrases, embedded = self._phrases([probe(statement)])
        rows = self._candidate_rows.heads(scope, [row.memory_id for row in picked
                                                  if row.memory_id])
        plan = _Proposed(
            rows=tuple(rows), same_fact=tuple(rows), statement=statement,
            handled=request.request_key, read_seq=self._commit_seq(),
            erase_epoch=self._epoch(scope), calls=0, decision=None,
            phrase=phrases[0] if phrases else None, embedded=embedded)
        draft = self._previewed(
            scope, grant, request, outcome, plan,
            ForgetStatementCallsV1(judge=0, embedding=embedded), reading=reading,
            reservation=None if request.request_key is None else _RequestReservation(
                from_add, turn, issued, add_id, statement))
        with self._writer.write_scope():
            return draft.publish()

    def _shown_sentences(
        self, plan: _Proposed, spans: Sequence[QuoteSpanV1],
    ) -> list[ForgetStatementSpanV1]:
        """The sentences the pick read, each marked by whether the confirmation withholds it,
        then every other sentence it withholds."""
        read = {_key(span) for span in map(_judged_span, plan.judged)}
        others = [span for span in spans if _key(span) not in read]
        return [*(row.model_copy(update={"target": _within(_judged_span(row), spans)})
                  for row in plan.judged),
                *(ForgetStatementSpanV1(
                    evidence_id=span.evidence_id, byte_start=span.byte_start,
                    byte_end=span.byte_end, text=text, role="same_fact", target=True)
                  for span, text in zip(others, self._quote_texts(others), strict=True))]

    def _previewed(
        self, scope: ScopeV1, grant: PrincipalGrant,
        request: MemoryForgetStatementPrepareRequestV1, outcome: Outcome, plan: _Proposed,
        calls: ForgetStatementCallsV1, *,
        reading: ReadRequest | None, reservation: _RequestReservation | None,
        told_whole: Sequence[str] = (),
    ) -> _StatementDraft:
        """The confirmation of one shown line: its whole memories, its wordings and its bytes,
        all read from the record.

        The list a person reads is made from the same line. What the confirmation takes stands
        in it, also a memory no planner read and the core found by itself."""
        core, question, record = self._core, outcome.question, outcome.record_id
        assert core is not None and question is not None
        shown = outcome.lines[0]
        taken = {row.memory_id for row in shown if row.memory_id and row.change == PART_WHOLE}
        # What the pick read, as it judged it, then what else is shown.
        wide = core.shown_wide(scope, record)
        read = [row.model_copy(update={
            "target": row.memory_id in taken,
            "bundled": (row.bundled or row.role == PART or row.memory_id in wide)
            and row.memory_id in taken and row.memory_id not in told_whole})
            for row in plan.read]
        going = self._rows(scope, sorted(taken))
        # A memory that another accepted forget took since the line was made is not shown again.
        standing = {row.memory_id for row in going}
        listed = {row.memory_id for row in read}
        read += [ForgetStatementCandidateV1(
            memory_id=row.memory_id, revision_id=row.revision_id, statement=row.statement,
            role="same_fact", target=True, bundled=row.memory_id in wide)
            for row in shown if row.memory_id in standing and row.memory_id not in listed
            and row.statement]
        targets = [ForgetStatementTargetV1(
            memory_id=row.memory_id, expected_revision_id=row.revision_id,
            expected_content_hash=IntegrityDigest(row.content_hash)) for row in going]
        from quotemem.service.forget_until_done import Selection, open_series

        # A longer selection goes on in pages after the confirmation, from the same shown rows.
        series = open_series() if len(going) > MAX_FORGET_TARGETS else None
        if len(going) > MAX_FORGET_TARGETS and series is None:
            raise QuoteMemError("budget_exceeded", "Select fewer memories at once")
        first = {row.memory_id for row in going[:MAX_FORGET_TARGETS]}
        # A memory the pick called wider than the request goes for the person's words: what
        # else it told may be told again.
        bundles = [row.memory_id for row in read if row.bundled and row.memory_id in first]
        after = {row.memory_id: row.after for row in shown if row.after is not None}
        own = [span for row in going for span in row.quotes]
        spans = list(core.shown_sources(scope, record, beside=own))
        if reservation and reservation.turn and not reservation.from_add:
            # The plugin can reach this preview after Add stored the turn but before it
            # linked the request. Bind the same evidence the confirmation will withhold.
            turn = reservation.turn
            places = self._own_request_spans(
                scope, request.client_session_id, request.request_key, turn,
                issued=reservation.issued)
            if places and (part := self._writer.get_row("evidence", places[0].evidence_id)):
                evidence = request.client_session_id, part["request_id"], part["ordinal"]
                for linked, sources in core.link(scope, {turn.binding: evidence}):
                    if linked.id == record:
                        spans = _with_names(spans, sources)
        wordings = core.shown_wordings(scope, record, plan.wordings)
        if not going and not spans:
            # Only wordings go and no word of theirs can still be taken out of a message: a
            # confirmation has nothing to withhold, so the request ends and takes nothing.
            core.dismiss(scope, record)
            return _StatementDraft((), lambda: MemoryForgetStatementPreparedV1(
                status="nothing_matched", confirmation=None, expires_at=None,
                candidates=read, decision=plan.decision, calls=calls, earlier=plan.earlier))
        # The confirmation checks the heads of what it shows and of nothing else.
        refs = [ForgetStatementCandidateRefV1(memory_id=row.memory_id, revision_id=row.revision_id)
                for row in shown if row.memory_id][:MAX_FORGET_CANDIDATES]
        binding = self._binding(scope, grant, request.client_session_id, request.request_id,
                                targets[:MAX_FORGET_TARGETS], refs, plan.erase_epoch,
                                question.expires_at, spans=spans, bundled=bundles,
                                statement=plan.statement if bundles else None)
        confirmation = MemoryForgetStatementRequestV1(
            schema_version=1, user_id=request.user_id,
            client_session_id=request.client_session_id, request_id=request.request_id,
            targets=targets[:MAX_FORGET_TARGETS], candidates=refs, erase_epoch=plan.erase_epoch,
            expires_at=question.expires_at, plan_binding=binding, spans=spans, bundled=bundles,
            statement=plan.statement if bundles else None)
        prepared = MemoryForgetStatementPreparedV1(
            status="confirmation_required", confirmation=confirmation,
            expires_at=question.expires_at, candidates=read, decision=plan.decision, calls=calls,
            spans=self._shown_sentences(plan, spans), earlier=plan.earlier,
            affected=[ForgetStatementAffectedV1(
                memory_id=memory_id, effect="reworded", statement=statement)
                for memory_id, statement in after.items()])

        # What tells the fact, or may, and is in no shown number: while it stands as it is
        # read now, the confirmation says so and names it.
        changed = {row.memory_id for row in shown}
        doubt = [row for row in outcome.left
                 if row.reason not in (VOTE_NOT_ASKED, PASSED_OVER)]
        standing = {*(row.memory_id for row in outcome.mentions),
                    *(row.memory_id for row in doubt)} - changed - {""}
        # A sentence whose asked words go with the plan leaves nothing to check, unless what is
        # left of it says another word of the request ("Forget Leduda and Rubica.").
        telling = {row.n for row in outcome.mentions}
        pieces = [row.statement for row in shown if not row.memory_id and row.statement]

        def still_asks(sentence: str) -> bool:
            for piece in pieces:
                sentence = sentence.replace(piece, " ")
            return bool(content_terms(sentence) & content_terms(plan.statement))

        # What the confirmation checks that no read still shows.
        named, told = self._asked_digests(
            scope, plan.statement, {row.memory_id: row for row in going}, set(bundles), spans,
            [], taken={*taken, *after}, passed=[
                row.statement for row in outcome.left
                if row.reason == PASSED_OVER and row.statement])

        def publish() -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
            words = core.asked(scope, record)
            # A shared name can also be another person's. Only the records of a distinct
            # bearer the pick read as unrelated can keep it.
            apart: set[str] = set()
            if plan.bound_people:
                asked = [asked_fact(text) for text in words]
                linked = changed | standing | set(plan.same_fact)
                others = [row.memory_id for row in read if row.role == UNRELATED
                          and row.memory_id not in linked
                          and not any(token_contained(text, row.statement) for text in asked)]
                for mid, head in self._heads(scope, others).items():
                    people = set(head.anchors) - {USER}
                    if people and people.isdisjoint(plan.bound_people):
                        apart.add(mid)
            facts = prepare_facts(
                self._writer, scope, clock=self._clock, route="statement",
                plan_ref=str(binding), read_seq=plan.read_seq,
                take=[(row.memory_id, row.revision_id) for row in going], withheld=spans,
                part_marked=bundles, kept=apart,
                requests=[request.statement], value_requests=words,
                request_key=request.request_key, reading=reading,
            ) if forget_hooks.wants_facts() or reservation is not None else None
            kept = self._remember_kept(
                scope, binding, question.expires_at, frozenset(), (), record=record,
                listed=first | after.keys(), past=self._past(scope, {
                    row.memory_id for row in shown if row.memory_id}),
                part_marked=frozenset(bundles), standing=standing,
                unchecked_sentences=sum(
                    row.n in telling or still_asks(row.statement or "")
                    for row in doubt if not row.memory_id),
                bound_people=self._still_whole(scope, plan.bound_people, {*after, *(
                    row.memory_id for row in outcome.left if row.memory_id
                    and row.reason == VOTE_NOT_ASKED and row.memory_id not in changed)}),
                held_due=plan.held_due, nickname=plan.nickname,
                cut=plan.cut,
                name_or_all=plan.naming or plan.whole, whole=plan.whole or plan.naming,
                name_asked=plan.naming, asked=plan.asked, named=named, told=told,
                read_seq=plan.read_seq,
                name_protection=None if facts is None else kept_name_protection(facts),
                rewordings=[ForgetRewordPlanV1(
                    memory_id=wording.memory_id, base_digest=wording.base_digest,
                    statement=wording.statement, tie=wording.tie,
                    support=[list(group) for group in wording.support],
                    keywords=list(wording.keywords)) for wording in wordings],
                words=ForgetPlanWordsV1(
                    statement=self._writer.withheld_seal().seal_words(
                        scope.scope_id, str(binding), plan.statement),
                    embedding=None if plan.phrase is None else list(plan.phrase.raw),
                    embedding_space=None if plan.phrase is None else plan.phrase.space),
                write=False)
            accepted = self._publish_statement(
                scope, request, prepared, kept, read_seq=plan.read_seq,
                handled=plan.handled or str(binding), facts=facts, reservation=reservation)
            if isinstance(accepted, StatementPlanReplay):
                return accepted
            if wordings:
                # The confirmation rewords by these vectors.
                cache = self._wording_cache
                cache[scope.scope_id, str(binding)] = tuple(wordings)
                while len(cache) > PHRASE_CACHE:
                    cache.pop(next(iter(cache)))
            return accepted if series is None else Selection(series, going, 0, record).offer(
                scope, grant, accepted)

        return _StatementDraft((), publish)

    def _quoting_targets(
        self, scope: ScopeV1, statement: str, words: str, spans: Sequence[QuoteSpanV1],
        targets: Mapping[str, _Candidate], *, read_ids: Set[str], ruled_out: Set[str],
        sender: Send, whole: bool,
    ) -> tuple[list[_Candidate], int]:
        """The scope's memories every quote of which lies in the withheld ``spans``, that no
        pick read (``read_ids``) and no rule kept (``ruled_out``), at most one pick's
        candidates, which a follow-up pick of their own finds stating the request, less what
        plainly states another fact (`_prepare_complete`); with the judge's calls."""
        quoting = [row for row in self._memories(scope)
                   if row.memory_id not in targets and row.memory_id not in read_ids
                   and row.memory_id not in ruled_out and row.quotes and all(any(
                       span.evidence_id == quote.evidence_id
                       and span.byte_start <= quote.byte_start
                       and quote.byte_end <= span.byte_end for span in spans)
                       for quote in row.quotes)][:MAX_FORGET_CANDIDATES]
        if not quoting:
            return [], 0
        quoting_pick = pick_targets(_in_context(statement, words, whole=whole),
                                    self._pick_statements(scope, quoting), sender,
                                    rounds=_rounds, minimal=False)
        return [quoting[index] for index in sorted(
            {*quoting_pick.targets,
             *(i for i, role in enumerate(quoting_pick.roles) if role in _PARTS)}
            - _spared(quoting, quoting_pick.roles))
            if exclusion(statement, quoting[index].statement) is None], quoting_pick.calls

    def _confirm_nominations(
        self, scope: ScopeV1, statement: str, phrase: _Phrase | None,
        candidates: Sequence[_Candidate], targets: Mapping[str, _Candidate],
        spans: Sequence[QuoteSpanV1], bundled: Set[int], nominated: Mapping[int, _Candidate],
        past_rows: Sequence[_Candidate], sender: Send, *, replacing: bool,
    ) -> tuple[set[str], list[str], int]:
        """Confirm only what word rules nominate beyond the targets' own links."""
        if not replacing or not (targets or spans or nominated or past_rows):
            return set(), [], 0
        ruled = self._ruled(scope, targets, spans, {
            candidates[index].memory_id for index in bundled}, [statement])
        trial = {**targets, **{row.memory_id: row for row in (*nominated.values(),
                                                                 *past_rows)}}
        trial_bundles = {*(candidates[index].memory_id for index in (*bundled, *nominated)),
                         *(row.memory_id for row in past_rows)}
        nominees = list(dict.fromkeys(
            nominee for nominee in (
                *(row.memory_id for row in (*nominated.values(), *past_rows)),
                *self._nominations(scope, trial, spans, None if trial or not spans
                                   else self._seed(scope, statement, spans, phrase),
                                   bundled=trial_bundles, words=[statement]))
            if nominee not in ruled))
        confirmed = self._confirmed(scope, [statement], nominees, sender)
        if confirmed is None:
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not settle what the forget takes")
        allowed, judge_calls = confirmed
        return allowed, [nominee for nominee in nominees if nominee not in allowed], judge_calls

    def _sparing(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                 wordings: Mapping[str, ForgetRewordV1], sources: Sequence[str],
                 withheld: Sequence[Mapping[str, Sequence[QuoteSpanV1]]],
                 taken: Set[tuple[str, int, int]]) -> list[QuoteSpanV1]:
        """``spans`` with each sentence the judge took or the contrast rule held (``taken``,
        keyed) that meets what a memory reworded without what names a value as replaced (one
        of ``wordings`` whose statement names a value of ``sources`` so, `replaced_values`)
        keeps of its quotes (their bytes outside its parts ``withheld``, cut to words,
        `_held_parts`) withheld but for that: "instead of Harrowgate Labs" of "I joined
        Pellucid Robotics instead of Harrowgate Labs." for a memory reworded "The user joined
        Pellucid Robotics." whose quote is the whole sentence. Only a quote that loses bytes to
        its parts (it shows what the rewording leaves out) keeps anything; nothing changes when
        none does."""
        rows = self._rows(scope, list(wordings))
        keeps = [piece for row in rows
                 if replaced_values(row.statement, [
                     source for source in sources if source != row.statement])
                 for quote, text in zip(row.quotes, self._quote_texts(row.quotes), strict=True)
                 if text and (pieces := _held_parts(quote, text, [
                     part for parts in withheld for part in parts.get(row.memory_id, ())]))
                 != [quote]
                 for piece in pieces]
        if not keeps:
            return list(spans)
        found: list[QuoteSpanV1] = []
        for span, text in zip(spans, self._quote_texts(spans), strict=True):
            # A mixed target is itself in the source set. Its new code can
            # therefore have caused _naming_clauses to take the change clause
            # as well as the contrast. Spare only the supported new part.
            change = _CHANGED_TO.search(text) if text and _overlaps(span, keeps) else None
            changed = change is not None and any(
                _overlaps(span, row.quotes)
                and code_forms(wordings[row.memory_id].statement, text[change.end():])
                and (denied := contrasted_values(row.statement, sources))
                and not any(code_forms(value, text) for value in denied)
                for row in rows)
            found += (_held_parts(span, text, keeps) if text and (_key(span) in taken or changed)
                      and _overlaps(span, keeps) else [span])
        return list({_key(span): span for span in found}.values())

    def _whole_quotes(self, scope: ScopeV1, spans: Sequence[QuoteSpanV1],
                      memory_ids: Set[str]) -> list[QuoteSpanV1]:
        """``spans`` with every quote of the ``memory_ids``' heads, up to
        ``MAX_RESTATING_SPANS``."""
        return list({_key(span): span for span in (*spans, *(
            span for row in self._rows(scope, sorted(memory_ids)) for span in row.quotes))
        }.values())[:MAX_RESTATING_SPANS]

    def _plan_residuals(
        self, scope: ScopeV1, targets: dict[str, _Candidate], spans: Sequence[QuoteSpanV1],
        judged: Sequence[_Judged], sender: Send, *, kept: Set[str], bundles: Set[str], names: bool,
    ) -> tuple[set[str], list[QuoteSpanV1], int, list[str], set[tuple[str, int, int]]]:
        """A complete prepare's `_residuals` of its targets but the ``bundles`` (and the ones
        about someone else too, `_shared`, which no other memory may be found to tell), of the
        sentences the judge took as stating the request and of the other ``spans`` the plan
        withholds ("We used to live on Hollis Street." named as left, `_naming_sentences`):
        each memory that still tells one is added to ``targets``, and each such sentence no
        memory quotes to the plan's ``spans``. A kept home (``kept``, `_kept_homes`) stays
        unless it names a forgotten value as what is not the case. Returns the memories added,
        the spans, the judge's calls, the texts of the facts it read (what a memory added
        is reworded against: "My locker code is 4471." for "The user's locker code is 8836
        now, not 4471.") and the keys of the sentence parts it holds (`_sparing` keeps of
        them what a memory reworded without its contrast tail keeps of its quote).

        Raises:
            QuoteMemError: ``provider_unavailable`` when the judge cannot answer.
        """
        read = {_key(entry.span) for entry in judged if entry.target or entry.role is None}
        withheld = [span for span in spans if _key(span) not in read]
        mine = [row for row in targets.values() if row.memory_id not in bundles]
        ruled = {row.statement for row in mine}
        own = [*self._forgotten_facts(mine, judged),
               *((text, [text]) for text in self._quote_texts(withheld) if text)]
        # A sentence taken only by the clauses naming the value as replaced (`_naming_clauses`,
        # `_naming_sentences`) is read again for the rest: "，不是6624了" of
        # "车位换了，现在是7015号，不是6624了。".
        planned = {_key(span) for span in spans}
        judged = [*judged, *self._sentences_of(scope, [
            span for span in withheld if not any(
                entry.span.evidence_id == span.evidence_id
                and entry.span.byte_start <= span.byte_start
                and span.byte_end <= entry.span.byte_end for entry in judged)])]
        partial = {_key(entry.span) for entry in judged
                   if entry.target and entry.role is not None and _key(entry.span) not in planned}
        found = self._residuals(
            scope, own, judged=judged, sender=sender, taken=set(targets),
            skip={*targets, *(self._namesake_plans(scope, set(targets)) if names else ()), *(
                row.memory_id for row in self._rows(scope, sorted(kept))
                if not contrasted_values(row.statement, [fact for fact, _ in own])
                and not any(_names_forgotten(row.statement, fact) for fact in ruled))},
            ruled=ruled, partial=partial)
        if found is None:
            raise QuoteMemError("provider_unavailable",
                                "The forget judge could not settle what still tells the fact")
        rows, held, calls, sentences = found
        for row in rows:
            targets.setdefault(row.memory_id, row)
        # What a memory taken here is reworded against: the facts it was read against, but a
        # sentence one of them quotes, which tells its own new value too ("I joined Pellucid
        # Robotics instead of Harrowgate Labs." the judge took for "forget Harrowgate").
        quoted = [span for row in rows for span in row.quotes]
        told = [*((row.statement, *self._quote_texts(row.quotes)) for row in mine),
                *((entry.text,) for entry in judged if entry.target and entry.role is not None
                  and not _overlaps(entry.span, quoted)),
                *((text,) for span, text in zip(withheld, self._quote_texts(withheld),
                                                strict=True)
                  if text and not _overlaps(span, quoted))]
        return ({row.memory_id for row in rows},
                list({_key(span): span for span in (*spans, *held)}.values())[
                    :MAX_RESTATING_SPANS], calls,
                list(dict.fromkeys(text for texts in told for text in texts if text)), sentences)

    def _sentences_of(self, scope: ScopeV1, parts: Sequence[QuoteSpanV1]) -> list[_Judged]:
        """The readable sentences of the scope that hold one of ``parts`` and more, each as a
        sentence taken in part: the rest of it is read again (`_plan_residuals`)."""
        writer = self._writer
        with writer.write_scope():
            rows = [row for evidence_id in sorted({part.evidence_id for part in parts})
                    if (row := original_evidence(writer, evidence_id)) is not None
                    and (row["scope_kind"], row["scope_id"]) == (scope.scope_kind, scope.scope_id)
                    and _active_evidence(row)]
        found: dict[tuple[str, int, int], _Judged] = {}
        for row in rows:
            for span, text in self._readable(row):
                if any(part.evidence_id == span.evidence_id and span.byte_start <= part.byte_start
                       and part.byte_end <= span.byte_end and _key(part) != _key(span)
                       for part in parts):
                    found.setdefault(_key(span), _Judged(span=span, text=text, role=PART,
                                                         target=True))
        return list(found.values())

    def _affected(
        self, scope: ScopeV1, targets: Sequence[str], spans: Sequence[QuoteSpanV1],
        seed: ForgetSeedV1 | None, promoted: Sequence[str] = (), *,
        bundled: Set[str] = frozenset(), words: Sequence[str] = (),
        allowed: Set[str] = frozenset(), names: Set[tuple[str, str]] = frozenset(),
        uncertain: bool = False, tie_names: bool = False, aliases: bool = False,
        within: Within | None = None, rewordings: Sequence[ForgetRewordV1] = (),
        asked: Set[ContentBindingDigest] = frozenset(), own_names: bool = True,
    ) -> tuple[list[ForgetStatementAffectedV1], list[str], list[ForgetRewordV1],
               tuple[QuoteSpanV1, ...]]:
        """The memories outside the judge's picks a plan's confirmation may change, each
        with its statement, which the plan's reader already may read: what
        ``ForgetOwner.preview`` of the targets, the first withholding ``spans``, finds may be
        left unreadable, and, when the workspace forgets completely, first the ``promoted``
        targets and what the targets' forgets take with them (``ForgetOwner.chains``), the
        ``bundled`` ones' for the user's ``words``, beyond the base links only what the judge
        confirmed (``allowed``). ``names`` are the names a name request's rule gives besides
        the targets' naming annotations (`_referent_namers`); when its referent was
        ``uncertain``, no name is taken by rule at all. With ``tie_names`` (a request asking a
        name), a target tying a name to someone of the user's by any description gives its
        name too ("Priya is the user's manager.", `_names`). Also the memories the targets'
        forgets take with them by their links (``ForgetOwner.chains``), and the planned
        ``rewordings`` the confirmation's forgets write (``ForgetOwner.admit_rewordings``,
        read with every forget the cascade adds), each listed ``reworded`` with its new
        statement; the others are read as kept and are planned again without them. Without
        ``own_names`` (a request for a colour or a breed), the names the
        targets and rewordings give are none the plan takes."""
        modifier = self._modifier(words)
        planned = {wording.memory_id for wording in rewordings}
        try:
            found, withheld = self._owner.preview_plan(
                scope, targets, restating=spans, seed=seed, bundled=bundled, words=words,
                cascade=True, allowed=allowed, requests=words, modifier=modifier,
                rewordings=rewordings)
            found = [(memory_id, covered) for memory_id, covered in found
                     if memory_id not in planned]
            taken = ([memory_id for memory_id in self._owner.chains(
                scope, targets, restating=spans, bundled=bundled, words=words,
                allowed=allowed)
                      if memory_id not in promoted and memory_id not in planned]
                     if self._owner.forgets_completely() else [])
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "binding_mismatch", "budget_exceeded"):
                raise
            # The confirmation still reports what it did.
            return [], [], [], ()
        listed = [*promoted, *taken]
        heads = {row.memory_id: row.statement for row in self._rows(scope, listed)}
        current = self._memories(scope)
        statements = {row.memory_id: row.statement for row in current}
        # A past memory the plan may leave unreadable is named by its head's statement too.
        statements.update((row.memory_id, row.statement) for row in self._rows(
            scope, [memory_id for memory_id, _ in found if memory_id not in statements]))
        named = {*targets, *listed, *(memory_id for memory_id, _ in found), *planned}
        # What the cascade may take besides (`_leftovers`): a survivor privacy compensation requotes
        # that still restates a tombstoned statement (no replacer's or bundle's: those keep none
        # of their own), then the bare names only it and the rest quoted.
        shown = self._memories(scope, past=True)
        restating = self._restating_survivors(
            scope, shown, named, [*withheld, *(span for row in self._rows(
                scope, list(promoted)) for span in row.quotes)],
            [*(memory_id for memory_id in (*targets, *promoted) if memory_id not in bundled)],
            words)
        named |= {row.memory_id for row in restating}
        # A memory that still shows a name the forget takes goes too (`_leftovers`' fourth
        # kind), whatever the judge decided of it.
        # A quote meeting what the plan withholds shows no forgotten name afterwards (no keeper
        # keeps one): only the others are read for it.
        # A memory the plan rewords still gives the names it gave, as it did as a target.
        namers = [*(memory_id for memory_id in (*targets, *promoted) if memory_id not in bundled),
                  *self._wording_namers(scope, rewordings)] if own_names else []
        # A memory the plan leaves unreadable that ties a name by the asked description gives it
        # too, as a target would (`_asked_names`).
        lost = [memory_id for memory_id, _ in found]
        holders = [row for row in self._name_holders(
            scope, self._forgotten_names(scope, names, self._names(
                scope, namers, ties=tie_names, aliases=aliases,
                every=tie_names and not aliases, person=_AskedPerson(_people_asked(words))) | (
                    self._asked_names(scope, lost, words) if tie_names and not aliases
                    else frozenset[tuple[str, str]]()), uncertain=uncertain, within=within),
            cover=[*spans, *(span for row in self._rows(scope, list(targets))
                             for span in row.quotes)],
            ties=self._tie_words(scope, [*namers, *lost]), skip={*targets, *promoted},
            within=within)
                   if row.memory_id not in named]
        # A memory that goes only for showing a forgotten name says what it says of others:
        # its quotes are no residue of the forgotten fact, nor does it keep a name told.
        named |= {row.memory_id for row in holders}
        gone = [*targets, *listed, *(memory_id for memory_id, covered in found if covered),
                *(row.memory_id for row in restating)]
        residue = self._bare_residue(scope, current, named, gone, withheld, words)
        taken_names = {memory_id for memory_id, snapshot in self._heads(scope, [
            *(memory_id for memory_id, covered in found if covered),
            *(row.memory_id for row in residue)]).items() if naming_only(snapshot)} \
            if tie_names or any(asks_everything(word) for word in words) else set[str]()
        if taken_names:
            # A name asked goes whole, as does everything about someone: the memories still
            # showing a bare name taken as the asked name's residue go with it ("小红 is a
            # teacher." beside "小红 is 小明's wife." for "忘掉小明老婆的名字"), as the cascade
            # takes them (`_cascade`).
            holders += [row for row in self._name_holders(
                scope, self._names(scope, sorted(taken_names)),
                cover=[*spans, *(span for row in self._rows(scope, list(targets))
                                 for span in row.quotes)],
                ties=self._tie_words(scope, [*namers, *lost]), skip={*targets, *promoted},
                within=within) if row.memory_id not in named | taken_names]
            named |= {row.memory_id for row in holders}
        # What the cascade takes besides withholds its own readable quotes, so it may leave
        # still other memories unreadable ("Ruby is the user's daughter." quoting only what a
        # bare "A person is named Ruby." taken as residue quotes): the plan of all of them is
        # read again, as the cascade's rounds take them (``CASCADE_ROUNDS``).
        taken_more = [*(row.memory_id for row in (*restating, *holders, *residue)),
                      *(memory_id for memory_id, covered in found if covered)]
        named |= set(taken_more)
        later: list[tuple[str, bool]] = []
        for _ in range(CASCADE_ROUNDS if taken_more else 0):
            try:
                again = [(memory_id, covered) for memory_id, covered in self._owner.preview_plan(
                    scope, [*targets, *taken_more], restating=spans, seed=seed,
                    bundled=bundled, words=words, cascade=True, allowed=allowed,
                    requests=words, modifier=modifier, rewordings=rewordings)[0]
                         if memory_id not in named]
            except QuoteMemError as error:
                if error.code not in ("reference_missing", "binding_mismatch",
                                      "budget_exceeded"):
                    raise
                break
            if not again:
                break
            later += again
            named |= {memory_id for memory_id, _ in again}
            taken_more += [memory_id for memory_id, covered in again if covered]
        statements.update((row.memory_id, row.statement) for row in self._rows(
            scope, [memory_id for memory_id, _ in later if memory_id not in statements]))
        try:
            admitted = self._owner.admit_rewordings(
                scope, [*targets, *(memory_id for memory_id in taken_more
                                    if memory_id not in targets)],
                restating=spans, seed=seed, bundled=bundled, words=words, allowed=allowed,
                rewordings=rewordings, modifier=modifier, asked=asked) if rewordings else []
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "binding_mismatch", "budget_exceeded"):
                raise
            admitted = []
        olds = {row.memory_id: row.statement for row in self._rows(scope, list(planned))}
        return [*(ForgetStatementAffectedV1(memory_id=memory_id, effect="forgotten",
                                            statement=heads.get(memory_id))
                  for memory_id in listed),
                *(ForgetStatementAffectedV1(memory_id=memory_id,
                                            effect="forgotten" if covered else "unreadable",
                                            statement=statements.get(memory_id))
                  for memory_id, covered in found if memory_id not in listed),
                *(ForgetStatementAffectedV1(memory_id=row.memory_id, effect="forgotten",
                                            statement=row.statement)
                  for row in (*restating, *holders, *residue)),
                *(ForgetStatementAffectedV1(memory_id=memory_id,
                                            effect="forgotten" if covered else "unreadable",
                                            statement=statements.get(memory_id))
                  for memory_id, covered in later),
                # A memory reworded is listed with what it will say (no forgotten word).
                *(ForgetStatementAffectedV1(memory_id=wording.memory_id, effect="reworded",
                                            statement=wording.statement)
                  for wording in admitted
                  if olds.get(wording.memory_id) not in (None, wording.statement))], \
            taken, admitted, withheld

    def _detail(self, scope: ScopeV1, statement: str, words: str,
                targets: Mapping[str, _Candidate], given: Set[tuple[str, str]], *,
                uncertain: bool, within: Within | None) -> DetailRequest | None:
        """The detail ``statement`` asks to forget (`detail_request`), the thing a request
        names by its name alone read from the scope's naming memories (`with_thing`). An age
        request asks the age alone: the user's ``words``, which the asked part may cut short
        ("，还有他的名字"), must ask it alone too, or it asks no detail. Nor does one whose
        picks (``targets``) or the memories the rule takes for it (`_detail_rows`) give a
        name that another memory still shows (`_age_read`)."""
        detail = detail_request(statement)
        if detail is not None and detail.aspect == "age":
            if detail_request(words) != detail:
                return None
            read = {**{row.memory_id: row for row in self._detail_rows(scope, detail)},
                    **targets}
            return self._age_read(scope, detail, list(read), read, given,
                                  uncertain=uncertain, within=within)
        if detail is None or detail.thing is not None or detail.name is None:
            return detail
        return with_thing(detail, [row.statement for row in self._memories(scope)])

    def _detail_rows(self, scope: ScopeV1, detail: DetailRequest | None) -> list[_Candidate]:
        """The current memories showing the asked detail's value of the user's thing, which a
        request for it takes whatever the judge picked, to reword or take: a
        colour or breed of the thing (`detail_request_values`, `owned`), the place a statement says
        the user works at (`workplace_values`); none for any other request."""
        if detail is None or detail.aspect == "place":
            return []
        return [row for row in self._memories(scope)
                if (attribute(detail) and detail_request_values(row.statement, detail)
                    and owned(row.statement, detail))
                or (detail.aspect == "workplace" and workplace_values(row.statement))]

    def _age_read(
        self, scope: ScopeV1, detail: DetailRequest | None, namers: Sequence[str],
        targets: Mapping[str, _Candidate], given: Set[tuple[str, str]], *, uncertain: bool,
        within: Within | None,
    ) -> DetailRequest | None:
        """The detail a prepare reads ``detail`` as: a request for an age is read as any other
        forget (no detail) when a name ``namers`` give still shows in a memory outside the
        ``targets``, as a forget of that name would take it (`_name_holders`): "The user's son
        Max loves dinosaurs." beside "The user's 6-year-old son is named Max."."""
        if detail is None or detail.aspect != "age" or not namers:
            return detail
        names = self._forgotten_names(scope, given, self._names(scope, namers),
                                      uncertain=uncertain, within=within)
        cover = [span for row in targets.values() for span in row.quotes]
        if names and self._name_holders(scope, names, cover=cover,
                                        ties=self._tie_words(scope, namers),
                                        skip=set(targets), within=within):
            return None
        return detail

    def _prepare_quoted_choice(
        self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryForgetStatementPrepareRequestV1,
        memory_id: str, revision_id: str, *, retained: str, commands: Sequence[QuoteSpanV1] = (),
    ) -> MemoryForgetStatementPreparedV1:
        """Publish the selected quote edit under the same read and intent checks."""
        handled = self._handled_key(scope, request.client_session_id, request.statement)

        def refuse() -> MemoryForgetStatementPreparedV1:
            return MemoryForgetStatementPreparedV1(
                status=NOTHING_MATCHED, confirmation=None, expires_at=None,
                candidates=[], decision=None)

        def draft() -> _StatementDraft:
            edit = self._choice_edit(scope, request.statement, memory_id, revision_id)
            if not edit or edit[1] is not None:
                return _StatementDraft((), refuse)
            cut, _ = edit
            wording = cut.wordings[memory_id]
            if wording.statement != retained:
                return _StatementDraft((), refuse)
            spans, seed, approved = cut.spans, cut.seed, [wording]
            head = self._current_heads(scope)[memory_id]
            row = ForgetStatementCandidateV1(
                memory_id=memory_id, revision_id=revision_id, statement=head.statement,
                role=PART, target=False)

            if commands:
                spans = list(dict.fromkeys([*spans, *self._unwithheld(commands)]))
                lost, _ = self._owner.preview_plan(
                    scope, [], restating=spans, seed=seed, rewordings=approved, cascade=True)
                if any(mid != memory_id or gone for mid, gone in lost):
                    return _StatementDraft((), refuse)
            candidates = [row]
            shown = self._quote_texts(spans)

            def publish() -> MemoryForgetStatementPreparedV1 | StatementPlanReplay:
                seq, epoch = self._commit_seq(), self._epoch(scope)
                intent = self._owner.prepare_spans(
                    scope, grant, session_id=request.client_session_id, spans=spans,
                    seed=seed, enforces=self.source_before, rewordings=approved)
                expires, span_intent = intent.expires_at, intent.intent_key
                read = [ForgetStatementCandidateRefV1(
                    memory_id=r.memory_id, revision_id=r.revision_id) for r in candidates]
                binding = self._binding(
                    scope, grant, request.client_session_id, request.request_id, [], read,
                    epoch, expires, spans=spans, span_intent=span_intent)
                confirmation = MemoryForgetStatementRequestV1(
                    schema_version=1, user_id=request.user_id,
                    client_session_id=request.client_session_id, request_id=request.request_id,
                    targets=[], candidates=read, erase_epoch=epoch, expires_at=expires,
                    plan_binding=binding, spans=spans, span_intent=span_intent)
                kept = self._remember_kept(
                    scope, binding, expires, {memory_id}, [], write=False,
                    listed={r.memory_id for r in candidates} if retained else frozenset(),
                    words=ForgetPlanWordsV1(statement=self._writer.withheld_seal().seal_words(
                        scope.scope_id, str(binding), request.statement)) if retained else None,
                    rewordings=[ForgetRewordPlanV1(
                        memory_id=memory_id, base_digest=wording.base_digest,
                        statement=wording.statement, support=[list(g) for g in wording.support],
                        keywords=list(wording.keywords))])
                prepared = MemoryForgetStatementPreparedV1(
                    status="confirmation_required", confirmation=confirmation,
                    expires_at=expires, candidates=candidates, decision=None,
                    affected=[ForgetStatementAffectedV1(
                        memory_id=memory_id, effect="reworded", statement=wording.statement)],
                    spans=[ForgetStatementSpanV1(
                        evidence_id=q.evidence_id, byte_start=q.byte_start,
                        byte_end=q.byte_end, text=value, role=None, target=True)
                        for q, value in zip(spans, shown, strict=True)])
                accepted = self._publish_statement(
                    scope, request, prepared, kept, read_seq=seq, handled=handled,
                    facts=None, reservation=None)
                self._wording_cache[scope.scope_id, str(binding)] = tuple(approved)
                while len(self._wording_cache) > PHRASE_CACHE:
                    self._wording_cache.pop(next(iter(self._wording_cache)))
                return accepted

            return _StatementDraft(candidates, publish, needs_span_intent=True)

        with gate_for(self._writer).operation(scope.scope_id, [handled]):
            result = self._unraced(scope, draft, replay=None, request=request, reservation=None)
        assert isinstance(result, MemoryForgetStatementPreparedV1)
        return result

    def _corrected_code(
        self, scope: ScopeV1, statement: str, candidates: Sequence[_Candidate],
    ) -> tuple[_Candidate, QuoteSpanV1, PastSupport, ForgetRewordPlanV1] | None:
        """Bind an old code to the previous version of the very same user assertion.

        A correction can revise in place. No second head exists for the old value.
        Require the same subject in both user quotes, an explicit contrast in the
        correction and a single substitution in the otherwise identical statement.
        """
        plain = old_value(statement)
        if plain is None or not (label := _old_label(plain)):
            return None
        matches: list[tuple[_Candidate, QuoteSpanV1, PastSupport, ForgetRewordPlanV1]] = []
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for row in candidates:
                if row.other_only or len(row.quotes) != 1:
                    continue
                pair = self._correction_revisions(row, read)
                if pair is None:
                    continue
                old, head, _, _ = pair
                earlier, = old.quote_spans
                quote, = row.quotes
                previous = _read_user_quote(writer, read, earlier)
                text = _read_user_quote(writer, read, quote)
                if (not text or not previous or label not in previous or label not in text
                        or earlier.evidence_id == quote.evidence_id):
                    continue
                contrast = contrasted_values(head.statement, [text])
                if len(contrast) != 1 or not is_code("".join(contrast[0].split())):
                    continue
                gone, = contrast
                wording = reworded_statement(head.statement, names={}, values=[gone])
                if not wording or old.statement.count(gone) != 1:
                    continue
                kept = wording[0]
                old_forms = code_forms(gone, text)
                new_forms = code_forms(kept, text)
                if (len(old_forms) != 1 or len(new_forms) != 1 or not code_forms(gone, previous)
                        or old.statement.replace(gone, new_forms[0]) != kept):
                    continue
                placed = project_past_support(
                    text, quote, predecessor=PastValue("other", old_forms[0]),
                    successor=PastValue("other", new_forms[0]))
                if placed is None or label not in (
                        _read_user_quote(writer, read, placed.successor) or ""):
                    continue
                plan = ForgetRewordPlanV1(
                    memory_id=row.memory_id, base_digest=head.statement_digest, statement=kept,
                    support=[[placed.successor]], keywords=[
                        word for word in head.keywords if not code_forms(gone, word)])
                matches.append((row, earlier, placed, plan))
        return matches[0] if len(matches) == 1 else None

    def _source_wordings(
        self, scope: ScopeV1, detail: DetailRequest | None, candidates: Sequence[_Candidate],
        spans: list[QuoteSpanV1], judged: list[_Judged],
        retained: Sequence[tuple[PastSupport, QuoteSpanV1, ForgetRewordPlanV1]],
        *, effect_only: bool,
    ) -> tuple[list[QuoteSpanV1], list[_Judged], dict[str, ForgetRewordPlanV1]]:
        """Use precise cuts and independent source support from both target readers."""
        plans = {wording.memory_id: wording for _, _, wording in retained}
        if effect_only and (effects := self._effect_support(scope, detail, candidates, judged)):
            (source, cuts, wording), = effects
            spans, judged = _by_old_clauses(spans, judged, [source], cuts)
            spans = _with_names(spans, cuts)
            plans[wording.memory_id] = wording
        return spans, judged, plans

    def _old_tails(self, rows: Sequence[_Candidate]) -> list[str]:
        """The contrasts of the old values an old-value request took (`_old_values`) that say
        their value holds now: ", not 14 Oak Street" of "The user lives at 27 Pine Lane now,
        not 14 Oak Street." for "forget my old address". Such a memory tells the old value only
        in its contrast, which is what its rewording leaves out (`_reword_plans`,
        `contrasted_values`): the current value stays."""
        return [part for row in rows if self._now(row) for part in _contrast_parts(row.statement)]

    def _former_number(
        self, scope: ScopeV1, statement: str, current: _Candidate,
    ) -> _Candidate | None:
        """A unique, directly superseded number whose quote names the exact requested field."""
        field = _OLD_ASKED.sub("", statement).strip()
        code = _single_code(current.statement)
        if not field or code is None or not any(
                _single_code(text) == code for text in self._quote_texts(current.quotes)):
            return None
        past = self._replaced(scope, self._memories(scope))
        previous = self._predecessors(scope, current, past)
        if len(previous) != 1:
            return None
        old = previous[0]
        value = _single_code(old.statement)
        if value is None or value == code or len(value) < 4:
            return None
        if any(field in text and _single_code(text) == value
               for text in self._quote_texts(old.quotes)):
            return old
        return None

    def _held_into(self, scope: ScopeV1, targets: dict[str, _Candidate],
                   spans: Sequence[QuoteSpanV1], *, words: Sequence[str], allowed: Set[str],
                   bundled: Set[str], rewordings: Sequence[ForgetRewordV1],
                   ) -> list[_Candidate]:
        """Add to a prepare's ``targets`` what `_held_with` takes for its plan withholding
        ``spans``, and return what it added. What the plan's forgets take besides the targets
        counts as taken too ("The user's friend is named Bella." resting on a forgotten
        sentence, as ``ForgetOwner.preview_plan`` finds it); a target it rewords
        (``rewordings``) does not. Read only when the scope holds a fact an Add held apart."""
        reworded = {wording.memory_id for wording in rewordings}
        taken = [memory_id for memory_id in targets if memory_id not in reworded]
        if not taken:
            return []
        heads = self._current_heads(scope)
        people, _named = self._people(heads)
        held = self._held_apart(scope, people)
        if not held:
            return []
        lost: list[str] = []
        try:
            found, _withheld = self._owner.preview_plan(
                scope, taken, restating=spans, seed=None, bundled=bundled, words=words,
                cascade=True, allowed=allowed, requests=words, modifier=self._modifier(words),
                rewordings=rewordings) if taken else ([], ())
            lost = [memory_id for memory_id, covered in found if covered]
        except QuoteMemError as error:
            if error.code not in ("reference_missing", "binding_mismatch", "budget_exceeded"):
                raise
        added = [row for row in self._held_with(scope, [*taken, *lost], heads=heads, held=held)
                 if row.memory_id not in targets]
        targets.update((row.memory_id, row) for row in added)
        return added

    def _asked_digests(
        self, scope: ScopeV1, statement: str, targets: Mapping[str, _Candidate],
        bundled: Set[str], spans: Sequence[QuoteSpanV1],
        affected: Sequence[ForgetStatementAffectedV1], *, taken: Set[str],
        passed: Sequence[str] = (),
    ) -> tuple[frozenset[ContentBindingDigest], frozenset[ContentBindingDigest]]:
        """The keyed digests (``ASKED_VALUE_PURPOSE``) of the values the user's words name of
        what a plan takes (`forget_left.request_values`): of its targets' statements, its
        sentences and the memories it removes, and, for a request asking where the user
        lived, where or which, or for a former thing by its kind, of what they give as their
        own value (a statement whole, or its parts that give a value as replaced or ended),
        less what a memory the plan keeps (outside ``taken``) gives too and what a statement
        the person was shown and left (``passed``) shows: "Ada" when one of two is picked; and those
        (``FACT_NAME_PURPOSE``, ``FACT_VERB_PURPOSE``) of the names and the verb of a fact the
        words state of the user by its verb and names alone (`forget_left.fact_names`,
        `fact_verbs`, `bare_fact`). Its confirmation checks that no read shows one
        (`_left_named`); the record holds no word of them."""
        own = [row.statement for memory_id, row in targets.items() if memory_id not in bundled]
        bundles = [row.statement for memory_id, row in targets.items() if memory_id in bundled]
        sentences = [text for text in self._quote_texts(list(spans)) if text]
        removed = [row.statement for row in _forgotten_rows(affected) if row.statement]
        others = [row.statement for row in affected if row.effect != "forgotten" and row.statement]
        owned = [*(part for text in (*own, *removed) for part in (_old_parts(text) or [text])),
                 *(part for text in (*bundles, *sentences, *others) for part in _old_parts(text))]
        # The scope's memories are listed only for a request whose values they decide.
        current = self._memories(scope) if reads_kept(statement) else []
        took = [*own, *bundles, *removed, *sentences]
        values = request_values(
            statement, took, statements=owned,
            kept=[row.statement for row in current if row.memory_id not in taken],
            addresses=[row.statement for row in current])
        values = [value for value in values
                  if not any(_value_shown(value, text) for text in passed)]
        writer = self._writer
        bare = bare_fact(statement)
        return frozenset(writer.bind_content(ASKED_VALUE_PURPOSE, value_key(value))
                         for value in values), frozenset({
            *(writer.bind_content(FACT_NAME_PURPOSE, value_key(name))
              for name in (fact_names(statement, took) if bare else ())),
            *(writer.bind_content(FACT_VERB_PURPOSE, verb)
              for verb in (fact_verbs(statement) if bare else ()))})

    def _asked_shadow(self, statement: str, statements: Sequence[str],
                      ) -> frozenset[ContentBindingDigest]:
        """The keyed digests (``SHADOW_PURPOSE``) of the shadow names of the values the request
        asks of ``statements`` (the targets) that name another value too (`asked_sources`):
        the forget shadow keeps the value the user kept out (``ForgetOwner._shadow``)."""
        asked = {run for source in asked_sources(statement, statements)[1:]
                 for run in [source] if source not in statements}
        if not asked:
            return frozenset()
        names = {name for value in asked for name in shadow_terms(f"the name {value}").names}
        writer = self._writer
        return frozenset(writer.bind_content(SHADOW_PURPOSE, name) for name in names)

    def _bare_residue(
        self, scope: ScopeV1, current: Sequence[_Candidate], named: Set[str],
        gone: Sequence[str], spans: Sequence[QuoteSpanV1], requests: Sequence[str],
    ) -> list[_Candidate]:
        """The bare naming memories outside ``named`` (one naming its single non-user entity
        and anchoring nothing else) every quote of which lies in what the plan withholds
        (``spans``) or a memory of ``gone`` quotes: the cascade takes them as the forgotten
        fact's residue (`_leftovers`' second kind), unless another memory outside ``named`` is
        about the entity and its name is no part of what ``gone`` states or ``requests`` ask,
        or no forgotten statement shows it (`bare_name_stays`)."""
        cover: dict[str, list[tuple[int, int]]] = {}
        for span in (*spans, *(span for row in self._rows(scope, list(gone))
                               for span in row.quotes)):
            cover.setdefault(span.evidence_id, []).append((span.byte_start, span.byte_end))
        every = self._heads(scope, [row.memory_id for row in current])
        heads = {memory_id: snapshot for memory_id, snapshot in every.items()
                 if memory_id not in named}
        bare = {memory_id for memory_id, snapshot in heads.items() if naming_only(snapshot)}
        about = _told(snapshot for memory_id, snapshot in heads.items() if memory_id not in bare)
        names = {entry.name for snapshot in every.values()
                 for entry in given_naming(snapshot.naming)}
        facts: list[ForgottenFact] = [
            *((snapshot.statement, snapshot.entity_id, snapshot.about_entity_ids)
              for snapshot in self._heads(scope, list(gone)).values()),
            *self._tombstone_facts(scope)]
        tied = names_tied((snapshot.statement, snapshot.entity_id, snapshot.about_entity_ids)
                          for snapshot in every.values())
        return [row for row in current if row.memory_id in bare and row.quotes
                and not bare_name_stays(heads[row.memory_id], requests, names, facts, tied,
                                        told=heads[row.memory_id].entity_id in about) and all(
            _covered(span.byte_start, span.byte_end, cover.get(span.evidence_id, []))
            for span in row.quotes)]

    def _restating_survivors(
        self, scope: ScopeV1, current: Sequence[_Candidate], named: Set[str],
        held: Sequence[QuoteSpanV1], stones_of: Sequence[str], words: Sequence[str],
    ) -> list[_Candidate]:
        """The memories outside ``named`` the confirmation's cascade may take as still
        restating what is forgotten (`_leftovers`' third kind: a memory privacy compensation
        requotes whose statement still restates a forgotten statement), for the prepare to name: a
        current memory privacy compensation may requote (a quote of it meets ``held``, what the plan
        withholds and the quotes of the memories forgotten beside it, or it carries a keyword
        the forget drops, ``forgotten_keywords``) whose statement restates a tombstoned
        statement (one of ``stones_of``'s, or the user's ``words``). A quote the plan leaves
        readable loses no byte, so its memory is not requoted and stays as it is ("Tom is the
        user's younger brother." on "My younger brother Tom" beside a forgotten "goes to
        college in Boston"; "The user's son is named Leo." on "My son Leo" beside a forgotten
        "at Willowbrook Primary")."""
        forgotten = list(dict.fromkeys([
            *(row.statement for row in self._rows(scope, list(stones_of))), *words]))
        stones = [(statement, terms) for statement in forgotten
                  if len(terms := content_terms(statement)) >= CHAT_SCAN_SHARED]
        return [row for row in current
                if row.memory_id not in named
                and (any(span.evidence_id == other.evidence_id
                         and span.byte_start < other.byte_end
                         and other.byte_start < span.byte_end
                         for span in row.quotes for other in held)
                     or forgotten_keywords(row.statement, row.keywords, forgotten,
                                           self._quote_texts(row.quotes)))
                and any(_restates(row.statement, [terms]) and support_words(
                    row.statement) & _said(statement, row.statement,
                                           modifier=self._modifier(words))
                        and not names_apart(statement, row.statement)
                        and not (names_another(statement, row.statement) and not all(
                            text.isascii() for text in self._quote_texts(row.quotes)))
                        for statement, terms in stones)]

    def _change_shadow(
        self, statement: str, targets: Mapping[str, _Candidate], candidates: Sequence[_Candidate],
        reading: ReadRequest | None, reservation: _RequestReservation | None, *, uncertain: bool,
    ) -> frozenset[ContentBindingDigest]:
        """A tagged replacement supplies its reading and authenticated turn binding."""
        if (not uncertain and reservation and reservation.from_add and reservation.turn
                and reading and _named_change(reading) and (told := reading.replacement)
                and told.source == reading.sentence.source
                and reading.asked[0].byte_end <= told.byte_start):
            if bound := self._distinct_head(
                    statement, targets, candidates, reservation.turn.binding,
                    told.byte_start, told.byte_end):
                return bound
        return self._asked_shadow(statement, [row.statement for row in targets.values()])

    def _bound_changes(
        self, scope: ScopeV1, statement: str, reading: ReadRequest, turn: ForgetTurnCoordinate,
        pick: ForgetPickV1, candidates: Sequence[_Candidate], targets: Mapping[str, _Candidate],
    ) -> tuple[list[_Candidate], _Candidate | None]:
        """The new values stated apart from the request, and an exact former name if found."""
        if reading.refers_back:
            return [], None
        replacement = reading.replacement
        if (reading.kind == VALUE and replacement is not None
                and replacement.source == reading.sentence.source
                and replacement.byte_start == reading.sentence.byte_start
                and replacement.byte_end <= reading.asked[0].byte_start):
            # A judge can call a new number the same fact as the old one.
            # The bound quote is stronger evidence here. Require a single
            # whole number on each side, even if one ends with the other.
            old = _single_code(statement)
            if not old or len(old) < 4:
                return [], None

            def whole(code: str) -> str:
                return code.replace(" ", "").replace("-", "").casefold()

            kept = self._bound_replacements(
                targets.values(), turn.binding, replacement.byte_start,
                replacement.byte_end, content_terms(statement))
            return [row for row in targets.values() if row.memory_id in kept
                    and (new := _single_code(row.statement)) is not None
                    and len(whole(new)) >= 4 and whole(old) != whole(new)
                    and all(_single_code(text) == new
                            for text in self._quote_texts(row.quotes))], None
        if reading.kind not in ("entity", "names"):
            return [], None
        unrelated = {item.key for item in pick.stages[0].decisions
                     if item.decided == UNRELATED and not item.fallback}
        rows = [row for i, row in enumerate(candidates) if f"role:{i}" in unrelated]
        # Capture can move the requested name into the past before the pick
        # sees it. Follow the bound replacement's update in either sentence form.
        for row in rows:
            previous = self._renamed_from(scope, statement, reading, turn, row)
            if previous is not None and targets.keys() <= {row.memory_id, previous.memory_id}:
                return [row], previous
        if replacement is None:
            return [], None
        code = _single_code(statement)
        if (not code or len(code) < 4 or replacement.source != reading.sentence.source
                or not any(code_forms(statement, row.statement) for row in targets.values())):
            return [], None
        # A replayed reading supplies byte ranges. Only the user's bound
        # quotes can prove that the stored code is the distinct replacement.
        distinct = [row for row in rows if row.memory_id in targets and _single_code(row.statement)
                    and not code_forms(statement, row.statement, ending=True)]
        kept = self._bound_replacements(
            distinct, turn.binding, replacement.byte_start, replacement.byte_end,
            content_terms(statement))
        return [row for row in distinct if row.memory_id in kept and all(
            _single_code(text) and code_forms(row.statement, text)
            and not code_forms(statement, text, ending=True)
            for text in self._quote_texts(row.quotes))], None

    def _renamed_from(
        self, scope: ScopeV1, statement: str, reading: ReadRequest,
        turn: ForgetTurnCoordinate, row: _Candidate,
    ) -> _Candidate | None:
        """An exact former name of the entity renamed by this authenticated Add."""
        if not row.quotes or shows(row.statement, statement):
            return None
        replacement = reading.replacement
        if replacement is None:
            # A separate sentence lies outside the parsed request.
            start, end = reading.sentence.byte_end, max(q.byte_end for q in row.quotes)
        elif replacement.source == reading.sentence.source:
            start, end = replacement.byte_start, replacement.byte_end
        else:
            return None
        if not self._bound_replacements([row], turn.binding, start, end, frozenset()):
            return None
        past = self._witnesses(scope, later=[row.memory_id])
        if len(past) != 1:
            return None
        previous, = past
        heads = self._heads(scope, [previous, row.memory_id])
        if previous not in heads or row.memory_id not in heads:
            return None
        before = {(entry.entity_id, entry.name) for entry in given_naming(heads[previous].naming)}
        for entry in given_naming(heads[row.memory_id].naming):
            if ((entry.entity_id, statement) in before and entry.name != statement
                    and entry.entity_id != USER and self._kind(entry.entity_id) != "person"
                    and not any(_head_naming(head) for head in heads.values())
                    and all(shows(text, entry.name) and not shows(text, statement)
                            for text in self._quote_texts(row.quotes))):
                return next(iter(self._rows(scope, [previous])), None)
        return None

    def _forget_spans(
        self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
        spans: Sequence[QuoteSpanV1], *, statement: str | None = None,
        intent: str | None = None, seed: ForgetSeedV1 | None = None,
        enforces: int | None = None, rewordings: Sequence[ForgetRewordV1] = (),
        naming: ForgetSeedV1 | None = None,
    ) -> ForgetStatementOutcomeV1:
        """Forget sentences no forgotten memory withheld: through ``intent``,
        else through one prepared now under ``seed``, else seeded with ``statement`` (else
        the first sentence) and the first sentence's Evidence vector; ``enforces`` and
        ``rewordings`` as `_forget`'s. ``naming`` is the name the request
        asked, for one prepared now (``ForgetIntentV1.naming``)."""
        try:
            if intent is None:
                seed = seed or self._seed(scope, statement or "", spans, None)
                intent = self._owner.prepare_spans(
                    scope, grant, session_id=session_id, spans=spans, seed=seed,
                    enforces=enforces, rewordings=rewordings,
                    requests=_REQUESTS.get(), naming=naming).intent_key
            done = self._owner.forget_spans(scope, grant, session_id=session_id, intent=intent)
        except QuoteMemError as error:
            if error.code not in (
                    "operation_conflict", "scope_denied", "reference_missing", *REFUSALS):
                raise
            return ForgetStatementOutcomeV1(memory_id=None, outcome="changed")
        _note_ran(done, enforces)
        outcome = ForgetStatementOutcomeV1(
            memory_id=None, withheld_spans=len(spans), outcome=VERIFIED,
            controller_run_id=done.controller_run_id, receipt_ref=ArtifactId(done.receipt_ref),
            receipt=done.receipt)
        facts = forget_hooks.running()
        if forget_hooks.verdict_wanted("statement_spans") and not verdict(VerdictInput(
                "statement_spans", None if facts is None else facts.route, scope.scope_id,
                None if facts is None else facts.plan_ref, (), facts,
                store=WriterStore(self._writer, self._clock)), True).clear:
            # A hook found something of them left: the forget is not complete.
            return outcome.model_copy(update={"outcome": "left_readable"})
        return outcome

    def _asked_namers(self, scope: ScopeV1, statement: str, naming: Sequence[_Candidate], *,
                      found: int) -> list[_Candidate]:
        """The past memories ``naming`` the asked value; when there are none and the plan
        ``found`` nothing else (no target, sentence or nomination), the readable memories,
        current or past, that show a name, code or e-mail address a request's asked part
        names (`_request_names`), when one of them names it as not, or no longer, the case
        (`_named_ended`: "The user's dad is no longer with Halvorsen Shipping." for "forget
        Halvorsen Shipping"), at most ``MAX_FORGET_CANDIDATES``: the forget judge's
        nominations (``_confirmed``). None is taken by rule."""
        if naming or found:
            return list(naming)
        rows = self._memories(scope, past=True)
        values = _request_names(statement, [row.statement for row in rows])
        shown = [row for row in rows
                 if any(_value_shown(value, row.statement) for value in values)]
        if not any(_named_ended(row.statement, values) for row in shown):
            return []
        return shown[:MAX_FORGET_CANDIDATES]


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import (
    _CHANGED_TO,
    _OLD_ASKED,
    _PARTS,
    _REQUESTS,
    CASCADE_ROUNDS,
    CHAT_SCAN_SHARED,
    CHAT_SEARCH_TOP_K,
    PHRASE_CACHE,
    PREPARE_ATTEMPTS,
    StatementPlanReplay,
    Within,
    _active_evidence,
    _AskedPerson,
    _bare_bearer,
    _by_old_clauses,
    _Candidate,
    _contrast_parts,
    _contrasts,
    _correction_targets,
    _covered,
    _dependent_identities,
    _head_naming,
    _held_parts,
    _in_context,
    _Judged,
    _keep_wordings,
    _key,
    _listed_request,
    _named_change,
    _names_forgotten,
    _naming_clauses,
    _note_ran,
    _old_label,
    _old_parts,
    _overlaps,
    _part_context,
    _part_scope,
    _people_asked,
    _Phrase,
    _Picked,
    _read_once,
    _read_user_quote,
    _request_names,
    _RequestReservation,
    _restates,
    _rounds,
    _said,
    _single_code,
    _spared,
    _stem,
    _tells_scope,
    _together,
    _told,
    _unrelated_heads,
    _value_shown,
    _with_names,
    _within,
    classifications,
    not_the_fact,
    sentence_classifications,
    the_fact_itself,
    topic_pages,
    topic_rows,
)

_TELLING: frozenset[Role] = frozenset[Role]({*_PARTS, IDENTITY})
"""The roles of a candidate that names or states what the request is about: the memories a
rewording uses to identify the forgotten values."""


def _judged_span(row: ForgetStatementSpanV1) -> QuoteSpanV1:
    return QuoteSpanV1(evidence_id=row.evidence_id, byte_start=row.byte_start,
                       byte_end=row.byte_end)


def _residual_detail(detail: DetailRequest | None) -> bool:
    """Whether a prepare reads what else still tells what it forgets (`_residuals`): any
    request but one for a detail other than an age, whose forms alone the forget reads; an age
    other words may tell ("her third birthday party")."""
    return detail is None or detail.aspect == "age"


def _not_requested() -> MemoryForgetStatementPreparedV1:
    """An unkeyed statement can quote a conversation without asking for deletion."""
    return MemoryForgetStatementPreparedV1(
        status=NOTHING_MATCHED, confirmation=None, expires_at=None, candidates=[], decision=None,
        message="This does not ask me to forget anything. Nothing was deleted.")


def _named_ended(text: str, values: Sequence[str]) -> bool:
    """Whether a text names one of ``values`` as not, or no longer, the case, in whoever's
    clause (`_contrasts`, `_ended_parts`): "The user's dad is no longer with Halvorsen
    Shipping." names "Halvorsen Shipping" so."""
    parts = [*_contrasts(text), *(text[low:high] for low, high, *_ in _ended_parts(text))]
    return any(_value_shown(value, part) for value in values for part in parts)


def _forgotten_rows(affected: Sequence[ForgetStatementAffectedV1],
                    ) -> Iterator[ForgetStatementAffectedV1]:
    """Yield the plan entries removed in full, in the order the plan gives them."""
    return (row for row in affected if row.effect == "forgotten")


def _older_statements(affected: Sequence[ForgetStatementAffectedV1],
                      current: Set[str]) -> list[str]:
    """The statements of the past memories a plan forgets (``affected`` as ``forgotten``, none
    of ``current``): the older values a later memory replaced."""
    return [entry.statement for entry in _forgotten_rows(affected)
            if entry.memory_id not in current and entry.statement]


def _statement_target(statement: str, reading: ReadRequest | None) -> tuple[str, bool, bool]:
    """Project the words, names flag and whole scope into the statement planner."""
    if reading is not None:
        return statement, reading.kind == "names", reading.whole
    asked = asked_part(statement)
    return asked, asks_name(asked), forget_hooks.asks_whole(asked)


def _handled_read_after(entry: ForgetHandledEntryV1 | None) -> int | None:
    """Use the latest read across both routes once either route forgot something."""
    if entry is None or "forgotten" not in (entry.statement, entry.in_chat):
        return None
    statement_seq, chat_seq = entry.statement_seq, entry.chat_seq
    if statement_seq is None:
        return chat_seq
    if chat_seq is None:
        return statement_seq
    return max(statement_seq, chat_seq)


@dataclass(frozen=True, slots=True)
class _Proposed:
    """What a prepare suggests to the forget core, and what its answer reports beside it."""

    rows: tuple[str, ...]
    """Every memory a finder named, in order; naming one takes nothing."""
    same_fact: tuple[str, ...]
    """Those at least one reading linked to the request, or a rule picked."""
    statement: str = field(repr=False)
    handled: str | None
    read_seq: int
    erase_epoch: int
    calls: int
    decision: ForgetStatementDecisionV1 | None
    wordings: tuple[ForgetRewordV1, ...] = ()
    sentences: tuple[QuoteSpanV1, ...] = ()
    """The sentences its picks called the asked fact."""
    words: tuple[QuoteSpanV1, ...] = ()
    """The names, values and clauses it found by place in other sentences."""
    review: tuple[QuoteSpanV1, ...] = ()
    naming: bool = False
    whole: bool = False
    phrase: _Phrase | None = None
    query: str = field(default="", repr=False)
    after: int | None = None
    embedded: int = 0
    earlier: ForgetStatementEarlierV1 | None = None
    read: tuple[ForgetStatementCandidateV1, ...] = ()
    judged: tuple[ForgetStatementSpanV1, ...] = ()
    asked: frozenset[ContentBindingDigest] = frozenset()
    people: tuple[str, ...] = ()
    """The people the asked name may mean; with several nothing else is suggested."""
    offered: tuple[str, ...] = ()
    """The memories told in the period the request names; nothing else is suggested."""
    bound_people: frozenset[str] = frozenset()
    held_due: frozenset[str] = frozenset()
    """Whom the request named, and what went with them: the confirmation reads both back."""
    nickname: bool = False
    cut: bool = False
    """More places tell it than one plan holds: the confirmation says incomplete."""
    unseen: tuple[QuoteSpanV1, ...] = ()
    """Sentences no reader saw, and where the memories no reader saw are told."""
    classifications: tuple[Classification, ...] = ()
    doubted: frozenset[str] = frozenset()
    """Memories the pick read and did not call the asked fact itself."""
    itself: frozenset[str] = frozenset()
    """Memories it called the asked fact, and no vote a part of it."""


def _refers(request: MemoryForgetStatementPrepareRequestV1, reading: ReadRequest | None,
            statement: str) -> str:
    """What a request that points back was read to mean; "" for one that says it itself."""
    said = request.statement if reading is None else reading.sentence.text
    return statement if points_back(said) and not token_contained(statement, said) else ""


def _kept_apart(reading: ReadRequest) -> bool:
    """Whether the message limits the request outside its asked words (``limits_apart``)."""
    places, limits = ([(quote.byte_start, quote.byte_end) for quote in quotes
                       if quote.source == reading.sentence.source]
                      for quotes in (reading.asked, reading.scope))
    return bool(limits_apart(places, limits))


def _all_named(pick: ForgetPickV1 | None, page: Sequence[_Candidate]) -> bool:
    """Whether the page was full and one vote at least named each memory of it."""
    return (pick is not None and len(page) >= MAX_FORGET_CANDIDATES
            and len(named_by_one(pick)) == len(page))


def _past_the_pages(
    pages: Sequence[tuple[ForgetPickV1, Sequence[_Candidate]]], first: Sequence[_Candidate],
    current: Sequence[_Candidate],
) -> list[QuoteSpanV1]:
    """Where the memories past the last page of the pick are told, when that page, the nearest
    first, still named one: the next may tell it too. A page that names none ends the topic."""
    if not pages or not named_by_one(pages[-1][0]):
        return []
    seen = {row.memory_id for rows in (first, *(page for _, page in pages)) for row in rows}
    return [quote for row in current if row.memory_id not in seen for quote in row.quotes[:1]]


def _linked(pick: ForgetPickV1 | None, rows: Sequence[_Candidate]) -> list[str]:
    """The memories at least one reading of the pick called the fact or a part of it. The
    pick finds; whether a row goes is for the votes over what would happen to it."""
    if pick is None:
        return []
    told = {decision.key: {role for role, count in decision.votes if count}
            for stage in pick.stages for decision in stage.decisions}
    return [row.memory_id for index, row in enumerate(rows)
            if pick.roles[index] in _PARTS or index in pick.also
            or told.get(f"role:{index}", set[str]()) & _PARTS]


@dataclass(frozen=True, slots=True)
class _StatementDraft:
    """Candidates to recheck and the work to do once their read is accepted."""

    candidates: Sequence[ForgetStatementCandidateV1 | _Candidate]
    publish: Callable[[], MemoryForgetStatementPreparedV1 | StatementPlanReplay]
    needs_span_intent: bool = False


@dataclass(frozen=True, slots=True)
class _RewordingParts:
    """Quote parts each rewording leaves out, grouped by how the memory was found, and what
    hides a memory about someone else too that no rewording stands for (``hidden``)."""

    bundled: dict[str, list[QuoteSpanV1]]
    forms: dict[str, list[QuoteSpanV1]]
    hidden: dict[str, list[QuoteSpanV1]]

    def withheld_spans(
        self, spans: Sequence[QuoteSpanV1], wordings: dict[str, ForgetRewordV1],
        targets: dict[str, _Candidate], candidates: Sequence[_Candidate], *,
        bundled: set[int], bundle_ids: set[str],
    ) -> list[QuoteSpanV1]:
        for memory_id, parts in self.bundled.items():
            if memory_id not in wordings:
                continue
            merged = list({_key(span): span for span in (*spans, *parts)}.values())
            if len(merged) > MAX_RESTATING_SPANS:
                # Keep the whole target if its left-out parts cannot all be withheld.
                del wordings[memory_id]
                continue
            del targets[memory_id]
            bundled -= {index for index, row in enumerate(candidates)
                        if row.memory_id == memory_id}
            bundle_ids.discard(memory_id)
            spans = merged
        # One about someone else too is never taken for the one asked: without a rewording,
        # the name's own bytes go, and it stays stored, unreadable.
        for memory_id, parts in self.hidden.items():
            if memory_id in wordings or targets.pop(memory_id, None) is None:
                continue
            bundled -= {index for index, row in enumerate(candidates)
                        if row.memory_id == memory_id}
            bundle_ids.discard(memory_id)
            spans = [*parts, *spans]
        # Every form of what a reworded memory leaves out goes from its own quotes too,
        # another script's in parentheses as well ("罗晓东（Luo Xiaodong）").
        return list({_key(span): span for span in (*spans, *(
            span for memory_id in wordings if memory_id not in self.bundled
            for span in self.forms.get(memory_id, ())))}.values())[:MAX_RESTATING_SPANS]

    def unheld_targets(self, spans: Sequence[QuoteSpanV1],
                       wordings: Mapping[str, ForgetRewordV1]) -> list[str]:
        held_keys = {_key(span) for span in spans}
        return [memory_id for memory_id, parts in self.bundled.items()
                if memory_id in wordings
                and any(_key(part) not in held_keys for part in parts)]


def _decision(pick: ForgetPickV1, statement: str) -> ForgetStatementDecisionV1:
    """The pick's votes, with the prompt its classify votes of ``statement`` sent."""
    _, version, digest = forget_prompt("classify", statement)
    return ForgetStatementDecisionV1(
        prompt_version=cast(PickPromptVersion, version),
        prompt_digest=digest, method=pick.method, calls=pick.calls,
        answered=sum(stage.answered for stage in pick.stages), fallbacks=pick.fallbacks,
        votes=[ForgetStatementVoteV1(
            stage=stage.stage, key=decision.key, votes=dict(decision.votes),
            decided=decision.decided, fallback=decision.fallback,
        ) for stage in pick.stages for decision in stage.decisions],
    )
