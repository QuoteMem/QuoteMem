"""A scoped, exact source selection. No statement matching or language decisions.

A confirmation forgets the memories first and then withholds the messages. It is written down
before its first change (`_Accepted`), so a deletion that stopped in between is finished at the
next start, or by the same confirmation sent again: the memories that chose the messages may
be gone by then, and nothing else names the rest.
"""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import batched
from typing import TYPE_CHECKING

from quotemem.api.memory_forget import (
    ConversationCountsV1,
    ForgetStatementAffectedV1,
    ForgetStatementCandidateV1,
    ForgetStatementOutcomeV1,
    ForgetStatementTargetV1,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementPrepareRequestV1,
    MemoryForgetStatementRequestV1,
    MemoryForgetStatementResponseV1,
)
from quotemem.api.memory_list import MemoryListing
from quotemem.api.memory_many import MemoryManyEntryV1, RevisionChanged
from quotemem.api.memory_source import conversation_handle
from quotemem.core.controls import SELECTED_CONVERSATION, ForgetSeriesV1
from quotemem.core.entities import QuoteSpanV1, taken_whole
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import ConsentV1
from quotemem.core.forget_outcome import INCOMPLETE, Status
from quotemem.core.forget_state import INTENT_TTL_MS, MAX_RESTATING_SPANS
from quotemem.core.identity import ContentBindingDigest, IntegrityDigest, integrity_digest
from quotemem.core.query import ScopeV1
from quotemem.forget.request_record import (
    UNFINISHED,
    AdminFacts,
    LeftOpen,
    LeftV1,
    Lists,
    left_span,
)
from quotemem.providers.auth import PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.forget_outcome import (
    answer_remains,
    places,
    told_remains,
    verdict_places,
)
from quotemem.service.forget_preview import PAGE_ROWS, Previews
from quotemem.service.forget_sequence import WriterStore, arm_in_turn, commit_seq, prepare_facts
from quotemem.service.forget_statement import _active_evidence
from quotemem.store.consent import REFUSALS
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import Withheld, gate_for
from quotemem.store.forget_ledger import RECEIPT_MS
from quotemem.store.indexed import EvidenceRows
from quotemem.store.memory_commit import readability
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.service.forget import ForgetService
    from quotemem.service.forget_statement import _Candidate
    from quotemem.store.writer import Writer

_ENDED = REFUSALS | {"operation_conflict", "intent_expired", "scope_denied"}
"""Refusals another try of the same confirmation meets again."""


class _Accepted(StrictModel):
    """A confirmed selection with work left."""

    plan: MemoryForgetStatementRequestV1
    kept: list[str]
    """The memories the preview keeps: they no longer cite a message once it went."""
    lists: list[str] = []
    """The records of every list made of it, each named here before its first change: another
    try makes new ones, and the answer says what all of them changed."""


@dataclass
class _Selection:
    spans: list[QuoteSpanV1]
    messages: int
    take: list[_Candidate]
    keep: list[_Candidate]
    handles: dict[str, str]
    shared: bool = False


def _hidden(service: ForgetService, scope: ScopeV1) -> frozenset[str]:
    return MemoryListing(service._writer, service._owner._publisher, service._auth,
                         clock=service._now).hidden(scope)


