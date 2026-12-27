"""The Add owner's completion: request results, its prefix split and its record.

A request's first result is the copied ``add_outcome:{scope}:{request_key}``
control, written by its completing owner before release and visible only
once that owner succeeded. It never changes after that first completion, so an
exact resend returns the same six counts; only a request whose messages wait
(``add_waiting``, ``store.set_aside``) gets another result, from the owner that reads
them again. ``completion_requests`` splits
an owner's frozen prefix into the requests it completes and those an earlier
owner froze; ``owner_positions`` reads every position the owner settled from its
durable records; the attribution (``core/add_outcome.attribute_outcomes``)
consumes both, and ``record_add_completion`` freezes the resulting completion
record (``result_index:add_completion``) and its results before release
(``store/owner_lease.release_finalize``). ``stored_completion`` finds a record an
interrupted invocation stored but never attached, which its owner then attaches.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import batched, chain
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from quotemem.core.add_outcome import (
    AddCompletionRecordV1,
    AddWaitingV1,
    CompletedAddOutcomeV1,
    PositionOutcome,
)
from quotemem.core.admission import session_request_family
from quotemem.core.commit_plan import CommitJournalV1
from quotemem.core.controls import ControlRowV1
from quotemem.core.entities import MemorySnapshotV2, PositionKey, QuoteSpanV1, ReasonCode
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_records import ErasedProposalV1
from quotemem.core.forget_remainder import remainder_text
from quotemem.core.identity import ArtifactId, ContentBindingDigest, control_id
from quotemem.core.log_words import waiting_reason
from quotemem.core.outcome_table import outcome_rule
from quotemem.core.proposal import ProposalV2
from quotemem.core.query import ScopeV1
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.run_inputs import PrivacyPosition, SessionDurableRunInputV1
from quotemem.ingestion.authorization import check_add_grant
from quotemem.store.extraction_erasure import erased_extraction_records
from quotemem.store.metadata import StrictModel
from quotemem.store.offline import ExistingStore
from quotemem.store.row_cache import MEMBERSHIP_ANY, MISSING, membership_family, membership_key

if TYPE_CHECKING:
    from quotemem.ingestion.finalize_receipts import FinalizeReceipt
    from quotemem.ingestion.service import AddReceipt
    from quotemem.providers.auth import PrincipalGrant
    from quotemem.store.finalize_ticket import FinalizeLeaseTicket
    from quotemem.store.writer import RowWrite, Writer


def request_key(
    writer: Writer, scope: ScopeV1, session_id: str, request_id: str,
) -> ContentBindingDigest:
    """Bind one external request to its scope-keyed receipt identity."""
    return writer.bind_content("add-request-key", {
        "scope_id": scope.scope_id, "session_id": session_id, "request_id": request_id,
    })


def completed_result(writer: Writer, scope: ScopeV1, key: str) -> CompletedAddOutcomeV1 | None:
    """Return a request's first result once its completing owner has succeeded.

    Raises:
        QuoteMemError: If a stored result changed its request or completion owner.
    """
    raw = writer.get_control(f"add_outcome:{scope.scope_id}:{key}")
    if raw is None:
        return None
    value = _bound_result(raw, key)
    owner = writer.get_row("run", value.completed_by_run_id)
    return value if _result_is_visible(scope, value, owner) else None


def _bound_result(raw: dict[str, Any], key: str) -> CompletedAddOutcomeV1:
    """Validate the result under the exact requested key."""
    value = ControlRowV1.model_validate(raw).value
    if not isinstance(value, CompletedAddOutcomeV1) or value.request_key != key:
        raise QuoteMemError("binding_mismatch", "Add result changed its request binding")
    return value


def _result_is_visible(
    scope: ScopeV1, value: CompletedAddOutcomeV1, owner: dict[str, Any] | None,
) -> bool:
    """Prove the exact completing owner before accepting its recorded result."""
    if owner is None or (owner["scope_kind"], owner["scope_id"], owner["run_kind"]) != (
        scope.scope_kind, scope.scope_id, "finalize",
    ):
        raise QuoteMemError("binding_mismatch", "Add result lost its completion owner")
    if value.state == "skipped":
        # The owner was set aside: it failed ``input_abandoned`` in the same transaction
        # (``store.set_aside``).
        if (owner["status"], owner["failure_code"]) != ("failed", "input_abandoned"):
            raise QuoteMemError("binding_mismatch", "A skipped Add result lost its skipped owner")
        return True
    return (owner["status"], owner["stage"]) == ("succeeded", "release")


def waiting_add(writer: Writer, scope: ScopeV1, key: str) -> AddWaitingV1 | None:
    """What of a request waits to be read again (``store.set_aside``), or None."""
    raw = writer.get_control(f"add_waiting:{scope.scope_id}:{key}")
    return None if raw is None else waiting_value(raw)


def waiting_value(raw: Mapping[str, Any]) -> AddWaitingV1:
    """The waiting record of one stored ``add_waiting`` row."""
    value = ControlRowV1.model_validate(raw).value
    if not isinstance(value, AddWaitingV1):
        raise QuoteMemError("binding_mismatch", "A waiting record changed its contract")
    return value


def words_left(writer: Writer, waiting: AddWaitingV1) -> bool:
    """Whether anything of the waiting parts may still be read, or a deletion or a forget
    took all of it."""
    return any(
        row is not None and row["state"] == "active" and remainder_text(
            row["text"], row["byte_start"],
            ((span["byte_start"], span["byte_end"]) for span in row["withheld_spans"] or ()))
        for row in writer.get_rows("evidence", waiting.evidence_ids))


def words_taken_since(writer: Writer, scope_id: str, at: int) -> bool:
    """Whether a deletion or a forget changed what may be read of the scope at ``at`` or
    later."""
    return any(row is not None and row["updated_at"] >= at for row in (
        writer.get_control(f"erase_epoch:{scope_id}"),
        writer.get_control(f"consent_epoch:{scope_id}")))


def _waiting_rows(writer: Writer, scope: ScopeV1) -> Iterator[dict[str, Any]]:
    reader = writer.indexed_reader()
    after: str | None = None
    while rows := reader.scope_family_controls("add_waiting", scope.scope_id, after=after):
        yield from rows
        after = rows[-1]["key"]


def waiting_of(writer: Writer, scope: ScopeV1) -> list[AddWaitingV1]:
    """The user's requests with messages that wait to be read again or to be checked."""
    return [waiting_value(raw) for raw in _waiting_rows(writer, scope)]


