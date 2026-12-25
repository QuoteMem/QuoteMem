"""Owner recovery: explicit resume, provider-pause selection, cold classification.

This module holds the recovery proofs over the Add owner. It decides; it never
writes by itself. Every durable change runs in the sole Writer through the
``RecoveryStore`` seam, which the owner lease and the Writer bind; the
pool fences come from the scheduler's ``OwnerScheduling``.

- **Counted resume.** At most 33 per owner, each a fresh
  allowance of at most 1,740 seconds from the resume transaction, also after
  the original deadline; only while the scope's privacy epochs equal the owner's
  admitted ones, after a real join of the previous worker, with the lease
  renewed in the same transaction and a clock regression refused as
  ``clock_rollback``. The Add controller may invoke these same proofs for
  the first 32 resumptions; the last remains available for explicit repair.
- **Provider pause.** The only recoverable failure is a provider
  pause of ``source_labels``, ``extract``, ``embedding`` or ``judge``; the
  owner's ``result_index:provider_failure`` is its original stored proof.
- **Cold classification.** A legal state change settles, a recoverable
  interruption is adopted by the same owner under the new Writer epoch with its
  prefix and deadline unchanged, and only an integrity break quarantines its own
  scope.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from quotemem.api.bench_recovery import (
    ProviderFailureKind,
    ProviderFailureV1,
    RecoveryRequestV1,
    RecoveryResponseV1,
    ResumeRequestV1,
    ResumeResponseV1,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import scope_id
from quotemem.core.query import ScopeV1
from quotemem.core.request_budget import DEFAULT_COMPLETION_WORK_BUDGET_MS, MAX_OWNER_RESUMES
from quotemem.service.bench_workers import BenchWork

if TYPE_CHECKING:
    from quotemem.api.completion_recovery import CompletionResumeRequestV3
    from quotemem.ingestion.add_scheduler import OwnerScheduling
    from quotemem.service.bench_workers import RetiredOwnerJoined

MAX_RESUME_ALLOWANCE_MS: Final = DEFAULT_COMPLETION_WORK_BUDGET_MS
"""The longest fresh allowance one explicit resume grants."""

_OWNER_STAGES: Final[frozenset[ProviderFailureKind]] = frozenset(
    {"extract", "embedding", "judge"},
)

_LABEL_CHILD_FAILURES: Final[frozenset[str]] = frozenset(
    {"provider_error", "schema_invalid", "budget_exceeded"},
)
"""Every failure a label child settles with that pauses its owner (``store.source_labels``).

