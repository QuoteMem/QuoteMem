"""The forget owner's check that a confirmed plan still matches what is stored."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

from quotemem.core.forget_state import ForgetIntentV1
from quotemem.core.query import ScopeV1
from quotemem.forget_kernel.fence import PlanReads, unchanged_since
from quotemem.store.forget_ledger import WriterChanges
from quotemem.store.forget_owner_base import ForgetOwnerBase
from quotemem.store.withheld_bytes import original_row


class OwnerExact(ForgetOwnerBase):
    """Whether a forget plan is still exact against the store."""

    def _intent_exact(self, scope: ScopeV1, value: ForgetIntentV1,
                      planned: _AdmissionPlan) -> bool:
        """Whether an intent issued at an older ``erase_epoch`` is still exactly its plan.

        The caller has already recomputed the selection at the intent's own epoch (same head,
        content, session, seed and sentences). The plan computed now must also concern only
        rows that no change since the intent's read point touched, ordered by sequence numbers
        (``forget_kernel.fence.unchanged_since``, at the commit, epoch and tombstone point the
        intent read with its selection): every memory it forgets, rewords, replaces or lists,
        every Evidence it withholds or cites, and no tombstone or memory of its facts written
        since. A workspace whose intent did not bind the memories its prepare listed binds
        none, so the plan computed now stands in.
        """
        memories = {*planned.chain, *planned.replacers, *planned.reworded, *planned.rewords,
                    *(value.listed or ()), *(value.allowed or ()),
                    *(reword.memory_id for reword in value.rewordings)}
        if value.memory_id is not None:
            memories.add(value.memory_id)
        spans = [*planned.spans, *value.restating_spans,
                 *(quote for version in planned.versions
                   for quote in version.snapshot.quote_spans)]
        # A source Evidence none of the plan's sentences or quotes points into is read whole.
        quoted = {span.evidence_id for span in spans}
        evidence = {item for version in planned.versions
                    for item in version.source_evidence_ids if item not in quoted}
        digests = {version.snapshot.statement_digest for version in planned.versions}
        entities = set(planned.entity_ids)
        if value.seed is not None and value.seed.entity_id:
            entities.add(value.seed.entity_id)
        if value.read_seq is None:
            return False
        writer = self._writer
        with writer.write_scope():
            # A whole-part selection depended on every other claim sharing
            # that part. Removing one can expand this plan's mask even
            # when the other forget left every shared byte readable.
            for span in spans:
                row = original_row(writer, writer.get_row("evidence", span.evidence_id))
                if (row is not None and span.byte_start == row["byte_start"]
                        and span.byte_end == row["byte_end"]):
                    evidence.add(span.evidence_id)
            change = unchanged_since(
                WriterChanges(writer, scope.scope_kind), scope.scope_id, PlanReads(
                    memories=frozenset(memories), evidence=frozenset(evidence),
                    spans=tuple((span.evidence_id, span.byte_start, span.byte_end)
                                for span in spans),
                    digests=frozenset(digests), entities=frozenset(entities)),
                read_seq=value.read_seq, read_epoch=value.erase_epoch,
                read_tombstone_seq=value.read_tombstone_seq)
        return change is None


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.store.forget_run import _AdmissionPlan
