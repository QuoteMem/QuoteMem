"""The numbered lines of a question, in words.

One place words them for every route: a chat's reply, a client that shows numbered choices,
the console's page, a prepared plan and the text an answer in other words is read beside
(`question_lines`). The numbers, and what each may take, are the record's
(``forget.request_record.QuestionV1``).

A line says what stays of a memory it changes, and what a memory says that it takes whole. Two
kinds of line would not tell a person what they pick, and carry the sentence of the message as
well: one that takes only words of a message, and one that reads like another line which does
the same ("Correction" of two messages that begin so). Lines that still read alike carry the
day it was said on, then the time if that tells them apart.

A question goes only to the person whose memories it is about, as the answer to what they
asked (``forget_answers.somebody_there``), and nobody who may read it may not read the list. So
a line gives the text of a memory marked sensitive like any other: a line without it would not
tell the person which of their memories they pick.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final, Literal

from quotemem.core.entities import USER
from quotemem.core.statement import token_seq
from quotemem.forget.last_offer import leaves_statement
from quotemem.forget.request_record import VERSIONS, WHOLE, UnitV1, displayed
from quotemem.forget.seams import Line, OutcomeRow, Takes
from quotemem.service.forget_parts import meets

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.query import ScopeV1
    from quotemem.forget.request_record import QuestionV1
    from quotemem.forget.units import CandidateRow
    from quotemem.service.forget_core import Rows

_ERASED: Final = "erased"
_SENTENCES: Final = 3
"""The most sentences a line shows of the messages its words stand in."""

type _Detail = Literal["plain", "sentence", "day", "time"]
"""How much a line tells beside what it takes; each tells what the one before it does."""
_APART: Final[tuple[_Detail, ...]] = ("sentence", "day", "time")


def outcome_row(unit: UnitV1, reason: str | None = None) -> OutcomeRow:
    """A unit as the reply names it. A sentence no memory stands for names no memory."""
    item = unit.item
    return OutcomeRow(
        n=unit.n, memory_id="" if item is None else item.memory_id,
        revision_id="" if item is None else item.revision_id,
        change=unit.change, statement=unit.now, after=unit.after, reason=reason,
        message=unit.sources[0].evidence_id if item is None else None,
        span=unit.sources[0] if item is None else None)


@dataclass(frozen=True, slots=True)
class _Wording:
    """What the units of one question say, unit by unit.

    Attributes:
        heads: The memories of the units as the store gives them.
        told: Where the words of each unit stand: the sentence, and what is left of it.
        days: The local dates and times each unit was said on.
    """

    heads: Mapping[str, CandidateRow]
    told: Mapping[tuple[int, str], tuple[tuple[str, str], ...]]
    days: Mapping[tuple[int, str], tuple[str, ...]] = field(
        default_factory=dict[tuple[int, str], tuple[str, ...]])

    def stands(self, unit: UnitV1) -> bool:
        """Whether the memory still says what the question was made from."""
        if unit.item is None:
            return True
        head = self.heads.get(unit.row)
        return head is not None and head.readable and head.lifecycle != _ERASED and (
            head.revision_id == unit.item.revision_id
            or unit.change != VERSIONS and head.statement_digest == unit.statement_digest)

    def people(self, units: Sequence[UnitV1]) -> set[str]:
        return {person for unit in units if (head := self.heads.get(unit.row)) is not None
                for person in (head.entity_id, *head.about) if person and person != USER}

    def shown(self, units: Sequence[UnitV1]) -> list[UnitV1]:
        return [unit for unit in units if unit.now]

    def row(self, unit: UnitV1) -> OutcomeRow:
        return replace(outcome_row(unit), statement=self.goes(unit) or None)

    def _in_sentence(self, unit: UnitV1, text: str, detail: _Detail) -> str:
        """``text`` with the sentences its words stand in, unless it says them itself."""
        # What a memory says may be the same before and after: only the message changes then.
        change = leaves_statement(unit)
        where = [(f'"{before}" → "{after}"' if after else f'"{before}" → —') if change
                 else f'"{before}"'
                 for before, after in self.told.get((unit.n, unit.row), ())
                 if token_seq(before) != token_seq(text)]
        if detail in ("day", "time"):
            stamps = self.days.get((unit.n, unit.row), ())
            where += (stamps[:_SENTENCES] if detail == "time" else
                      tuple(dict.fromkeys(s.partition(" ")[0] for s in stamps))[:_SENTENCES])
        return f"{text} ({'; '.join(where)})" if where else text

    def goes(self, unit: UnitV1, detail: _Detail = "plain") -> str:
        """What a unit takes, as it reads now."""
        text = unit.now or ""
        return self._in_sentence(unit, text, detail) if (
            detail != "plain" or unit.item is None) else text

    def stays(self, unit: UnitV1, detail: _Detail = "plain") -> str:
        """What is left of a memory; "" where nothing is."""
        if unit.change == VERSIONS:
            head = self.heads.get(unit.row)
            text = "" if head is None else head.statement
        else:
            text = unit.after or ""
        return self._in_sentence(unit, text, detail) if text and (
            detail != "plain" or leaves_statement(unit)) else text

    def text(self, units: Sequence[UnitV1], detail: _Detail = "plain") -> str:
        """A line about ``units``: what stays, else what goes."""
        shown = self.shown(units)
        texts = [text for unit in shown if (text := self.stays(unit, detail))] or [
            self.goes(unit, detail) for unit in shown]
        return " ".join(dict.fromkeys(texts))

    def kept(self, units: Sequence[UnitV1]) -> str:
        """What ``units`` say now, which the line that takes nothing leaves."""
        return " ".join(dict.fromkeys(
            head.statement if (head := self.heads.get(unit.row)) is not None else self.goes(unit)
            for unit in self.shown(units)))

    def change(self, units: Sequence[UnitV1], detail: _Detail = "plain") -> str:
        """What each unit reads now and, after an arrow, what would stay of it."""
        return "; ".join(self.goes(unit, detail) if unit.after is None else
                         f"{self.goes(unit)} → {self.stays(unit, detail)}"
                         for unit in self.shown(units))


def _said(units: Iterable[UnitV1], heads: Mapping[str, CandidateRow],
          ) -> dict[tuple[int, str], Sequence[QuoteSpanV1]]:
    """Where each unit was said: the words it takes of messages, else what its memory quotes."""
    return {(unit.n, unit.row): unit.sources or (
        heads[unit.row].quotes if unit.row in heads else ()) for unit in units}


def _told(rows: Rows, units: Sequence[UnitV1], heads: Mapping[str, CandidateRow],
          ) -> dict[tuple[int, str], tuple[tuple[str, str], ...]]:
    """The sentences each unit's words stand in, with what is left of them."""
    said_in = _said(units, heads)
    places = rows.sentences([span for spans in said_in.values() for span in spans])
    found: dict[tuple[int, str], tuple[tuple[str, str], ...]] = {}
    for unit in units:
        told: dict[QuoteSpanV1, str] = {}
        for span in said_in[unit.n, unit.row]:
            place = places.get(span)
            if place is not None:
                told.setdefault(*place)
        said: dict[str, str] = {}
        for whole, text in told.items():
            left = bytearray(text.encode())
            for span in unit.sources:
                if meets(span, (whole,)):
                    low, high = (min(max(at - whole.byte_start, 0), len(left))
                                 for at in (span.byte_start, span.byte_end))
                    left[low:high] = b" " * (high - low)
            said.setdefault(_plain(text), _plain(left.decode(errors="ignore")))
        found[unit.n, unit.row] = tuple(said.items())[:_SENTENCES]
    return found


