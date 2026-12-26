"""One sealed selection, durable cursor and independent by-ID verdicts.

The public confirmation cannot be split into individual permissions. The Writer checks
the entire order and every head before accepting it. Each step uses the same by-ID
controller and sweep as a single selection. The saved intent lets a retry join that
controller, even after a crash between its commit and the cursor write.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import ExitStack
from functools import cache, partial
from itertools import starmap
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, ConfigDict

from quotemem.api.memory_forget import MemoryForgetPrepareRequestV1, MemoryForgetRequestV1
from quotemem.api.memory_many import (
    DirectEffect,
    ManyAffectedV1,
    ManyOutcomeV1,
    MemoryManyConfirmV1,
    MemoryManyPreparedV1,
    MemoryManyPrepareV1,
    MemoryManyResponseV1,
    OfferedEditV1,
    RevisionChanged,
    SelectedMemoryV1,
    SelectedSpanV1,
)
from quotemem.core import privacy_epoch
from quotemem.core.controls import SELECTED_IDS, ForgetSeriesV1
from quotemem.core.entities import USER, MemorySnapshotV2, QuoteSpanV1, given_naming
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget import ForgetRemainV1, TopicSearchV1
from quotemem.core.forget_consent import ItemRef
from quotemem.core.forget_outcome import INCOMPLETE, VERIFIED, Finding
from quotemem.core.forget_receipts import StayV1
from quotemem.core.forget_state import INTENT_TTL_MS, ForgetIntentV1
from quotemem.core.forgotten_names import written_form
from quotemem.core.identity import ContentBindingDigest, integrity_digest, new_ulid
from quotemem.core.query import ScopeV1
from quotemem.forget.account import FORGOTTEN, PARTLY, Account
from quotemem.forget.request_record import Unread
from quotemem.forget_kernel.surfaces import one_reading
from quotemem.providers.auth import PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.forget_evidence import _active_original, readable_pieces
from quotemem.service.forget_outcome import (
    NOT_CHECKED,
    Before,
    answer_remains,
    from_selection,
    places,
    references,
    refused_outcome,
    told_remains,
)
from quotemem.service.forget_parts import applying_parts
from quotemem.service.forget_preview import ShownRow, within_sources
from quotemem.service.forget_sequence import armed_run
from quotemem.store.consent import PlanExceeds
from quotemem.store.entity_ops import requoted_from
from quotemem.store.erasure_gate import Withheld, gate_for
from quotemem.store.forget_run import ForgetOutcome

if TYPE_CHECKING:
    from quotemem.service.forget import ForgetService
    from quotemem.service.forget_kept import ClauseReadings


def _grounded_name(
    head: MemorySnapshotV2, subject: str, quotes: list[str],
    witnesses: dict[str, list[tuple[QuoteSpanV1, str]]],
) -> str | None:
    """One spelling, tied to one person in both the statement and its source."""
    if {head.entity_id, *head.about_entity_ids} - {USER} != {subject} or len(quotes) != 1:
        return None
    names = {(entry.entity_id, entry.name) for entry in given_naming(head.naming)}
    # A separate naming row can supply the tie on the very same bytes.
    if not names and len(head.quote_spans) == 1:
        quote, = head.quote_spans
        names = {(subject, name) for span, name in witnesses.get(subject, ())
                 if span.evidence_id == quote.evidence_id and quote.byte_start <= span.byte_start
                 and span.byte_end <= quote.byte_end}
    if len(names) != 1:
        return None
    entity, name = names.pop()
    if (entity != subject or len(written_form(name, head.statement)) != 1
            or len(written_form(name, quotes[0])) != 1):
        return None
    return name


class _Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    request: MemoryForgetRequestV1
    before: Before
    restating: list[QuoteSpanV1]
    applied: ForgetOutcome | None = None
    cover: tuple[QuoteSpanV1, ...] = ()
    tells: tuple[ItemRef, ...] = ()
    """The memories the preview found still telling this member's fact."""
    unseen: tuple[QuoteSpanV1, ...] = ()
    """The sentences the preview left open about it."""
    search: TopicSearchV1 | None = None
    """How far its readers got among the others."""
    shared: set[str] = set()
    losses: set[str] = set()
    kept: tuple[forget_hooks.SpanRef, ...] = ()
    findings: tuple[forget_hooks.RemainRef, ...] = ()
    refused: list[ForgetRemainV1] | None = None