def _select(service: ForgetService, scope: ScopeV1, handle: str | None,
            rows: list[MemoryManyEntryV1] | None = None) -> _Selection:
    """Expand only the cited messages, including all parts of each message."""
    writer = service._writer
    txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, service._now(), "")
    read = readability(txn)
    memories = service._statement_forget()._memories(scope, past=True)
    wanted: set[tuple[str, str, int]] = set()
    if rows:
        heads = {m.memory_id: m for m in memories}
        changed = [r.memory_id for r in rows if r.memory_id not in heads
                   or heads[r.memory_id].revision_id != r.expected_revision_id]
        if changed:
            raise RevisionChanged(changed)
        for r in rows:
            for quote in heads[r.memory_id].quotes:
                part = txn.get("evidence", quote.evidence_id)
                if part is not None and read.p_span(quote):
                    wanted.add((part["session_id"], part["request_id"], part["ordinal"]))
    messages: dict[str, tuple[str, str, int]] = {}
    handles: dict[str, str] = {}
    spans: list[QuoteSpanV1] = []
    for row in txn.pages(EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)):
        session = row["session_id"]
        key = (session, row["request_id"], row["ordinal"])
        if rows and key not in wanted:
            continue
        if session not in handles:
            handles[session] = conversation_handle(writer.bind_content, scope, session)
        if ((not rows and handles[session] != handle) or not _active_evidence(row)
                or taken_whole(row["withheld_spans"])):
            continue
        messages[row["object_id"]] = key
        spans.append(QuoteSpanV1(evidence_id=row["object_id"], byte_start=row["byte_start"],
                                 byte_end=row["byte_end"]))
    result = _Selection(spans, len(set(messages.values())), [], [],
                        {eid: handles[key[0]] for eid, key in messages.items()})
    seen: set[tuple[str, str, int]] = set()
    for memory in memories:
        cited = {messages[span.evidence_id] for span in memory.quotes
                 if span.evidence_id in messages}
        if not cited:
            continue
        if rows and not seen.isdisjoint(cited):
            result.shared = True
        seen.update(cited)
        independent = any(
            all(memory.quotes[i].evidence_id not in messages for i in group)
            and read.p_group(memory.quotes, group) for group in memory.groups)
        (result.keep if independent else result.take).append(memory)
    if rows and not {r.memory_id for r in rows} <= {m.memory_id for m in result.take}:
        raise QuoteMemError("operation_conflict", "The selected sources are no longer readable")
    return result


def _plan(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant,
          request: MemoryForgetStatementPrepareRequestV1 | MemoryForgetStatementRequestV1,
          selected: _Selection, expires: int) -> MemoryForgetStatementRequestV1:
    targets = [ForgetStatementTargetV1(
        memory_id=m.memory_id, expected_revision_id=m.revision_id,
        expected_content_hash=IntegrityDigest(m.content_hash)) for m in selected.take]
    fields = {
        "schema_version": 1, "user_id": request.user_id,
        "client_session_id": request.client_session_id, "request_id": request.request_id,
        "conversation": request.conversation, "expires_at": expires,
        "targets": [t.model_dump(mode="json") for t in targets], "candidates": [],
        "spans": [s.model_dump(mode="json") for s in selected.spans],
        "erase_epoch": service._epoch(scope),
    }
    if request.delete_sources:
        fields["delete_sources"] = [r.model_dump(mode="json") for r in request.delete_sources]
    binding = service._writer.bind_content("forget-conversation", [
        scope.scope_id, grant.principal_id, fields,
        [[m.memory_id, m.revision_id] for m in selected.keep]])
    return MemoryForgetStatementRequestV1.model_validate({**fields, "plan_binding": binding})


def _facts(service: ForgetService, scope: ScopeV1, plan: MemoryForgetStatementRequestV1,
           kept: Sequence[str]) -> None:
    writer = service._writer
    forget_hooks.prepared(prepare_facts(
        writer, scope, route="statement", plan_ref=plan.plan_binding, read_seq=commit_seq(writer),
        take=[(t.memory_id, t.expected_revision_id) for t in plan.targets], clock=service._now,
        withheld=plan.spans, kept=kept))


