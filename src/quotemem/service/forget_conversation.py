"""A scoped, exact source selection. No statement matching or language decisions."""

# pyright: reportPrivateUsage=false
from __future__ import annotations

from dataclasses import dataclass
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
from quotemem.api.memory_source import conversation_handle
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import ConsentV1
from quotemem.core.forget_state import INTENT_TTL_MS, MAX_RESTATING_SPANS
from quotemem.core.identity import IntegrityDigest, integrity_digest
from quotemem.core.query import ScopeV1
from quotemem.forget.request_record import AdminFacts
from quotemem.providers.auth import PrincipalGrant
from quotemem.service import forget_hooks
from quotemem.service.forget_outcome import answer_remains
from quotemem.service.forget_preview import PAGE_ROWS, Previews
from quotemem.service.forget_sequence import WriterStore, arm_in_turn, commit_seq, prepare_facts
from quotemem.service.forget_statement import _active_evidence
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import EvidenceRows
from quotemem.store.memory_commit import readability

if TYPE_CHECKING:
    from quotemem.service.forget import ForgetService
    from quotemem.service.forget_statement import _Candidate


@dataclass
class _Selection:
    spans: list[QuoteSpanV1]
    messages: int
    take: list[_Candidate]
    keep: list[_Candidate]


def _hidden(service: ForgetService, scope: ScopeV1) -> frozenset[str]:
    return MemoryListing(service._writer, service._owner._publisher, service._auth,
                         clock=service._now).hidden(scope)


def _select(service: ForgetService, scope: ScopeV1, handle: str) -> _Selection:
    writer = service._writer
    txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, service._now(), "")
    messages: set[tuple[str, int]] = set()
    spans: list[QuoteSpanV1] = []
    handles: dict[str, str] = {}
    for row in txn.pages(EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id)):
        session = row["session_id"]
        if session not in handles:
            handles[session] = conversation_handle(writer.bind_content, scope, session)
        if (handles[session] != handle or not _active_evidence(row)
                or any(s.get("whole_conversation") for s in row["withheld_spans"])):
            continue
        messages.add((row["request_id"], row["ordinal"]))
        spans.append(QuoteSpanV1(evidence_id=row["object_id"], byte_start=row["byte_start"],
                                 byte_end=row["byte_end"]))
    result = _Selection(spans, len(messages), [], [])
    if not spans:
        return result
    parts = {s.evidence_id for s in spans}
    read = readability(txn)
    for memory in service._statement_forget()._memories(scope, past=True):
        if not any(span.evidence_id in parts for span in memory.quotes):
            continue
        independent = any(
            all(memory.quotes[i].evidence_id not in parts for i in group)
            and read.p_group(memory.quotes, group) for group in memory.groups)
        (result.keep if independent else result.take).append(memory)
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
    binding = service._writer.bind_content("forget-conversation", [
        scope.scope_id, grant.principal_id, fields,
        [[m.memory_id, m.revision_id] for m in selected.keep]])
    return MemoryForgetStatementRequestV1.model_validate({**fields, "plan_binding": binding})


def _facts(service: ForgetService, scope: ScopeV1, plan: MemoryForgetStatementRequestV1,
           selected: _Selection) -> None:
    writer = service._writer
    forget_hooks.prepared(prepare_facts(
        writer, scope, route="statement", plan_ref=plan.plan_binding, read_seq=commit_seq(writer),
        take=[(m.memory_id, m.revision_id) for m in selected.take], clock=service._now,
        withheld=selected.spans, kept=[m.memory_id for m in selected.keep]))


def prepare(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant,
            request: MemoryForgetStatementPrepareRequestV1) -> MemoryForgetStatementPreparedV1:
    """Only the signed confirmation contains source coordinates. Never echo a message."""
    assert request.conversation is not None
    marks = service._owner.wait_unheld(scope), service._epoch(scope)
    hidden = _hidden(service, scope)
    with service._writer.reading_revisions(), service._writer.write_scope():
        selected = _select(service, scope, request.conversation)
        if not selected.spans:
            raise QuoteMemError("invalid_request", "No such conversation")
        plan = _plan(service, scope, grant, request, selected, service._now() + INTENT_TTL_MS)
    _facts(service, scope, plan, selected)
    if marks != service._marks(scope):
        raise QuoteMemError("erasure_in_progress", "Prepare the conversation again")
    return MemoryForgetStatementPreparedV1(
        status="confirmation_required", confirmation=plan, expires_at=plan.expires_at,
        conversation=ConversationCountsV1(messages=selected.messages,
                                           memories_forgotten=len(selected.take),
                                           memories_kept=len(selected.keep)),
        candidates=[ForgetStatementCandidateV1(
            memory_id=m.memory_id, revision_id=m.revision_id, statement=m.statement,
            role="same_fact", target=True) for m in selected.take if m.memory_id not in hidden],
        affected=[ForgetStatementAffectedV1(
            memory_id=m.memory_id, effect="requoted", statement=m.statement)
            for m in selected.keep if m.memory_id not in hidden], decision=None)