def awaiting_review(writer: Writer | ExistingStore, scope: ScopeV1) -> frozenset[str]:
    """New memories a saved request has yet to check. A change to the queue ends the scan."""
    family = f"add_waiting:{scope.scope_id}"
    if isinstance(writer, ExistingStore):
        return frozenset(memory for raw in writer.controls(f"{family}:")
                         for memory in waiting_value(raw).reviewing)
    memo = writer.scan_memo()
    key = ("awaiting-review", family)
    kept = memo.lookup(key)
    if kept is not MISSING:
        return kept
    token = writer.storage_epoch
    proof = [MEMBERSHIP_ANY, membership_family("control"), membership_key("control", family)]
    found: set[str] = set()
    for raw in _waiting_rows(writer, scope):
        proof.append(("control", raw["object_id"]))
        if raw["value"].get("reviewing"):
            found.update(waiting_value(raw).reviewing)
    frozen = frozenset(found)
    memo.store(key, token, proof, frozen)
    return frozen


def left_unread(writer: Writer, scope: ScopeV1, owner_run_id: str) -> bool:
    """Whether the owner ended with messages it could not read."""
    return any(raw["updated_by_run_id"] == owner_run_id and raw["value"]["evidence_ids"]
               for raw in _waiting_rows(writer, scope))


def later_add_read(writer: Writer, scope: ScopeV1, since: int) -> bool:
    """Whether the owner that completed last began after ``since`` and read a new Add: one
    whose first result it wrote, and nothing of which waits."""
    raw = writer.get_control(f"add_completion:{scope.scope_id}")
    if raw is None:
        return False
    owner = writer.get_row("run", raw["value"]["owner_run_id"])
    if owner is None or owner["status"] != "succeeded" or owner["created_at"] <= since:
        return False
    record = writer.read_logical(raw["value"]["result_ref"], "result_index")
    return isinstance(record, AddCompletionRecordV1) and any(
        not request.unread and result is not None and result["version"] == 0
        for request in record.completed_requests
        for result in [writer.get_control(f"add_outcome:{scope.scope_id}:{request.request_key}")])


def retried_add(writer: Writer, scope: ScopeV1, owner_run_id: str) -> AddWaitingV1 | None:
    """The waiting request the owner was admitted to read again, or did, or None for an owner
    of newly ordered requests."""
    return next((waiting_value(raw) for raw in _waiting_rows(writer, scope)
                 if raw["value"]["owner_run_id"] == owner_run_id), None)


