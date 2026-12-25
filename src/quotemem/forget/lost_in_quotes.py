"""Find in a memory's own quotes the words a smaller change takes out of its statement.

A correction is stored as "... in Epping, not in Harlow" and was written "done with Harlow".
The statement loses its old place, and the message it rests on still tells it. The cut is one
change in both places: where a clause of the quote still says a word the statement
loses, that clause is read by itself and the words alone go.

Reads stored statements and quotes: no list of words, no pattern, no script.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_consent import VOTE_NOT_ASKED, VOTE_PART
from quotemem.core.privacy import clause_pieces
from quotemem.core.recall_agent import request_sentences
from quotemem.core.shared_clause import only_words
from quotemem.decide.policy import at_least, verdict
from quotemem.forget.effect import Effect
from quotemem.forget.request_record import CUT, DROP_ASIDE, EffectAnswer, LeftOpen, UnitV1
from quotemem.forget.units import CandidateRow

type _Key = tuple[int, str]


@dataclass(frozen=True, slots=True)
class LostWords:
    """The words one clause of a quote still says of what a change takes out of its memory.

    Attributes:
        unit: The change, by its number and its memory.
        clause: The clause that says them, as it is put to the votes.
        spans: The bytes of those words alone.
        open: The change names nothing else in this quote, so what stays there is in doubt even
            when no vote asked for it.
    """

    unit: _Key
    clause: str
    spans: tuple[QuoteSpanV1, ...]
    open: bool


def lost_in_quotes(
    units: Iterable[UnitV1], numbers: Collection[int], rows: Mapping[str, CandidateRow],
    retold: Mapping[str, Sequence[tuple[QuoteSpanV1, str]]] = MappingProxyType({}),
    sure: Collection[int] = (),
) -> tuple[LostWords, ...]:
    """The clauses that still say what the changes ``numbers`` take out of a statement.

    A clause another memory rests on is that memory's: its own vote decided about it. What the
    same change already takes there, or one of those that go for ``sure``, is not read twice.
    Another line of a question is no such change: the person takes one of them.

    ``retold`` are the sentences of other messages the readers found to tell the same fact as a
    memory. They are read like its quotes, also where another memory rests on them: "I used to
    live in Harlow; I'm in Epping now" tells the old place whoever quotes it.
    """
    units = tuple(units)
    changed = {unit.row for unit in units if unit.n in numbers}
    claimed = [(unit.n, span) for unit in units if unit.n in numbers and not unit.protected
               for span in unit.sources]
    staying = [quote for key, row in rows.items() if key not in changed for quote in row.quotes]
    found: list[LostWords] = []
    for unit in units:
        row = rows.get(unit.row)
        if (unit.n not in numbers or unit.change not in (CUT, DROP_ASIDE) or unit.protected
                or row is None or unit.now is None or unit.after is None):
            continue
        taken = [span for n, span in claimed if n == unit.n or n in sure]
        quoted = tuple(zip(row.quotes, row.quote_texts, strict=False))
        for quote, text in (*quoted, *retold.get(unit.row, ())):
            raw = text.encode()
            if not text or len(raw) != quote.byte_end - quote.byte_start:
                continue
            for low, high in _clauses(text):
                clause = raw[low:high].decode()
                spans = tuple(span for a, b in only_words(clause, unit.now, unit.after)
                              if not _meets(span := quote.model_copy(update={
                                  "byte_start": quote.byte_start + low + a,
                                  "byte_end": quote.byte_start + low + b}), taken))
                whole = quote.model_copy(update={"byte_start": quote.byte_start + low,
                                                 "byte_end": quote.byte_start + high})
                other = any(_inside(whole, held) and held != quote for held in staying)
                if spans and (not other or (quote, text) not in quoted):
                    found.append(LostWords((unit.n, unit.row), clause, spans,
                                           open=not other and not _meets(quote, unit.sources)))
    return tuple(found)


def settle_lost(
    units: Sequence[UnitV1], numbers: Collection[int], rows: Mapping[str, CandidateRow],
    votes: Callable[[Sequence[Effect]], Mapping[str, Sequence[EffectAnswer]]],
    retold: Mapping[str, Sequence[tuple[QuoteSpanV1, str]]] = MappingProxyType({}),
    sure: Collection[int] = (),
) -> tuple[tuple[UnitV1, ...], LeftOpen]:
    """The changes with the words their quotes lose too, and the words that stay in doubt.

    "asked" and "part" both say that what was asked for is in a clause, and only the words of
    the change go, so a majority of either takes them. Without it the clause stays, and the
    answer says that something is left, unless a majority refused it and the change took its
    words elsewhere in the same quote.
    """
    found = lost_in_quotes(units, numbers, rows, retold, sure)
    if not found:
        return tuple(units), LeftOpen()
    shown = {lost.clause: f"lost-{at}" for at, lost in enumerate(found)}
    given = votes([Effect(key, clause) for clause, key in shown.items()])
    more: dict[_Key, list[QuoteSpanV1]] = {}
    doubt: dict[str, LeftOpen] = {}
    for lost in found:
        key = shown[lost.clause]
        ballot = given.get(key, ())
        if at_least(ballot, VOTE_PART):
            more.setdefault(lost.unit, []).extend(lost.spans)
        elif lost.open or verdict(ballot) != VOTE_NOT_ASKED:
            doubt.setdefault(key, LeftOpen.voted(ballot, None, lost.spans))
    return tuple(unit.model_copy(update={
        "sources": tuple(dict.fromkeys((*unit.sources, *more[unit.n, unit.row]))),
        "exact_sources": True}) if (unit.n, unit.row) in more else unit for unit in units
    ), LeftOpen().joined(*doubt.values())


def _clauses(text: str) -> list[tuple[int, int]]:
    return [piece for start, end in request_sentences(text)
            for piece in clause_pieces(text, start, end)]


def _inside(part: QuoteSpanV1, quote: QuoteSpanV1) -> bool:
    return (part.evidence_id == quote.evidence_id and quote.byte_start <= part.byte_start
            and part.byte_end <= quote.byte_end)


def _meets(span: QuoteSpanV1, others: Iterable[QuoteSpanV1]) -> bool:
    return any(span.evidence_id == other.evidence_id and span.byte_start < other.byte_end
               and other.byte_start < span.byte_end for other in others)
