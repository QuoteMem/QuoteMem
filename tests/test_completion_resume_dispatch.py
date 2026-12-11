"""Tests of the completion-resume dispatch in the Add controller.

The controller chooses which proof one explicit completion resume takes. A
provider-paused owner whose allowance also ended reports the V3 cause
``provider`` on an exhausted budget; the controller must send that owner to the
provider proof, because the exhausted-allowance resume refuses a paused owner
(``Budget recovery requires its running owner``).

These drive the controller's own ``_resume_completion_budget`` method over
stubbed seams; only the durable Writer is left out.

Run: python -m unittest discover -s tests
"""

from __future__ import annotations

import unittest
from typing import Any, Literal, cast

from quotemem.api.completion_recovery import (
    CompletionRecoveryResponseV2,
    CompletionRecoveryResponseV3,
    CompletionResumeRequestV2,
    CompletionResumeRequestV3,
)
from quotemem.core.controls import FinalizeBudgetRefusalV4, FinalizeBudgetV2
from quotemem.core.errors import QuoteMemError
from quotemem.core.extraction_bounds import ExtractionRefusalDetailV1
from quotemem.core.query import ScopeV1
from quotemem.ingestion.add_scheduler import AddController

OWNER_RUN_ID = "01M989QMEAAP8NSZB5S63G9KY8"
SCOPE_ID = "sc_e0dmUOJnZxVklEQgsYMp9XoTbm_RWlnQQ-XX1q6E"
NOW = 1_700_000_000_000
BUDGET_VERSION = 156
RECOVERY_COUNT = 32


def _budget(state: Literal["active", "exhausted"] = "exhausted") -> FinalizeBudgetV2:
    return FinalizeBudgetV2(
        owner_run_id=OWNER_RUN_ID, owner_attempt=RECOVERY_COUNT, state=state,
        accepted_prefix_commit_seq=1527, admitted_at=NOW - 1_000,
        deadline_at=NOW - 1_000 + 1_740_000,
        erase_epoch=0, consent_epoch=0, recovery_count=RECOVERY_COUNT,
    )


def _request() -> CompletionResumeRequestV3:
    return CompletionResumeRequestV3(
        schema_version=3, user_id="bella", owner_run_id=OWNER_RUN_ID,
        budget_version=BUDGET_VERSION, recovery_count=RECOVERY_COUNT,
    )


def _request_v2() -> CompletionResumeRequestV2:
    return CompletionResumeRequestV2(
        schema_version=2, user_id="bella", owner_run_id=OWNER_RUN_ID,
        budget_version=BUDGET_VERSION, recovery_count=RECOVERY_COUNT,
    )


class _FakeRecovery:
    """The recovery seam, recording which proof the controller asked for."""

    def __init__(self) -> None:
        self.provider_paused: list[ScopeV1] = []
        self.refused: list[ScopeV1] = []
        self.quarantine: list[ScopeV1] = []

    def resume_provider_paused(self, scope: ScopeV1, request: CompletionResumeRequestV3) -> None:
        self.provider_paused.append(scope)

    def resume_refused(self, scope: ScopeV1, request: CompletionResumeRequestV3) -> None:
        self.refused.append(scope)

    def repair_quarantine(self, scope: ScopeV1, request: CompletionResumeRequestV3) -> None:
        self.quarantine.append(scope)


class _StubController:
    """The controller's dispatch, with every durable seam stubbed out.

    The dispatch method itself is the production one, bound to these stubs.
    """

    def __init__(
        self, recovery: _FakeRecovery,
        observed: CompletionRecoveryResponseV2 | CompletionRecoveryResponseV3,
    ) -> None:
        self._recovery = recovery
        self._observed = observed
        self.exhausted: list[ScopeV1] = []

    def inspect_completion_budget(
        self, request: Any,
    ) -> CompletionRecoveryResponseV2 | CompletionRecoveryResponseV3:
        return self._observed

    def _resume_exhausted_owner(self, scope: ScopeV1, request: Any) -> None:
        self.exhausted.append(scope)


def _dispatch(
    controller: _StubController,
    request: CompletionResumeRequestV2 | CompletionResumeRequestV3,
) -> Any:
    """Run the production dispatch over the stubbed controller."""
    return AddController._resume_completion_budget(  # pyright: ignore[reportPrivateUsage]
        cast(Any, controller), request,
    )