def completes(writer: Writer, scope: ScopeV1, key: str, owner_run_id: str) -> bool:
    """Whether a request is the owner's to complete: it has no visible result, or the owner
    was admitted to read what waits of it."""
    if completed_result(writer, scope, key) is None:
        return True
    waiting = waiting_add(writer, scope, key)
    return waiting is not None and waiting.owner_run_id == owner_run_id


def read_add_outcome(
    writer: Writer, scope: ScopeV1, receipt: AddReceipt, *, grant: PrincipalGrant,
    clock: Callable[[], int],
) -> CompletedAddOutcomeV1 | None:
    """Point-read the exact accepted request; newer scope work cannot change it."""
    with writer.mutex:
        writer.validate_storage_owner()
        check_add_grant(grant, scope, clock())
        if writer.is_scope_quarantined(scope.scope_id):
            raise QuoteMemError("scope_quarantined", "Completed Add scope requires explicit repair")
        run = writer.get_row("run", receipt.run_id)
        if run is None or (run["scope_kind"], run["scope_id"]) != (
            scope.scope_kind, scope.scope_id,
        ):
            raise QuoteMemError("binding_mismatch", "Add result requires its reception owner")
        selected = writer.read_logical(run["input_ref"], "run_input")
        if not isinstance(selected, SessionDurableRunInputV1) or (
            selected.visibility_commit_seq != receipt.visibility_commit_seq
        ):
            raise QuoteMemError("binding_mismatch", "Add result changed its durable receipt")
        return completed_result(writer, scope, selected.request_key)


def is_read_again(writer: Writer, scope: ScopeV1, receipt: AddReceipt) -> bool:
    """Whether the owner that read the request's waiting messages has written its next result
    and not released yet: the earlier one is replaced, the next one not visible."""
    with writer.mutex:
        run = writer.get_row("run", receipt.run_id)
        selected = None if run is None else writer.read_logical(run["input_ref"], "run_input")
        return isinstance(selected, SessionDurableRunInputV1) and writer.get_control(
            f"add_outcome:{scope.scope_id}:{selected.request_key}") is not None and (
            completed_result(writer, scope, selected.request_key) is None)


def read_completed_add(
    writer: Writer, scope: ScopeV1, session_id: str, request_id: str,
) -> CompletedAddOutcomeV1 | None:
    """Return one request's first visible result for completion inspection.

    The caller holds the Writer mutex and has already checked its grant.
    """
    writer.validate_storage_owner()
    return completed_result(writer, scope, request_key(writer, scope, session_id, request_id))


def read_admitted_add(
    writer: Writer, scope: ScopeV1, session_id: str, request_id: str,
) -> CompletedAddOutcomeV1 | None:
    """Return one acknowledged Add's result, under its own id or a re-admission's.

    A forget that overtook the Add left its result under a derived request id
    (``core/readmission.py``); the first id with a visible result answers. The caller
    holds the Writer mutex and has already checked its grant.
    """
    for admitted in admitted_request_ids(request_id):
        found = read_completed_add(writer, scope, session_id, admitted)
        if found is not None:
            return found
    return None


def read_waiting_add(
    writer: Writer, scope: ScopeV1, session_id: str, request_id: str,
) -> AddWaitingV1 | None:
    """What of one acknowledged Add waits to be read again, under its own id or a
    re-admission's, also while its next result has no reader yet. The caller holds the
    Writer mutex and has already checked its grant."""
    return next((found for admitted in admitted_request_ids(request_id) if (
        found := waiting_add(writer, scope, request_key(
            writer, scope, session_id, admitted))) is not None), None)


def received_privacy(
    writer: Writer, scope: ScopeV1, session_id: str, request_id: str,
) -> PrivacyPosition | None:
    """The position of the privacy-data switch that the receipt of an ordered Add keeps; None
    when it keeps none.

    Raises:
        QuoteMemError: ``binding_mismatch`` when the request has no receipt.
    """
    with writer.mutex:
        run = writer.indexed_reader().latest_run(
            "session_ingestion", session_request_family(scope, session_id, request_id))
        receipt = None if run is None else writer.read_logical(run["input_ref"], "run_input")
        if not isinstance(receipt, SessionDurableRunInputV1):
            raise QuoteMemError("binding_mismatch", "An extracted Add lost its receipt")
        return receipt.privacy_data