def prepare(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant,
            request: MemoryForgetStatementPrepareRequestV1) -> MemoryForgetStatementPreparedV1:
    """Only the signed confirmation contains source coordinates. Never echo a message."""
    marks = service._owner.wait_unheld(scope), service._epoch(scope)
    hidden = _hidden(service, scope)
    with service._writer.reading_revisions(), service._writer.write_scope():
        selected = _select(service, scope, request.conversation, request.delete_sources)
        if request.delete_sources and any(m.memory_id in hidden for m in selected.take):
            raise QuoteMemError("operation_conflict", "A selected memory cannot be previewed")
        if not selected.spans:
            raise QuoteMemError("invalid_request", "No such conversation")
        plan = _plan(service, scope, grant, request, selected, service._now() + INTENT_TTL_MS)
    _facts(service, scope, plan, [m.memory_id for m in selected.keep])
    elsewhere = 0
    if request.conversation:
        verdict = forget_hooks.hook_verdict(
            _check_input(service, scope, plan, "conversation_preview"), True)
        _, elsewhere = _check(service, scope, plan, verdict)
    if marks != service._marks(scope):
        raise QuoteMemError("erasure_in_progress", "Prepare the conversation again")
    return MemoryForgetStatementPreparedV1(
        status="confirmation_required", confirmation=plan, expires_at=plan.expires_at,
        conversation=ConversationCountsV1(messages=selected.messages,
                                           memories_forgotten=len(selected.take),
                                           memories_kept=len(selected.keep),
                                           shared=selected.shared,
                                           said_elsewhere=elsewhere),
        candidates=[ForgetStatementCandidateV1(
            memory_id=m.memory_id, revision_id=m.revision_id, statement=m.statement,
            role="same_fact", target=True) for m in selected.take if m.memory_id not in hidden],
        affected=[ForgetStatementAffectedV1(
            memory_id=m.memory_id, effect="requoted", statement=m.statement)
            for m in selected.keep if m.memory_id not in hidden], decision=None)


def _key(scope: ScopeV1, binding: str) -> str:
    return f"forget_series:{scope.scope_id}:{SELECTED_CONVERSATION}{binding}"


def owns(key: str) -> bool:
    return key.rsplit(":", 1)[1].startswith(SELECTED_CONVERSATION)


def outcome(writer: Writer, scope: ScopeV1, binding: str) -> Status | None:
    """How the confirmation of this plan ended, from its record; None while it has not."""
    key = _key(scope, binding)
    if (stored := writer.get_control(key)) is None:
        return None
    record = ForgetSeriesV1.model_validate(stored["value"])
    return None if record.unfinished(key) else record.result or INCOMPLETE


def _hide(service: ForgetService, key: str, plan: MemoryForgetStatementRequestV1 | None) -> None:
    """Withhold an accepted selection from reads until its work is done."""
    gate_for(service._writer).series(key.split(":")[1], key, Withheld() if plan is None else
                                     Withheld(frozenset(t.memory_id for t in plan.targets),
                                              tuple(plan.spans)))


def restore(service: ForgetService, key: str, record: ForgetSeriesV1) -> bool:
    """Hide what an accepted selection still has to erase, before the listener opens; whether
    it has work left. An answered one repeats its answer for as long as a receipt is kept."""
    if not record.unfinished(key):
        if record.expires + RECEIPT_MS <= service._now():
            service.series.store.delete([key])
        return False
    _hide(service, key, _Accepted.model_validate_json(_words(service, key, record)).plan)
    return True


def resume(service: ForgetService, key: str) -> None:
    """Finish an accepted selection after a restart."""
    with service.series.store.locked():
        _, record = service.series._read(key)
        if not record.unfinished(key):
            return
        plan = _Accepted.model_validate_json(_words(service, key, record)).plan
    service.forget_statement(plan)


def _words(service: ForgetService, key: str, record: ForgetSeriesV1) -> str:
    return service._writer.withheld_seal().open_words(key.split(":")[1], key, record.sealed)


def _stored(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant,
            plan: MemoryForgetStatementRequestV1) -> tuple[int, ForgetSeriesV1] | None:
    """The record of this very confirmation, accepted before."""
    key = _key(scope, plan.plan_binding)
    if service.series.store.read(key) is None:
        return None
    version, record = service.series._read(key)
    if (record.principal != integrity_digest(grant.principal_id)
            or record.digest != integrity_digest(plan.model_dump(mode="json"))):
        raise QuoteMemError("operation_conflict", "The confirmation changed")
    return version, record