The child's own code says why its one call ended. The owner is paused alike on
each, and its resume goes on with that call's labels ambiguous; a child ended by a
source loss (``stale_evidence``) never pauses.
"""


# ---------------------------------------------------------------- explicit resume


@dataclass(frozen=True, slots=True)
class ResumeAllowance:
    """The counted fresh allowance one proved resume grants its owner.

    Attributes:
        admitted_at: The resume transaction's trusted time.
        deadline_at: ``admitted_at`` plus the allowance; it may follow the
            original deadline.
        recovery_count: The owner's resume count after this resume.
    """

    admitted_at: int
    deadline_at: int
    recovery_count: int


def explicit_resume_allowance(
    *,
    recovery_count: int,
    admitted_epochs: tuple[int, int],
    current_epochs: tuple[int, int],
    heartbeat_at: int,
    now: int,
    allowance_ms: int,
) -> ResumeAllowance:
    """Check one explicit resume's authority and return its fresh allowance.

    The caller holds the Writer's write scope, has validated the pool's actual
    join proof and commits the returned allowance with the renewed lease in one
    transaction. Sends reserved before the resume stay spent.

    Args:
        recovery_count: The owner's resumes so far.
        admitted_epochs: The owner's admitted ``(erase_epoch, consent_epoch)``.
        current_epochs: The scope's current ``(erase_epoch, consent_epoch)``.
        heartbeat_at: The owner's lease heartbeat, the latest trusted time it holds.
        now: The resume transaction's trusted clock.
        allowance_ms: The selected allowance (the request's, or the scope policy's).

    Returns:
        The allowance from ``now``, with the incremented count.

    Raises:
        QuoteMemError: ``operation_conflict`` at the shared resume cap or when the scope's
            privacy authority changed since admission; ``invalid_request`` for an
            allowance outside 1 ms to 1,740 seconds; ``clock_rollback`` when
            ``now`` precedes the lease heartbeat.
    """
    if recovery_count >= MAX_OWNER_RESUMES:
        raise QuoteMemError("operation_conflict",
                            "The owner has used its counted resume allowances")
    if admitted_epochs != current_epochs:
        raise QuoteMemError("operation_conflict", "Explicit resume changed privacy authority")
    if not 1 <= allowance_ms <= MAX_RESUME_ALLOWANCE_MS:
        raise QuoteMemError("invalid_request", "An explicit resume grants at most 1,740 seconds")
    if now < heartbeat_at:
        raise QuoteMemError("clock_rollback", "Explicit resume clock regressed")
    return ResumeAllowance(now, now + allowance_ms, recovery_count + 1)


# ---------------------------------------------------------------- provider pause


def provider_failure(
    owner: Mapping[str, Any], failed: Mapping[str, Any], kind: ProviderFailureKind, *,
    key_refused: bool = False,
) -> ProviderFailureV1 | None:
    """Select the owner's current provider pause from its proved Runs.

    ``failed`` is the Run that wrote the owner's ``result_index:provider_failure``:
    the failed label child for ``source_labels``, the owner itself for
    ``extract``, ``embedding`` and ``judge``. A label call whose key the
    provider refused leaves its child running and the owner indexes the pause
    (``key_refused``): ``failed`` is then that running child.

    Args:
        owner: The owner's current Run row.
        failed: The failed Run's current row.
        kind: The index's call kind.
        key_refused: The label child still runs after a refused key.

    Returns:
        The content-free locator, or None when the owner is not paused on a
        provider failure (it completed, or a resume already moved it on).

    Raises:
        QuoteMemError: ``binding_mismatch`` when the index names a Run that is not
            this owner's failed stage.
    """
    if (owner["status"], owner["failure_code"]) != ("manual_attention", "provider_error"):
        return None
    if kind in _OWNER_STAGES:
        if failed["object_id"] != owner["object_id"]:
            raise QuoteMemError("binding_mismatch", "An owner-run stage failed in another Run")
    elif failed["object_id"] == owner["object_id"] or failed["parent_run_id"] != (
        owner["object_id"]
    ) or not (
        (failed["status"], failed["failure_code"]) == ("running", None) if key_refused else
        failed["status"] == "failed" and failed["failure_code"] in _LABEL_CHILD_FAILURES
    ):
        raise QuoteMemError("binding_mismatch",
                            "A provider pause names no failed child of its owner")
    return ProviderFailureV1(
        owner_run_id=owner["object_id"], child_run_id=failed["object_id"],
        owner_attempt=owner["attempt"], child_attempt=failed["attempt"], kind=kind,
    )


def require_selected(
    selection: ProviderFailureV1 | None, request: ResumeRequestV1,
) -> ProviderFailureV1:
    """Compare all four observed locators before the original proof is consumed.

    Raises:
        QuoteMemError: ``operation_conflict`` when no pause is current or any locator changed.
    """
    if selection is None or (
        selection.owner_run_id, selection.child_run_id,
        selection.owner_attempt, selection.child_attempt,
    ) != (
        request.owner_run_id, request.child_run_id, request.owner_attempt, request.child_attempt,
    ):
        raise QuoteMemError("operation_conflict",
                            "The observed provider pause is no longer current")
    return selection


# ---------------------------------------------------------------- cold classification


type LeaseState = Literal["preparing", "held", "released", "cancelled"]
type RunStatus = Literal["queued", "running", "succeeded", "failed", "manual_attention"]
type ColdAction = Literal["settle", "adopt", "quarantine"]


@dataclass(frozen=True, slots=True)
class ColdOwner:
    """The content-free durable state of one scope's owner at boot step 14.

    Attributes:
        scope_id: The scope.
        lease_state: The ``lease:finalize:{s}`` state.
        lease_owner_run_id: The owner the lease names.
        lease_writer_epoch: The lease's Writer epoch.
        owner_run_id: The owner Run found, or None when it is missing.
        owner_status: The owner Run's status.
        owner_writer_epoch: The owner Run's Writer epoch.
        owner_scope_id: The owner Run's scope.
        current_writer_epoch: This boot's Writer epoch.
        children: ``(status, writer_epoch)`` of each judge and publish child.
        history_proved: Whether the released history validated (finalized
            marker, frozen input digest and baseline) for a released cycle.
    """

    scope_id: str
    lease_state: LeaseState
    lease_owner_run_id: str
    lease_writer_epoch: int
    owner_run_id: str | None
    owner_status: RunStatus | None
    owner_writer_epoch: int | None
    owner_scope_id: str | None
    current_writer_epoch: int
    children: Sequence[tuple[RunStatus, int]] = ()
    history_proved: bool = False


@dataclass(frozen=True, slots=True)
class ColdDisposition:
    """What boot step 14 does with one scope; ``error_code`` only for a quarantine."""

    action: ColdAction
    error_code: Literal["binding_mismatch"] | None = None


_TERMINAL: Final[frozenset[RunStatus]] = frozenset({"succeeded", "failed"})
_LIVE: Final[frozenset[RunStatus]] = frozenset({"queued", "running", "manual_attention"})


def classify_cold_owner(state: ColdOwner) -> ColdDisposition:
    """Classify one scope's owner after a restart.

    A released cycle with its succeeded owner, ended children and proved history
    is a legal state change: settle. A cancelled cycle settles once its
    children ended; its owner did not succeed. A preparing or held cycle is a
    recoverable interruption: the same owner is adopted under the new Writer
    epoch, whether it still ran, was paused or reached its bookkeeping before
    release. So is a released lease before an owner that still runs: the owner's
    end is the release, so the owner holds its cycle again and releases it.
    Anything that cannot be proven quarantines this scope only.

    The epochs are ordered: every child's epoch is at most the owner's, which
    is at most the current Writer's.
    """
    if state.owner_run_id is None or state.owner_status is None or (
        state.owner_writer_epoch is None
    ):
        return _quarantine()
    if state.owner_run_id != state.lease_owner_run_id or state.owner_scope_id != state.scope_id:
        return _quarantine()
    if not state.owner_writer_epoch <= state.current_writer_epoch or not (
        state.lease_writer_epoch <= state.current_writer_epoch
    ) or any(epoch > state.owner_writer_epoch for _, epoch in state.children):
        return _quarantine()
    ended = all(status in _TERMINAL for status, _ in state.children)
    if state.lease_state == "released":
        if state.owner_status == "succeeded" and ended and state.history_proved:
            return ColdDisposition("settle")
        if state.owner_status == "running" and ended:
            return ColdDisposition("adopt")
        return _quarantine()
    if state.lease_state == "cancelled":
        if state.owner_status != "succeeded" and ended:
            return ColdDisposition("settle")
        return _quarantine()
    if state.owner_status in _LIVE or state.owner_status == "succeeded":
        return ColdDisposition("adopt")
    return _quarantine()


def _quarantine() -> ColdDisposition:
    return ColdDisposition("quarantine", "binding_mismatch")


# ---------------------------------------------------------------- explicit recovery


class RecoveryStore(Protocol):
    """The Writer-side seam of explicit recovery (hooks; bound in the merge).

    Every method runs under ``exclusive``; each commit re-validates the selected
    original proof and the pool's join proof inside its own Writer transaction,
    renews the exact lease there and applies ``explicit_resume_allowance``.
    """

    def exclusive(self) -> AbstractContextManager[object]:
        """The sole Writer's mutex."""
        ...

    def authorize(self, scope: ScopeV1) -> None:
        """Check the caller's Add grant for the scope; refuse before any private read."""
        ...

    def paused_failure(self, scope: ScopeV1) -> ProviderFailureV1 | None:
        """The scope owner's current provider pause from its stored proof, or None."""
        ...

    def commit_provider_resume(
        self, scope: ScopeV1, selection: ProviderFailureV1, joined: RetiredOwnerJoined,
        *, request: CompletionResumeRequestV3 | None = None,
    ) -> None:
        """Resume the paused owner on its next attempt in one Writer transaction."""
        ...

    def commit_refused_resume(
        self, scope: ScopeV1, request: CompletionResumeRequestV3, joined: RetiredOwnerJoined,
    ) -> None:
        """Replace the observed refusal and move the owner to its next attempt."""
        ...

    def commit_quarantine_repair(
        self, scope: ScopeV1, request: CompletionResumeRequestV3, joined: RetiredOwnerJoined,
    ) -> None:
        """Lift the scope's quarantine around its owner's explicit resume."""
        ...


