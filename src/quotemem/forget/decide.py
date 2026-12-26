"""Decide what a request's votes allow, from a table of answers and no text (but `still_open`).

A change goes when the votes call it asked (`UnitV1.asked`). One thing more is needed for a
whole row that holds a smaller change, or that replaced an older memory: a majority must have
called each of those not asked. Measured live, a request for an old value is now and then
called a request for the whole row by both votes, and a request for the whole row nearly always
counts as one for the old value too, so two such answers do not say which was meant. A person
is asked then. With nobody there to answer, the smaller change goes, because either reading
contains it.

Details of one memory ("at the pool", "on Mondays") are judged beside what it says without
them (``units.votes_of``): the whole row is asked for only when no piece of it was refused, and
then it goes with its details. Otherwise the details most votes asked for go together in one
change, and without one the person is asked.

A row the votes did not settle, or have no answer for, becomes one line of a question. Every
other row is left. A number is taken only when all of its rows are. A row that is taken does
not wait for one that is unclear.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from quotemem.core.forget_consent import (
    PART_VERSIONS,
    VOTE_ASKED,
    VOTE_NOT_ASKED,
    VOTE_UNSURE,
)
from quotemem.decide.policy import (
    SMALLER,
    full,
    half_refused,
    is_refused,
    maybe_asked,
    one_mind,
    support,
    verdict,
)
from quotemem.forget.request_record import (
    CUT,
    REWORD,
    SENTENCE_ONLY,
    WHOLE,
    UnitV1,
    asked_about,
)
from quotemem.forget.told_beside import loses_only_its_words
from quotemem.forget.units import fit


@dataclass(frozen=True, slots=True)
class Decision:
    """What the votes allow: unit numbers only."""

    take: tuple[int, ...]
    """Numbers every vote called asked for each of their rows: carried out now."""
    ask: tuple[tuple[int, ...], ...]
    """One tuple per row in doubt: its numbers, least loss first, the whole row last. With
    nobody there to answer, these are the rows to report as left."""
    leave: tuple[int, ...]
    """Numbers nobody asked for: untouched, and they stop nothing."""


def _all(units: Iterable[UnitV1], answer: str) -> bool:
    if answer == VOTE_ASKED:
        return all(unit.asked for unit in units)
    return all(verdict(unit.votes) == answer for unit in units)


def _whole(unit: UnitV1) -> bool:
    return unit.change in (WHOLE, SENTENCE_ONLY)


def _left_open(big: UnitV1 | None) -> bool:
    """Whether a rule or a reader left the whole memory open and most did not refuse it."""
    return big is not None and VOTE_UNSURE in big.votes and not is_refused(big.votes)


def _details(cuts: Sequence[UnitV1], big: UnitV1 | None) -> UnitV1 | None:
    """The one change that takes every detail the votes asked for. None when there is none, or
    when the votes want part of the whole row kept and do not say which."""
    asked = [unit for unit in cuts if _all([unit], VOTE_ASKED)]
    best = max(asked, key=lambda unit: len(unit.details), default=None)
    if best is None:
        return None
    # A grouped unsure answer may stand for a split whole vote. Only a
    # separately bound resolution can select its smaller effect.
    if _left_open(big) and not (best.basis and best.basis.resolution == SMALLER):
        return None
    return best if {d for unit in asked for d in unit.details} <= set(best.details) else None


def _detail_lines(cuts: Sequence[UnitV1], big: UnitV1 | None) -> list[int]:
    """The details to show in a question, the likeliest first: those the votes did not refuse,
    or each of them when none is and the whole row was not what was meant either. Before them
    the change that takes exactly those most votes asked for, where they are several."""
    each = [unit for unit in cuts if len(unit.details) == 1 and unit.votes]
    open_ = [unit for unit in each if not _all([unit], VOTE_NOT_ASKED)]
    if not open_ and _left_open(big):
        return []
    asked = {unit.details[0] for unit in each if verdict(unit.votes) == VOTE_ASKED}
    return [unit.n for unit in cuts if len(unit.details) > 1 and set(unit.details) == asked] + [
        unit.n for unit in sorted(open_ or each, key=lambda unit: -support(unit.votes))]


def _everything(whole: Mapping[str, UnitV1], small: Mapping[str, Sequence[UnitV1]]) -> bool:
    """Whether the votes ask for all that is told of somebody or something: every one called
    two memories of different facts asked whole, and at least one of them has no smaller
    change and no older memory, so nothing less of it can have been meant. A memory with a
    cut counts for nothing: "Forget Cedar Pool." takes the pool's name and leaves the swim."""
    asked = [unit for unit in whole.values() if _all([unit], VOTE_ASKED)
             and unit.item is not None and unit.followed_by not in whole and not any(
                 other.change == CUT and not other.details for other in small[unit.row])]
    return len(asked) > 1 and any(
        unit.followed_by is None and not small[unit.row] for unit in asked)


