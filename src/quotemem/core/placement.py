"""Where a text tells a claim: the one answer the cuts of a forget rest on.

"I breed angora rabbits and knit scarves" tells "The user knits scarves." in its last three
words. `place` finds them by the stems the claim says, in any script, and keeps them apart from
what another claim says in the same words, from the claim's words where the text tells something
else, and from what fits no claim. A claim with a word the text shows nowhere is not found.

Reads texts alone: no list of words, no model, no row.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from itertools import groupby, pairwise

from quotemem.core.forget_left import opens_user_predicate, user_verb, verb_stem
from quotemem.core.forget_match import about_user, denials, negated
from quotemem.core.forget_reword import LIST_JOINS
from quotemem.core.judge_structure import restates_relative
from quotemem.core.privacy import clause_pieces, clause_words, fact_terms, leads, word_start
from quotemem.core.recall_agent import request_sentences
from quotemem.core.relearn import by_user
from quotemem.core.statement import number_spans, own_token, token_seq, token_spans, whole_numbers

type ByteRanges = tuple[tuple[int, int], ...]
type Claims = Sequence[tuple[str, Sequence[tuple[int, int]]]]
"""Statements, each with the bytes of a text its memory quotes."""

_NOT = frozenset({"not"})


class Says:
    """The words a statement says: its stems, and its pairs of adjacent characters where a
    script writes no spaces (`fact_terms`)."""

    def __init__(self, statement: str) -> None:
        terms = fact_terms(whole_numbers(statement))
        self.stems = frozenset(term for term in terms if not own_token(term[0]))
        self.pairs = terms - self.stems
        self.terms = self.stems | {sign for pair in self.pairs for sign in pair}


class Words:
    """A text's words with their stems and UTF-8 byte offsets, and the tokens of each clause.

    A light word ("I", "the") has no stem: it tells nothing by itself.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.tokens: list[tuple[str, int, int]] = []
        numbers = number_spans(text)
        for word, start, end in token_spans(text, original=True):
            # "don't" is one word: it says "not", which neither of its two tokens does. "1,250"
            # is one too: it does not say "250".
            _, first, last = self.tokens[-1] if self.tokens else ("", end, end)
            if any(low <= first and end <= high for low, high in numbers if first < end) or (
                    text[last:start] in ("'", "’") and clause_words(text[first:end]) == _NOT):
                self.tokens.pop()
                word, start = whole_numbers(text[first:end]), first
            self.tokens.append((word, start, end))
        self.stems = [clause_words(word) for word, _, _ in self.tokens]
        denied = denials(text)
        self.denials = {at for at, (_, start, end) in enumerate(self.tokens)
                        if any(start < high and low < end for low, high in denied)}
        """The tokens that deny something: "never", "no", the Han word for not."""
        self.places = [(len(text[:start].encode("utf-8")), len(text[:end].encode("utf-8")))
                       for _, start, end in self.tokens]
        self.pieces = [piece for start, end in request_sentences(text)
                       for piece in clause_pieces(text, start, end)]
        self.clauses = [self.within([piece]) for piece in self.pieces]
        first = {inside[0] for inside in self.clauses if inside}
        self.lead = list(range(len(self.tokens)))
        """For each token the first of the pronouns and articles that lead up to it."""
        for at in range(1, len(self.tokens)):
            if at not in first and leads(self.tokens[at - 1][0]):
                self.lead[at] = self.lead[at - 1]

    def within(self, ranges: Sequence[tuple[int, int]]) -> list[int]:
        """The tokens that stand inside one of ``ranges``."""
        return [at for at, (start, end) in enumerate(self.places)
                if any(low <= start and end <= high for low, high in ranges)]

    def says(self, claim: Says, at: int) -> bool:
        """Whether ``claim`` says the token at ``at``."""
        word, start, end = self.tokens[at]
        if not self.stems[at]:
            return False
        if not own_token(word):
            return self.stems[at] <= claim.stems
        before = self.tokens[at - 1] if at and self.tokens[at - 1][2] == start else None
        after = self.tokens[at + 1] if (
            at + 1 < len(self.tokens) and self.tokens[at + 1][1] == end) else None
        return word in claim.pairs or (
            before is not None and before[0] + word in claim.pairs) or (
            after is not None and word + after[0] in claim.pairs)

    def shown(self, inside: Sequence[int]) -> frozenset[str]:
        """The stems of the tokens ``inside``."""
        return frozenset[str]().union(*(self.stems[at] for at in inside))

    def denying_more(self, told: Collection[int]) -> set[int]:
        """The words of ``told`` that deny other words of their clause as well: what a word
        denies stands after it ("never" of "I never smoke or drink" beside "never drinks")."""
        found: set[int] = set()
        for inside in self.clauses:
            rest = max((at for at in inside if self.stems[at] and at not in told), default=-1)
            found.update(at for at in inside if at < rest and at in told and at in self.denials)
        return found

    def runs(self, inside: Sequence[int], told: Callable[[int], bool]) -> list[tuple[int, int]]:
        """The first and last token of each stretch of ``inside`` that is ``told``."""
        return [(run[0], run[-1]) for picked, group in groupby(inside, key=told) if picked
                for run in [list(group)]]

    def bytes(
        self, runs: Sequence[tuple[int, int]], *, lead: bool = False, claim: str = "",
    ) -> ByteRanges:
        """The byte ranges of the runs, with their leading words or an attested initial."""
        def start(first: int, last: int) -> int:
            if lead:
                return self.places[self.lead[first]][0]
            at = self.tokens[first][1]
            begin = word_start(self.text, at, end=self.tokens[last][2], claim=claim)
            return self.places[first][0] - len(self.text[begin:at].encode())

        return tuple(sorted((start(first, last), self.places[last][1]) for first, last in runs))


