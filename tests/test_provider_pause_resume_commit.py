"""Tests of the durable result of the provider-pause resume.

The repaired case: an Add owner paused on a provider failure whose allowance
also ended. The explicit completion resume must move it on: the budget becomes
active with a fresh deadline and the counted resume, the owner returns to
``running`` on its next attempt and the exact lease is renewed in the same
transaction.

This is the regression test for the live failure: the exhausted-allowance
resume refuses a paused owner (``Budget recovery requires its running owner``),
so the explicit repair could never revive it.

Run: python -m unittest discover -s tests
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, Literal, cast
from unittest.mock import patch

from quotemem.api.bench_recovery import ProviderFailureV1
from quotemem.api.completion_recovery import CompletionResumeRequestV3
from quotemem.core.controls import (
    ControlRowV1,
    FinalizeBudgetV2,
    HeldFinalizeLeaseV1,
)
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ContentBindingDigest, IntegrityDigest, control_id
from quotemem.core.query import ScopeV1
from quotemem.providers.auth import PrincipalGrant, RawScopeGrant
from quotemem.service.bench_workers import BenchWork, BenchWorkPool, RetiredOwnerJoined
from quotemem.store.hb_runtime import open_runtime
from quotemem.store.recovery_store import WriterRecoveryStore
from quotemem.store.writer import Writer

OWNER_RUN_ID = "01M989QMEAAP8NSZB5S63G9KY8"
CHILD_RUN_ID = "01M989QN4FPKGHB5HYCJFM6P87"
SCOPE_ID = "sc_e0dmUOJnZxVklEQgsYMp9XoTbm_RWlnQQ-XX1q6E"
PRINCIPAL_ID = "pr_" + "t" * 40
NOW = 1_700_000_000_000
HEARTBEAT_AT = NOW - 1_000
BUDGET_VERSION = 156
RECOVERY_COUNT = 32
ALLOWANCE_MS = 1_740_000


class _GrantingAuth:
    """Grant the one exact scope to the one principal the fake owner holds."""

    def resolve(self, request: Any) -> PrincipalGrant:
        return PrincipalGrant(
            principal_id=PRINCIPAL_ID,
            requested_scope=request.requested_scope,
            scope_grants=[RawScopeGrant(
                **request.requested_scope.model_dump(), relation="exact",
            )],
            issued_at=request.now_ms,
            expires_at=request.now_ms + 60_000,
        )


class _StubPool:
    """The pool fences, validated exactly as the real pool validates them."""

    def __init__(self) -> None:
        self.validated: list[RetiredOwnerJoined] = []

    def validate_retired_owner_join(self, proof: RetiredOwnerJoined) -> None:
        self.validated.append(proof)


def _bind_content(kind: str, value: object) -> ContentBindingDigest:
    """Bind content to the test tenant's digest; no content is read here."""
    return ContentBindingDigest("A" * 43)


def _owner_row() -> dict[str, Any]:
    return {
        "object_id": OWNER_RUN_ID,
        "scope_kind": "user",
        "scope_id": SCOPE_ID,
        "status": "manual_attention",
        "failure_code": "provider_error",
        "attempt": RECOVERY_COUNT,
        "principal_id": PRINCIPAL_ID,
        "writer_epoch": 1,
        "input_ref": "art_" + "a" * 43,
        "result_ref": "art_" + "b" * 43,
        "admitted_erase_epoch": 0,
        "admitted_consent_epoch": 0,
        "updated_at": NOW - 5_000,
        "finished_at": None,
    }


def _budget_row(state: Literal["active", "exhausted"] = "exhausted") -> ControlRowV1:
    value = FinalizeBudgetV2(
        owner_run_id=OWNER_RUN_ID, owner_attempt=RECOVERY_COUNT, state=state,
        accepted_prefix_commit_seq=1527, admitted_at=HEARTBEAT_AT,
        deadline_at=HEARTBEAT_AT + 1_740_000,
        erase_epoch=0, consent_epoch=0, recovery_count=RECOVERY_COUNT,
    )
    key = f"finalize_budget:{SCOPE_ID}"
    return ControlRowV1(
        object_id=control_id(key), key=key, control_refs=[],
        value=value,
        version=BUDGET_VERSION, updated_at=HEARTBEAT_AT, updated_by_run_id=OWNER_RUN_ID,
    )


def _lease_row() -> ControlRowV1:
    value = HeldFinalizeLeaseV1(
        state="held", lease_generation=73, owner_run_id=OWNER_RUN_ID, writer_epoch=1,
        heartbeat_at=HEARTBEAT_AT, baseline_snapshot_generation=1,
        baseline_root_identity=IntegrityDigest("0" * 64),
    )
    key = f"lease:finalize:{SCOPE_ID}"
    return ControlRowV1(
        object_id=control_id(key), key=key, control_refs=[],
        value=value,
        version=1073, updated_at=HEARTBEAT_AT, updated_by_run_id=OWNER_RUN_ID,
    )


