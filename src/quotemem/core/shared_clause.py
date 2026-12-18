"""One clause two memories rest on: the words each of them tells by itself.

"I share my flat in Vaasa with my dog Bram" supports a memory of the flat and one of the dog.
Forgetting one withholds the words that tell only that one. What another memory that stays tells
is no part of the request, and a word neither tells stays where it stands apart from the
forgotten ones. No clause mark separates the two facts, so the stored statements do: a word of
the clause belongs to the statement that says it, in any script.

Reads texts alone: no list of words, no model, no row.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby

from quotemem.core.privacy import clause_pieces, clause_words, fact_terms
from quotemem.core.recall_agent import content_terms, request_sentences
from quotemem.core.statement import own_token, token_spans

type ByteRanges = tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class SharedClause:
    """One clause that tells the forgotten statement and one that stays.

    Attributes:
        clause: The clause with the marks around it, as UTF-8 byte offsets of its text.
        own: The bytes that go: in each stretch no staying statement interrupts, from the first
            to the last forgotten word.
        beside: The bytes of the words neither says, where no forgotten word stands with them,
            up to the next word that a statement says.
        told: For each staying statement, the stretches that say its words and no other's.
        located: Whether every word the forgotten statement alone says stands in the text.
            Otherwise a word neither says may tell the rest of it in other words, and goes too.
    """

    clause: tuple[int, int]
    own: ByteRanges
    beside: ByteRanges
    told: tuple[ByteRanges, ...]
    located: bool


class _Says:
    """The words a statement says: its stems, and its pairs of adjacent characters where a
    script writes no spaces (`fact_terms`)."""

    def __init__(self, statement: str) -> None:
        terms = fact_terms(statement)
        self.stems = frozenset(term for term in terms if not own_token(term[0]))
        self.pairs = terms - self.stems
        self.terms = self.stems | {sign for pair in self.pairs for sign in pair}

    def word(self, at: int, tokens: Sequence[tuple[str, int, int]],
             stems: Sequence[frozenset[str]]) -> bool:
        """Whether it says the token at ``at`` of a text."""
        word, start, end = tokens[at]
        if not stems[at]:
            return False
        if not own_token(word):
            return stems[at] <= self.stems
        before = tokens[at - 1] if at and tokens[at - 1][2] == start else None
        after = tokens[at + 1] if at + 1 < len(tokens) and tokens[at + 1][1] == end else None
        return word in self.pairs or (before is not None and before[0] + word in self.pairs) or (
            after is not None and word + after[0] in self.pairs)


def _clauses(text: str) -> list[tuple[int, int]]:
    return [piece for start, end in request_sentences(text)
            for piece in clause_pieces(text, start, end)]


def shared_clauses(
    text: str, forgotten: str, staying: Sequence[str], *, names: Sequence[str] = (),
) -> tuple[SharedClause, ...]:
    """The clauses of ``text`` that tell words only ``forgotten`` says beside words only the
    ``staying`` statements say.

    Args:
        text: A quote both rest on, in any script.
        forgotten: The forgotten statement.
        staying: The statements of the memories that stay and quote ``text``.
        names: Names the forget withdraws: their words go, whoever else says them.

    Returns:
        Those clauses in text order; a clause that tells only one of them is none.
    """
    tokens = token_spans(text, original=True)
    stems = [clause_words(word) for word, _, _ in tokens]
    gone, stay = _Says(forgotten), [_Says(statement) for statement in staying]
    barred = frozenset[str]().union(*(clause_words(name) for name in names))
    mine = [gone.word(at, tokens, stems) or bool(stems[at]) and stems[at] <= barred
            for at in range(len(tokens))]
    theirs = [[says.word(at, tokens, stems) and not stems[at] <= barred
               for at in range(len(tokens))] for says in stay]
    kept = [any(row[at] for row in theirs) for at in range(len(tokens))]
    # What the forgotten statement alone says, against what of it the text shows.
    stay_stems = frozenset[str]().union(*(says.stems for says in stay))
    stay_pairs = frozenset[str]().union(*(says.pairs for says in stay))
    shown = frozenset[str]().union(*(stems[at] for at, told in enumerate(mine) if told))
    located = gone.stems - stay_stems <= shown and {
        sign for pair in gone.pairs - stay_pairs for sign in pair} <= shown
    places = [(len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8")))
              for _, start, end in tokens]

    def stretches(inside: Sequence[int], part: Sequence[bool]) -> list[list[int]]:
        """The words of each run of tokens that are ``part`` or say nothing."""
        runs: list[list[int]] = [[]]
        for at in inside:
            if stems[at] and not part[at]:
                runs.append([])
            elif stems[at]:
                runs[-1].append(at)
        return [run for run in runs if run]

    found: list[SharedClause] = []
    clauses = _clauses(text)
    for place, (low, high) in enumerate(clauses):
        inside = [at for at, (start, end) in enumerate(places) if low <= start and end <= high]
        if not any(mine[at] and not kept[at] for at in inside) or not any(
                kept[at] and not mine[at] for at in inside):
            continue
        # What stands before and after it up to the next clause says nothing of its own.
        before = clauses[place - 1][1] if place else 0
        after = clauses[place + 1][0] if place + 1 < len(clauses) else len(text.encode("utf-8"))
        own: list[tuple[int, int]] = []
        for run in stretches(inside, [not told for told in kept]):
            first, last = run[0], run[-1]
            if located:
                said = [at for at in run if mine[at]]
                if not said:
                    continue
                first, last = said[0], said[-1]
            own.append((places[first][0], places[last][1]))
        words = [at for at in inside if stems[at]]
        free = [not kept[at] and not any(low <= places[at][0] < high for low, high in own)
                for at in words]
        beside = [(places[words[i - 1]][1] if i else before,
                   places[words[i + 1]][0] if i + 1 < len(words) else after)
                  for i, alone in enumerate(free) if alone]
        found.append(SharedClause(
            (before, after), tuple(own), tuple(beside),
            tuple(tuple((places[run[0]][0], places[run[-1]][1])
                        for run in stretches(inside, row)) for row in theirs),
            located))
    return tuple(found)


@dataclass(frozen=True, slots=True)
class SpokenClauses:
    """What of a text the going statements say themselves.

    Attributes:
        own: The bytes they say: whole clauses, or the stretches of the one clause that says
            all of them.
        beside: The other words of that one clause, when it is cut inside; None when only whole
            clauses are ``own``, and every other clause is to be read as one.
        others: The clauses that tell something else, neighbours with the marks between them.
            One that says all of theirs again is one of these unless ``retold`` was asked for.
        around: The same with the marks beside them, up to the next clause that is none.
        missing: The words of theirs that neither ``own`` nor a staying statement shows.
    """

    own: ByteRanges
    beside: ByteRanges | None
    others: ByteRanges
    around: ByteRanges
    missing: frozenset[str]


def spoken_clauses(
    text: str, going: Sequence[str], staying: Sequence[tuple[str, Sequence[tuple[int, int]]]],
    *, denied: Sequence[tuple[int, int]] = (), retold: bool = False,
) -> SpokenClauses:
    """Which words of a quote the ``going`` statements say, and no ``staying`` one.

    A clause that says nothing but their words is theirs ("Salt", "Sand" and "Sunday" of one
    song's title). When there is none, the one clause that says all of them is cut
    around them ("I share my flat in Vaasa with [my dog Bram]"); so is the only clause there is,
    though it says the rest in other words. No other clause is cut: one that repeats a word of
    theirs ("the twins' party") is another sentence.

    Args:
        text: The quote.
        going: The statements that go.
        staying: Each statement that stays, with the bytes of ``text`` its memory quotes: a word
            it says there is not the going one's.
        denied: Bytes of ``text`` that set apart, as no longer so, what another memory said that
            goes with them: "not Python" of "Cedar uses Rust, not Python" is no other sentence.
        retold: Whether a clause that says all of theirs again, and more, is left out of the
            others: it may tell the fact again or tell of somebody else, and its vote decides.
    """
    tokens = token_spans(text, original=True)
    stems = [clause_words(word) for word, _, _ in tokens]
    places = [(len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8")))
              for _, start, end in tokens]
    gone = [_Says(statement) for statement in going]
    theirs = [any(says.word(at, tokens, stems) and any(
        low <= start and end <= high for low, high in quotes)
        for says, quotes in ((_Says(statement), quotes) for statement, quotes in staying))
        for at, (start, end) in enumerate(places)]
    mine = [not theirs[at] and any(says.word(at, tokens, stems) for says in gone)
            for at in range(len(tokens))]
    kept = frozenset[str]().union(*(stems[at] for at, told in enumerate(theirs) if told))
    needed = frozenset[str]().union(*(says.terms for says in gone)) - kept
    pieces = _clauses(text)
    clauses = [[at for at, (start, end) in enumerate(places) if low <= start and end <= high]
               for low, high in pieces]
    whole = [inside for inside in clauses
             if all(mine[at] for at in inside if stems[at])]

    def shown(inside: Sequence[int]) -> frozenset[str]:
        return frozenset[str]().union(*(stems[at] for at in inside if mine[at]))

    def others(own: Sequence[Sequence[int]], *, marks: bool = False) -> ByteRanges:
        found: list[tuple[int, int]] = []
        before = False
        ends = [0, *(high for _, high in pieces)]
        starts = [*(low for low, _ in pieces), len(text.encode("utf-8"))]
        for place, ((low, high), inside) in enumerate(zip(pieces, clauses, strict=True)):
            other = inside not in own and not (
                retold and needed and needed <= shown(inside)) and not any(
                    start < high and low < end for start, end in denied)
            low, high = (ends[place], starts[place + 1]) if marks else (low, high)
            if other and before:
                found[-1] = found[-1][0], high
            elif other:
                found.append((low, high))
            before = other
        return tuple(found)

    if whole:
        own = [(places[inside[0]][0], places[inside[-1]][1]) for inside in whole]
        return SpokenClauses(tuple(own), None, others(whole), others(whole, marks=True),
                             needed.difference(*(shown(inside) for inside in whole)))
    clause = next((inside for inside in clauses if needed and needed <= shown(inside)), None)
    if clause is None and len(clauses) == 1 and shown(clauses[0]):
        clause = clauses[0]
    if clause is None:
        return SpokenClauses((), None, (), (), needed)
    stretches: list[tuple[int, int]] = []
    beside: list[tuple[int, int]] = []
    words = [at for at in clause if stems[at]]
    for told, run in groupby(words, key=lambda at: mine[at]):
        inside = list(run)
        piece = places[inside[0]][0], places[inside[-1]][1]
        if told:
            stretches.append(piece)
        elif not any(theirs[at] for at in inside):
            beside.append(piece)
    rest = [(places[inside[0]][0], places[inside[-1]][1]) for inside in clauses
            if inside is not clause]
    missing = needed - shown(clause)
    return SpokenClauses(tuple(stretches), tuple(sorted((*beside, *rest))),
                         () if missing else others([clause]),
                         () if missing else others([clause], marks=True), missing)


def own_stretches(text: str, statement: str) -> ByteRanges:
    """Each whole clause, or stretch within one, that says only the statement's words.

    The rest of such a clause tells something else, or the same in other words: which of the two,
    only a reader can say. So does a clause that says other things and only repeats a word the
    statement's own clauses said: "May" of "I fly in May, but my brother says May is hot".
    """
    tokens = token_spans(text, original=True)
    stems = [clause_words(word) for word, _, _ in tokens]
    says = _Says(statement)
    mine = [says.word(at, tokens, stems) for at in range(len(tokens))]
    places = [(len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8")))
              for _, start, end in tokens]
    found: list[tuple[int, int]] = []
    mixed: list[list[int]] = []
    said = frozenset[str]()
    for low, high in clause_pieces(text):
        inside = [at for at, (start, end) in enumerate(places)
                  if stems[at] and low <= start and end <= high]
        if inside and all(mine[at] for at in inside):
            found.append((low, high))
            said = said.union(*(stems[at] for at in inside))
        elif inside:
            mixed.append(inside)

    def new(inside: Sequence[int]) -> frozenset[str]:
        return frozenset[str]().union(*(stems[at] for at in inside if mine[at])) - said

    while mixed:
        clause = max(mixed, key=lambda inside: len(new(inside)))
        if not new(clause):
            break
        mixed.remove(clause)
        said |= new(clause)
        run: list[int] = []
        for at in [*clause, None]:
            if at is not None and mine[at]:
                run.append(at)
                continue
            if run:
                found.append((places[run[0]][0], places[run[-1]][1]))
            run = []
    return tuple(sorted(found))


def only_words(clause: str, longer: str, shorter: str) -> ByteRanges:
    """Where a clause says the words a statement has and its ``shorter`` form has no more.

    Nothing unless every such word stands there: "a small red boat" isn't told by "a small
    one". A script without spaces is read by its pairs of characters.
    """
    tokens = token_spans(clause, original=True)
    stems = [clause_words(word) for word, _, _ in tokens]
    says, stays = _Says(longer), _Says(shorter)
    lost = [says.word(at, tokens, stems) and not stays.word(at, tokens, stems)
            for at in range(len(tokens))]
    shown = frozenset[str]().union(*(stems[at] for at, gone in enumerate(lost) if gone))
    needed = clause_words(" ".join(content_terms(longer))) & says.stems
    if not shown or not needed - stays.stems <= shown:
        return ()
    return tuple(
        (len(clause[:tokens[run[0]][1]].encode("utf-8")),
         len(clause[:tokens[run[-1]][2]].encode("utf-8")))
        for gone, group in groupby(range(len(tokens)), key=lost.__getitem__) if gone
        for run in [list(group)])
