"""Setting aside a stopped Add cycle, so that the Adds behind it go on.

All Adds of a user stand in one order, and one owner at a time completes the requests at
its front. An owner that waits for its provider keeps its place: nobody could go on. One
that stopped for a reason of its own and gets no further when it is resumed
(``AddScheduler``) is set aside here, whatever stopped it: a refused or malformed reply, an
allowance that ran out, a fault that quarantined the scope.

In one Writer transaction:

- the owner and every unended child of it fail ``input_abandoned``;
- its lease is cancelled (``repair_skip``) and the scope's quarantine, if any, is lifted
  (``owner_lease.adopted_adds``);
- each request the cycle froze and had not completed gets its result, ``skipped``, with the
  counts of what the owner committed (attribution, as a completion counts them);
- the parts of its messages that no owner finished wait beside that result
  (``add_waiting:{scope}:{request_key}``, `AddWaitingV1`).

Nothing committed is lost: the owner's formal commits stand and its pending positions stay
for re-entry. The next Add admits a new cycle once ``owner_lease.cancelled_settled`` proves
this one settled; that cycle's prefix holds none of the requests set aside.

A waiting request is read again by an owner admitted for it alone
(``owner_lease.admit_finalize``, a claim in the transaction that admits the owner), while no
other Add of the user waits. An Add that comes meanwhile soon goes first: that owner is set
aside too (``AddScheduler._give_way``). Its
messages keep their own Evidence rows, with their time and with every part a later forget
withheld, so what was said or forgotten after them acts on them as on any earlier message.
A retry a forget cancels stays a waiting request.

What such an owner learned is checked before the record goes (``AddWaitingV1.unchecked``,
`reread_checked`): against what the user forgot, as after every Add, and by the requests to
forget that came while nobody had read the messages (``forget_request.awaited``).

Privacy comes first: a cycle is not set aside while a tomb, an erasure or a pending privacy
operation holds the scope. An owner that failed its parity check is never set aside, since
its commits cannot be proved.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from quotemem.core.add_outcome import (
    AddWaitingV1,
    CompletedAddOutcomeV1,
    attribute_outcomes,
    with_earlier_items,
)
from quotemem.core.controls import (
    CancelledFinalizeLeaseV1,
    ControlRowV1,
    FinalizeBudgetRefusalV4,
    FinalizeBudgetV2,
    HeldFinalizeLeaseV1,
    PreparingFinalizeLeaseV1,
    ScopeQuarantineV1,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.query import ScopeV1
from quotemem.core.run_inputs import FinalizeOwnerRunInputV1

if TYPE_CHECKING:
    from quotemem.store.owner_pause import OwnerPause
    from quotemem.store.writer import RowWrite, Writer


@dataclass(frozen=True, slots=True)
class SetAside:
    """What setting one cycle aside did: the requests that got a result, how many of them
    wait to be read again, and the provider call that stopped the owner, if one did."""

    requests: int
    waiting: int
    pause: OwnerPause | None


def set_aside_cycle(
    writer: Writer, scope: ScopeV1, owner_run_id: str, *, now: int,
) -> SetAside:
    """Set the scope's stopped cycle aside (the module's transaction).

    The caller holds the Writer mutex and has proved that the owner's pool callbacks joined.

    Args:
        writer: The sole Writer.
        scope: The owner's scope.
        owner_run_id: The stopped owner.
        now: The transaction's trusted clock.

    Returns:
        What was set aside.

    Raises:
        QuoteMemError: ``operation_conflict`` when the lease no longer names the owner's
            cycle; ``binding_mismatch`` for an owner that cannot be proved;
            ``parity_mismatch`` for a parity-failed owner; ``index_rebuilding`` while
            privacy work owns the scope; ``clock_rollback`` for a clock behind the lease.
    """
    from quotemem.core.admission import admission_identity, finalize_admission
    from quotemem.ingestion.finalize_receipts import inspect_finalize_receipts
    from quotemem.store.add_outcome import completion_requests, owner_positions, retried_add
    from quotemem.store.owner_lease import (
        _adopted_cycles,  # pyright: ignore[reportPrivateUsage]
        _paused_owners,  # pyright: ignore[reportPrivateUsage]
        adopted_adds,
        owner_stopped,
    )
    from quotemem.store.owner_pause import OwnerPause, current_pause
    from quotemem.store.read_model import StoreReadModel
    from quotemem.store.request_completion import read_budget
    from quotemem.store.writer import RowWrite

    with writer.write_scope():
        raw = writer.get_control(f"scope_quarantine:{scope.scope_id}")
        receipt = None if raw is None else ControlRowV1.model_validate(raw).value
        raw_lease = writer.get_control(f"lease:finalize:{scope.scope_id}")
        lease = None if raw_lease is None else ControlRowV1.model_validate(raw_lease)
        value = None if lease is None else lease.value
        owner = writer.get_row("run", owner_run_id)
        if lease is None or owner is None or (
            not isinstance(value, PreparingFinalizeLeaseV1 | HeldFinalizeLeaseV1)
            or value.owner_run_id != owner_run_id
        ) or raw is not None and (
            not isinstance(receipt, ScopeQuarantineV1)
            or (receipt.owner_run_id, receipt.finalize_cycle)
            != (owner_run_id, value.lease_generation)
        ):
            raise QuoteMemError("operation_conflict", "The stopped owner no longer holds its cycle")
        family, digest, _ = admission_identity(finalize_admission(
            principal_id=owner["principal_id"], scope=scope, cycle=value.lease_generation,
        ), writer.bind_content)
        if (
            (owner["run_kind"], owner["commit_mode"], owner["target_kind"], owner["target_id"])
            != ("finalize", "orchestrator", "scope", scope.scope_id)
            or (owner["scope_kind"], owner["scope_id"]) != (scope.scope_kind, scope.scope_id)
            or owner["parent_run_id"] is not None or owner["run_generation"] != 0
            or (owner["idempotency_key"], owner["admission_digest"]) != (family, digest)
            or lease.updated_by_run_id != owner_run_id
        ):
            raise QuoteMemError("binding_mismatch", "A stopped owner lost its original cycle")
        if (owner["status"], owner["failure_code"]) == ("manual_attention", "parity_mismatch"):
            raise QuoteMemError("parity_mismatch", "A parity-failed owner is never set aside")
        if owner["status"] != "running" and not owner_stopped(owner):
            raise QuoteMemError("binding_mismatch", "Only a running or stopped owner is set aside")
        reader = writer.indexed_reader()
        if writer.get_control(f"tomb:{scope.scope_id}") is not None or (
            reader.scope_fences(scope.scope_id) or reader.pending_privacy(scope.scope_id, limit=1)
        ):
            raise QuoteMemError("index_rebuilding", "Privacy settlement comes first")
        if now < value.heartbeat_at:
            raise QuoteMemError("clock_rollback", "The clock regressed behind the owner's lease")
        budget = read_budget(writer, scope, owner_run_id)
        budget_value = None if budget is None else budget.value
        if not isinstance(budget_value, FinalizeBudgetV2 | FinalizeBudgetRefusalV4):
            raise QuoteMemError("binding_mismatch", "A stopped owner lost its allowance")
        # The cycle's requests: its frozen input's receipts, or, before it froze,
        # every request ordered before its admission (``request_completion.budget_row``).
        cutoff = budget_value.accepted_prefix_commit_seq
        if owner["input_ref"] is not None:
            selected = writer.read_logical(owner["input_ref"], "run_input")
            if not isinstance(selected, FinalizeOwnerRunInputV1):
                raise QuoteMemError("binding_mismatch", "A stopped owner lost its frozen input")
            cutoff = selected.receipt_high_watermark
        census = inspect_finalize_receipts(
            writer, scope, receipt_high_watermark=cutoff, check=lambda: None,
        )
        retried = retried_add(writer, scope, owner_run_id)
        split = completion_requests(writer, scope, census.past, check=lambda: None,
                                    retried=retried)
        positions = owner_positions(writer, owner_run_id, split, admitted=(), refused=())
        completed = attribute_outcomes(
            positions, pending=split.pending, finished=split.finished, cause=split.cause,
        )
        rows: list[RowWrite] = [RowWrite("run", writer.parse_row("run", dict(
            owner, status="failed", failure_code="input_abandoned", updated_at=now,
            finished_at=now,
        )))]
        after: str | None = None
        while page := reader.run_children(owner_run_id, after=after):
            for child in page:
                if (child["scope_kind"], child["scope_id"]) != (scope.scope_kind, scope.scope_id):
                    raise QuoteMemError("binding_mismatch", "A stopped owner has a foreign child")
                if child["status"] not in {"succeeded", "failed"}:
                    rows.append(RowWrite("run", writer.parse_row("run", dict(
                        child, status="failed", failure_code="input_abandoned",
                        updated_at=now, finished_at=now,
                    ))))
            after = page[-1]["object_id"]
        cancelled = CancelledFinalizeLeaseV1(
            state="cancelled", lease_generation=value.lease_generation,
            owner_run_id=owner_run_id, writer_epoch=value.writer_epoch,
            heartbeat_at=value.heartbeat_at, cancelled_from=value.state, cancelled_at=now,
            cancel_reason="repair_skip",
        )
        rows.append(RowWrite("control", writer.materialize_control(
            lease.key, cancelled.model_dump(mode="json"), lease.version + 1, now, owner_run_id,
        )))
        pause = OwnerPause("extract", "schema_invalid", None) if isinstance(
            budget_value, FinalizeBudgetRefusalV4) else current_pause(writer, owner_run_id)
        if pause is None and raw is None and retried is not None and retried.stage is not None:
            # Nothing went wrong with an owner that ends for the Adds behind it.
            pause = OwnerPause(retried.stage, retried.error_class, retried.status)
        # A provider that was out for all says nothing of the message, so that try does not
        # count. A rate limit can be the message's own, however long it lasts.
        counts = pause is None or not pause.outage or pause.error_class == "rate_limited"
        finished = finished_parts(writer, owner_run_id)
        gone = [] if raw is None else [raw]
        waiting = 0
        for request in completed:
            key = f"add_outcome:{scope.scope_id}:{request.request_key}"
            earlier = retried if retried is not None and (
                retried.request_key == request.request_key) else None
            result = with_earlier_items(request, earlier)
            previous = writer.get_control(key)
            rows.append(RowWrite("control", writer.materialize_control(
                key, CompletedAddOutcomeV1(
                    state="skipped", request_key=request.request_key,
                    completed_by_run_id=owner_run_id, recovery_count=budget_value.recovery_count,
                    outcome=result.outcome,
                ).model_dump(mode="json"),
                0 if previous is None else ControlRowV1.model_validate(previous).version + 1,
                now, owner_run_id,
            )))
            parts = (split.parts_of(request.request_key) if earlier is None
                     else earlier.evidence_ids)
            unread = sorted(set(parts) - finished)
            # What a reread committed before it stopped is checked too.
            unchecked = None if earlier is None else earlier.any_part if positions else (
                earlier.unchecked)
            held = writer.get_control(f"add_waiting:{scope.scope_id}:{request.request_key}")
            if not unread and unchecked is None:
                gone += [] if held is None else [held]
                continue
            waiting += bool(unread)
            rows.append(waiting_row(writer, scope, AddWaitingV1(
                request_key=request.request_key, evidence_ids=unread,
                since=owner["created_at"] if earlier is None else earlier.since,
                tried_at=max(owner["updated_at"], budget_value.admitted_at)
                if earlier is None or counts else earlier.since,
                tries=1 if earlier is None else earlier.tries - (not counts),
                stage=None if pause is None else pause.stage,
                error_class=None if pause is None else pause.error_class,
                status=None if pause is None else pause.status,
                owner_run_id=None if earlier is None else owner_run_id, items=result.items,
                unchecked=unchecked,
            ), owner_run_id, now))
        if raw is not None:
            writer_lease = writer.get_control("lease:writer")
            if writer_lease is None:
                raise QuoteMemError("lease_lost", "Setting aside lost the process Writer epoch")
            rows += adopted_adds(writer, scope, writer_lease["value"]["writer_epoch"])
        _, plan = writer.plan_rows(rows, None)
        if gone:
            writer.plan_deletes(plan, [("control", row) for row in gone])
        writer.write_plan(plan)
        _adopted_cycles(writer).pop(scope.scope_id, None)
        _paused_owners(writer).pop(owner_run_id, None)
        publisher = StoreReadModel.get(writer)
        if publisher is not None:
            publisher.publish_finalize_cancelled(
                writer, scope, owner_run_id, value.lease_generation, value.writer_epoch,
            )
        writer._finalize_tickets.pop(owner_run_id, None)  # pyright: ignore[reportPrivateUsage]
        # As a release does: the in-memory admission order no longer holds this owner as
        # running, so the user's next Add admits its cycle in this lifetime.
        writer.add_admission.owner_released(scope.scope_id)
        drop_unsettled_extraction_records(writer, owner_run_id)
    return SetAside(len(completed), waiting, pause)


def waiting_row(
    writer: Writer, scope: ScopeV1, value: AddWaitingV1, run_id: str, now: int,
) -> RowWrite:
    """New memories from unread parts wait for the first check of any saved request."""
    from quotemem.store.forget_request import awaited
    from quotemem.store.read_model import StoreReadModel
    from quotemem.store.writer import RowWrite

    key = f"add_waiting:{scope.scope_id}:{value.request_key}"
    previous = writer.get_control(key)
    if value.unchecked and previous is not None and not previous["value"].get("unchecked"):
        parts: set[str] = set(previous["value"]["evidence_ids"])
        added = {memory for item in value.items
                 if item.position_key[0] == run_id and item.category == "added"
                 and any(span.evidence_id in parts for span in item.quote_spans)
                 for memory in item.memory_ids}
        if added and awaited(writer, scope, value.request_key, run_id):
            publisher = StoreReadModel.get(writer)
            if publisher is not None:
                new = publisher.unpublished_memories(scope, run_id, added)
                value = value.model_copy(update={"reviewing": new})
    return RowWrite("control", writer.materialize_control(
        key, value.model_dump(mode="json"),
        0 if previous is None else ControlRowV1.model_validate(previous).version + 1, now, run_id,
    ))


def reread_checked(
    writer: Writer, scope: ScopeV1, waiting: AddWaitingV1, *, now: int, retry: bool = False,
) -> bool:
    """End the first look even on a failed attempt. Keep the check owed across retries.

    Returns:
        Whether nothing is left to check: False while a request that waited for these messages
        (``forget_request.awaited``) is not carried out, or one is in progress, which may have
        looked at the memories before these were stored.
    """
    from quotemem.store.add_outcome import waiting_add
    from quotemem.store.forget_request import awaited, in_progress

    with writer.write_scope():
        if waiting_add(writer, scope, waiting.request_key) != waiting:
            return True
        # Discovery can run before the service attaches the check at startup.
        if not retry and awaited(writer, scope, waiting.request_key, waiting.owner_run_id):
            return False
        retry = retry or in_progress(writer, scope, now)
        if retry and not waiting.reviewing:
            return False
        if (retry or waiting.evidence_ids) and waiting.owner_run_id is not None:
            left = waiting.model_copy(update={
                "unchecked": waiting.unchecked if retry else None, "reviewing": []})
            _, plan = writer.plan_rows(
                [waiting_row(writer, scope, left, waiting.owner_run_id, now)], None)
            writer.write_plan(plan)
        else:
            writer.delete_controls([f"add_waiting:{scope.scope_id}:{waiting.request_key}"])
    return not retry


def finished_parts(writer: Writer, owner_run_id: str) -> frozenset[str]:
    """The Evidence parts whose unit the owner finished: its reply gave facts, and each of
    them has its candidate row. A unit without a fact is not told apart from one whose facts
    were never written, so it is read again."""
    from quotemem.core.extraction_context import ExtractContextV2
    from quotemem.core.proposal import ProposalV2

    settled = _settled_positions(writer, owner_run_id)
    owed = {body.position_key[1]
            for _, body in writer.find_logical_candidates(owner_run_id, "proposal_snapshot")
            if isinstance(body, ProposalV2) and body.position_key not in settled}
    done = {unit for _, unit, _ in settled} - owed
    return frozenset(
        member.evidence_id
        for _, body in writer.find_logical_candidates(owner_run_id, "decision_set")
        if isinstance(body, ExtractContextV2) and body.unit.unit_no in done
        for member in body.unit.member_bindings
    )


def _settled_positions(writer: Writer, owner_run_id: str) -> set[tuple[str, int, int]]:
    """The owner's own positions that have a candidate row, from its commit journals."""
    from quotemem.core.commit_plan import CommitJournalV1

    settled: set[tuple[str, int, int]] = set()
    for _reference, body in writer.find_logical_candidates(owner_run_id, "write_set"):
        if not isinstance(body, CommitJournalV1) or body.owner_run_id != owner_run_id:
            continue
        for written in body.written:
            if written.kind != "candidate":
                continue
            row = writer.get_row("candidate", written.object_id)
            if row is not None and row["owner_run_id"] == owner_run_id:
                settled.add((owner_run_id, int(row["unit_no"]), int(row["position"])))
    return settled