type RequestCoordinate = tuple[str, str]
"""One accepted request: ``(session_id, request_id)``."""


@dataclass(frozen=True, slots=True)
class OwnerRequests:
    """An owner's frozen prefix split by first completion.

    Attributes:
        keys: Every prefix request's receipt identity, by its coordinates.
        order: Each request's reception position, its ordering commit and
            coordinates, by receipt identity.
        sources: Each prefix Evidence row's request, by Evidence id.
        pending: The requests without a visible result, and the one it reads again: this
            owner completes them.
        finished: The requests whose first result an earlier owner froze.
        cause: The newest pending request in reception order, the Add whose
            processing caused this owner's effects; None when it completes none.
    """

    keys: Mapping[RequestCoordinate, ContentBindingDigest]
    order: Mapping[ContentBindingDigest, tuple[int, RequestCoordinate]]
    sources: Mapping[str, ContentBindingDigest]
    pending: frozenset[ContentBindingDigest]
    finished: frozenset[ContentBindingDigest]
    cause: ContentBindingDigest | None

    def parts_of(self, key: str) -> list[str]:
        """The Evidence parts of one prefix request."""
        return [part for part, request in self.sources.items() if request == key]

    def newest(self, evidence_ids: Iterable[str]) -> ContentBindingDigest:
        """Return the newest request among one position's own source spans.

        A position refused at admission has no admitted span; its unit's fresh
        sources name its request.

        Raises:
            QuoteMemError: ``binding_mismatch`` when a source lies outside the owner's
                prefix or no source is named.
        """
        requests: set[ContentBindingDigest] = set()
        for evidence_id in evidence_ids:
            key = self.sources.get(evidence_id)
            if key is None:
                raise QuoteMemError(
                    "binding_mismatch", "A position's source lies outside the owner prefix",
                )
            requests.add(key)
        if not requests:
            raise QuoteMemError("binding_mismatch", "A position's attribution names no source")
        return max(requests, key=self.order.__getitem__)


def _with_visible_results(
    writer: Writer, scope: ScopeV1, keys: Iterable[ContentBindingDigest], *,
    check: Callable[[], None],
) -> set[ContentBindingDigest]:
    """The requests among ``keys`` that have a visible result, read outside the Writer mutex.

    Whether a request's result is visible is a function of its result row and that
    row's owner Run. It is kept per request while the journal proves both unchanged,
    so an Add reads the rows of the requests whose state may have changed, not the
    result of every earlier request of its scope.
    """
    finished: set[ContentBindingDigest] = set()
    memo = writer.binding_memo()
    unread: list[ContentBindingDigest] = []
    for key in keys:
        kept = memo.lookup(("add-result-visible", scope.scope_kind, scope.scope_id, key))
        if kept is MISSING:
            unread.append(key)
        elif kept:
            finished.add(key)
    for batch in batched(unread, 128):
        check()
        token = writer.storage_epoch
        identities = [control_id(f"add_outcome:{scope.scope_id}:{key}") for key in batch]
        controls = writer.get_rows("control", identities)
        results = {key: _bound_result(row, key)
                   for key, row in zip(batch, controls, strict=True) if row is not None}
        owner_ids = list(dict.fromkeys(result.completed_by_run_id for result in results.values()))
        owners = dict(zip(owner_ids, writer.get_rows("run", owner_ids), strict=True))
        for key, identity in zip(batch, identities, strict=True):
            result = results.get(key)
            visible = result is not None and _result_is_visible(
                scope, result, owners[result.completed_by_run_id])
            proof = [MEMBERSHIP_ANY, ("control", identity)]
            if result is not None:
                proof.append(("run", result.completed_by_run_id))
            memo.store(("add-result-visible", scope.scope_kind, scope.scope_id, key),
                       token, proof, visible, value_bytes=64)
            if visible:
                finished.add(key)
    return finished


def stored_adds(
    writer: Writer, scope: ScopeV1, requests: Iterable[RequestCoordinate],
) -> set[RequestCoordinate]:
    """Those acknowledged Adds of one scope that have a result, as `read_admitted_add` finds
    it; read outside the Writer mutex. The caller has already checked its grant."""
    writer.probe_storage_owner()
    keys = {(session_id, request_id): [
        request_key(writer, scope, session_id, admitted)
        for admitted in admitted_request_ids(request_id)]
        for session_id, request_id in requests}
    visible = _with_visible_results(
        writer, scope, dict.fromkeys(chain.from_iterable(keys.values())),
        check=writer.probe_storage_owner)
    return {request for request, own in keys.items() if not visible.isdisjoint(own)}