@dataclass(frozen=True, slots=True)
class Placement:
    """Where a text tells one claim, as UTF-8 byte ranges in text order.

    Attributes:
        own: What says only its words, in the clauses that tell it: a whole clause, or the
            stretches of the one clause that says most of it, and of the clauses after it.
        shared: Its words that another claim says there too.
        apart: Its other words, in earlier clauses that tell something else too and in clauses
            about somebody else.
        unknown: The words of the text that no claim says, and the one of its own that denies
            them too ("don't" of "I don't smoke or drink").
        held: All its words, whoever else says them, with the pronouns and articles that lead up
            to them: what a memory that stays needs of the text ("My brother").
        missing: Its words that neither the text nor another claim with a word of its own there
            says, and all of them where only a clause that denies it shows any. Unless this is
            empty the claim is not found: the rest may be told in other words, or be another
            fact.
    """

    own: ByteRanges
    shared: ByteRanges
    apart: ByteRanges
    unknown: ByteRanges
    held: ByteRanges
    missing: frozenset[str]

    @property
    def told(self) -> ByteRanges:
        """Every stretch that tells a part of the claim, whoever else says it."""
        return tuple(sorted((*self.own, *self.shared, *self.apart)))


def _window(
    text: Words, runs: Sequence[tuple[int, int]], needed: frozenset[str],
) -> Sequence[tuple[int, int]]:
    """The ``runs`` of the shortest stretch that shows all of ``needed``, none of them cut:
    a name that writes one Han character twice says more than that character."""
    best = runs
    latest: dict[str, int] = {}
    for at, (start, last) in enumerate(runs):
        latest.update(dict.fromkeys(text.shown(range(start, last + 1)) & needed, at))
        if len(latest) == len(needed) and last - runs[
                first := min(latest.values())][0] < best[-1][1] - best[0][0]:
            best = runs[first:at + 1]
    return best


def _repeated_verb(words: Words) -> tuple[int, int] | None:
    """The speaker's opening verb and its single repetition."""
    if words.denials or not (verb := user_verb(words.text)):
        return None
    verbs = [i for i, (word, _, _) in enumerate(words.tokens) if verb_stem(word) == verb]
    return (verbs[0], verbs[1]) if len(verbs) == 2 else None


def _shared_object(words: Words, claim: str) -> int | None:
    """Find an embedded assertion that repeats the speaker's verb and shares its object."""
    if about_user(claim) or not (verbs := _repeated_verb(words)):
        return None
    tokens, text = words.tokens, words.text
    first, second = verbs
    _, low, high = tokens[second]
    for join in range(first + 2, second - 1):
        if words.stems[join]:
            continue
        _, start, end = tokens[join]
        obj = text[tokens[first][2]:start]
        if (clause_words(obj) and clause_words(text[end:low])
                and restates_relative(claim, text[start:high] + obj + text[high:])):
            return join
    return None