def unsettled_extraction_records(writer: Writer, owner_run_id: str) -> frozenset[str]:
    """The stored extraction outputs of every unit of the owner that settled nothing.

    A unit with any candidate row keeps all its records: a published or pending
    position cites its proposal, and re-entry and History read them. Of every
    other unit, the extraction replies, the proposals and the statement
    embeddings that only those proposals use are selected.

    Args:
        writer: The sole Writer (read only).
        owner_run_id: The ended Add owner.

    Returns:
        The records' logical ids.

    Raises:
        QuoteMemError: ``binding_mismatch`` for a record of another shape.
    """
    from quotemem.core.extraction_context import ExtractContextV2
    from quotemem.core.inference import StoredInferenceOutput
    from quotemem.core.proposal import ProposalV2
    from quotemem.core.semantic_embedding import StatementEmbeddingV1

    settled = {unit for _, unit, _ in _settled_positions(writer, owner_run_id)}
    units: dict[str, int] = {}
    for _reference, body in writer.find_logical_candidates(owner_run_id, "decision_set"):
        if isinstance(body, ExtractContextV2):
            units[body.input_digest] = body.unit.unit_no
    found: set[str] = set()
    for reference, body in writer.find_logical_candidates(owner_run_id, "llm_output"):
        if not isinstance(body, StoredInferenceOutput):
            raise QuoteMemError("binding_mismatch", "An Add owner stored another reply variant")
        unit = units.get(body.input_digest)
        if body.purpose == "extract" and unit is not None and unit not in settled:
            found.add(reference)
    kept: set[str] = set()
    for reference, body in writer.find_logical_candidates(owner_run_id, "proposal_snapshot"):
        if not isinstance(body, ProposalV2):
            raise QuoteMemError("binding_mismatch", "An Add owner stored another proposal variant")
        if body.position_key[1] in settled:
            kept |= {use.ref for use in (body.statement_embedding, body.cue_embedding)
                     if use is not None}
        else:
            found.add(reference)
    for reference, body in writer.find_logical_candidates(owner_run_id, "semantic_embedding"):
        if not isinstance(body, StatementEmbeddingV1):
            raise QuoteMemError("binding_mismatch", "An Add owner stored another embedding variant")
        if reference not in kept and not any(
            use[1] in settled for entry in body.entries for use in entry.uses
        ):
            found.add(reference)
    return frozenset(found)


def drop_unsettled_extraction_records(writer: Writer, owner_run_id: str) -> int:
    """Delete ``unsettled_extraction_records`` in bounded delete-only transactions.

    The caller holds the Writer's write scope, after the owner ended. A crash
    between transactions leaves only records no reader needs.

    Returns:
        How many rows were deleted.
    """
    from quotemem.store.finalize_privacy import delete_record_groups
    from quotemem.store.privacy_compensation import record_groups

    return delete_record_groups(writer, record_groups(
        writer, unsettled_extraction_records(writer, owner_run_id),
    ))