@dataclass(frozen=True, slots=True)
class SourceAdd:
    """A visible result can still have individual parts waiting to be read again."""

    finished: bool
    waiting: frozenset[str] = frozenset()
    reason: str | None = None


def source_adds(
    writer: Writer, scope: ScopeV1, requests: Iterable[RequestCoordinate], *,
    owner: str | None, capped: bool,
) -> dict[RequestCoordinate, SourceAdd]:
    """Read a page's distinct Adds in batches. Evidence already names the admitted ids.

    The same result and release proof as `stored_adds` covers both normal and skipped
    owners. A saved result alone does not settle the parts left in `add_waiting`.
    """
    from quotemem.store.owner_pause import current_pause

    keys = {request_key(writer, scope, *pair): pair for pair in set(requests)}
    finished = _with_visible_results(writer, scope, keys, check=writer.probe_storage_owner)
    pause = current_pause(writer, owner) if owner and len(finished) < len(keys) else None
    stopped = None if pause is None else waiting_reason(
        pause.error_class, pause.status, capped=capped)
    results: dict[RequestCoordinate, SourceAdd] = {}
    for batch in batched(keys, 128):
        ids = [control_id(f"add_waiting:{scope.scope_id}:{key}") for key in batch]
        for key, row in zip(batch, writer.get_rows("control", ids), strict=True):
            record = None if row is None else waiting_value(row)
            if record is not None and record.request_key != key:
                raise QuoteMemError("binding_mismatch", "A waiting Add changed its request")
            done = key in finished
            if record is not None and record.evidence_ids:
                results[keys[key]] = SourceAdd(
                    done, frozenset(record.evidence_ids),
                    waiting_reason(record.error_class, record.status))
            else:
                results[keys[key]] = SourceAdd(done, reason=None if done else stopped)
    return results


def completion_requests(
    writer: Writer, scope: ScopeV1, receipts: Iterable[FinalizeReceipt], *,
    check: Callable[[], None], retried: AddWaitingV1 | None = None,
) -> OwnerRequests:
    """Split an owner's frozen prefix into the requests it completes and frozen ones.

    A request without a visible first result is pending: this owner completes
    it. A request an earlier succeeded owner completed keeps its result, which
    froze at that first completion. A request set aside keeps its result for every
    owner but the one admitted to read it again.

    Args:
        writer: The sole Writer, read outside its mutex.
        scope: The owner's exact scope.
        receipts: Every accepted request at or below the owner's receipt cutoff
            (``inspect_finalize_receipts(...).past``).
        check: Caller lifetime check between reads.
        retried: The waiting request this owner was admitted for (`retried_add`).

    Returns:
        The split, with each request's reception order and Evidence rows.

    Raises:
        QuoteMemError: ``parity_mismatch`` when the prefix repeats a request, an
            Evidence row, or a receipt lacks its one ordering binding.
    """
    keys: dict[RequestCoordinate, ContentBindingDigest] = {}
    order: dict[ContentBindingDigest, tuple[int, RequestCoordinate]] = {}
    sources: dict[str, ContentBindingDigest] = {}
    for receipt in receipts:
        check()
        coordinate = receipt.session_id, receipt.request_id
        # The receipt's own decoded values (``FinalizeReceipt.visibility``, ``parts``):
        # every Add reads every earlier receipt here, twice.
        visibility = receipt.visibility
        if coordinate in keys or len(visibility) != 1:
            raise QuoteMemError("parity_mismatch",
                                "Owner prefix repeats or lost an accepted request")
        key = request_key(writer, scope, *coordinate)
        keys[coordinate] = key
        order[key] = visibility[0], coordinate
        for part in receipt.parts:
            if sources.setdefault(part.object_id, key) != key:
                raise QuoteMemError("parity_mismatch", "Owner prefix repeats a source row")
    finished = _with_visible_results(writer, scope, order, check=check)
    if retried is not None:
        finished.discard(retried.request_key)
    pending = order.keys() - finished
    return OwnerRequests(
        keys=MappingProxyType(keys), order=MappingProxyType(order),
        sources=MappingProxyType(sources), pending=frozenset(pending),
        finished=frozenset(finished),
        cause=max(pending, key=order.__getitem__) if pending else None,
    )


