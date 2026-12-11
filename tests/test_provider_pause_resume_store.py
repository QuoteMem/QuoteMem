"""Tests of the store-side provider-pause resume.

A provider-paused owner whose allowance also ended is repaired by the explicit
completion resume. The store commits that resume in one Writer transaction and
only on the proofs the automatic recovery uses: the owner's stored provider
failure must still be current, the observed budget version and resume count
must still match, the pool's join proof must be valid, and the counted resume
must be inside the owner's shared cap with its admitted privacy epochs and its
lease heartbeat unchanged.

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
from quotemem.core.controls import ControlRowV1, FinalizeBudgetV2
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import ContentBindingDigest, control_id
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


def _budget_row(
    state: Literal["active", "exhausted"] = "exhausted",
    recovery_count: int = RECOVERY_COUNT,
) -> ControlRowV1:
    value = FinalizeBudgetV2(
        owner_run_id=OWNER_RUN_ID, owner_attempt=recovery_count, state=state,
        accepted_prefix_commit_seq=1527, admitted_at=HEARTBEAT_AT,
        deadline_at=HEARTBEAT_AT + 1_740_000,
        erase_epoch=0, consent_epoch=0, recovery_count=recovery_count,
    )
    key = f"finalize_budget:{SCOPE_ID}"
    return ControlRowV1(
        object_id=control_id(key), key=key, control_refs=[],
        value=value,
        version=BUDGET_VERSION, updated_at=HEARTBEAT_AT, updated_by_run_id=OWNER_RUN_ID,
    )


class ProviderPauseResumeGuards(unittest.TestCase):
    """The proofs the store's provider-pause resume commits on."""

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
        self.joined = RetiredOwnerJoined(
            BenchWork(SCOPE_ID, OWNER_RUN_ID, "finalize"),
        )

    def tearDown(self) -> None:
        self.runtime.close()
        self._root.cleanup()

    def _request(self, *, budget_version: int = BUDGET_VERSION,
                 recovery_count: int = RECOVERY_COUNT) -> CompletionResumeRequestV3:
        return CompletionResumeRequestV3(
            schema_version=3, user_id="bella", owner_run_id=OWNER_RUN_ID,
            budget_version=budget_version, recovery_count=recovery_count,
        )

    def _selection(self) -> ProviderFailureV1:
        return ProviderFailureV1(
            owner_run_id=OWNER_RUN_ID, child_run_id=CHILD_RUN_ID,
            owner_attempt=RECOVERY_COUNT, child_attempt=0, kind="source_labels",
        )

    def _patched(self, *, budget: ControlRowV1 | None = None,
                 owner: dict[str, Any] | None = None,
                 selection: ProviderFailureV1 | None = None,
                 no_pause: bool = False):
        """Patch the store's state reads, leaving its guard logic untouched."""
        observed = None if no_pause else (
            selection if selection is not None else self._selection()
        )
        return (
            patch.object(self.store, "_resumable", return_value=(
                owner if owner is not None else _owner_row(),
                budget if budget is not None else _budget_row(),
                NOW,
            )),
            patch.object(self.store, "paused_failure", return_value=observed),
            patch.object(self.store, "_epochs", return_value=(0, 0)),
            patch.object(self.store, "_heartbeat", return_value=HEARTBEAT_AT),
            patch.object(self.store, "_allowance", return_value=1_740_000),
        )

    def test_a_stale_budget_version_is_refused(self) -> None:
        """A budget that moved since it was observed resumes nothing."""
        budget = _budget_row().model_copy(update={"version": BUDGET_VERSION + 1})
        patches = self._patched(budget=budget)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(), self.joined,
                )
        self.assertEqual(caught.exception.code, "operation_conflict")
        # The stale-observation guard refuses it, not the pause guard.
        self.assertIn("provider pause is no longer current", str(caught.exception))

    def test_a_stale_resume_count_is_refused(self) -> None:
        """A resume count that moved since it was observed resumes nothing."""
        patches = self._patched(budget=_budget_row(recovery_count=RECOVERY_COUNT + 1))
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(recovery_count=RECOVERY_COUNT), self.joined,
                )
        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertIn("provider pause is no longer current", str(caught.exception))

    def test_a_moved_pause_is_refused(self) -> None:
        """A pause that names another owner resumes nothing.

        The owner moved on: the current pause belongs to a different owner, so
        the resume that names this one must not spend its allowance.
        """
        selection = ProviderFailureV1(
            owner_run_id="01M989QMEAAP8NSZB5S63G9KY9", child_run_id=CHILD_RUN_ID,
            owner_attempt=RECOVERY_COUNT, child_attempt=0, kind="source_labels",
        )
        patches = self._patched(selection=selection)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(), self.joined,
                )
        # The pause guard itself refuses it, not a later one.
        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertIn("provider pause is no longer current", str(caught.exception))

    def test_a_pause_that_is_gone_is_refused(self) -> None:
        """A pause that no longer exists resumes nothing.

        The owner holds no current provider pause at all, so the resume that
        names one must not spend its allowance.
        """
        patches = self._patched(no_pause=True)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(), self.joined,
                )
        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertIn("provider pause is no longer current", str(caught.exception))

    def test_an_owner_that_is_not_paused_is_refused(self) -> None:
        """An owner that already moved on resumes nothing.

        The owner is ``running`` again, so the pause proof no longer holds and
        the resume that names it must not spend its allowance.
        """
        owner = {**_owner_row(), "status": "running", "failure_code": None}
        patches = self._patched(owner=owner)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(), self.joined,
                )
        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertIn("provider pause is no longer current", str(caught.exception))

    def test_the_shared_resume_cap_is_refused(self) -> None:
        """A spent shared resume cap grants no further allowance."""
        patches = self._patched(budget=_budget_row(recovery_count=33))
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(recovery_count=33), self.joined,
                )
        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertIn("counted resume allowances", str(caught.exception))

    def test_changed_privacy_authority_is_refused(self) -> None:
        """A scope whose privacy epochs moved grants no allowance."""
        patches = self._patched()
        with patches[0], patches[1], patches[3], patches[4], \
                patch.object(self.store, "_epochs", return_value=(1, 0)):
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(), self.joined,
                )
        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertIn("changed privacy authority", str(caught.exception))

    def test_a_regressed_clock_is_refused(self) -> None:
        """A resume before the lease heartbeat grants no allowance."""
        patches = self._patched()
        with patches[0], patches[1], patches[2], patches[4], \
                patch.object(self.store, "_heartbeat", return_value=NOW + 1):
            with self.assertRaises(QuoteMemError) as caught:
                self.store.commit_provider_pause_resume(
                    self.scope, self._request(), self.joined,
                )
        self.assertEqual(caught.exception.code, "clock_rollback")
        self.assertIn("clock regressed", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