def decide(units: Sequence[UnitV1], *, answerable: bool = True) -> Decision:
    """Apply the table to closed, voted units.

    Args:
        units: The units of one request as the builder numbered them: for each row its
            smaller changes first, the whole row last.
        answerable: Whether a person is there to answer a question.
    """
    units = asked_about(units)
    numbers: dict[int, list[UnitV1]] = {}
    small: dict[str, list[UnitV1]] = {}
    """By memory: its own smaller changes, then the older memories it replaced."""
    whole: dict[str, UnitV1] = {}
    for unit in units:
        numbers.setdefault(unit.n, []).append(unit)
        small.setdefault(unit.row, [])
        if _whole(unit):
            whole[unit.row] = unit
        else:
            small[unit.row].append(unit)
    for unit in whole.values():
        if unit.followed_by in small:
            small[unit.followed_by].append(unit)
    agreed = {n for n, members in numbers.items() if _all(members, VOTE_ASKED)}
    refused = {n for n, members in numbers.items() if _all(members, VOTE_NOT_ASKED)}
    take = set(agreed)
    everything = _everything(whole, small)
    lines: list[tuple[int, ...]] = []
    for memory_id, smaller in small.items():
        big = whole.get(memory_id)
        if big is not None and loses_only_its_words(big, units, take):
            continue
        cuts = [unit for unit in smaller if unit.details]
        smaller = [unit for unit in smaller if not unit.details]
        wanted = _details(cuts, big)
        take -= {unit.n for unit in cuts if unit is not wanted}
        details = _detail_lines(cuts, big)
        apart = smaller
        if wanted is not None:
            smaller = [*smaller, wanted]
        own = [unit.n for unit in smaller if not _whole(unit) and unit.n in agreed]
        line = tuple(dict.fromkeys(
            [unit.n for unit in apart] + details + ([big.n] if big is not None else [])))
        if big is None or big.n not in agreed:
            # Each smaller change shows the text left when it alone is made, so one goes.
            take -= set(own[1:])
            settled = [unit.n for unit in smaller if unit.n in agreed]
        elif big.followed_by is not None:
            # What was replaced holds no current value: the whole of it goes with its parts.
            take -= {n for n in own if n != big.n}
            settled = [big.n]
        elif _all(apart, VOTE_NOT_ASKED) or everything and not any(
                len(numbers[n]) > 1 for n in own) or (
                    full(big.votes) and one_mind(big.votes, VOTE_ASKED) and not own):
            # Asked for everything, or for this one by four readers who saw no smaller change to
            # ask for, a whole memory contains each smaller change of it, and the older one it
            # replaced goes by its own votes.
            take -= {unit.n for unit in cuts} | set(own)
            settled = [big.n]
        elif named := [unit.n for unit in smaller if unit.change == REWORD and unit.n in agreed]:
            # A name is offered only to a request that was read as asking for the name, so
            # the name is what was meant, and what is known stays.
            take -= {big.n, *(n for n in own if n != named[0])}
            settled = named
        elif all(unit.change == CUT for unit in apart if not _all([unit], VOTE_NOT_ASKED)):
            # A cut is shown with the text it leaves, and every vote called that change what was
            # asked. It takes all that was asked, so the rest of the memory stays.
            take -= {big.n, *own[1:]}
            settled = own[:1]
        else:
            take.discard(big.n)
            meant = [unit.n for unit in smaller if unit.n in agreed]
            if answerable:
                take -= set(meant)
            else:
                take -= set(own[1:])
            settled = []
        if not settled and any(n not in refused for n in line):
            lines.append(line)
    ask: list[tuple[int, ...]] = []
    for line in lines:
        rest = tuple(n for n in line if n not in take)
        if any(n not in refused for n in rest):
            ask.append(rest)
    # Every number held back is in one line, and a line inside another says nothing more.
    shown = {n for line in ask for n in line}
    shown |= {unit.n for unit in units if unit.details}
    done = {unit.row for n in take for unit in numbers[n]}
    ask += [(n,) for n in sorted(agreed - take - shown)
            if any(unit.row not in done for unit in numbers[n])]
    ask = [line for at, line in enumerate(ask) if not any(
        set(line) < set(other) or (line == other and at > first)
        for first, other in enumerate(ask))]
    shown = {n for line in ask for n in line}
    return Decision(tuple(sorted(take)), tuple(ask),
                    tuple(sorted(numbers.keys() - take - shown)))