def owner_positions(
    writer: Writer, owner_run_id: str, requests: OwnerRequests, *,
    admitted: Collection[PositionKey],
    refused: Iterable[tuple[PositionKey, ReasonCode, Sequence[str]]],
) -> list[PositionOutcome]:
    """Read every position the owner settled from its durable records.

    The owner's create-once commit journals (``CommitJournalV1``) name
    every candidate row its settlement, rejection and component transactions
    wrote, in both rounds and across its invocations: what settlement decided
    before the judge (the unresolved primaries), each round's
    final code, the duplicates written with their representative and
    the re-entered rows it touched or settled. A position's final
    disposition is its row as it stands now, so a resumed owner counts what it
    committed before its stop, a component its replay skips included. A
    re-entered position of an earlier owner counts only with a formal effect,
    its other dispositions staying with its frozen receipt. A position
    admission refused has no row; its unit's sources name its request.
    An item's anchors are entity ids only: a written version's anchors
    after the entity verdict, else the row's resolved primary. Every input is
    durable, so an invocation that repeats a completion computes it again
    exactly.

    Args:
        writer: The sole Writer.
        owner_run_id: The completing owner.
        requests: Its prefix split (``completion_requests``), which names each
            position's newest own request in reception order.
        admitted: Every position the owner admitted; each must have its row.
        refused: Each position admission refused, with its code and its unit's
            fresh Evidence parts.

    Returns:
        One outcome per position, refused ones included, sorted by position.

    Raises:
        QuoteMemError: ``binding_mismatch`` when an admitted position has no row or
            a position's sources lie outside the owner's prefix;
            ``reference_missing`` for a journaled row or version that is gone.
    """
    rows: dict[PositionKey, dict[str, Any]] = {}
    for _reference, body in writer.find_logical_candidates(owner_run_id, "write_set"):
        if not isinstance(body, CommitJournalV1) or body.owner_run_id != owner_run_id:
            continue
        for written in body.written:
            if written.kind != "candidate":
                continue
            row = writer.get_row("candidate", written.object_id)
            if row is None:
                raise QuoteMemError("reference_missing", "A journaled candidate row is gone")
            rows[(row["owner_run_id"], row["unit_no"], row["position"])] = row
    if set(admitted) - set(rows):
        raise QuoteMemError("binding_mismatch", "An admitted position has no candidate row")
    positions: list[PositionOutcome] = []
    erased: dict[str, dict[PositionKey, ErasedProposalV1]] = {}
    for key, row in sorted(rows.items()):
        code: ReasonCode = row["reason_code"]
        revision_id: str | None = row["revision_id"]
        if key[0] != owner_run_id and not outcome_rule(code).formal:
            continue
        spans: Sequence[QuoteSpanV1]
        if writer.get_row("artifact", row["proposal_ref"]) is None:
            if key[0] not in erased:
                _replies, erased[key[0]] = erased_extraction_records(writer, key[0])
            metadata = erased[key[0]].get(key)
            if metadata is None or metadata.proposal_ref != row["proposal_ref"]:
                raise QuoteMemError("binding_mismatch", "A candidate lost its proposal accounting")
            spans = metadata.quote_spans
        else:
            proposal = writer.read_logical(row["proposal_ref"], "proposal_snapshot")
            if not isinstance(proposal, ProposalV2):
                raise QuoteMemError("binding_mismatch",
                                    "A candidate's proposal is not a ProposalV2")
            spans = proposal.quote_spans
        if revision_id is not None:
            version = writer.get_row("revision", revision_id)
            if version is None:
                raise QuoteMemError("reference_missing", "A published candidate lost its revision")
            snapshot = MemorySnapshotV2.model_validate(version["snapshot"])
            entities = (snapshot.entity_id, *snapshot.about_entity_ids)
        else:
            entities = () if row["entity_id"] is None else (row["entity_id"],)
        positions.append(PositionOutcome(
            position_key=key, reason_code=code, status=row["status"], revision_id=revision_id,
            request_key=requests.newest(row["evidence_ids"]),
            memory_ids=() if row["memory_id"] is None else (row["memory_id"],),
            target_memory_ids=tuple(row["target_memory_ids"]), entity_ids=entities,
            quote_spans=tuple(sorted({(span.evidence_id, span.byte_start, span.byte_end)
                                      for span in spans})),
            judge_result_ref=row["judge_result_ref"],
        ))
    positions.extend(
        PositionOutcome(position_key=key, reason_code=code, status=None, revision_id=None,
                        request_key=requests.newest(sources))
        for key, code, sources in refused
    )
    return sorted(positions, key=lambda position: position.position_key)


