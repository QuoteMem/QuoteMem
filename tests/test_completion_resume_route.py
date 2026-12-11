"""Tests of the explicit completion-recovery routes.

These cover the repair of a provider-paused owner whose allowance also ended:
the V3 observation reports the cause ``provider`` on an exhausted budget, and
the explicit resume must take the provider proof rather than the exhausted
allowance, which refuses a paused owner.

Run: python -m unittest discover -s tests
"""

from __future__ import annotations

import unittest

from quotemem.core.errors import QuoteMemError
from quotemem.core.request_budget import MAX_AUTOMATIC_RESUMES, MAX_OWNER_RESUMES
from quotemem.ingestion.owner_recovery import completion_resume_route


class CompletionResumeRoute(unittest.TestCase):
    """The route one explicit completion resume of a stopped owner takes."""

    def test_provider_pause_on_an_exhausted_budget_takes_the_provider_route(self) -> None:
        """A provider pause resumes on its stored provider-failure proof.

        This is the repaired case: the paused owner is not ``running``, so the
        exhausted-allowance resume refuses it.
        """
        self.assertEqual(
            completion_resume_route(
                failure_cause="provider", budget_state="exhausted", observed=True,
            ),
            "provider",
        )

    def test_quarantine_takes_precedence_over_every_other_cause(self) -> None:
        """A quarantined scope is repaired by the resume its receipt names.

        ``failure_cause`` is already the outcome of the cause mapping, which
        reports a quarantined scope as ``integrity`` whatever else holds.
        """
        self.assertEqual(
            completion_resume_route(
                failure_cause="integrity", budget_state="exhausted", observed=True,
            ),
            "quarantine",
        )
        self.assertEqual(
            completion_resume_route(
                failure_cause="integrity", budget_state="active", observed=True,
            ),
            "quarantine",
        )

    def test_refused_budget_takes_the_refused_route(self) -> None:
        """A refused budget resumes its refused unit."""
        self.assertEqual(
            completion_resume_route(
                failure_cause="whole_output", budget_state="refused", observed=True,
            ),
            "refused",
        )

    def test_exhausted_budget_without_a_pause_takes_the_exhausted_route(self) -> None:
        """An allowance that ran out with no pause resumes in place."""
        self.assertEqual(
            completion_resume_route(
                failure_cause="budget", budget_state="exhausted", observed=True,
            ),
            "exhausted",
        )

    def test_a_live_budget_never_resumes(self) -> None:
        """An active allowance of an unquarantined scope never resumes.

        Resuming a live allowance would extend one that has not ended and let
        one owner spend two, so no cause opens this route.
        """
        for cause in ("provider", "whole_output", "budget", None):
            with self.subTest(cause=cause):
                self.assertIsNone(
                    completion_resume_route(
                        failure_cause=cause, budget_state="active", observed=True,
                    ),
                )

    def test_no_budget_does_not_resume(self) -> None:
        """Without a budget there is no owner to resume."""
        with self.assertRaises(QuoteMemError) as caught:
            completion_resume_route(
                failure_cause=None, budget_state=None, observed=False,
            )
        self.assertEqual(caught.exception.code, "operation_conflict")

    def test_a_moved_observation_is_refused(self) -> None:
        """An observation that no longer matches the request resumes nothing."""
        with self.assertRaises(QuoteMemError) as caught:
            completion_resume_route(
                failure_cause="provider", budget_state="exhausted", observed=False,
            )
        self.assertEqual(caught.exception.code, "operation_conflict")


class ResumeBounds(unittest.TestCase):
    """The counted resume bounds an explicit provider repair works within."""

    def test_one_explicit_repair_remains_after_the_automatic_bound(self) -> None:
        """The automatic bound leaves exactly one explicit repair."""
        self.assertEqual(MAX_AUTOMATIC_RESUMES, 32)
        self.assertEqual(MAX_OWNER_RESUMES, MAX_AUTOMATIC_RESUMES + 1)

    def test_a_provider_pause_at_the_automatic_bound_can_still_be_repaired(self) -> None:
        """The reported failure keeps one counted resume available."""
        observed_recovery_count = MAX_AUTOMATIC_RESUMES
        self.assertLess(observed_recovery_count, MAX_OWNER_RESUMES)


if __name__ == "__main__":
    unittest.main()
