"""Vote rules and safe sides of every typed model decision, and the one place that counts votes.

Two readers are asked first, two more when they do not agree, and a fifth only when four leave
no majority. Three alike decide; on the scale not asked < part < asked the middle answer decides
when no three are alike. What the majority asked for goes and what it refused stays, but a whole
memory goes only when no reader said "part"; otherwise its smaller change goes if that change
has a majority of its own.

A missing or unsure reader is no vote, and without a majority nothing is taken: the decision
lands on its documented safe side (`SAFE_SIDE`). `settle` runs a decision round by round, and
`ballot` says which answers count for one row of a page. Every module that reads votes asks the
functions here what they come to, and counts nothing itself.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import accumulate
from types import MappingProxyType
from typing import Final, Literal, cast

from quotemem.core.forget_consent import (
    PART_WHOLE,
    VOTE_ASKED,
    VOTE_NOT_ASKED,
    VOTE_PART,
    VOTE_UNSURE,
    EffectAnswer,
)
from quotemem.core.settings_table import start_value
from quotemem.decide.records import DecisionName, ReasonName

type DecisionKind = DecisionName
"""Every decision the envelope runs."""

type RuleName = DecisionKind | Literal["forget_beyond", "forget_compare", "forget_limited"]
"""Every vote rule: a decision's own, a loss the person was never shown, the comparison of a
piece with what is left without it, and a whole memory of a request that says what stays."""

type Reason = ReasonName
"""How a decision ended: one answer agreed by its rule, or why it did not."""


@dataclass(frozen=True, slots=True)
class Rule:
    """How many readers a decision asks and when it accepts.

    Attributes:
        rounds: The readers of each round. The first round decides when all of it gives one
            answer, a later one when a majority of all readers does. The next round is asked
            only while its readers could still bring that majority.
        stands: The first answers given, as many as the first round has readers, decide for
            good when they agree: a vote without a valid reply before them, or one asked later
            for another key of the decision, changes nothing.
        every: The readers of the first round must all give one answer, and any other ends the
            decision. Later rounds only replace readers who gave none.
        twice: Two readers who ask for all of it are not enough: the second round is asked as
            if they had not agreed.
    """

    rounds: tuple[int, ...]
    stands: bool = False
    every: bool = False
    twice: bool = False


RULES: Final[Mapping[RuleName, Rule]] = {
    "forget_ask": Rule((2, 2, 1)),
    "forget_parse": Rule((2, 2, 1)),
    "forget_screen": Rule((1,)),
    "plain_names": Rule((1,)),
    "relearn_tells": Rule((2, 2, 1), stands=True),
    "relearn_same": Rule((2, 2, 1), stands=True),
    "forget_beyond": Rule((2, 2), every=True),
    "forget_compare": Rule((2, 2)),
    "forget_limited": Rule((2, 2, 1), twice=True),
}

NO_RULES: Final[Mapping[str, RuleName]] = MappingProxyType({})
"""For a decision all of whose keys have its own rule."""

SAFE_SIDE: Final[Mapping[DecisionKind, str]] = {
    # A referent the votes do not settle is contested: nothing is taken, the user is asked
    # which one is meant.
    "forget_ask": "which_one",
    # A sentence the votes do not settle is asked back; its facts are kept out of recall
    # until the user answers.
    "forget_parse": "ask",
    # A message the screen does not read is parsed sentence by sentence: none is passed over.
    "forget_screen": "parse",
    # A name nobody says anything of is linked to no fact.
    "plain_names": "unanswered",
    # A text the votes do not settle on telling a forgotten fact again is not taken for it.
    "relearn_tells": "stays",
    "relearn_same": "stays",
}

SCALE: Final[tuple[EffectAnswer, ...]] = (VOTE_NOT_ASKED, VOTE_PART, VOTE_ASKED)
"""The answers of an effect vote by how much they ask for. "unsure" has no place on it."""
_FULL: Final = 4
"""The answers of a ballot that went past its first round, none of them missing."""
_LEAD: Final = 3
"""The votes that part a piece from what is left without it."""
_SURE: Final = 8
"""The readers of one mind who outweigh a piece half of them ask for."""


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


# What votes come to ------------------------------------------------------------------------
def _need(count: int) -> int:
    """The votes a majority of ``count`` has: both of two, else more than half and three."""
    return 2 if count == 2 else max(3, count // 2 + 1)


def _majority(votes: Sequence[str], scale: Sequence[str]) -> str | None:
    """The answer a majority gave, else the middle one on ``scale``: a majority says at least
    that much and a majority at most that much."""
    if len(votes) < 2:
        return None
    need = _need(len(votes))
    value, top = Counter(votes).most_common(1)[0]
    if top >= need:
        return value
    places = [scale.index(vote) for vote in votes if vote in scale]
    return next((answer for place, answer in enumerate(scale)
                 if sum(at >= place for at in places) >= need
                 and sum(at <= place for at in places) >= need), None)


def verdict(votes: Sequence[str]) -> EffectAnswer | None:
    """The answer the votes on one effect come to; None without a majority."""
    return cast(EffectAnswer | None, _majority(votes, SCALE))


def at_least(votes: Sequence[str], answer: EffectAnswer) -> bool:
    """Whether a majority asked for that much or more."""
    return _many(votes, SCALE[SCALE.index(answer):])


def at_most(votes: Sequence[str], answer: EffectAnswer) -> bool:
    """Whether a majority asked for that much or less."""
    return _many(votes, SCALE[:SCALE.index(answer) + 1])


def _many(votes: Sequence[str], answers: Sequence[EffectAnswer]) -> bool:
    return len(votes) > 1 and sum(vote in answers for vote in votes) >= _need(len(votes))


def support(votes: Sequence[str]) -> float:
    """The share of the readers who asked for it, to put several changes in order."""
    return votes.count(VOTE_ASKED) / len(votes) if votes else 0.0


def maybe_asked(votes: Sequence[str]) -> bool:
    """Whether some reader asked for it or could not tell."""
    return VOTE_ASKED in votes or VOTE_UNSURE in votes


def half_refused(votes: Sequence[str]) -> bool:
    """Whether half of the readers or more called it not asked. A fifth who could not tell is
    left out, as one who gave no answer is."""
    told = len(votes) - (len(votes) > _FULL and VOTE_UNSURE in votes)
    return bool(votes) and half(votes.count(VOTE_NOT_ASKED), told)


def is_refused(votes: Sequence[str]) -> bool:
    """Whether every reader who answered called it not asked, or a majority did. What was
    refused stays, and what protects it does not depend on one reader more or less."""
    return one_mind(votes, VOTE_NOT_ASKED) or at_most(votes, VOTE_NOT_ASKED)


def one_mind(votes: Sequence[str], *answers: str) -> bool:
    """Whether there are votes and every one of them is one of ``answers``."""
    return bool(votes) and all(vote in answers for vote in votes)


def enough(some: int, readers: int) -> bool:
    """Whether so many of the readers who answered decide, where they name things instead of
    choosing one of a few answers."""
    return some >= _need(readers)


def half(some: int, readers: int) -> bool:
    """Whether so many readers are half of those who answered or more."""
    return 2 * some >= readers


def unread(votes: Sequence[object]) -> bool:
    """Whether too few readers answered for the votes to say anything."""
    return len(votes) < 2


def full(votes: Sequence[object]) -> bool:
    """Whether four readers or more answered."""
    return len(votes) >= _FULL


def whole_ballot[T](votes: Sequence[T | None]) -> list[T | None]:
    """The answers to read one by one, None for a reader who gave none. Beside four who did he is
    left out: they are a whole ballot, and only the last reader is missing."""
    given: list[T | None] = [vote for vote in votes if vote is not None]
    return given if full(given) else [*votes]


def half_asked(votes: Sequence[str]) -> bool:
    """Whether half of the readers or more asked for it."""
    return bool(votes) and 2 * votes.count(VOTE_ASKED) >= len(votes)


def even(votes: Sequence[str]) -> bool:
    """Whether the votes stayed divided and half of them asked: what the tie setting decides."""
    return (full(votes) and verdict(votes) is None
            and votes.count(VOTE_ASKED) == len(votes) // 2)


def together(ballots: Sequence[Sequence[EffectAnswer]]) -> tuple[EffectAnswer, ...]:
    """The votes on several pieces at once: a reader asked for all of them when he asked for
    each, else he said what he said of the first he did not ask for.

    A ballot that ended before the others was settled, so it says the same for the readers
    asked after it.
    """
    if not all(ballots):
        return ()
    readers = max(map(len, ballots), default=0)
    level = [(*votes, *(verdict(votes) or VOTE_UNSURE for _ in range(readers - len(votes))))
             for votes in ballots]
    return tuple(next((answer for answer in said if answer != VOTE_ASKED), VOTE_ASKED)
                 for said in zip(*level, strict=True))


def as_votes(answer: EffectAnswer) -> tuple[EffectAnswer, ...]:
    """What a rule decided itself, written as the votes of two readers who agree."""
    return (answer,) * RULES["forget_ask"].rounds[0]


def beside(votes: Sequence[EffectAnswer], mark: EffectAnswer) -> tuple[EffectAnswer, ...]:
    """The votes on a change a rule holds open, with the rule's ``mark`` beside them. The mark
    is no reader. It can hold open what most asked for and takes no other majority away: where
    it would, their answer stands once more."""
    said = verdict(votes)
    marked: tuple[EffectAnswer, ...] = (*votes, mark)
    if said is None or said == VOTE_ASKED or verdict(marked) == said:
        return marked
    return (*votes, said, mark)


@dataclass(frozen=True, slots=True)
class Compared:
    """A piece of a memory against what is left without it, over every time the same readers
    were asked for both.

    Attributes:
        piece: The readers who asked for the piece; of several, for the one most asked for.
        rest: The readers who asked for what is left.
        readers: The readers who answered.
    """

    piece: int = 0
    rest: int = 0
    readers: int = 0

    @classmethod
    def of(cls, pieces: Iterable[Sequence[str]], rest: Sequence[str]) -> Compared:
        """Compare the votes given so far."""
        return cls(max((votes.count(VOTE_ASKED) for votes in pieces), default=0),
                   rest.count(VOTE_ASKED), len(rest))

    @property
    def parted(self) -> bool:
        """Whether one side leads by enough votes to stop asking."""
        return abs(self.piece - self.rest) >= _LEAD

    @property
    def lasting(self) -> bool:
        """Whether so many readers answered that one mind among them is certain."""
        return self.readers >= _SURE

    @property
    def rest_asked(self) -> bool:
        """Whether that many readers without exception asked for what is left."""
        return self.lasting and self.rest == self.readers

    @property
    def half(self) -> bool:
        """Whether half of the readers or more asked for the piece."""
        return 2 * self.piece >= self.readers

    @property
    def most(self) -> bool:
        """Whether more than half of the readers asked for the piece."""
        return 2 * self.piece > self.readers


# The vote settings -------------------------------------------------------------------------
TiePolicy = Literal["smaller", "whole", "none"]
SMALLER: Final = "smaller"


def tie_policy() -> TiePolicy:
    """What an even ballot takes. Default: a supported smaller change."""
    return cast(TiePolicy, start_value("forget_tie", os.environ))


def whole_threshold() -> Literal[2, 3]:
    """The experimental two-vote threshold takes precedence over a tie rule."""
    return 2 if start_value("forget_whole_threshold", os.environ) == "2" else 3


def whole_allowed(votes: Sequence[str]) -> bool:
    """Whether the votes on a whole memory allow taking it whole.

    One "part" keeps it, except where it is the only dissent: that memory still needs the pick
    to have linked it to a broad request. Under a threshold of two, two of the first four
    readers are enough.
    """
    if not full(votes):
        return len(votes) > 1 and one_mind(votes, VOTE_ASKED)
    if whole_threshold() == 2:
        return votes[:_FULL].count(VOTE_ASKED) >= 2
    if verdict(votes) == VOTE_ASKED:
        return VOTE_PART not in votes or votes.count(VOTE_ASKED) == len(votes) - 1
    return even(votes) and tie_policy() == PART_WHOLE


def smaller_allowed(votes: Sequence[str]) -> bool:
    """Whether the votes on a whole memory leave it to its smaller change: some readers asked
    for the whole and one for a part, or the ballot is even and the tie setting says so."""
    if not contested(votes) or whole_threshold() == 2 or whole_allowed(votes):
        return False
    return tie_policy() == SMALLER if even(votes) else VOTE_PART in votes


def contested(votes: Sequence[str]) -> bool:
    """Whether the votes on a whole memory are divided so that a request stores what they
    came to: two readers or more asked for it, and not all."""
    return (full(votes) and votes.count(VOTE_ASKED) >= 2
            and not one_mind(votes, VOTE_ASKED))


# How many readers a decision asks -----------------------------------------------------------
def last_round(rule: RuleName, votes: Sequence[object]) -> int:
    """The readers of the last round of several, once every reader before it was asked and the
    provider still answers; else 0."""
    rounds = RULES[rule].rounds
    before = sum(rounds[:-1])
    return rounds[-1] if len(rounds) > 1 and len(votes) == before and not _silent(
        votes[:-rounds[-2]], votes[-rounds[-2]:]) else 0


def _silent(earlier: Sequence[object], last: Sequence[object]) -> bool:
    """Whether the provider gave no answer in a round after the first one, or fewer than three
    in all: asking on would only repeat the outage."""
    given = sum(vote is not None for vote in last)
    return not given or given + sum(vote is not None for vote in earlier) < 3


def settle(rule: RuleName, votes: Sequence[str | None],
           unsure: frozenset[str] = frozenset(), scale: Sequence[str] = ()) -> Settled:
    """Settle one decision key from the answers of the votes asked so far.

    Args:
        rule: The vote rule, normally the decision's own.
        votes: One answer per vote, in the order they were asked; None for a vote without a
            valid reply.
        unsure: Answers that mean the votes could not tell.
        scale: The answers by how much they ask for, for a middle answer; none without one.

    Returns:
        Settled: The accepted answer, or why there is none, or how many votes to add.
    """
    def accepted(value: str) -> Settled:
        return Settled(None, "unsure", 0) if value in unsure else Settled(value, "agreed", 0)

    table = RULES[rule]
    first, total, asked = table.rounds[0], sum(table.rounds), len(votes)
    given = [vote for vote in votes if vote is not None]
    kinds = dict.fromkeys(given)
    divided = Settled(None, "split" if len(kinds) > 1 else "unavailable", 0)
    if (table.stands or table.every) and len(given) >= first and len(
            set(given[:first])) == 1:
        return accepted(given[0])
    if table.every:
        left = min(first - len(given), total - asked)
        return divided if len(kinds) > 1 else Settled(None, "unavailable", max(0, left))
    if asked < first:
        return Settled(None, "unavailable", first - asked)
    if len(given) == asked and len(kinds) == 1 and not (
            table.twice and asked == first and given[0] == VOTE_ASKED):
        return accepted(given[0])
    start = first
    for end in tuple(accumulate(table.rounds))[1:]:
        if asked < end:
            # The last readers are asked only while they could still bring a majority.
            answers = scale or [kind for kind in kinds if kind not in unsure]
            hope = start == first or any(
                _majority([*given, *[answer] * (end - asked)], scale) for answer in answers)
            return Settled(None, "split", end - asked) if hope else divided
        found = _majority(given, scale) if len(given) > 2 else None
        if found is not None:
            return accepted(found)
        if end < total and _silent(votes[:start], votes[start:end]):
            return divided
        start = end
    return divided


def ballot(votes: Sequence[str | None], rule: RuleName = "forget_ask",
           ) -> tuple[EffectAnswer, ...]:
    """The effect answers that count for one row of a page, in the order they were asked.

    A page ends when its last row is settled, and a reader who was asked for another row says
    nothing about this one: the answers are those up to the round that settled the row. A
    missing answer is none of them. The first round ends a page only when it settled every
    row, so past it the answers of the second round always count.

    Args:
        votes: One answer per vote of the page, in the order they were asked; None for a vote
            without a valid reply.
        rule: The rule the page was asked by.

    Returns:
        tuple[EffectAnswer, ...]: The answers, or none when too few readers gave one.
    """
    table = RULES[rule]
    given = [vote for vote in votes if vote is not None]
    if table.every or len(votes) <= table.rounds[0]:
        return _answers(given if len(given) >= table.rounds[0] else ())
    for end in tuple(accumulate(table.rounds))[1:]:
        some = [vote for vote in votes[:end] if vote is not None]
        if len(some) > 2 and verdict(some) is not None:
            return _answers(some)
    return _answers(given if len(given) > 2 else ())


def _answers(votes: Sequence[str]) -> tuple[EffectAnswer, ...]:
    return cast(tuple[EffectAnswer, ...], tuple(votes))