def _left(writer: Writer, spans: Sequence[QuoteSpanV1]) -> list[QuoteSpanV1]:
    """The message parts of a selection that are not withheld whole yet."""
    rows = writer.get_rows("evidence", [span.evidence_id for span in spans])
    return [span for span, row in zip(spans, rows, strict=True) if row is not None
            and _active_evidence(row) and not taken_whole(row["withheld_spans"])]


def _handles(writer: Writer, scope: ScopeV1, parts: Iterable[str]) -> dict[str, str]:
    """The conversation each of these message parts lies in."""
    rows = writer.get_rows("evidence", list(parts))
    return {row["object_id"]: conversation_handle(writer.bind_content, scope, row["session_id"])
            for row in rows if row is not None}


def _memory_facts(plan: MemoryForgetStatementRequestV1, handles: Mapping[str, str],
                  ids: tuple[str, ...], principal: str) -> AdminFacts:
    return AdminFacts(principal_id=principal, memory_ids=ids, conversation=plan.conversation,
                      message_parts=tuple(handles.items()) if plan.delete_sources else ())


def _proved(lists: Lists, facts: Iterable[AdminFacts]) -> list[ConsentV1]:
    """The store's own lists for a selection, one per page of candidates.

    Raises:
        QuoteMemError: ``operation_conflict`` when rows do not prove everything a page
            names: the caller showed more than the store would take.
    """
    proved: list[ConsentV1] = []
    for page in facts:
        made = lists("conversation", page)
        if (set(made.whole()) != set(page.memory_ids)
                or not page.memory_ids and set(page.spans) != set(made.sources)):
            raise QuoteMemError("operation_conflict", "Prepare the selection again")
        proved.append(made)
    return proved


def _lists(writer: Writer, lists: Lists, plan: MemoryForgetStatementRequestV1,
           handles: Mapping[str, str], principal: str,
           ) -> tuple[list[ConsentV1], list[tuple[str, ConsentV1]]]:
    """Prove everything the selection still has to take first. Each cut stays bound to its own
    conversation."""
    ids = [target.memory_id for target in plan.targets]
    rows = [mid for mid, item in zip(ids, writer.get_rows("item", ids), strict=True)
            if item is not None]
    memories = _proved(lists, (
        _memory_facts(plan, handles, page, principal) for page in batched(rows, PAGE_ROWS)))
    groups: dict[str, list[QuoteSpanV1]] = defaultdict(list)
    for span in _left(writer, plan.spans):
        groups[handles[span.evidence_id]].append(span)
    messages: list[tuple[str, ConsentV1]] = []
    for handle, spans in groups.items():
        given = _proved(lists, (AdminFacts(spans=page, conversation=handle)
                                for page in batched(spans, MAX_RESTATING_SPANS)))
        messages.extend((handle, consent) for consent in given)
    return memories, messages


def _apply(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant, lists: Lists,
           plan: MemoryForgetStatementRequestV1, memories: Sequence[ConsentV1],
           messages: Sequence[tuple[str, ConsentV1]], handles: Mapping[str, str], at: int,
           listed: Callable[[Iterable[ConsentV1]], None]) -> None:
    owner = service._owner
    of = {memory_id: consent for consent in memories for memory_id in consent.whole()}
    for target in plan.targets:
        item = service._writer.get_row("item", target.memory_id)
        if item is None:
            continue  # An earlier one of the list took it along.
        given = of[target.memory_id]
        if item["current_revision_id"] != target.expected_revision_id:
            # An earlier one dropped a forgotten keyword from it. The store proves it again.
            facts = _memory_facts(plan, handles, (target.memory_id,), grant.principal_id)
            given, = _proved(lists, [facts])
            listed([given])
        prepared = owner.prepare(
            scope, grant, session_id=plan.client_session_id, memory_id=target.memory_id,
            expected_revision_id=item["current_revision_id"], enforces=at, allowed=[],
            support_only=True, consent=given)
        owner.forget(
            scope, grant, session_id=plan.client_session_id, memory_id=target.memory_id,
            expected_revision_id=prepared.expected_revision_id,
            expected_content_hash=prepared.expected_content_hash, intent=prepared.intent_key)
    for handle, consent in messages:
        cut = owner.prepare_spans(
            scope, grant, session_id=plan.client_session_id, spans=consent.sources, seed=None,
            enforces=at, conversation=ContentBindingDigest(handle),
            single_messages=bool(plan.delete_sources), consent=consent)
        owner.forget_spans(scope, grant, session_id=plan.client_session_id, intent=cut.intent_key)


