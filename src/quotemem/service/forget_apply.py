"""Forget by statement: the run of a confirmed plan through the forget owner."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Sequence, Set

from quotemem.api.memory_forget import (
    ForgetStatementOutcomeV1,
    ForgetStatementTargetV1,
    MemoryForgetStatementRequestV1,
)
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import ConsentV1
from quotemem.core.forget_state import (
    MAX_FORGET_KEPT_LISTED,
    ForgetRewordV1,
    ForgetSeedV1,
)
from quotemem.core.identity import ArtifactId, ContentBindingDigest
from quotemem.core.query import ScopeV1
from quotemem.forget_kernel.fence import PlanReads, unchanged_since
from quotemem.providers.auth import PrincipalGrant
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_hooks import VerdictInput, running, verdict, verdict_wanted
from quotemem.service.forget_sequence import WriterStore
from quotemem.store.consent import REFUSALS
from quotemem.store.entity_ops import requoted_from
from quotemem.store.forget_ledger import WriterChanges, ledger_of


class StatementApply(StatementForgetBase):
    """The run of a confirmed forget by statement."""

    # A source-limited operation enforces the original command's clock.
    source_before: int | None = None

    def _forget(
        self, scope: ScopeV1, grant: PrincipalGrant, session_id: str,
        target: ForgetStatementTargetV1, *, restating: Sequence[QuoteSpanV1] = (),
        seed: ForgetSeedV1 | None = None, enforces: int | None = None,
        allowed: Set[str] = frozenset(), listed: Set[str] | None = None,
        support_only: bool = False, modifier: bool = False,
        rewordings: Sequence[ForgetRewordV1] = (),
        asked: Set[ContentBindingDigest] = frozenset(), name_asked: bool = False,
        naming: ForgetSeedV1 | None = None, consent: ConsentV1 | None = None,
        companions: Sequence[ForgetStatementTargetV1] = (),
    ) -> ForgetStatementOutcomeV1:
        """One target's forget; ``restating`` sentences join the spans it withholds, a bundled
        target's ``seed`` is its tombstone, and ``enforces`` is the admission time of the forget a
        relearn check enforces on it (`ForgetOwner.prepare`: the forget shadow's stamps then stay
        where that forget put them). A complete forget takes beyond the base links only what the
        judge confirmed (``allowed``) and, with ``listed``, refuses to take a memory its prepare did
        not name; with ``support_only`` (the cascade's) it takes no replacer; with ``modifier`` the
        user asked to forget only a modifier of a thing of theirs (``asks_modifier``,
        `ForgetOwner.prepare`'s ``modifier_only``). It rewords the ``rewordings``' memories it
        settles. ``naming`` is the name its request asked, tombstoned apart
        (``ForgetIntentV1.naming``); ``consent`` is the closed list the forget is admitted
        under, and ``companions`` the targets of it that go in this same forget: all or none."""
        state, head, content_hash = self._state(scope, target)
        if state != "pending":
            return ForgetStatementOutcomeV1(
                memory_id=target.memory_id,
                outcome="forgotten_earlier" if state == "gone" else "changed")
        if enforces is None:
            enforces = self.source_before
        try:
            prepared = self._owner.prepare(
                scope, grant, session_id=session_id, memory_id=target.memory_id,
                expected_revision_id=head, restating=restating, seed=seed,
                enforces=enforces, allowed=sorted(allowed)[:MAX_FORGET_KEPT_LISTED],
                listed=None if listed is None else sorted(listed), support_only=support_only,
                modifier_only=modifier,
                rewordings=[wording for wording in rewordings
                            if wording.memory_id != target.memory_id], asked=sorted(asked),
                name_asked=name_asked, requests=_REQUESTS.get(), naming=naming,
                consent=consent, companions=[self._state(scope, row)[1] for row in companions])
            done = self._owner.forget(
                scope, grant, session_id=session_id, memory_id=target.memory_id,
                expected_revision_id=head, expected_content_hash=content_hash,
                intent=prepared.intent_key)
        except QuoteMemError as error:
            if error.code not in ("operation_conflict", "scope_denied", *REFUSALS):
                raise
            state = self._state(scope, target)[0]
            return ForgetStatementOutcomeV1(
                memory_id=target.memory_id,
                outcome="forgotten_earlier" if state == "gone" else "changed")
        _note_ran(done, enforces)
        outcome = ForgetStatementOutcomeV1(
            memory_id=target.memory_id, outcome="verified",
            controller_run_id=done.controller_run_id, receipt_ref=ArtifactId(done.receipt_ref),
            receipt=done.receipt)
        facts = running()
        if verdict_wanted("statement_apply") and not verdict(VerdictInput(
                "statement_apply", None if facts is None else facts.route, scope.scope_id,
                None if facts is None else facts.plan_ref,
                (target.memory_id, *(row.memory_id for row in companions)), facts,
                store=WriterStore(self._writer, self._clock)), True).clear:
            # A hook found something of it left: the memory went, the forget is not complete.
            return outcome.model_copy(update={"outcome": "left_readable"})
        return outcome

    def _state(
        self, scope: ScopeV1, target: ForgetStatementTargetV1,
    ) -> tuple[TargetState, str, str]:
        """A target's state, with the head and content hash its forget binds when pending.

        An earlier target's forget may requote this one on its readable support or drop
        its keywords: the statement the plan bound is unchanged, so the
        target is pending at its new head (``requoted_from``).
        """
        writer = self._writer
        with writer.write_scope():
            item = writer.get_row("item", target.memory_id)
            if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                return "gone", "", ""
            head = writer.get_row("revision", item["current_revision_id"])
            planned = head
            while planned is not None and planned["object_id"] != target.expected_revision_id:
                previous = (None if planned["previous_revision_id"] is None
                            else writer.get_row("revision", planned["previous_revision_id"]))
                planned = (previous if previous is not None and requoted_from(planned, previous)
                           else None)
        if head is None or planned is None or (
                planned["content_hash"] != target.expected_content_hash):
            return "changed", "", ""
        return "pending", head["object_id"], head["content_hash"]

    def _check_unchanged(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1) -> None:
        """Before any target is forgotten, the scope must read as the plan read it.

        Another forget that finished after the prepare moves the scope's ``erase_epoch``. That
        alone does not cancel the plan: it stands when it is still exactly what was prepared
        (`_plan_stands`, by commit sequence): every memory it read, targets and every memory the
        prepare listed, judged allowed, kept as residue or rewords, unchanged since the
        prepare, with the same heads; no byte its sentences and memories quote withheld
        since; no tombstone or memory of its facts written since. A candidate the judge
        passed over may have been erased meanwhile; any other change to one refuses. The plan
        binding seals the epoch, so a forged or replayed plan fails the binding before this,
        and a stale one fails here.
        """
        writer = self._writer
        # A target the prepare read past (a replaced value, or a promoted one, ``_promoted``)
        # need not be current: its own forget checks its head as every target's does. Any
        # other memory the plan read must still be current. Every mode's plan keeps which were
        # past; one without a record has none.
        planned = self._planned(scope, request.plan_binding)
        past, record = planned.past, planned if self._complete() else None
        with writer.write_scope():
            epoch = writer.get_counter(f"erase_epoch:{scope.scope_id}")
            moved = epoch != request.erase_epoch
            if moved and not self._plan_stands(scope, request, record):
                raise QuoteMemError("operation_conflict", "The scope changed since the plan")
            # A candidate the judge read and passed over that another forget erased since
            # (its memory is gone) does not change what the plan forgets; any other change to
            # a candidate does, as does the loss of one the plan acts on.
            acted = _acted_on(request, record)
            for row in request.candidates:
                item = writer.get_row("item", row.memory_id)
                if item is None and moved and row.memory_id not in acted:
                    continue
                if item is None or item["current_revision_id"] != row.revision_id or (
                        item["lifecycle_state"] != "active" and row.memory_id not in past):
                    raise QuoteMemError("operation_conflict", "The scope changed since the plan")

    def _read_at_least(self, request: MemoryForgetStatementRequestV1) -> int:
        """The newest commit among the revisions a statement plan read (its targets' and
        candidates' heads): its prepare read the scope no earlier."""
        revisions = {*(row.expected_revision_id for row in request.targets),
                     *(row.revision_id for row in request.candidates)}
        with self._writer.write_scope():
            rows = self._writer.get_rows("revision", sorted(revisions))
        return max((int(row["commit_seq"]) for row in rows if row is not None), default=0)

    def _plan_stands(self, scope: ScopeV1, request: MemoryForgetStatementRequestV1,
                     record: _PlanRecord | None) -> bool:
        """Whether a plan read at an older ``erase_epoch`` is still exact (`_check_unchanged`).

        A complete workspace's plan stands only with its prepare's record (``held``), so the
        memories the prepare listed are compared too; the targets' heads are compared with
        the plan's expected heads.
        """
        if self._complete() and (record is None or not record.held):
            return False
        writer = self._writer
        for target in request.targets:
            item = writer.get_row("item", target.memory_id)
            head = None if item is None else writer.get_row(
                "revision", item["current_revision_id"])
            if head is None or (item is not None and (
                    item["current_revision_id"] != target.expected_revision_id)) or (
                    head["content_hash"] != target.expected_content_hash):
                return False
        # The candidates the judge passed over are checked by `_check_unchanged`.
        memories = set(_acted_on(request, record))
        digests: set[str] = set()
        entities: set[str] = set()
        for target in request.targets:
            item = writer.get_row("item", target.memory_id)
            if item is not None:
                digests.add(item["statement_digest"])
                if item["entity_id"]:
                    entities.add(item["entity_id"])
        # The read point: the plan's ledger row (its tombstone point was read after the read
        # point, so it stands only if no forget moved the epoch between the two). A plan the
        # ledger does not hold (a workspace that does not forget completely) is read from no
        # later than the newest revision it read: anything changed after its true read point
        # is changed after that too.
        plan = ledger_of(writer, self._clock).plan(scope.scope_id, str(request.plan_binding))
        if plan is not None:
            read_seq = plan.read_seq
            stones = plan.read_tombstone_seq if plan.read_epoch == request.erase_epoch else None
        else:
            read_seq, stones = self._read_at_least(request), None
        with writer.write_scope():
            change = unchanged_since(
                WriterChanges(writer, scope.scope_kind), scope.scope_id, PlanReads(
                    memories=frozenset(memories),
                    spans=tuple((span.evidence_id, span.byte_start, span.byte_end)
                                for span in request.spans),
                    digests=frozenset(digests), entities=frozenset(entities)),
                read_seq=read_seq, read_epoch=request.erase_epoch,
                read_tombstone_seq=stones)
        return change is None


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import (
    _REQUESTS,
    TargetState,
    _note_ran,
    _PlanRecord,
)


def _acted_on(request: MemoryForgetStatementRequestV1, record: _PlanRecord | None) -> set[str]:
    """The memories a statement plan forgets, lists, allows, keeps as residue or rewords."""
    acted = {row.memory_id for row in request.targets}
    if record is not None:
        acted.update(record.listed, record.allowed, record.residue,
                     (plan.memory_id for plan in record.rewordings))
    return acted