class ExplicitRecovery:
    """Explicit recovery of a stopped owner over the scheduler's fences (``OwnerRecovery``).

    The bounded automatic controller reuses this exact proof seam.
    Observation is read-only. A resume selects the same original proof the
    caller observed, retires the owner's submission, proves its callbacks
    actually joined, commits the durable resume and only then releases the
    fence and resubmits the same owner, outside the Writer mutex. A refused
    commit keeps the fence; the owner stays stopped for a later explicit resume.
    """

    def __init__(self, scheduling: OwnerScheduling, store: RecoveryStore) -> None:
        self._scheduling = scheduling
        self._store = store

    def inspect_recovery(self, request: RecoveryRequestV1) -> RecoveryResponseV1:
        """Observe the scope owner's provider pause without reviving it."""
        scope = _user_scope(request.user_id)
        with self._store.exclusive():
            self._store.authorize(scope)
            return RecoveryResponseV1(failure=self._store.paused_failure(scope))

    def resume_recovery(self, request: ResumeRequestV1) -> ResumeResponseV1:
        """Resume the exact observed provider pause through its original owner."""
        scope = _user_scope(request.user_id)
        with self._store.exclusive():
            self._store.authorize(scope)
            selected = require_selected(self._store.paused_failure(scope), request)
            joined = self._join(BenchWork(scope.scope_id, selected.owner_run_id, "finalize"))
            self._store.commit_provider_resume(scope, selected, joined)
        # Outside the Writer mutex, as the scheduler's own resume submits.
        self._scheduling.resume(joined)
        return ResumeResponseV1(selection=selected)

    def resume_provider_paused(self, scope: ScopeV1, request: CompletionResumeRequestV3) -> None:
        """Join the paused owner before committing the observed V3 repair."""
        with self._store.exclusive():
            selected = self._store.paused_failure(scope)
            if selected is None or selected.owner_run_id != request.owner_run_id:
                raise QuoteMemError("operation_conflict", "The observed provider pause changed")
            joined = self._join(BenchWork(scope.scope_id, selected.owner_run_id, "finalize"))
            self._store.commit_provider_resume(scope, selected, joined, request=request)
        self._scheduling.resume(joined)

    def resume_refused(self, scope: ScopeV1, request: CompletionResumeRequestV3) -> None:
        """Resume the observed refused budget on the same owner and frozen prefix.

        The scheduler has authorized the caller and compared the observed budget.
        """
        with self._store.exclusive():
            joined = self._join(BenchWork(scope.scope_id, request.owner_run_id, "finalize"))
            self._store.commit_refused_resume(scope, request, joined)
        self._scheduling.resume(joined)

    def repair_quarantine(self, scope: ScopeV1, request: CompletionResumeRequestV3) -> None:
        """Repair the scope's observed quarantine through its owner's explicit resume.

        The quarantine left the owner, its lease and its budget as they stood; the
        resume proves that cycle, lifts the receipt and resubmits the same owner,
        which continues from its durable records. The scheduler has authorized the
        caller and compared the observed budget.
        """
        with self._store.exclusive():
            joined = self._join(BenchWork(scope.scope_id, request.owner_run_id, "finalize"))
            self._store.commit_quarantine_repair(scope, request, joined)
        self._scheduling.resume(joined)

    def _join(self, work: BenchWork) -> RetiredOwnerJoined:
        if not self._scheduling.retire(work):
            raise QuoteMemError("extraction_busy", "The stopped owner cannot retire yet")
        return self._scheduling.issue_join_proof(work)


def recovery_factory(
    store: Callable[[], RecoveryStore],
) -> Callable[[OwnerScheduling], ExplicitRecovery]:
    """Build the scheduler's ``RecoveryFactory`` over one Writer-side store."""

    def build(scheduling: OwnerScheduling) -> ExplicitRecovery:
        return ExplicitRecovery(scheduling, store())

    return build


def _user_scope(user_id: str) -> ScopeV1:
    return ScopeV1(scope_kind="user", scope_id=scope_id("user", user_id))