def _lists(previews: Previews, scope: ScopeV1, plan: MemoryForgetStatementRequestV1,
           ) -> tuple[list[ConsentV1], list[ConsentV1]]:
    """The store's own lists of the confirmed selection: its memories, then its messages.

    The store keeps of them only what its rows prove to be of this conversation. They are
    made together, before the first change: a memory with support elsewhere is not on one.
    """
    rows = [target.memory_id for target in plan.targets]
    return (
        previews.administer(scope, "conversation", [
            AdminFacts(memory_ids=page, conversation=plan.conversation)
            for page in batched(rows, PAGE_ROWS)]),
        previews.administer(scope, "conversation", [
            AdminFacts(spans=page, conversation=plan.conversation)
            for page in batched(plan.spans, MAX_RESTATING_SPANS)]))


def _apply(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant, previews: Previews,
           plan: MemoryForgetStatementRequestV1, memories: list[ConsentV1],
           messages: list[ConsentV1]) -> None:
    owner = service._owner
    at = service._now()
    of = {memory_id: consent for consent in memories for memory_id in consent.whole()}
    for target in plan.targets:
        item = service._writer.get_row("item", target.memory_id)
        if item is None:
            continue  # An earlier one of the list took it along.
        given = of[target.memory_id]
        if item["current_revision_id"] != target.expected_revision_id:
            # An earlier one dropped a forgotten keyword from it. The store proves it again.
            given, = previews.administer(scope, "conversation", [AdminFacts(
                memory_ids=(target.memory_id,), conversation=plan.conversation)])
            memories.append(given)
        prepared = owner.prepare(
            scope, grant, session_id=plan.client_session_id, memory_id=target.memory_id,
            expected_revision_id=item["current_revision_id"], enforces=at, allowed=[],
            support_only=True, consent=given)
        owner.forget(
            scope, grant, session_id=plan.client_session_id, memory_id=target.memory_id,
            expected_revision_id=prepared.expected_revision_id,
            expected_content_hash=prepared.expected_content_hash, intent=prepared.intent_key)
    for consent in messages:
        cut = owner.prepare_spans(
            scope, grant, session_id=plan.client_session_id, spans=consent.sources, seed=None,
            enforces=at, conversation=plan.conversation, consent=consent)
        owner.forget_spans(scope, grant, session_id=plan.client_session_id, intent=cut.intent_key)


def confirm(service: ForgetService, scope: ScopeV1, grant: PrincipalGrant,
            plan: MemoryForgetStatementRequestV1) -> MemoryForgetStatementResponseV1:
    """Recompute both sides before the first change, under one erasure turn."""
    assert plan.conversation is not None
    owner, writer = service._owner, service._writer
    previews = Previews(writer, service._now)
    ids = tuple(t.memory_id for t in plan.targets)
    with (owner.erasure_turn(scope), writer.reading_revisions(),
          owner.refusing(None), forget_hooks.applying()):
        with writer.write_scope():
            selected = _select(service, scope, plan.conversation)
            if (not selected.spans or plan.expires_at <= service._now()
                    or plan != _plan(service, scope, grant, plan, selected, plan.expires_at)):
                raise QuoteMemError("operation_conflict", "Prepare the conversation again")
            memories, messages = _lists(previews, scope, plan)
        service._purge_early(scope)
        if forget_hooks.facts_of(plan.plan_binding) is None:
            _facts(service, scope, plan, selected)
        with (service._hiding_queries(scope), owner.withhold(scope, ids, plan.spans),
              arm_in_turn(writer, scope, route="statement", plan_ref=plan.plan_binding,
                          clock=service._now)):
            _apply(service, scope, grant, previews, plan, memories, messages)
        with writer.write_scope():
            gone = not _select(service, scope, plan.conversation).spans
            gone = gone and all(item is None for item in writer.get_rows("item", ids))
            # Every message of the conversation is withheld, so a kept memory shows none of
            # its words from there, whether or not it still cites them.
            remaining = {
                m.memory_id for m in service._statement_forget()._memories(scope, past=True)}
        clear = (gone and all(m.memory_id in remaining for m in selected.keep)
                 and not forget_hooks.applied_remains())
        verdict = forget_hooks.verdict(forget_hooks.VerdictInput(
            "statement_confirm", "statement", scope.scope_id, plan.plan_binding, ids,
            forget_hooks.facts_of(plan.plan_binding), store=WriterStore(writer, service._now)),
            clear)
        verified = verdict.clear and clear
        previews.close(scope, [consent.request.rsplit(":", 1)[1]
                               for consent in (*memories, *messages)], done=verified)
    return MemoryForgetStatementResponseV1(
        status="verified" if verified else "incomplete",
        request_digest=integrity_digest(plan.model_dump(mode="json")),
        outcomes=[ForgetStatementOutcomeV1(
            memory_id=mid, outcome="verified" if verified else "left_readable") for mid in ids],
        remains=answer_remains(verdict.remains), forgotten=len(ids), withheld_spans=len(plan.spans),
        affected=[ForgetStatementAffectedV1(memory_id=m.memory_id, effect="requoted")
                  for m in selected.keep if m.memory_id in remaining],
        scope_state="maintenance_pending" if service._scope_state(scope) else "ready")