class _Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    confirmation: MemoryManyConfirmV1
    epoch: int
    steps: list[_Step]
    request: str
    """The record of the rows and source bytes the preview showed (``forget_preview``)."""
    intent: str | None = None


_LEFT_ALONE: Final = frozenset({"consent_exceeded", "consent_refused", "operation_conflict"})
"""Refusals of one member that another try would meet again: the admission's, before its first
write, and that of a forget that ended on its way."""


def _references(rows: Iterable[ForgetRemainV1]) -> tuple[forget_hooks.RemainRef, ...]:
    """What an answer names, as the checks name it."""
    return tuple(forget_hooks.RemainRef(row.surface, row.row_ref, row.kind, row.count, row.part_id)
                 for row in rows)


def _key(scope: ScopeV1, confirmation: MemoryManyConfirmV1) -> str:
    return f"forget_series:{scope.scope_id}:{SELECTED_IDS}{confirmation.selection}"


class GroupedForget:
    """Own the direct form of this service's series control."""

    def __init__(self, service: ForgetService) -> None:
        self.service = service
        self.writer = service._writer
        self.series = service.series
        self.store = self.series.store

    @staticmethod
    def owns(key: str) -> bool:
        return key.rsplit(":", 1)[1].startswith(SELECTED_IDS)

    def _check(self, scope: ScopeV1, request: MemoryManyPrepareV1) -> None:
        entries = request.memory_ids
        rows = self.writer.get_rows("item", [e.memory_id for e in entries])
        changed = [e.memory_id for e, row in zip(entries, rows, strict=True)
                   if row is None or row["scope_id"] != scope.scope_id
                   or row["scope_kind"] != scope.scope_kind
                   or row["current_revision_id"] != e.expected_revision_id]
        if changed:
            raise RevisionChanged(changed)
        if gate_for(self.writer).withheld(scope.scope_id):
            raise QuoteMemError("erasure_in_progress", "A forget is already in progress")

    def prepare(self, request: MemoryManyPrepareV1) -> MemoryManyPreparedV1:
        from quotemem.service.forget_statement import selection_messages

        service = self.service
        scope, grant = service._scope(request.user_id)
        marks = service._owner.wait_unheld(scope), service._epoch(scope)
        with self.store.locked():
            self._check(scope, request)
        try:
            with privacy_epoch.operation(), selection_messages(
                    self.writer, scope, len(request.memory_ids)):
                return self._prepare(scope, grant, request, marks)
        except QuoteMemError:
            with self.store.locked():
                self._check(scope, request)
            raise

    def other_people(self, scope: ScopeV1, key: str) -> tuple[tuple[str, str], ...]:
        """The people introduced with a chosen memory who are somebody else than its own.

        Comparing bare statements loses the subject of an identical naming. The result keeps
        each one apart at the revision it was read.
        """
        statements = self.service._statement_forget()
        head = statements._heads(scope, [key]).get(key)
        if (head is None or len(head.quote_spans) != 1
                or not ({head.entity_id, *head.about_entity_ids} - {USER})):
            return ()
        source = head.quote_spans[0].evidence_id
        displayed: dict[str, tuple[str, str]] = {}
        with self.writer.write_scope():
            for mid, row in statements._current_heads(scope).items():
                if len(row.quote_spans) != 1 or row.quote_spans[0].evidence_id != source:
                    continue
                people = {row.entity_id, *row.about_entity_ids} - {USER}
                if len(people) != 1:
                    continue
                subject, = people
                item = self.writer.get_row("item", mid)
                if subject and item and statements._person(subject):
                    displayed[mid] = (item["current_revision_id"], subject)
        return self._separate(scope, displayed, {key}).get(key, ())

    def _separate(
        self, scope: ScopeV1, displayed: dict[str, tuple[str, str]], selected: set[str],
    ) -> dict[str, tuple[tuple[str, str], ...]]:
        others = displayed.keys() - selected
        if not others or not selected <= displayed.keys():
            return {}
        statements = self.service._statement_forget()
        with self.writer.write_scope():
            heads = statements._heads(scope, list(displayed))
            if not selected <= heads.keys():
                return {}
            support = Withheld(spans=tuple(
                span for mid in selected for span in heads[mid].quote_spans))
            names: dict[str, str] = {}
            witnesses: dict[str, list[tuple[QuoteSpanV1, str]]] = {}
            unnamed: dict[str, list[str]] = {}
            for mid, head in heads.items():
                revision, subject = displayed[mid]
                item = self.writer.get_row("item", mid)
                if item is None or item["current_revision_id"] != revision:
                    continue
                if mid in others and support.touches(mid, head.quote_spans):
                    continue
                if len(head.quote_spans) != 1:
                    continue
                quotes = statements._quote_texts(head.quote_spans)
                if name := _grounded_name(head, subject, quotes, {}):
                    names[mid] = name
                    witnesses.setdefault(subject, []).append((head.quote_spans[0], name))
                else:
                    unnamed[mid] = quotes
            for mid, quotes in unnamed.items():
                if name := _grounded_name(heads[mid], displayed[mid][1], quotes, witnesses):
                    names[mid] = name
        return {
            mid: tuple((key, displayed[key][0]) for key in sorted(others)
                       if displayed[key][1] != displayed[mid][1] and names.get(key) == names[mid])
            for mid in selected if mid in names
        }

    def _prepare(self, scope: ScopeV1, grant: PrincipalGrant, request: MemoryManyPrepareV1,
                 marks: tuple[int, int]) -> MemoryManyPreparedV1:
        service = self.service
        statements = service._statement_forget()
        heads = {row.memory_id: row for row in statements._memories(scope, past=True)}
        selected: list[SelectedMemoryV1] = []
        steps: list[_Step] = []
        edits: list[OfferedEditV1] = []
        expiries: list[int] = []
        stays: list[StayV1] = []
        ids = [entry.memory_id for entry in request.memory_ids]
        reserved = set(ids)
        # One reading of the store answers for every member.
        readings: ClauseReadings = {}
        shares = cache(partial(service._shares, scope, request.reword, ids))
        for entry in request.memory_ids:
            head = heads.get(entry.memory_id)
            if head is None:
                raise QuoteMemError("scope_denied", "A selected memory is unreadable")
            selected.append(SelectedMemoryV1(memory_id=head.memory_id,
                                              revision_id=head.revision_id,
                                              statement=head.statement))
            single = MemoryForgetPrepareRequestV1(
                schema_version=1, user_id=request.user_id, request_id=request.request_id,
                client_session_id=request.client_session_id, memory_id=entry.memory_id,
                expected_revision_id=entry.expected_revision_id, reword=request.reword)
            unresolved: list[QuoteSpanV1] = []
            searches: list[TopicSearchV1 | None] = []
            prepared, restating, tells = service._draft_memory(
                scope, grant, single, selection=reserved, shares=shares,
                unresolved=unresolved, stays=stays, searches=searches, readings=readings)
            reserved.update(edit.memory_id for edit in prepared.edits)
            edits.extend(prepared.edits)
            expiries.append(prepared.expires_at)
            target = prepared.confirmation
            with self.store.locked():
                before = from_selection(self.writer, scope, target.intent_key, (head.memory_id,),
                                        clock=service._now, by_id=True)
            # Exactly the chosen memories go. Another one that repeats the fact, or that
            # replaced it, stays, and the answer names it.
            steps.append(_Step(
                request=target, before=before, restating=list(restating), tells=tells,
                unseen=tuple(unresolved), search=TopicSearchV1.told(searches)))
        for step in steps:
            step.tells = tuple(row for row in step.tells if row.memory_id not in request.reword)
        fixed = {row.memory_id for step in steps for row in step.tells} - reserved
        chosen = [row for row in edits if row.memory_id in request.reword]
        if sorted(row.memory_id for row in chosen) != sorted(request.reword):
            raise QuoteMemError("operation_conflict", "Prepare the rewording again")
        # A surviving support group for one cut can itself go with another.
        # Compute the combined cut with every selected head absent as a keeper.
        repeats = [span for step in steps for span in step.restating]
        by_item: dict[str, tuple[QuoteSpanV1, ...]] = {}
        settled = service._selection_cuts(
            scope, request.reword, repeats, ids, by_item, readings=readings)
        cuts = settled.withheld
        stays = [*settled.stays, *stays]
        kept = [stay.span for stay in stays]
        for step in steps:
            mid = step.request.memory_id
            step.restating = list(within_sources(step.restating, cuts))
            step.unseen = service._left_open(
                scope, mid, step.unseen, (*by_item.get(mid, ()), *step.restating, *kept),
                (*cuts, *kept), settled.unread)
        confirmation = MemoryManyConfirmV1(
            schema_version=1, user_id=request.user_id, request_id=request.request_id,
            client_session_id=request.client_session_id, memory_ids=request.memory_ids,
            selection=new_ulid(), spans=list(dict.fromkeys(cuts)), reword=request.reword)
        key = _key(scope, confirmation)
        record = ForgetSeriesV1(
            principal=integrity_digest(grant.principal_id), total=len(ids),
            digest=integrity_digest(confirmation.model_dump(mode="json")), expires=min(expiries))
        with self.store.locked():
            self._check(scope, request)
            if service._marks(scope) != marks or service._now() >= record.expires:
                raise QuoteMemError("operation_conflict", "Prepare the selection again")
            preview = self._preview(scope, confirmation.spans)
            shown = [ShownRow(
                mid, heads[mid].revision_id, heads[mid].statement,
                sources=by_item.get(mid, ()))
                for mid in ids]
            shown += starmap(ShownRow, service._owner.refuted(scope, ids))
            shown += [ShownRow(row.memory_id, row.revision_id, row.statement, row.after)
                      for row in chosen]
            request_record = self.series.previews.show(
                scope, grant, key=confirmation.selection, rows=shown, expires=record.expires,
                sources=tuple(span for step in steps for span in step.restating), exact=True,
                stays=stays, supported=settled.supported,
                search=TopicSearchV1.told(step.search for step in steps),
                unseen=tuple(dict.fromkeys(span for step in steps for span in step.unseen)))
            self.series._save(key, 0, record, _Selection(
                confirmation=confirmation, epoch=marks[1], steps=steps,
                request=request_record))
            service._suspend_early(scope, record.expires, key)
        return MemoryManyPreparedV1(
            confirmation=confirmation, expires_at=record.expires, selected=selected,
            edits=edits, spans=preview,
            still_mentions=[SelectedMemoryV1(memory_id=mid, revision_id=heads[mid].revision_id,
                                             statement=heads[mid].statement)
                            for mid in sorted(fixed) if mid in heads],
            affected=[ManyAffectedV1(memory_id=row.memory_id, effect=DirectEffect.REWORDED,
                                     statement=row.after) for row in chosen])

    def _preview(self, scope: ScopeV1, spans: list[QuoteSpanV1]) -> list[SelectedSpanV1]:
        """Intersect the cuts with readable UTF-8 ranges before showing any text."""
        found: list[SelectedSpanV1] = []
        for span in spans:
            row = _active_original(self.writer, span.evidence_id)
            if row is None or row["scope_id"] != scope.scope_id:
                continue
            for offset, piece in readable_pieces(row):
                raw = piece.encode()
                start = max(offset, span.byte_start)
                end = min(offset + len(raw), span.byte_end)
                if start < end:
                    found.append(SelectedSpanV1(
                        evidence_id=span.evidence_id, byte_start=start, byte_end=end,
                        text=raw[start - offset:end - offset].decode()))
        return found

    def _open(self, key: str, record: ForgetSeriesV1) -> str:
        return self.writer.withheld_seal().open_words(key.split(":")[1], key, record.sealed)

    def _hold(self, key: str, work: _Selection) -> None:
        ids = frozenset(step.request.memory_id for step in work.steps) | set(
            work.confirmation.reword)
        gate_for(self.writer).series(key.split(":")[1], key, Withheld(
            ids, tuple(work.confirmation.spans)))

    def restore(self, key: str, record: ForgetSeriesV1) -> bool:
        """Restore accepted barriers before the listener opens. Never start a preview."""
        if record.started is None:
            if record.expires <= self.service._now():
                self.store.delete([key])
        if not record.unfinished(key):
            return False
        self._hold(key, _Selection.model_validate_json(self._open(key, record)))
        return True

    def resume(self, key: str) -> None:
        with self.store.locked():
            _, record = self.series._read(key)
            if not record.unfinished(key):
                return
            work = _Selection.model_validate_json(self._open(key, record))
        self.confirm(work.confirmation)

    def confirm(self, request: MemoryManyConfirmV1, *,
                answering_add: bool = False) -> MemoryManyResponseV1:
        scope, grant = self.service._scope(request.user_id)
        key = _key(scope, request)
        digest = integrity_digest(request.model_dump(mode="json"))
        with gate_for(self.writer).operation(scope.scope_id, [key]):
            with self.store.locked():
                if self.store.read(key) is None:
                    raise QuoteMemError("operation_conflict", "Prepare the selection again")
                version, record = self.series._read(key)
                if record.principal != integrity_digest(grant.principal_id) or (
                        record.digest != digest):
                    raise QuoteMemError("operation_conflict", "The confirmation changed")
                payload = self._open(key, record)
                if record.result or record.remains:
                    return self._report(scope, MemoryManyResponseV1.model_validate_json(payload))
                work = _Selection.model_validate_json(payload)
                if record.started is None:
                    now = self.service._now()
                    self._check(scope, request)
                    if now >= record.expires:
                        raise QuoteMemError("intent_expired", "Prepare the selection again")
                    if work.epoch != self.service._epoch(scope):
                        raise QuoteMemError("operation_conflict", "The scope changed")
                    record = record.model_copy(update={"started": now})
                    self.series.previews.accept(scope, work.request, request.selection,
                                                series=(key, record))
                    version += 1
                self._hold(key, work)
            self.service._purge_early(scope)
            answer = self._run(scope, key, version, record, work, answering_add=answering_add)
            return self._report(scope, answer)

    def _report(self, scope: ScopeV1, answer: MemoryManyResponseV1) -> MemoryManyResponseV1:
        if answer.account and answer.status == INCOMPLETE and any(
                self.series.reviewing(scope, row.memory_id) for row in answer.outcomes):
            return answer.model_copy(update={
                "account": answer.account.model_copy(update={"review_pending": True})})
        return answer

    def again(self, request: MemoryManyConfirmV1) -> MemoryManyResponseV1:
        """The stored answer after a later sweep took values wherever they stood: of the places
        it names, those that can still be read."""
        answer = self.confirm(request)
        scope, _ = self.service._scope(request.user_id)
        record = self.series.previews.confirmed(scope, None, key=request.selection)
        if answer.status == VERIFIED or not record:
            return answer
        named = _references(row for outcome in answer.outcomes for row in outcome.remains)
        account = self.service._memory_account(
            scope, record, [row for row in named if not places(self.writer, [row]).left])
        left = {(place.memory_id, place.evidence_id) for place in account.left}
        outcomes: list[ManyOutcomeV1] = []
        for outcome in answer.outcomes:
            remains = [row for row in outcome.remains if all(
                (place.memory_id, place.evidence_id) in left
                for place in places(self.writer, _references([row])).left)]
            outcomes.append(outcome.model_copy(update={
                "remains": remains, "status": INCOMPLETE if remains else VERIFIED}))
        clear = account.complete and all(row.status == VERIFIED for row in outcomes)
        return self._report(scope, answer.model_copy(update={
            "status": VERIFIED if clear else INCOMPLETE, "outcomes": outcomes,
            "account": account.public}))

    def _run(self, scope: ScopeV1, key: str, version: int, record: ForgetSeriesV1,
             work: _Selection, *, answering_add: bool) -> MemoryManyResponseV1:
        """Run the accepted selection as one operation for its readers.

        Each member is a whole forget, and each read the scope's revisions, memories and
        Evidence anew: what a forget keeps of them lives until its operation ends, and every
        member was its own operation. The members run one after another on one scope, and
        nothing changes between two of them but the rows the earlier ones wrote, which
        those readings already follow by the Writer's row proofs within a single forget.
        So the whole selection shares them; a member's steps join them. What its sweeps
        and checks derive of the scope's messages is kept the same way, until the next
        erasure advances the privacy epoch (``Writer.reading_revisions``).
        """
        with self.series.unfinished(key), self.writer.reading_revisions():
            return self._members(scope, key, version, record, work,
                                 answering_add=answering_add)

    def _members(self, scope: ScopeV1, key: str, version: int, record: ForgetSeriesV1,
                 work: _Selection, *, answering_add: bool) -> MemoryManyResponseV1:
        started = record.started
        assert started is not None
        gate = gate_for(self.writer)

        def handoff() -> None:
            # A numbered chat reply runs inside the admitted Add. Waiting for that
            # Add to finish would wait for the very confirmation executing here.
            if not answering_add:
                gate.yield_to_adds(scope.scope_id, self.series.stop, only_waiting=True)

        # Receipts are persisted with page progress. Recover the same authority
        # after a restart, including pages already verified before shutdown.
        workers = {s.applied.receipt.worker_token for s in work.steps[:record.forgotten]
                   if s.applied is not None}
        while record.forgotten < record.total:
            handoff()
            if self.series.stop.is_set():
                raise QuoteMemError("service_unhealthy", "The service is stopping")
            step = work.steps[record.forgotten]
            _, grant = self.service._scope(work.confirmation.user_id)
            if record.principal != integrity_digest(grant.principal_id):
                raise QuoteMemError("scope_denied", "The selection grant changed")
            # The scope's turn comes before the store's lock: nobody waits for it under
            # that lock. One member holds it from its admission to its last write.
            with self.service._owner.erasure_turn(scope):
                with self.store.locked():
                    if work.intent is not None:
                        # A stopped service may have persisted the page just before
                        # admission. Only an unconsumed, timed-out intent needs renewal.
                        raw = self.store.read(work.intent)
                        if raw is None:
                            raise QuoteMemError("operation_conflict", "The page intent is missing")
                        intent = ForgetIntentV1.model_validate(raw[1])
                        if intent.controller_run_id is None and (
                                self.service._now() >= intent.expires_at):
                            work.intent = None
                    if work.intent is None:
                        try:
                            work.intent = self._intent(
                                scope, grant, work.request, step, started, workers)
                        except QuoteMemError as error:
                            if error.code not in _LEFT_ALONE:
                                raise
                            step.refused = self._left(step)
                        if work.intent:
                            version += 1
                            self.series._save(key, version, record, work)
                # A preceding target can take a second one as a restatement. It still has
                # its original wish and witnesses, and gets the same final check.
                if work.intent:
                    try:
                        with (self.writer.reading_revisions(),
                              self.service._owner.refusing(work.intent), ExitStack() as parts,
                              forget_hooks.applying(), armed_run(
                                  self.writer, self.service._owner, scope, route="by_id",
                                  plan_ref=step.request.intent_key, clock=self.service._now)):
                            try:
                                step.applied, step.cover, step.shared = self.service._apply_memory(
                                    scope, grant, step.request, step.before, work.intent, parts)
                            except PlanExceeds as exceeds:
                                raise forget_hooks.Refusal("bundled") from exceeds
                            step.findings = forget_hooks.applied_remains()
                    except forget_hooks.Refusal as refused:
                        outcome = refused_outcome(refused, "memory", step.request.memory_id)
                        step.refused = answer_remains(references(outcome.remains))
                    except QuoteMemError as error:
                        if error.code not in _LEFT_ALONE:
                            raise
                        # The others go on, and the selection ends: it never stays open with
                        # the page barred.
                        step.refused = self._left(step)
            if step.applied is not None:
                workers.add(step.applied.receipt.worker_token)
            work.intent = None
            version += 1
            record = record.model_copy(update={"forgotten": record.forgotten + 1,
                                                "rounds": record.rounds + 1})
            with self.store.locked():
                self.series._save(key, version, record, work)
        # Other selected heads are not residuals. Check the late-message gate and
        # every remaining source only after the last head is gone. A restart before
        # the receipt repeats these idempotent checks against the same tombstones.
        for step in work.steps:
            if step.applied is None:
                continue
            handoff()
            if self.series.stop.is_set():
                raise QuoteMemError("service_unhealthy", "The service is stopping")
            with (self.writer.reading_revisions(), forget_hooks.applying(),
                  applying_parts(step.before.reading), armed_run(
                      self.writer, self.service._owner, scope, route="by_id",
                      plan_ref=step.request.intent_key, clock=self.service._now)):
                forget_hooks.applied(step.findings)
                step.before, step.losses, step.kept, unread = self.service._sweep_memory(
                    scope, step.request, step.before, started, step.applied, step.cover,
                    step.shared, asked_at=record.expires - INTENT_TTL_MS, enforces=started,
                    unread=Unread(step.unseen, step.search))
                step.unseen, step.search = unread.places, unread.search
                step.findings = forget_hooks.applied_remains()
        # Never let our own temporary read barrier supply evidence of erasure.
        gate.series(scope.scope_id, key, Withheld())
        # Every member is checked against the same final state: one reading of it.
        with self.writer.reading_revisions(), one_reading():
            found = [self._found(scope, step) for step in work.steps]
            account = self.service._memory_account(
                scope, work.request, [row for rows in found for row in rows], unread=Unread(
                    tuple(dict.fromkeys(span for step in work.steps for span in step.unseen)),
                    TopicSearchV1.told(step.search for step in work.steps)))
        outcomes = [self._outcome(step, rows, account)
                    for step, rows in zip(work.steps, found, strict=True)]
        clear = account.complete and all(row.status == VERIFIED for row in outcomes)
        answer = MemoryManyResponseV1(
            request_digest=integrity_digest(work.confirmation.model_dump(mode="json")),
            status=VERIFIED if clear else INCOMPLETE, outcomes=outcomes, account=account.public)
        with self.store.locked():
            done = record.model_copy(update={"result": VERIFIED if clear else None,
                                             "remains": not clear})
            self.series._save(key, version + 1, done, answer)
            self.service._lift_early(scope, key)
        return answer

    def _own_requotes(self, target: MemoryForgetRequestV1, revision: str,
                      workers: set[ContentBindingDigest]) -> bool:
        """An uninterrupted chain of privacy requotes from this accepted selection."""
        seen: set[str] = set()
        while revision != target.expected_revision_id:
            if revision in seen:
                return False
            seen.add(revision)
            row = self.writer.get_row("revision", revision)
            if (row is None or row["memory_id"] != target.memory_id
                    or not row["previous_revision_id"]
                    or self.writer.bind_content("forget-worker", row["origin_run_id"])
                    not in workers):
                return False
            revision = row["previous_revision_id"]
            previous = self.writer.get_row("revision", revision)
            if previous is None or not requoted_from(row, previous):
                return False
        return True

    def _intent(self, scope: ScopeV1, grant: PrincipalGrant, record: str, step: _Step,
                started: int, workers: set[ContentBindingDigest],
                ) -> str | None:
        """Pin admission at this page's epoch, under the member's part of the accepted list."""
        target = step.request
        item = self.writer.get_row("item", target.memory_id)
        if item is None:
            return None
        revision = item["current_revision_id"]
        if revision != target.expected_revision_id and not self._own_requotes(
                target, revision, workers):
            raise QuoteMemError("operation_conflict", "An accepted memory changed")
        given = self.series.previews.consent(scope, record)
        current = self.service._statement_forget()._unwithheld(
            within_sources(step.restating, given.sources))
        wordings = self.service._statement_forget().memory_wordings(
            scope, target.intent_key, target.reword, accepted_at=started)
        intent = self.service._owner.prepare(
            scope, grant, session_id=target.client_session_id, memory_id=target.memory_id,
            expected_revision_id=revision, enforces=started,
            restating=current, allowed=[], listed=sorted(given.whole()), support_only=True,
            consent=given, rewordings=wordings)
        if revision != target.expected_revision_id:
            # Persist the page binding with its intent. The signed selection,
            # preview witnesses and plan key still describe the original consent.
            step.request = target.model_copy(update={
                "expected_revision_id": intent.expected_revision_id,
                "expected_content_hash": intent.expected_content_hash,
            })
        return intent.intent_key

    def _left(self, step: _Step) -> list[ForgetRemainV1]:
        """What the answer names of a refused member: the memory that stays, or, where its
        forget took it before it ended, that nothing checked the rest."""
        target = step.request.memory_id
        return [ForgetRemainV1(surface="memory", row_ref=target, kind="readable")] if (
            self.writer.get_row("item", target)) else answer_remains([NOT_CHECKED])

    def _found(self, scope: ScopeV1,
               step: _Step) -> tuple[Finding | forget_hooks.RemainRef, ...]:
        """What the checks of one member found in the final state."""
        if step.refused is not None:
            return _references(step.refused)
        with forget_hooks.applying():
            forget_hooks.applied(step.findings)
            return self.service._judge_memory(
                scope, step.request, step.before, step.losses, step.kept,
                tells=step.tells, unseen=step.unseen).remains

    def _outcome(self, step: _Step, found: Sequence[Finding | forget_hooks.RemainRef],
                 account: Account) -> ManyOutcomeV1:
        """A member's share of the account of the selection."""
        target = step.request.memory_id
        mine = places(self.writer, found)
        own = {(place.memory_id, place.evidence_id) for place in mine.left}
        left = tuple(place for place in account.left if place.memory_id == target
                     or (place.memory_id, place.evidence_id) in own)
        remains = answer_remains(told_remains(
            Account(PARTLY if left or mine.stop else FORGOTTEN, mine.stop, left=left), found))
        gone = step.refused is None and self.writer.get_row("item", target) is None
        return ManyOutcomeV1(
            memory_id=target, status=VERIFIED if gone and not remains else INCOMPLETE,
            remains=remains or ([] if gone else [ForgetRemainV1(
                surface="memory", row_ref=target, kind="unchecked")]))
