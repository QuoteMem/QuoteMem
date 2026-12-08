"""Vote rules and safe sides of every typed model decision, in one table.

Each decision asks ``Rule.first`` votes, then ``Rule.escalate`` more when they do not all
give one answer. A decision that still does not settle (a split, an ``unsure`` answer or a
missing vote) lands on its documented safe side (`SAFE_SIDE`). No decision module counts
votes itself: `settle` is the one place that does.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from quotemem.decide.records import DecisionName, ReasonName

type DecisionKind = DecisionName
"""Every decision the envelope runs."""

type Reason = ReasonName
"""How a decision ended: one answer agreed by its rule, or why it did not."""


@dataclass(frozen=True, slots=True)
class Rule:
    """How many votes a decision asks and when it accepts.

    Attributes:
        first: Votes asked at once.
        escalate: Votes added when the first do not all give one answer (0: none).
        unanimous: Accept only when every vote asked gave the same answer; otherwise all
            but one of at least four votes asked suffice after escalation.
    """

    first: int
    escalate: int
    unanimous: bool


RULES: Final[Mapping[DecisionKind, Rule]] = {
    "masked_judge": Rule(first=2, escalate=2, unanimous=True),
    "semantic": Rule(first=2, escalate=0, unanimous=True),
    "forget_ask": Rule(first=2, escalate=2, unanimous=False),
    "forget_parse": Rule(first=2, escalate=2, unanimous=False),
    "relearn_tells": Rule(first=2, escalate=2, unanimous=True),
}

SAFE_SIDE: Final[Mapping[DecisionKind, str]] = {
    # A hit or a neighbour the votes do not clear stays a remain: the answer is incomplete.
    "masked_judge": "remain",
    "semantic": "remain",
    # A referent the votes do not settle is contested: nothing is taken, the user is asked
    # which one is meant.
    "forget_ask": "which_one",
    # A sentence the votes do not settle is asked back; its facts are kept out of recall
    # until the user answers.
    "forget_parse": "ask",
    # A statement received after a forget that the votes do not clear of restating a
    # forgotten fact stays withheld.
    "relearn_tells": "withhold",
}


@dataclass(frozen=True, slots=True)
class Settled:
    """One decision key after its votes.

    Attributes:
        value: The accepted answer; None unless ``reason`` is ``agreed``.
        reason: How it ended.
        more: Votes still to ask before it can end; 0 once it ended.
    """

    value: str | None
    reason: Reason
    more: int


def settle(decision: DecisionKind, votes: Sequence[str | None],
           unsure: frozenset[str] = frozenset()) -> Settled:
    """Settle one decision key from the answers of the votes asked so far.

    Args:
        decision: The decision, for its rule.
        votes: One answer per vote asked, in order; None for a vote without a valid reply.
        unsure: Answers that mean the votes could not tell.

    Returns:
        Settled: The accepted answer, or why there is none, or how many votes to add.
    """
    rule = RULES[decision]
    asked = len(votes)
    if asked < rule.first:
        return Settled(None, "unavailable", rule.first - asked)
    answered = [vote for vote in votes if vote is not None]
    counts = Counter(answered)
    if len(answered) == asked and len(counts) == 1:
        value = answered[0]
        return Settled(None, "unsure", 0) if value in unsure else Settled(value, "agreed", 0)
    total = rule.first + rule.escalate
    if asked < total:
        return Settled(None, "split", total - asked)
    if not rule.unanimous and asked >= 4 and counts:
        value, top = max(sorted(counts.items()), key=lambda item: item[1])
        if top >= asked - 1:
            return (Settled(None, "unsure", 0) if value in unsure
                    else Settled(value, "agreed", 0))
    if len(counts) <= 1:
        return Settled(None, "unavailable", 0)
    return Settled(None, "split", 0)