class CompletionResumeDispatch(unittest.TestCase):
    """Which proof the controller asks for, per observed cause."""

    def test_a_provider_pause_on_an_exhausted_budget_takes_the_provider_proof(self) -> None:
        """A provider-paused owner is never resumed as an exhausted allowance.

        This is the repaired case: the paused owner is not ``running``, so the
        exhausted-allowance resume would refuse it.
        """
        recovery = _FakeRecovery()
        observed = CompletionRecoveryResponseV3(
            budget=_budget("exhausted"), budget_version=BUDGET_VERSION,
            failure_cause="provider",
        )
        controller = _StubController(recovery, observed)

        _dispatch(controller, _request())

        self.assertEqual(len(recovery.provider_paused), 1)
        self.assertEqual(recovery.refused, [])
        self.assertEqual(recovery.quarantine, [])
        self.assertEqual(controller.exhausted, [])

    def test_an_exhausted_budget_without_a_pause_takes_the_exhausted_proof(self) -> None:
        """An allowance that ran out with no pause resumes in place."""
        recovery = _FakeRecovery()
        observed = CompletionRecoveryResponseV3(
            budget=_budget("exhausted"), budget_version=BUDGET_VERSION,
            failure_cause="budget",
        )
        controller = _StubController(recovery, observed)

        _dispatch(controller, _request())

        self.assertEqual(len(controller.exhausted), 1)
        self.assertEqual(recovery.provider_paused, [])
        self.assertEqual(recovery.refused, [])
        self.assertEqual(recovery.quarantine, [])

    def test_a_quarantine_takes_the_quarantine_proof(self) -> None:
        """A quarantined scope is repaired by the resume its receipt names."""
        recovery = _FakeRecovery()
        observed = CompletionRecoveryResponseV3(
            budget=_budget("exhausted"), budget_version=BUDGET_VERSION,
            failure_cause="integrity",
        )
        controller = _StubController(recovery, observed)

        _dispatch(controller, _request())

        self.assertEqual(len(recovery.quarantine), 1)
        self.assertEqual(recovery.provider_paused, [])
        self.assertEqual(recovery.refused, [])
        self.assertEqual(controller.exhausted, [])

    def test_a_refusal_takes_the_refused_proof(self) -> None:
        """A refused budget resumes its refused unit through explicit recovery."""
        recovery = _FakeRecovery()
        observed = CompletionRecoveryResponseV3(
            budget=FinalizeBudgetRefusalV4(
                owner_run_id=OWNER_RUN_ID, owner_attempt=RECOVERY_COUNT,
                accepted_prefix_commit_seq=1527, admitted_at=NOW - 1_000,
                deadline_at=NOW - 1_000 + 1_740_000,
                erase_epoch=0, consent_epoch=0, recovery_count=RECOVERY_COUNT,
                unit_no=3, refusal=ExtractionRefusalDetailV1(rule="truncated"),
            ),
            budget_version=BUDGET_VERSION,
            failure_cause="whole_output",
        )
        controller = _StubController(recovery, observed)

        _dispatch(controller, _request())

        self.assertEqual(len(recovery.refused), 1)
        self.assertEqual(recovery.provider_paused, [])
        self.assertEqual(recovery.quarantine, [])
        self.assertEqual(controller.exhausted, [])

    def test_a_v2_request_never_takes_the_provider_proof(self) -> None:
        """V2 observes no failure cause, so it keeps the exhausted proof.

        Only V3 reports the cause ``provider``; a V2 request must not be
        diverted to the provider route, whose repair needs the V3 contract.
        """
        recovery = _FakeRecovery()
        observed = CompletionRecoveryResponseV2(
            budget=_budget("exhausted"), budget_version=BUDGET_VERSION,
        )
        controller = _StubController(recovery, observed)

        _dispatch(controller, _request_v2())

        self.assertEqual(len(controller.exhausted), 1)
        self.assertEqual(recovery.provider_paused, [])
        self.assertEqual(recovery.refused, [])
        self.assertEqual(recovery.quarantine, [])

    def test_a_v2_request_against_a_live_allowance_resumes_nothing(self) -> None:
        """A live allowance of an unquarantined scope never resumes."""
        recovery = _FakeRecovery()
        observed = CompletionRecoveryResponseV2(
            budget=_budget("active"), budget_version=BUDGET_VERSION,
        )
        controller = _StubController(recovery, observed)

        with self.assertRaises(QuoteMemError) as caught:
            _dispatch(controller, _request_v2())

        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertEqual(controller.exhausted, [])
        self.assertEqual(recovery.provider_paused, [])


if __name__ == "__main__":
    unittest.main()