def place(text: str, claim: str, others: Claims = ()) -> Placement:
    """Where ``text`` tells ``claim``, and which of those words the ``others`` say as well.

    A clause that says nothing but the claim's words tells it, unless one of the two is denied
    and the other is not ("I no longer sing"). Without one the clause that says most of it
    does, in the shortest stretch that holds those words: a word it repeats elsewhere is
    another telling. What a later clause adds is told there too ("Last May, I moved to Bergen
    and changed jobs"), but not where that one is about somebody else ("I sing in a choir, and
    my sister lives in Bergen").

    Args:
        text: A quote or a sentence, in any script.
        claim: The statement to find.
        others: The other claims, with the bytes of ``text`` each of them quotes.
    """
    words = Words(text)
    says = Says(claim)
    mine = {at for at in range(len(words.tokens)) if words.says(says, at)}
    beside = [(Says(statement), quotes) for statement, quotes in others]
    theirs = {at for other, quotes in beside for at in words.within(quotes)
              if words.says(other, at)}
    denied = _polarities(claim, clause_pieces(claim))
    every = [(piece, content, no in denied) for piece, inside, no in zip(
        words.pieces, words.clauses, _polarities(text, words.pieces), strict=True)
             if (content := [at for at in inside if words.stems[at]])]
    against = not any(agrees and not mine.isdisjoint(inside) for _, inside, agrees in every)
    clauses = [(piece, inside) for piece, inside, agrees in every if agrees or against]
    foreign = _foreign(words, claim, [
        (piece, telling) for piece, inside in clauses
        if (telling := [at for at in inside if at in mine])])
    whole = [(piece, inside) for piece, inside in clauses if (mine - foreign).issuperset(inside)]
    mixed = [inside for _, inside in clauses if not (mine - foreign).issuperset(inside)]
    alone = [piece for piece, inside in whole if theirs.isdisjoint(inside)]
    divided = [inside for _, inside in whole if not theirs.isdisjoint(inside)]
    own = [run for inside in divided for run in words.runs(inside, lambda at: at not in theirs)]
    shared = [run for inside in divided for run in words.runs(inside, theirs.__contains__)]
    found = words.shown([at for _, inside in whole for at in inside])

    def new(inside: Sequence[int]) -> frozenset[str]:
        return words.shown([at for at in inside if at in mine]) - found

    parts: list[tuple[Sequence[int], set[int], int]] = []
    while mixed := [inside for inside in mixed if new(inside)]:
        clause = max(mixed, key=lambda inside: (foreign.isdisjoint(inside), len(new(inside))))
        needed = new(clause)
        parts.append((clause, {at for first, last in _window(
            words, words.runs(clause, mine.__contains__), needed)
            for at in range(first, last + 1)}, len(needed)))
        found |= needed
    # What it is about is named before it is told: "My niece Lena is eight, and she …".
    start = whole[0][1][0] if whole else max((clause[0] for clause, _, count in parts if (
        count == parts[0][2] and foreign.isdisjoint(clause))), default=0)
    apart: list[tuple[int, int]] = []
    held = [(inside[0], inside[-1]) for _, inside in whole]
    kept = {at for at in range(len(words.tokens)) if at not in mine} | words.denying_more(mine)
    kept -= theirs
    for clause, told, _ in parts:
        shared.extend(words.runs(clause, (told & theirs).__contains__))
        (apart if clause[0] < start or not foreign.isdisjoint(clause) else own).extend(
            words.runs(clause, (told - theirs - kept).__contains__))
        held.extend(words.runs(clause, told.__contains__))
    unknown = [run for _, inside, _ in every for run in words.runs(inside, kept.__contains__)]
    if len(words.pieces) == 1 and alone and (join := _shared_object(words, claim)) is not None:
        # Only the second assertion was stated. The first needs its own decision.
        alone[0] = words.places[join][0], alone[0][1]
        unknown.append((0, join - 1))
    # "Mia" tells "sister" where another claim says both; a claim without a word here does not.
    elsewhere = frozenset[str]().union(*(other.terms for other, _ in beside if any(
        at not in mine and words.says(other, at) for at in range(len(words.tokens)))))
    return Placement(
        own=tuple(sorted((*alone, *words.bytes(own, claim=claim)))),
        shared=words.bytes(shared, claim=claim),
        apart=words.bytes(apart, claim=claim), unknown=words.bytes(unknown),
        held=words.bytes(held, lead=True),
        missing=says.terms if against else says.terms - found - elsewhere)