@contextmanager
def _ending(service: ForgetService, scope: ScopeV1,
            plan: MemoryForgetStatementRequestV1) -> Iterator[list[BaseException]]:
    """Drop the record of a selection that failed, and show it again, when nothing was erased
    yet and no forget of it stands open. After that a refusal another try would meet again ends
    it with its account: it is given in the list. For any other error the selection stays, to
    be finished."""
    ended: list[BaseException] = []
    try:
        yield ended
    except BaseException as error:
        if service._epoch(scope) == plan.erase_epoch and not (
                service._writer.indexed_reader().scope_fences(scope.scope_id)):
            key, store = _key(scope, plan.plan_binding), service.series.store
            if store.read(key) is not None:
                store.delete([key])
            _hide(service, key, None)
        elif isinstance(error, forget_hooks.Refusal) or (
                isinstance(error, QuoteMemError) and error.code in _ENDED):
            ended.append(error)
            return
        raise


def _check_input(
    service: ForgetService, scope: ScopeV1, plan: MemoryForgetStatementRequestV1,
    site: forget_hooks.VerdictSite,
) -> forget_hooks.VerdictInput:
    return forget_hooks.VerdictInput(
        site, "statement", scope.scope_id, plan.plan_binding,
        tuple(t.memory_id for t in plan.targets), forget_hooks.facts_of(plan.plan_binding),
        store=WriterStore(service._writer, service._now))


def _check(
    service: ForgetService, scope: ScopeV1, plan: MemoryForgetStatementRequestV1,
    verdict: forget_hooks.Veto,
) -> tuple[LeftOpen, int]:
    """Count conversations with the same words at the time of this check."""
    writer = service._writer
    asked, elsewhere = _asked(plan, verdict_places(writer, verdict))
    others = set(_handles(writer, scope, elsewhere).values()) - {plan.conversation}
    return asked, len(others)


def _asked(plan: MemoryForgetStatementRequestV1, found: LeftOpen) -> tuple[LeftOpen, set[str]]:
    """What a check found of the selection, and the messages of other conversations that say
    the same words. Those stay, as nobody asked for them."""
    if plan.delete_sources:
        return found, set()
    selected = {span.evidence_id for span in plan.spans}
    others = {place.evidence_id for place in found.left if place.evidence_id is not None} - selected
    return replace(found, left=tuple(
        place for place in found.left if place.evidence_id not in others)), others