_COMPLETING_STAGES = frozenset({"extract", "settle", "review", "commit"})
"""Owner stages after the frozen input is selected and before release."""


def _owned_control(
    writer: Writer, key: str, value: StrictModel, owner_run_id: str, now: int,
) -> RowWrite:
    """Prepare one owner-written Control as the next version of whatever the key holds."""
    from quotemem.store.writer import RowWrite

    previous = writer.get_control(key)
    version = 0 if previous is None else ControlRowV1.model_validate(previous).version + 1
    return RowWrite("control", writer.materialize_control(
        key, value.model_dump(mode="json"), version, now, owner_run_id,
    ))


def stored_completion(
    writer: Writer, owner_run_id: str, recovery_count: int,
) -> AddCompletionRecordV1 | None:
    """The completion record an interrupted invocation stored but never attached.

    ``record_add_completion`` stores the record's Artifact before the transaction
    that attaches it to the owner, so a process that dies between the two leaves
    it unattached. That record froze the owner's first completion: the owner's
    next invocation attaches it, reusing the put-once Artifact, instead of
    computing another. A record from before an explicit resume carries
    another ``recovery_count`` and is not this attempt's.

    Args:
        writer: The sole Writer.
        owner_run_id: The owner Run that created the record.
        recovery_count: The owner's durable automatic/explicit resume total.

    Returns:
        The stored record, or None.

    Raises:
        QuoteMemError: ``binding_mismatch`` for a stored record naming another owner
            or for more than one record of this attempt.
    """
    found = [record for _, record in writer.find_logical_candidates(owner_run_id, "result_index")
             if isinstance(record, AddCompletionRecordV1)
             and record.recovery_count == recovery_count]
    if len(found) > 1 or any(record.owner_run_id != owner_run_id for record in found):
        raise QuoteMemError("binding_mismatch", "The owner's stored completion cannot be proved")
    return found[0] if found else None


