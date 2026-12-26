"""Sentences of saved messages that tell what a request asks to forget, as units of its record.

A finder nominates sentences (``StatementForget._scan``): every readable sentence sharing words
with the request or near its vector, the assistant's included. It may be wrong in every one.
`SentencePick` asks the forget pick which of them tell the asked fact, with the prompt, pages
and votes the pick always had, and then which of the request's candidate rows each one tells.

- A sentence that tells a candidate row goes with that row: its bytes join that row's
  ``sources``, so it is withheld when a number of that row is taken and by nothing else. Taking
  one number never withholds a sentence that tells another.
- A sentence no candidate row stands for is a unit of its own (change ``sentence``), with its
  own number and its own effect votes (`sentence_units`). It is withheld only when every vote
  calls it asked. Withholding it changes no memory.

Nothing here writes. The record stores what was picked, and only a consent made from the record
withholds a byte.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Protocol

from quotemem.core.forget_pick import MAX_FORGET_CANDIDATES, PART
from quotemem.core.recall_agent import content_terms, request_sentences
from quotemem.core.statement import statement_digest, token_seq
from quotemem.forget.request_record import UnitV1

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.forget_pick import ForgetPickV1
    from quotemem.core.query import ScopeV1
    from quotemem.forget.units import CandidateRow

type Pick = Callable[[str, Sequence[str]], ForgetPickV1]
"""One forget pick: the target and at most ``MAX_FORGET_CANDIDATES`` texts."""
type Veto = Callable[[str, str], object | None]
"""A reason why a text plainly tells something else than the target, or None
(``core.forget_match.exclusion``)."""

_SENTENCE: Final = "sentence"


@dataclass(frozen=True, slots=True)
class PickedSentences:
    """What of the nominated sentences tells the asked fact."""

    of_row: Mapping[str, tuple[QuoteSpanV1, ...]] = field(
        default_factory=dict[str, tuple["QuoteSpanV1", ...]])
    """Memory id to the sentences that tell the same fact as that row."""
    alone: tuple[tuple[QuoteSpanV1, str], ...] = ()
    """The sentences no candidate row stands for, each with its readable text."""

    def within(self, nominated: Sequence[QuoteSpanV1]) -> PickedSentences:
        """These less every sentence nobody nominated: a pick chooses, it adds none."""
        return PickedSentences(
            {memory_id: kept for memory_id, spans in self.of_row.items()
             if (kept := tuple(span for span in spans if span in nominated))},
            tuple(entry for entry in self.alone if entry[0] in nominated))


class Sentences(Protocol):
    """The pick over the sentences a planner nominated."""

    def __call__(self, statements: Sequence[str], spans: Sequence[QuoteSpanV1],
                 rows: Sequence[CandidateRow], *,
                 picked: Sequence[QuoteSpanV1] = ()) -> PickedSentences: ...


type Clauses = Callable[
    [ScopeV1, Sequence[str], Sequence[tuple[QuoteSpanV1, str]]],
    Mapping[QuoteSpanV1, tuple[tuple[QuoteSpanV1, str], ...]]]
"""For each sentence that is cut, its parts that tell one of the asked statements, each with its
readable text (`StatementForget.own_clauses`)."""


def no_sentences(statements: Sequence[str], spans: Sequence[QuoteSpanV1],
                 rows: Sequence[CandidateRow], *,
                 picked: Sequence[QuoteSpanV1] = ()) -> PickedSentences:
    """A core without a sentence pick withholds no nominated sentence."""
    del statements, spans, rows, picked
    return PickedSentences()


type AnswerParts = Callable[[Sequence[str], str], tuple[tuple[int, int], ...]]
"""The byte ranges of an answer that tell one of the statements it was about."""


def whole_answer(statements: Sequence[str], text: str) -> tuple[tuple[int, int], ...]:
    """All of an answer: it was read, whole, as asking for what was taken."""
    del statements
    return ((0, len(text.encode("utf-8"))),)


def _pages[T](rows: Sequence[T]) -> list[Sequence[T]]:
    return [rows[start:start + MAX_FORGET_CANDIDATES]
            for start in range(0, len(rows), MAX_FORGET_CANDIDATES)]


def _nearest(
    texts: Sequence[str], rows: Sequence[CandidateRow],
) -> list[list[list[Sequence[CandidateRow]]]]:
    """For each sentence the rows in the order they are asked about: steps of pages, a step
    being asked at once.

    A row is near by the words the sentence shares with its statement and with the words it
    quotes (a memory is stored in English, whatever was said), a word that few of the rows hold
    counting for more: of a hundred "kayak trip" rows the number tells them apart. A sentence
    that shares no word with any row has no nearest one, so all of them are one step, as is one
    page.
    """
    if len(rows) <= MAX_FORGET_CANDIDATES:
        return [[_pages(rows)] for _ in texts]
    terms = [content_terms(" ".join((row.statement, *row.quote_texts))) for row in rows]
    held = Counter(term for some in terms for term in some)
    ordered: list[list[list[Sequence[CandidateRow]]]] = []
    for text in texts:
        said = content_terms(text)
        near = [sum(1 / held[term] for term in said & some) for some in terms]
        ordered.append([_pages(rows)] if not any(near) else [
            [page] for page in _pages([rows[at] for at in sorted(
                range(len(rows)), key=lambda at: -near[at])])])
    return ordered


def _quotes(row: CandidateRow, span: QuoteSpanV1) -> bool:
    """Whether the row is made of words of this sentence."""
    return any(quote.evidence_id == span.evidence_id and quote.byte_start < span.byte_end
               and span.byte_start < quote.byte_end for quote in row.quotes)


def _told(pick: ForgetPickV1) -> set[int]:
    """The candidates a pick says tell the target or a part of it."""
    return {*pick.targets, *(i for i, role in enumerate(pick.roles) if role in ("same_fact", PART))}


@dataclass(frozen=True, slots=True)
class SentencePick:
    """`Sentences` over the forget pick.

    Attributes:
        read: Each span's text as a reader of the store sees it; "" for one withheld by now.
        pick: One forget pick, its prompt bytes frozen.
        veto: Drops a picked text that plainly tells another fact.
        run: Runs the picks of one step, concurrently or in order, results in order.
    """

    read: Callable[[Sequence[QuoteSpanV1]], Sequence[str]]
    pick: Pick
    veto: Veto
    run: Callable[[Sequence[Callable[[], ForgetPickV1]]], Sequence[ForgetPickV1]] = (
        lambda calls: [call() for call in calls])

    def __call__(self, statements: Sequence[str], spans: Sequence[QuoteSpanV1],
                 rows: Sequence[CandidateRow], *,
                 picked: Sequence[QuoteSpanV1] = ()) -> PickedSentences:
        """Judge the sentences against what was asked, then place each that was picked.

        ``picked`` are those a planner's own pick already called the asked fact: they are only
        placed.

        Raises:
            QuoteMemError: ``provider_unavailable`` when a pick got fewer than two answered
                votes: nothing was closed, so the same request sent again starts over.
        """
        distinct = list(dict.fromkeys(spans))
        shown = [(span, text) for span, text in zip(distinct, self.read(distinct), strict=True)
                 if text.strip()]
        asked = [statement for statement in dict.fromkeys(statements) if statement.strip()]
        settled = set(picked)
        told = settled.union(span for span, _ in self._picked(
            asked, [entry for entry in shown if entry[0] not in settled]))
        found = [entry for entry in shown if entry[0] in told]
        offered = [row for row in rows if row.readable and row.statement.strip()]
        if not found or not offered:
            return PickedSentences(alone=tuple(found))
        return self._placed(found, offered)

    def _picked(self, asked: Sequence[str],
                shown: Sequence[tuple[QuoteSpanV1, str]]) -> list[tuple[QuoteSpanV1, str]]:
        jobs = [(statement, page) for statement in asked for page in _pages(shown)]
        taken: set[QuoteSpanV1] = set()
        for (statement, page), pick in zip(jobs, self._ask(
                [(statement, [text for _, text in page]) for statement, page in jobs]),
                strict=True):
            taken.update(page[i][0] for i in _told(pick)
                         if self.veto(statement, page[i][1]) is None)
        return [entry for entry in shown if entry[0] in taken]

    def _placed(self, picked: Sequence[tuple[QuoteSpanV1, str]],
                rows: Sequence[CandidateRow]) -> PickedSentences:
        """Which rows each picked sentence tells: the same pick with the sentence as target.

        With one row to go with, a sentence that tells the asked fact still has to tell the
        row's: the row can be there for a name alone. Of more rows than one pick takes, the
        nearest to the sentence are asked about first (`_nearest`), and the next ones only while
        a pick names one that is not made of this sentence (`_quotes`): a hundred trips would
        otherwise be a thousand picks.
        """
        of_row: dict[str, dict[QuoteSpanV1, None]] = {}
        placed: set[QuoteSpanV1] = set()
        waiting: list[tuple[QuoteSpanV1, str, list[list[Sequence[CandidateRow]]]]] = [
            (span, text, steps) for (span, text), steps in zip(
            picked, _nearest([text for _, text in picked], rows), strict=True)]
        while waiting:
            jobs = [(at, page) for at, (_, _, steps) in enumerate(waiting) for page in steps[0]]
            further: set[int] = set()
            for (at, page), pick in zip(jobs, self._ask(
                    [(waiting[at][1], [row.statement for row in page]) for at, page in jobs]),
                    strict=True):
                span, text, _ = waiting[at]
                for i in _told(pick):
                    if self.veto(text, page[i].statement) is None:
                        of_row.setdefault(page[i].memory_id, {})[span] = None
                        placed.add(span)
                        if not _quotes(page[i], span):
                            further.add(at)
            waiting = [(span, text, steps[1:]) for at, (span, text, steps) in enumerate(waiting)
                       if at in further and len(steps) > 1]
        return PickedSentences(
            {memory_id: tuple(found) for memory_id, found in of_row.items()},
            tuple(entry for entry in picked if entry[0] not in placed))

    def answer_parts(self, statements: Sequence[str], text: str) -> tuple[tuple[int, int], ...]:
        """Which bytes of an answer in other words tell one of ``statements``.

        The votes read the whole message as asking for what was taken. One sentence is that
        answer, whole. Of several, each goes on its own when the pick says it tells what was
        asked or taken; what the person said beside the answer stays.
        """
        cut = [(start, end) for start, end in request_sentences(text) if text[start:end].strip()]
        if len(cut) < 2:
            return whole_answer(statements, text)
        asked = [words for words in dict.fromkeys(statements) if words.strip()]
        jobs = [(words, page) for words in asked for page in _pages(cut)]
        told: set[tuple[int, int]] = set()
        for (words, page), pick in zip(jobs, self._ask(
                [(words, [text[start:end] for start, end in page]) for words, page in jobs]),
                strict=True):
            told.update(page[i] for i in _told(pick)
                        if self.veto(words, text[slice(*page[i])]) is None)
        return tuple((len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8")))
                     for start, end in cut if (start, end) in told)

    def _ask(self, jobs: Sequence[tuple[str, Sequence[str]]]) -> Sequence[ForgetPickV1]:
        def call(target: str, texts: Sequence[str]) -> Callable[[], ForgetPickV1]:
            return lambda: self.pick(target, texts)

        return self.run([call(target, texts) for target, texts in jobs]) if jobs else ()


def sentence_units(alone: Sequence[tuple[QuoteSpanV1, str]], first: int) -> tuple[UnitV1, ...]:
    """One unit per sentence no row stands for, numbered from ``first``: its words now, nothing
    after, its own bytes as the only ones it may withhold. The same words said in several
    places are one unit."""
    said: dict[tuple[str, ...], list[QuoteSpanV1]] = {}
    for span, text in alone:
        said.setdefault(tuple(token_seq(text)) or (text,), []).append(span)
    texts = {tuple(token_seq(text)) or (text,): text for _, text in reversed(alone)}
    return tuple(
        UnitV1(n=number, item=None, change=_SENTENCE, now=texts[key], after=None,
               statement_digest=statement_digest(texts[key]), sources=tuple(dict.fromkeys(spans)))
        for number, (key, spans) in enumerate(said.items(), first))