def confirm(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant,
            plan: MemoryForgetStatementRequestV1) -> MemoryForgetStatementResponseV1:
    """Recompute both sides before the first change, under one erasure turn. The same
    confirmation again finishes what an earlier try left, or repeats its answer."""
    owner, writer, series = service._owner, service._writer, service.series
    previews, key = Previews(writer, service._now), _key(scope, plan.plan_binding)
    ids = tuple(t.memory_id for t in plan.targets)
    with (series.unfinished(key), owner.erasure_turn(scope), writer.reading_revisions(),
          owner.refusing(None), forget_hooks.applying(),
          service._records.administering(scope) as lists):
        with writer.write_scope():
            stored = _stored(service, scope, grant, plan)
            if stored is not None and (stored[1].result or stored[1].remains):
                return MemoryForgetStatementResponseV1.model_validate_json(
                    _words(service, key, stored[1]))
            if stored is None:
                selected = _select(service, scope, plan.conversation, plan.delete_sources)
                if (not selected.spans or plan.expires_at <= service._now()
                        or plan != _plan(service, scope, grant, plan, selected, plan.expires_at)):
                    raise QuoteMemError("operation_conflict", "Prepare the conversation again")
                work = _Accepted(plan=plan, kept=[m.memory_id for m in selected.keep])
            else:
                work = _Accepted.model_validate_json(_words(service, key, stored[1]))
            handles = _handles(writer, scope, (span.evidence_id for span in plan.spans))
            memories: list[ConsentV1] = []
            messages: list[tuple[str, ConsentV1]] = []
            with _ending(service, scope, plan) as ended:
                memories, messages = _lists(writer, lists, plan, handles, grant.principal_id)
        service._purge_early(scope)
        if forget_hooks.facts_of(plan.plan_binding) is None:
            _facts(service, scope, plan, work.kept)
        version, record = stored or (-1, ForgetSeriesV1(
            principal=integrity_digest(grant.principal_id), total=len(ids),
            digest=integrity_digest(plan.model_dump(mode="json")), expires=plan.expires_at,
            started=service._now()))

        def listed(made: Iterable[ConsentV1]) -> None:
            nonlocal version, work
            work = work.model_copy(update={"lists": [
                *work.lists, *(consent.request.rsplit(":", 1)[1] for consent in made)]})
            version += 1
            series._save(key, version, record, work)

        listed([*memories, *(consent for _, consent in messages)])
        assert record.started is not None
        if not ended:
            with _ending(service, scope, plan) as ended:
                _hide(service, key, plan)
                with (service._hiding_queries(scope), owner.withhold(scope, ids, plan.spans),
                      arm_in_turn(writer, scope, route="statement", plan_ref=plan.plan_binding,
                                  clock=service._now)):
                    _apply(service, scope, grant, lists, plan, memories, messages, handles,
                           record.started, listed)
        # What the selection itself hides is no evidence that it went.
        _hide(service, key, None)
        with writer.write_scope():
            spans = _left(writer, plan.spans) if plan.delete_sources else (
                _select(service, scope, plan.conversation).spans)
            standing = [mid for mid, item in zip(ids, writer.get_rows("item", ids), strict=True)
                        if item is not None]
            # Every message of the conversation is withheld, so a kept memory shows none of
            # its words from there, whether or not it still cites them.
            remaining = {
                m.memory_id for m in service._statement_forget()._memories(scope, past=True)}
        leads = LeftOpen((
            *(LeftV1(memory_id=mid) for mid in standing), *map(left_span, spans),
            *(LeftV1(memory_id=mid, lost=True) for mid in work.kept if mid not in remaining),
        ), UNFINISHED if ended else None).joined(places(writer, forget_hooks.applied_remains()))
        verdict = forget_hooks.verdict(
            _check_input(service, scope, plan, "statement_confirm"), True)
        asked, elsewhere = _check(service, scope, plan, verdict)
        account = previews.settle_all(
            scope, work.lists, service._statement_forget()._candidate_rows,
            leads=leads.joined(asked))
        verified = account.complete
        answer = MemoryForgetStatementResponseV1(
            status="verified" if verified else "incomplete",
            request_digest=integrity_digest(plan.model_dump(mode="json")),
            outcomes=[ForgetStatementOutcomeV1(
                memory_id=mid, outcome="left_readable" if mid in standing else "verified")
                for mid in ids],
            remains=answer_remains(told_remains(account, verdict.remains)),
            forgotten=len(ids) - len(standing),
            withheld_spans=account.sentences,
            affected=[ForgetStatementAffectedV1(memory_id=mid, effect="requoted")
                      for mid in work.kept if mid in remaining],
            said_elsewhere=elsewhere,
            account=account.public,
            scope_state="maintenance_pending" if service._scope_state(scope) else "ready")
        series._save(key, version + 1, record.model_copy(update={
            "result": "verified" if verified else None, "remains": not verified}), answer)
    return answer