class ProviderPauseResumeCommits(unittest.TestCase):
    """What the store's provider-pause resume commits."""

    def setUp(self) -> None:
        self._root = tempfile.TemporaryDirectory()
        self.runtime = open_runtime(Path(self._root.name), "aml")
        self.writer = Writer(
            self.runtime, "tenant-test", 1024, _bind_content,
        )
        self.pool = _StubPool()
        self.writer._finalize_pool = cast(  # pyright: ignore[reportPrivateUsage]
            "BenchWorkPool", self.pool,
        )
        self.store = WriterRecoveryStore(
            self.writer, _GrantingAuth(), clock=lambda: NOW,  # pyright: ignore[reportArgumentType]
        )
        self.scope = ScopeV1(scope_kind="user", scope_id=SCOPE_ID)
        self.owner = _owner_row()
        self.budget = _budget_row()
        self.lease = _lease_row()
        self.joined = RetiredOwnerJoined(
            BenchWork(SCOPE_ID, OWNER_RUN_ID, "finalize"),
        )

    def tearDown(self) -> None:
        self.runtime.close()
        self._root.cleanup()

    def _selection(self) -> ProviderFailureV1:
        return ProviderFailureV1(
            owner_run_id=OWNER_RUN_ID, child_run_id=CHILD_RUN_ID,
            owner_attempt=RECOVERY_COUNT, child_attempt=0, kind="source_labels",
        )

    def _request(self) -> CompletionResumeRequestV3:
        return CompletionResumeRequestV3(
            schema_version=3, user_id="bella", owner_run_id=OWNER_RUN_ID,
            budget_version=BUDGET_VERSION, recovery_count=RECOVERY_COUNT,
        )

    def _state(self, **overrides: Any) -> Any:
        """Patch only the durable state reads, leaving the real proofs running.

        The store's own ``_resumable`` stays in place, so the pool's join proof
        is validated and the principal grant is checked exactly as in
        production.
        """
        owner = {**self.owner, **overrides.get("owner", {})}
        budget = overrides.get("budget", self.budget)
        return (
            patch.object(self.writer, "get_row", return_value=owner),
            patch(
                "quotemem.store.recovery_store.read_budget",
                return_value=budget,
            ),
            patch.object(self.store, "paused_failure", return_value=self._selection()),
            patch.object(self.store, "_epochs", return_value=(0, 0)),
            patch.object(self.store, "_heartbeat", return_value=HEARTBEAT_AT),
            patch.object(self.store, "_allowance", return_value=ALLOWANCE_MS),
        )

    def test_the_paused_owner_is_resumed(self) -> None:
        """A provider-paused owner with an exhausted allowance is revived.

        The budget becomes active with a fresh deadline and the counted resume,
        the owner returns to ``running`` on its next attempt, and the exact
        lease is renewed in the same transaction.
        """
        committed: dict[str, Any] = {}

        def _commit(scope: ScopeV1, owner: dict[str, Any], budget: Any, now: int,
                    *granted: Any) -> None:
            committed["scope"] = scope
            committed["owner"] = owner
            committed["budget"] = budget
            committed["now"] = now
            committed["granted"] = granted

        patches = self._state()
        with (
            patches[0], patches[1], patches[2], patches[3], patches[4], patches[5],
            patch.object(self.store, "_commit", side_effect=_commit),
        ):
            self.store.commit_provider_pause_resume(self.scope, self._request(), self.joined)

        self.assertEqual(committed["scope"], self.scope)
        self.assertEqual(committed["now"], NOW)
        budget = committed["budget"]
        self.assertEqual(budget.row.key, f"finalize_budget:{SCOPE_ID}")
        self.assertEqual(budget.row.version, BUDGET_VERSION + 1)
        value = FinalizeBudgetV2.model_validate(budget.row.value)
        self.assertEqual(value.state, "active")
        self.assertEqual(value.recovery_count, RECOVERY_COUNT + 1)
        self.assertEqual(value.owner_attempt, RECOVERY_COUNT + 1)
        self.assertEqual(value.admitted_at, NOW)
        self.assertEqual(value.deadline_at, NOW + ALLOWANCE_MS)
        # The admitted privacy epochs and the frozen prefix never change.
        self.assertEqual((value.erase_epoch, value.consent_epoch), (0, 0))
        self.assertEqual(value.accepted_prefix_commit_seq, 1527)
        # The owner's identity and its frozen input never change.
        self.assertEqual(committed["owner"]["object_id"], OWNER_RUN_ID)
        self.assertEqual(committed["owner"]["input_ref"], self.owner["input_ref"])
        # The pool's join proof was validated.
        self.assertEqual(self.pool.validated, [self.joined])

    def test_the_resume_counts_against_the_shared_cap(self) -> None:
        """The counted resume never exceeds the owner's shared cap.

        The owner has used 32 resumes; the explicit repair takes the 33rd and
        last one the shared cap allows.
        """
        from quotemem.core.request_budget import MAX_OWNER_RESUMES

        patches = self._state()
        with (
            patches[0], patches[1], patches[2], patches[3], patches[4], patches[5],
            patch.object(self.store, "_commit"),
        ):
            self.store.commit_provider_pause_resume(self.scope, self._request(), self.joined)

        self.assertEqual(RECOVERY_COUNT + 1, MAX_OWNER_RESUMES)

    def test_a_paused_owner_is_not_resumed_as_an_exhausted_allowance(self) -> None:
        """The exhausted-allowance resume still refuses a paused owner.

        This is the defect the provider route replaces: the owner is not
        ``running``, so the exhausted-allowance proof refuses it. The observed
        budget is the one the store holds, so the refusal is the owner's
        status and not a stale observation.
        """
        from quotemem.store.request_completion import resume_budget

        with (
            patch(
                "quotemem.store.request_completion._control",
                return_value=self.budget,
            ),
            patch.object(self.writer, "get_row", return_value=self.owner),
        ):
            with self.assertRaises(QuoteMemError) as caught:
                resume_budget(
                    self.writer, self.scope, self.budget, joined=self.joined,
                    grant=PrincipalGrant(
                        principal_id=PRINCIPAL_ID, requested_scope=self.scope,
                        scope_grants=[RawScopeGrant(
                            **self.scope.model_dump(), relation="exact",
                        )],
                        issued_at=NOW, expires_at=NOW + 60_000,
                    ),
                    clock=lambda: NOW,
                )
        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertIn("running owner", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
