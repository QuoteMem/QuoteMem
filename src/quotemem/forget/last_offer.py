"""What a request that found nothing can still be a question about.

Every finder came back empty, or the readers could not settle what was asked. Two things the
store holds may still be what the person meant:

- a word that stands in a message and in no memory, written otherwise there ("Mjke lent me
  his drill." of a memory that says Mike): the one change that takes those bytes and leaves
  every statement as it is, and each memory resting on them whole;
- the one memory that holds all the asked words, or whose replaced value they name.

The votes are asked about the word by itself first, like about any other words that stand only in
messages (``ForgetCore._in_messages``): what they settle is not asked about. A unit made here is
in doubt from the start, so it is a line of a question when a person can answer and is named as
left when nobody can. No vote takes it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from difflib import SequenceMatcher
from typing import Final

from quotemem.core.ended_parts import replaced_part, replaced_text
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.forget_consent import PART_REWORD, ItemRef
from quotemem.core.recall_agent import content_terms
from quotemem.core.statement import statement_digest, token_contained, token_seq, token_spans
from quotemem.core.written_names import name_words
from quotemem.forget.request_record import CUT, SENTENCE_ONLY, UnitV1
from quotemem.forget.units import CandidateRow

type Standing = Callable[[Sequence[str]], Mapping[str, tuple[QuoteSpanV1, ...]]]
"""Where each of the given words stands in the readable messages of the scope."""

_MAX_RESTING: Final = 3
"""A question has five lines: words more memories rest on are offered by themselves."""


def _told(row: CandidateRow) -> tuple[str, ...]:
    """What a memory itself says: its statement, its keywords and what it calls anybody."""
    return (row.statement, *row.keywords, *row.names, *row.labels)


def _shown(term: str, texts: Iterable[str]) -> bool:
    return any(token_contained(term, text) for text in texts)


def unrecorded_words(
    phrases: Sequence[str], rows: Sequence[CandidateRow], standing: Standing,
) -> tuple[str, tuple[QuoteSpanV1, ...]] | None:
    """The asked word that only messages show, and every place it stands in.

    The request must align with a unique stored spelling around the displaced
    position. Only the person's own message can supply the alternative. Content
    outside the aligned span may identify a fact instead, in which case no word
    is offered on its own.
    """
    texts = [text for row in rows for text in _told(row)]
    support: dict[str, set[tuple[str, str]]] = {}
    quotes = [quote for row in rows for quote in row.quote_texts if quote]
    # An unlabelled spelling needs support from the same fact on both sides.
    for row in rows:
        names = (*row.names, *row.labels)
        if not names and any(
                content_terms(row.statement) & content_terms(quote) for quote in row.quote_texts):
            names = tuple(name_words(row.statement))
        for name in names:
            support.setdefault(name.casefold(), set()).update(
                (row.statement, quote) for quote in row.quote_texts if quote)
    forms: set[str] = set()
    for phrase in phrases:
        for start, end in _alternatives(phrase, quotes):
            form = phrase[start:end]
            name = _unique(form.casefold(), support)
            if name is None or _shown(form, (text.casefold().replace(name, " ") for text in texts)):
                continue
            if form.casefold() in name and token_seq(phrase) != token_seq(form):
                continue
            beside = content_terms(phrase[:start]) | content_terms(phrase[end:])
            if not any(_shown(term, texts) for term in beside):
                forms.add(form)
    if not forms:
        return None
    # A request for a shorter spelling cannot take a substring of a stored name.
    longer = {name for name in support if any(form.casefold() in name for form in forms)}
    places = standing(sorted(forms | longer))
    held = [span for name in longer for span in places.get(name, ())]
    found: dict[str, tuple[QuoteSpanV1, ...]] = {}
    for form in forms:
        free = tuple(span for span in places.get(form, ()) if not any(
            span.evidence_id == other.evidence_id and other.byte_start <= span.byte_start
            and span.byte_end <= other.byte_end for other in held))
        if free:
            found[form] = free
    return next(iter(found.items())) if len(found) == 1 else None


def _alternatives(phrase: str, quotes: Sequence[str]) -> set[tuple[int, int]]:
    """The words asked for and maximal spans grounded by the same tokens in a quote."""
    tokens = token_spans(phrase, original=True)
    if not tokens:
        return set()
    spans = {(start, end) for _, start, end in tokens}
    spans.add((tokens[0][1], tokens[-1][2]))
    words = [word for word, _, _ in tokens]
    for quote in quotes:
        matched = SequenceMatcher(None, words, token_seq(quote), autojunk=False)
        for start, _, size in matched.get_matching_blocks():
            if size:
                spans.add((tokens[start][1], tokens[start + size - 1][2]))
    return spans


def _unique(form: str, support: Mapping[str, set[tuple[str, str]]]) -> str | None:
    """A unique spelling neighbour, or an alternative attested by the same fact."""
    if form in support:
        return None
    matched = None
    for name, evidence in support.items():
        alignment = SequenceMatcher(None, name, form, autojunk=False)
        edits = alignment.get_opcodes()
        changes = [op for op in edits if op[0] != "equal"]
        if len(changes) != 1 or len(changes) == len(edits):
            continue
        # A wider change needs the same assertion on both sides. Merely
        # appearing in a quote about the bearer is insufficient.
        cost = sum(max(end - start, right - left) for _, start, end, left, right in changes)
        if cost != 1 and not (edits[0][0] == edits[-1][0] == "equal" and any(
                token_contained(form, quote) and token_contained(name, statement)
                and token_seq(quote.casefold().replace(form, name)) == token_seq(statement)
                for statement, quote in evidence)):
            continue
        if matched:
            return None
        matched = name
    return matched


def one_meant(phrases: Sequence[str], rows: Sequence[CandidateRow]) -> CandidateRow | None:
    """The one memory a request no finder settled may mean.

    It holds every asked word, in its statement or in what it quotes; or the only asked words
    the store knows are those of the value it replaced, and nothing that holds now shows them.
    None when there is no such memory, or more than one.
    """
    found: dict[str, CandidateRow] = {}
    for phrase in phrases:
        terms = content_terms(phrase)
        if not terms:
            continue
        for row in rows:
            quotes = " ".join(text for text in row.quote_texts if text)
            if all(token_contained(term, row.statement) for term in terms) or all(
                    token_contained(term, quotes) for term in terms):
                found[row.memory_id] = row
        known = {term for term in terms if _shown(term, (
            text for row in rows for text in (*_told(row), *row.quote_texts)))}
        for row in rows if known else ():
            old, now = _replaced(row)
            if old and all(token_contained(term, old) for term in known) and not any(
                    token_contained(term, now) for term in known) and not any(
                    _shown(term, (*_told(other), *other.quote_texts)) for term in known
                    for other in rows if other.memory_id != row.memory_id):
                found[row.memory_id] = row
    return next(iter(found.values())) if len(found) == 1 else None


def _replaced(row: CandidateRow) -> tuple[str, str]:
    """The value a memory replaced, by its statement or else by its quotes, and the rest."""
    if (half := replaced_part(row.statement)) is not None:
        return half[1], half[0]
    old: list[str] = []
    now = [row.statement]
    for text in row.quote_texts:
        at = 0
        for start, end in replaced_text(text):
            old.append(text[start:end])
            now.append(text[at:start])
            at = end
        now.append(text[at:])
    return " ".join(old), " ".join(now)


def words_units(words: str, spans: Sequence[QuoteSpanV1],
                rows: Sequence[CandidateRow]) -> tuple[UnitV1, ...]:
    """Number 1: those words wherever they stand, and nothing else.

    A memory that quotes them keeps its statement and rests on the rest of its quote. Places no
    memory quotes are one unit of their own under the same number.
    """
    left = list(dict.fromkeys(spans))
    units: list[UnitV1] = []
    for row in rows:
        mine = tuple(span for span in left if _quotes(row, span))
        if not mine:
            continue
        units.append(UnitV1(
            n=1, item=ItemRef(memory_id=row.memory_id, revision_id=row.revision_id,
                              part=PART_REWORD, after_digest=row.statement_digest),
            change=CUT, now=row.statement, after=row.statement,
            statement_digest=row.statement_digest, sources=mine, spelling=statement_digest(words)))
    held = [span for unit in units for span in unit.sources]
    if free := tuple(span for span in left if span not in held):
        units.append(UnitV1(n=1, item=None, change=SENTENCE_ONLY, now=words, after=None,
                            statement_digest=statement_digest(words), sources=free))
    return tuple(units)


def resting(spans: Sequence[QuoteSpanV1],
            rows: Sequence[CandidateRow]) -> tuple[CandidateRow, ...]:
    """The memories that quote one of these places; none when they are too many to list."""
    found = tuple(row for row in rows if any(_quotes(row, span) for span in spans))
    return found if len(found) <= _MAX_RESTING else ()


def _quotes(row: CandidateRow, span: QuoteSpanV1) -> bool:
    return any(quote.evidence_id == span.evidence_id and quote.byte_start <= span.byte_start
               and span.byte_end <= quote.byte_end for quote in row.quotes)


def leaves_statement(unit: UnitV1) -> bool:
    """Whether a unit takes bytes of messages alone and leaves its memory's statement."""
    return unit.item is not None and unit.item.after_digest == unit.statement_digest
