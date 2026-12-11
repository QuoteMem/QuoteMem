"""Tests of the explicit provider-pause resume seam.

A provider pause stops the Add owner with ``manual_attention``; its allowance
may also run out, and the V3 observation then reports the cause ``provider`` on
an exhausted budget. The explicit repair of that owner must take the provider
proof: it retires the owner's submission, proves its callbacks joined, commits
the durable resume and only then releases the fence and resubmits the owner.

Run: python -m unittest discover -s tests
"""

from __future__ import annotations

import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from quotemem.api.completion_recovery import CompletionResumeRequestV3
from quotemem.core.errors import QuoteMemError
from quotemem.core.query import ScopeV1
from quotemem.ingestion.owner_recovery import ExplicitRecovery
from quotemem.service.bench_workers import BenchWork, RetiredOwnerJoined

OWNER_RUN_ID = "01M989QMEAAP8NSZB5S63G9KY8"
SCOPE_ID = "sc_e0dmUOJnZxVklEQgsYMp9XoTbm_RWlnQQ-XX1q6E"


def _request() -> CompletionResumeRequestV3:
    return CompletionResumeRequestV3(
        schema_version=3, user_id="bella", owner_run_id=OWNER_RUN_ID,
        budget_version=156, recovery_count=32,
    )


class _FakeScheduling:
    """The scheduler fences, recording what the recovery did with them."""

    def __init__(self, *, retirable: bool = True) -> None:
        self.retirable = retirable
        self.retired: list[BenchWork] = []
        self.issued: list[BenchWork] = []
        self.resumed: list[RetiredOwnerJoined] = []

    def retire(self, work: BenchWork) -> bool:
        self.retired.append(work)
        return self.retirable

    def issue_join_proof(self, work: BenchWork) -> RetiredOwnerJoined:
        self.issued.append(work)
        return RetiredOwnerJoined(work)

    def check_join_proof(self, joined: RetiredOwnerJoined) -> None:
        return None

    def resume(self, joined: RetiredOwnerJoined) -> None:
        self.resumed.append(joined)


class _FakeStore:
    """The Writer-side seam, recording the commit it was asked for."""

    def __init__(self, *, commit_error: QuoteMemError | None = None) -> None:
        self.commit_error = commit_error
        self.paused: list[ScopeV1] = []
        self.commits: list[tuple[ScopeV1, CompletionResumeRequestV3, RetiredOwnerJoined]] = []
        self.exclusive_depth = 0
        self.max_exclusive_depth = 0

    @contextmanager
    def exclusive(self) -> Iterator[object]:
        self.exclusive_depth += 1
        self.max_exclusive_depth = max(self.max_exclusive_depth, self.exclusive_depth)
        try:
            yield self
        finally:
            self.exclusive_depth -= 1

    def authorize(self, scope: ScopeV1) -> None:
        return None

    def paused_failure(self, scope: ScopeV1) -> None:
        self.paused.append(scope)
        return None

    def commit_provider_resume(self, scope: ScopeV1, selection: Any, joined: Any) -> None:
        raise AssertionError("the provider-pause resume must not use the V1 provider proof")

    def commit_provider_pause_resume(
        self, scope: ScopeV1, request: CompletionResumeRequestV3, joined: RetiredOwnerJoined,
    ) -> None:
        if self.commit_error is not None:
            raise self.commit_error
        self.commits.append((scope, request, joined))

    def commit_refused_resume(self, scope: ScopeV1, request: Any, joined: Any) -> None:
        raise AssertionError("a provider pause must not resume as a refusal")

    def commit_quarantine_repair(self, scope: ScopeV1, request: Any, joined: Any) -> None:
        raise AssertionError("a provider pause must not repair a quarantine")


class ResumeProviderPaused(unittest.TestCase):
    """The explicit repair of a provider-paused owner."""

    def test_the_resume_joins_the_fence_commits_and_resubmits(self) -> None:
        """A provider-pause resume retires, joins, commits and resubmits."""
        scheduling = _FakeScheduling()
        store = _FakeStore()
        recovery = ExplicitRecovery(scheduling, store)  # pyright: ignore[reportArgumentType]
        scope = ScopeV1(scope_kind="user", scope_id=SCOPE_ID)
        request = _request()

        recovery.resume_provider_paused(scope, request)

        self.assertEqual(
            scheduling.retired, [BenchWork(SCOPE_ID, OWNER_RUN_ID, "finalize")],
        )
        self.assertEqual(scheduling.issued, scheduling.retired)
        self.assertEqual(len(store.commits), 1)
        committed_scope, committed_request, committed_join = store.commits[0]
        self.assertEqual(committed_scope, scope)
        self.assertEqual(committed_request, request)
        self.assertEqual(committed_join.work.run_id, OWNER_RUN_ID)
        self.assertEqual(scheduling.resumed, [committed_join])

    def test_the_commit_runs_under_the_writers_exclusion(self) -> None:
        """The durable commit happens inside the Writer's own exclusion."""
        scheduling = _FakeScheduling()
        store = _FakeStore()
        recovery = ExplicitRecovery(scheduling, store)  # pyright: ignore[reportArgumentType]

        recovery.resume_provider_paused(
            ScopeV1(scope_kind="user", scope_id=SCOPE_ID), _request(),
        )

        self.assertEqual(store.max_exclusive_depth, 1)

    def test_a_refused_commit_keeps_the_fence(self) -> None:
        """A refused commit releases no fence and resubmits nothing."""
        scheduling = _FakeScheduling()
        store = _FakeStore(commit_error=QuoteMemError("operation_conflict", "The pause moved"))
        recovery = ExplicitRecovery(scheduling, store)  # pyright: ignore[reportArgumentType]

        with self.assertRaises(QuoteMemError) as caught:
            recovery.resume_provider_paused(
                ScopeV1(scope_kind="user", scope_id=SCOPE_ID), _request(),
            )

        self.assertEqual(caught.exception.code, "operation_conflict")
        self.assertEqual(scheduling.resumed, [])

    def test_an_owner_that_cannot_retire_is_refused(self) -> None:
        """A callback that has not joined grants no resume."""
        scheduling = _FakeScheduling(retirable=False)
        store = _FakeStore()
        recovery = ExplicitRecovery(scheduling, store)  # pyright: ignore[reportArgumentType]

        with self.assertRaises(QuoteMemError) as caught:
            recovery.resume_provider_paused(
                ScopeV1(scope_kind="user", scope_id=SCOPE_ID), _request(),
            )

        self.assertEqual(caught.exception.code, "extraction_busy")
        self.assertEqual(store.commits, [])
        self.assertEqual(scheduling.resumed, [])


if __name__ == "__main__":
    unittest.main()