def still_open(units: Sequence[UnitV1], decision: Decision, asked: str = "", *,
               several: bool = False) -> tuple[Decision, bool]:
    """What is left to ask about beside a change every vote asked for, and whether that change
    waits for the answer.

    It waits only when some vote asked for another memory too, or could not tell, and that
    memory has as many words of what was ``asked`` as the one that goes: the request may mean
    that one instead. One with fewer is asked about after the change, or stays when half of its
    votes or more refused it. So does what a vote refused and none asked for.

    A request that may mean ``several`` memories ("everything about Theo") can mean both, so
    the change waits only when the readers contradict each other on the other memory: some
    asked for it and some refused it ("the spare key", with one under the mat and one given
    away).
    """
    units = asked_about(units)
    less = _fit_less(units, decision.take, asked)
    over = {n for n in less if all(half_refused(unit.votes) for unit in units if unit.n == n)}
    votes = {n: [unit.votes for unit in units if unit.n == n]
             for line in decision.ask for n in line}
    whole = {unit.n for unit in units if _whole(unit)}
    clarify = {unit.row for unit in units if unit.basis and unit.basis.blocked}
    choices = {unit.n for unit in units if unit.row in clarify and _whole(unit)}
    ask = tuple(line for line in decision.ask if choices.intersection(line)
                or not over.issuperset(line) and any(
                    VOTE_ASKED in said or VOTE_NOT_ASKED not in said
                    for n in line for said in votes[n]))
    return replace(decision, ask=ask), any(
        VOTE_ASKED in said and VOTE_NOT_ASKED in said if several else maybe_asked(said)
        for line in ask for n in line if n in whole - less for said in votes[n])


def _fit_less(units: Sequence[UnitV1], take: Iterable[int], asked: str) -> set[int]:
    """The numbers whose every memory has fewer words of the request than one that goes. A bare
    sentence, or a memory that cannot be read, is not compared."""
    told = {unit.row: unit.now for unit in units if unit.now and unit.item is not None
            and unit.item.part != PART_VERSIONS}
    taken = {unit.row for unit in units if unit.n in take}
    best = max((fit(asked, told[row]) for row in taken & told.keys()), default=0)
    less = {row for row, text in told.items() if row not in taken and fit(asked, text) < best}
    return {unit.n for unit in units} - {unit.n for unit in units if unit.row not in less}
