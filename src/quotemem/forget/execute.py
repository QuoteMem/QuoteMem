"""The plan executor: a planner's `PlanV1` as the apply request the forget sequence runs.

Only an ``apply`` plan has anything to apply. A "which one?", an unclear ask or a plan with
nothing in it applies nothing and answers with its hints. The request carries ids, spans
and substitution keys only: the Writer recomputes every rewording from the statement it
reads and refuses one that differs (`forget.substitute.check_equal`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from quotemem.forget.plan import (
    APPLY,
    NOTHING,
    PICK,
    UNCLEAR,
    WHICH_ONE,
    PlanV1,
    SubstitutionV1,
    WithheldV1,
)
from quotemem.forget.substitute import Replace, Substitution, check_equal
from quotemem.service.forget_hooks import ApplyRequest, Rewording, SpanRef

type Status = Literal["apply", "which_one", "unclear", "nothing"]
"""What a planned apply does."""


@dataclass(frozen=True, slots=True)
class ApplyHints:
    """What the answer tells besides the apply: "which one?" ids, offered memories and the
    reasons the answer is ``incomplete``."""

    which_one: tuple[str, ...]
    offered: tuple[str, ...]
    incomplete: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PlannedApply:
    """One plan's apply request, by ids.

    Attributes:
        request_key: The request.
        plan_seq: The commit sequence the plan read.
        take: (memory id, revision id) taken whole.
        withheld: Message bytes withheld.
        rewordings: Substitutions, by spans and keys.
        hints: The answer's hints.
        status: ``apply`` when there is something to apply; otherwise what to answer.
    """

    request_key: str
    plan_seq: int
    take: tuple[tuple[str, str], ...]
    withheld: tuple[WithheldV1, ...]
    rewordings: tuple[SubstitutionV1, ...]
    hints: ApplyHints
    status: Status


def to_apply(plan: PlanV1) -> PlannedApply | None:
    """The apply request of a plan; None for a plan the pick decides (``pick``)."""
    if plan.outcome == PICK:
        return None
    hints = ApplyHints(tuple(plan.which_one), tuple(plan.offered), tuple(plan.reasons))
    if plan.outcome != APPLY or not (plan.take or plan.withheld or plan.substitutions):
        status: Status = NOTHING if plan.outcome == APPLY else plan.outcome
        return PlannedApply(plan.request_key, plan.plan_seq, (), (), (), hints, status)
    return PlannedApply(
        plan.request_key, plan.plan_seq,
        tuple((take.memory_id, take.revision_id) for take in plan.take),
        tuple(plan.withheld), tuple(plan.substitutions), hints, APPLY)


def admits(statement: str, rewording: SubstitutionV1, proposed: str) -> bool:
    """The Writer's check of one rewording: the substitution recomputed from the statement
    it read equals the proposed statement."""
    return check_equal(statement, Substitution(
        rewording.memory_id, rewording.revision_id,
        tuple(Replace(r.start, r.end, r.key) for r in rewording.replaced),
        rewording.language, proposed))


# The plan executor on the forget hooks ---------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlannedRequest(ApplyRequest):
    """An apply request from the planner: it keeps its plan, whose substitutions (spans and
    placeholder keys) the apply hands the Writer's equality check."""

    plan: PlanV1 | None = None


def executor(planned: object) -> ApplyRequest:
    """The ``plan_executor`` hook: a planner's plan as an apply request. "Which one?" and an
    unclear ask apply nothing and name what to ask."""
    from quotemem.forget.view import Planned

    if not isinstance(planned, Planned):
        return ApplyRequest()
    plan = planned.plan
    if plan.outcome in (WHICH_ONE, UNCLEAR):
        return PlannedRequest(which_one=tuple(plan.which_one), asks=(plan.outcome,), plan=plan)
    return PlannedRequest(
        take=tuple(take.memory_id for take in plan.take),
        withheld=tuple(SpanRef(span.evidence_id, span.byte_start, span.byte_end)
                       for span in plan.withheld),
        rewordings=tuple(Rewording(memory_id, statement)
                         for memory_id, statement in sorted(planned.statements.items())),
        plan=plan)