def _foreign(
    words: Words, claim: str, telling: Sequence[tuple[tuple[int, int], Sequence[int]]],
) -> set[int]:
    """The words of ``claim`` that stand in a clause about somebody else.

    It names one the claim does not ("my husband works nights" beside "I'm a midwife"), or it is
    the user's and tells of them what a fuller clause tells of the one the claim is about ("I
    paint houses, and my father paints barns and houses"). Never the clause that says most of
    the claim, nor one that says the claim's first word ("My friend Marcus is a chef" for
    "Marcus is a chef in Lisbon."). Another clause may give the one the claim is about a name:
    "My wife is Sofia. Sofia is a pharmacist". The capital that opens a sentence is no sign of a
    name ("Since you only drink tea, skip the espresso").

    Args:
        words: The text.
        claim: The statement to find.
        telling: The clauses that say a word of it, with those words.
    """
    if len(telling) < 2:
        return set()
    raw = words.text.encode("utf-8")
    texts: list[str] = []
    for (start, end), told in telling:
        before, clause = raw[:start].decode("utf-8").rstrip(" "), raw[start:end].decode("utf-8")
        within = before and (before[-1].isalnum() or before[-1] in ",;")
        # A repeated predicate can identify a subject even at the start of a sentence.
        head = token_seq(raw[start:words.places[told[0]][0]].decode())
        named = len(head) == 2 and opens_user_predicate(claim, head[1], words.tokens[told[0]][0])
        texts.append(clause if within or named else clause[:1].lower() + clause[1:])
    about = about_user(claim)
    first = next((stems for word, _, _ in token_spans(claim, original=True)
                  if (stems := clause_words(word))), frozenset[str]())
    users: list[bool | None] = []
    for i, (piece, told) in enumerate(telling):
        known = claim if about else "\n".join((claim, *texts[:i], *texts[i + 1:]))
        user = by_user(
            texts[i], len(raw[piece[0]:words.places[told[0]][0]].decode("utf-8")), known)
        users.append(user if user or about or first.isdisjoint(words.shown(told)) else None)
    best = max(range(len(telling)), key=lambda at: (
        not about or users[at] is not False, len(words.shown(telling[at][1])),
        users[at] is None, users[at] is False))
    foreign = {at for i, (_, told) in enumerate(telling) if i != best and (
        users[i] is False or users[i] and not about
        and not words.shown(told).isdisjoint(words.shown(telling[best][1]))) for at in told}
    # The second speaker lists the first speaker's object after their own.
    if about and foreign and (verbs := _repeated_verb(words)):
        action, echo = verbs
        if action in telling[best][1] and echo in foreign:
            obj = token_seq(raw[words.places[action][1]:telling[best][0][1]].decode())
            for ((_, end), said), ((start, stop), tail) in pairwise(telling):
                if (echo in said and raw[end:start].decode().strip().casefold() in LIST_JOINS
                        and obj == token_seq(raw[start:stop].decode())):
                    foreign.update(tail)
    return foreign


def denying_more(text: str, runs: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """The words of ``runs``, character ranges of ``text``, that deny other words of their clause
    as well (`Words.denying_more`)."""
    words = Words(text)
    told = {at for at, (_, start, end) in enumerate(words.tokens)
            if any(low <= start and end <= high for low, high in runs)}
    return [words.tokens[at][1:] for at in sorted(words.denying_more(told))]


def said(text: str, claim: str) -> ByteRanges:
    """The words of ``text`` that ``claim`` says, and nothing between two of them."""
    words, says = Words(text), Says(claim)
    runs = words.runs(range(len(words.tokens)), lambda at: words.says(says, at))
    return words.bytes(runs, claim=claim)


def _polarities(text: str, pieces: Sequence[tuple[int, int]]) -> list[bool]:
    """Whether each clause of ``text`` is denied."""
    raw = text.encode("utf-8")
    return [negated(raw[low:high].decode("utf-8")) for low, high in pieces]