def record_add_completion(
    writer: Writer, ticket: FinalizeLeaseTicket, record: AddCompletionRecordV1, *,
    grant: PrincipalGrant, clock: Callable[[], int],
) -> ArtifactId:
    """Freeze the owner's completion record and its request results, before release.

    The completion. The record is first stored as its put-once
    ``result_index:add_completion`` Artifact (chunked with ``part`` when large)
    in that Artifact's own Writer holds; one Writer scope then writes one
    ``add_outcome:{scope}:{request_key}`` result per completed request, the
    ``add_completion:{scope}`` bookkeeping that release validates, and the owner
    Run's ``result_ref``; the owner moves to ``release``. The results stay
    invisible until release settles the owner (``completed_result``), and a result
    an earlier owner froze is never replaced, except the one of a request this owner was
    admitted to read again. What the owner could not read either is written beside its
    request's result (``add_waiting``); what it read waits no more. Repeating the same
    record writes nothing.

    Args:
        writer: The sole Writer.
        ticket: The held owner's issued cycle.
        record: The owner's record, attributed by ``core/add_outcome.attribute_outcomes``
            over ``completion_requests``.
        grant: The owner principal's grant.
        clock: Trusted millisecond action clock.

    Returns:
        The record's Artifact, now the owner's ``result_ref``.

    Raises:
        QuoteMemError: ``binding_mismatch`` when the record names another owner or
            recovery count, or the owner's allowance is not active;
            ``operation_conflict`` when an earlier owner froze a request's result;
            ``parity_mismatch`` when the owner completed with another record;
            ``invalid_run_transition`` before the owner's frozen input;
            ``lease_lost`` for a lost cycle.
    """
    from quotemem.core.controls import AddCompletionV1, FinalizeBudgetV2, HeldFinalizeLeaseV1
    from quotemem.store.owner_pause import paused_index
    from quotemem.store.request_completion import read_budget
    from quotemem.store.set_aside import waiting_row
    from quotemem.store.writer import RowWrite

    staged: ArtifactId | None = None
    with writer.write_scope():
        run, lease, effect = writer.read_finalize_fences(ticket)
        scope = ScopeV1(scope_kind=run["scope_kind"], scope_id=run["scope_id"])
        staged_at = clock()
        check_add_grant(grant, scope, staged_at, run["principal_id"])
        if not isinstance(lease.value, HeldFinalizeLeaseV1) or ticket.state != "held":
            raise QuoteMemError("lease_lost", "Add completion requires the held owner")
        if record.owner_run_id != ticket.owner_run_id:
            raise QuoteMemError("binding_mismatch", "Completion record names another owner")
        completing = run["result_ref"] is None and run["status"] == "running" and (
            run["input_ref"] is not None and run["stage"] in _COMPLETING_STAGES
        )
    if completing:
        # The record's put-once Artifact is stored in its own short Writer holds
        # before the completing transaction, which then only attaches it. Stored
        # but unattached is what an interrupted completion leaves; the owner's next
        # invocation attaches it (``stored_completion``).
        staged = writer.put_logical_artifact(effect, "result_index", record, created_at=staged_at)
    with writer.write_scope():
        run, lease, effect = writer.read_finalize_fences(ticket)
        scope = ScopeV1(scope_kind=run["scope_kind"], scope_id=run["scope_id"])
        now = clock()
        check_add_grant(grant, scope, now, run["principal_id"])
        if not isinstance(lease.value, HeldFinalizeLeaseV1) or ticket.state != "held":
            raise QuoteMemError("lease_lost", "Add completion requires the held owner")
        if record.owner_run_id != ticket.owner_run_id:
            raise QuoteMemError("binding_mismatch", "Completion record names another owner")
        if run["result_ref"] is not None:
            stored = writer._read_owned_business_artifact(  # pyright: ignore[reportPrivateUsage]
                effect, run["result_ref"], "result_index",
            )
            if stored != record:
                raise QuoteMemError("parity_mismatch", "The owner completed with another record")
            return run["result_ref"]
        if run["status"] != "running" or run["input_ref"] is None or (
            run["stage"] not in _COMPLETING_STAGES
        ):
            raise QuoteMemError("invalid_run_transition",
                                "Add completion requires the frozen input")
        writer.read_bound_input(run)
        budget = read_budget(writer, scope, ticket.owner_run_id)
        if budget is None or not isinstance(budget.value, FinalizeBudgetV2) or (
            budget.value.state != "active"
        ):
            raise QuoteMemError("binding_mismatch", "Add completion requires the owner's allowance")
        if budget.value.recovery_count != record.recovery_count:
            raise QuoteMemError("binding_mismatch", "Completion record predates the owner's repair")
        owner = ticket.owner_run_id
        rows: list[RowWrite] = []
        for request in record.completed_requests:
            if not completes(writer, scope, request.request_key, owner):
                raise QuoteMemError("operation_conflict",
                                    "An earlier owner already froze this result")
            held = writer.get_control(f"add_waiting:{scope.scope_id}:{request.request_key}")
            earlier = None if held is None else waiting_value(held)
            if request.unread or earlier is not None:
                pause = paused_index(writer, owner) if request.unread else None
                failure = None if pause is None else pause[1].provider_failure
                rows.append(waiting_row(writer, scope, AddWaitingV1(
                    request_key=request.request_key, evidence_ids=request.unread,
                    since=run["created_at"] if earlier is None else earlier.since, tried_at=now,
                    tries=1 if earlier is None else earlier.tries, stage="extract",
                    error_class=None if failure is None else failure.error_class,
                    status=None if failure is None else failure.attempts[-1].status_code,
                    owner_run_id=None if earlier is None else owner, items=request.items,
                    unchecked=None if earlier is None else earlier.any_part,
                ), owner, now))
            rows.append(_owned_control(
                writer, f"add_outcome:{scope.scope_id}:{request.request_key}",
                CompletedAddOutcomeV1(
                    request_key=request.request_key, completed_by_run_id=owner,
                    recovery_count=record.recovery_count, outcome=request.outcome,
                ), owner, now,
            ))
        reference = staged if staged is not None and (
            writer.get_row("artifact", staged) is not None
        ) else writer.put_logical_artifact(effect, "result_index", record, created_at=now)
        rows.append(_owned_control(writer, f"add_completion:{scope.scope_id}", AddCompletionV1(
            owner_run_id=owner, result_ref=reference, recovery_count=record.recovery_count,
            request_count=len(record.completed_requests), source_count=0,
        ), owner, now))
        run.update(result_ref=reference, stage="release", updated_at=now)
        rows.append(RowWrite("run", writer.parse_row("run", run)))
        _, plan = writer.plan_rows(rows, effect)
        check_add_grant(grant, scope, clock(), run["principal_id"])
        writer.write_plan(plan)
        return reference
