"""Whole-assertion thresholds for a four-reader decision.

The service and final projection use the same rule. A closed request stores
the chosen resolution so a later confirmation never reinterprets the votes.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Final, Literal, cast, get_args

from quotemem.core.forget_consent import PART_WHOLE, VOTE_ASKED

TiePolicy = Literal["smaller", "whole", "none"]
SMALLER: Final = "smaller"


def tie_policy() -> TiePolicy:
    """Default to a supported smaller edit on an even split."""
    value = os.environ.get("QUOTEMEM_FORGET_TIE", "").strip().casefold()
    return cast(TiePolicy, value) if value in get_args(TiePolicy) else SMALLER


def whole_threshold() -> Literal[2, 3]:
    """The experimental two-vote threshold takes precedence over a tie rule."""
    return 2 if os.environ.get("QUOTEMEM_FORGET_WHOLE_THRESHOLD", "").strip() == "2" else 3


def whole_allowed(votes: Sequence[str]) -> bool:
    """Check one original ballot, including a unanimous early two-reader result."""
    count = votes.count(VOTE_ASKED)
    if len(votes) == 4:
        return count >= whole_threshold() or count == 2 and tie_policy() == PART_WHOLE
    return len(votes) in (2, 3) and count == len(votes)


def smaller_allowed(votes: Sequence[str]) -> bool:
    """Only an exact two-of-four split can elect a smaller change by policy."""
    return (len(votes) == 4 and votes.count(VOTE_ASKED) == 2
            and whole_threshold() == 3 and tie_policy() == SMALLER)