def _days(rows: Rows, units: Sequence[UnitV1], heads: Mapping[str, CandidateRow],
          ) -> dict[tuple[int, str], tuple[str, ...]]:
    """The dates and times of each unit, earliest local day first."""
    said_in = _said(units, heads)
    days = rows.days([span for spans in said_in.values() for span in spans])
    return {key: tuple(sorted({days[span] for span in spans if span in days}))
            for key, spans in said_in.items()}


def _plain(text: str) -> str:
    """One line of text; "" where only signs are left."""
    return " ".join(text.split()) if token_seq(text) else ""


def _takes(units: Sequence[UnitV1]) -> Takes:
    """An old memory that goes with the words about it is part of that smaller change. Alone,
    it goes whole, and the line says so."""
    if not units:
        return "nothing"
    return "whole" if all(unit.item is None or unit.change == WHOLE for unit in units) else "part"


def question_lines(units: Sequence[UnitV1], question: QuestionV1 | None, rows: Rows,
                   scope: ScopeV1) -> tuple[Line, ...]:
    """The lines of ``question``, each under its number, in the order it shows them.

    What another line takes alone is not repeated (``request_record.displayed``).
    """
    if question is None:
        return ()
    groups = [[unit for unit in units if unit.n in line] for line in displayed(question.shown)]
    every = [unit for group in groups for unit in group]
    memories = list(dict.fromkeys(unit.row for unit in every if unit.item is not None))
    heads: Mapping[str, CandidateRow] = rows.heads(scope, memories) if memories else {}
    wording = _Wording(heads, {} if question.preview else _told(rows, every, heads))
    texts = [wording.text(group) if group else "" for group in groups]
    kinds: list[Takes] = [_takes(group) for group in groups]
    details: list[_Detail] = ["plain"] * len(groups)
    for detail in _APART:
        labels = list(zip(kinds, texts, strict=True))
        read = Counter(labels)
        alike = [n for n, group in enumerate(groups) if group and read[labels[n]] > 1]
        if alike and detail == "day":
            wording = replace(wording, days=_days(
                rows, [unit for n in alike for unit in groups[n]], heads))
        proposed = {n: wording.text(groups[n], detail) for n in alike}
        for n, text in proposed.items():
            if detail == "time" and not any(
                    labels[m] == labels[n] and other != text
                    for m, other in proposed.items()):
                continue
            details[n], texts[n] = detail, text
    first = next((group for group in groups if group), list[UnitV1]())
    lines: list[Line] = []
    for n, (kind, text, group, detail) in enumerate(
            zip(kinds, texts, groups, details, strict=True), 1):
        about = group or first
        people = wording.people(about)
        lines.append(Line(
            n=n, takes=kind, text=text if group else wording.kept(every),
            change=wording.change(group, detail),
            memory_id=next((unit.row for unit in about if unit.item is not None), None),
            subject_id=next(iter(people)) if len(people) == 1 else None,
            rows=tuple(map(wording.row, group)), stands=all(map(wording.stands, group))))
    return tuple(lines)


def answered_beside(lines: Sequence[Line]) -> str | None:
    """The question as an answer in other words is read beside it; None without one."""
    return "\n".join(f"{line.n}. {line.change or '—'}" for line in lines) or None


def line_of(lines: Sequence[Line]) -> dict[int, int]:
    """The number of the line that takes each unit, by the unit's own. What several lines take
    has none."""
    found: dict[int, set[int]] = {}
    for line in lines:
        for row in line.rows:
            found.setdefault(row.n, set()).add(line.n)
    return {n: min(at) for n, at in found.items() if len(at) == 1}
