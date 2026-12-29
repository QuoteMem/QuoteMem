"""The rules of a forget that stored rows alone decide, in one place for every route.

A vote reads one memory beside the request's words. Some things it cannot see: who else bears
a name, what a dry plan would bring back, what the same message tells as true, or which words
are outside the request. Each of these
is one named rule here: a function of the rows, their links, the request's record and the votes
it holds. No rule reads a word list and none calls a model.

``ForgetCore`` calls ``judge`` once the candidates and their votes are known and writes the
result into the votes (``bound_votes``) before the table sees them. The original ballot resolves
inferred extents. A later reading of the same request (an answer in other words) passes its
votes through the same two functions.

A verdict says of one row:

* nothing: the row is free and the votes decide;
* in doubt (the default of a verdict). No vote takes it; the person is asked when there is
  one to answer, and it is left and named when there is none. The person's own answer decides;
* ``keep``: it stays. No vote and no later reading takes it by this request;
* ``along``: it goes only under a number that holds the other row too, or it is in doubt.

``whole`` limits a verdict to the unit that takes the row whole: a smaller change of the row
is still the votes' to decide.
"""

from __future__ import annotations

import itertools
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field
from typing import Final, get_args

from quotemem.core.ended_parts import over, still_told
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.forget_consent import (
    PART_VERSIONS,
    VOTE_ASKED,
    VOTE_NOT_ASKED,
    VOTE_UNSURE,
    EffectAnswer,
)
from quotemem.core.forget_cut import omitted_interval
from quotemem.core.forget_left import (
    asked_fact,
    bare_fact,
    fact_names,
    fact_verbs,
    field_words,
    request_values,
    restates_fact,
    states_fact,
    user_verb,
    value_candidates,
    value_shown,
    verb_stem,
)
from quotemem.core.forget_match import chain_ties
from quotemem.core.forget_parts import BEARER, RELATION, VALUE, Parts
from quotemem.core.forget_reword import assigns_only
from quotemem.core.forgotten_names import denial_start, tie_of, user_tie
from quotemem.core.privacy import HAN_USER, clause_pieces, clause_words, leads, naming_value
from quotemem.core.recall_agent import GENERIC, content_terms, request_sentences, word_stem
from quotemem.core.relearn import by_user, other_person
from quotemem.core.statement import own_token, token_contained, token_seq, token_spans
from quotemem.core.technical_types import ReadKind
from quotemem.core.written_names import misspelt_in
from quotemem.decide.policy import as_votes, at_most, beside, is_refused, one_mind
from quotemem.forget.request_record import (
    CUT,
    DROP_ASIDE,
    SENTENCE_ONLY,
    WHOLE,
    ForgetRequestV1,
    UnitV1,
)
from quotemem.forget.request_record import (
    rows_refused as rows_refused,
)
from quotemem.forget.units import (
    CandidateRow,
    lost_words,
    said_exactly,
    says_all,
    says_no_more,
    two_memories,
)
from quotemem.ingestion.forget_requests import direct_object

type Votes = Mapping[tuple[int, str], tuple[EffectAnswer, ...]]

MORE_THAN_ASKED: Final[EffectAnswer] = "part"
"""The vote a held whole row gets when a smaller change of it is offered: that one is the unit."""


@dataclass(frozen=True, slots=True)
class Stored:
    """What the store's own readers say of a request before anything is picked, as ids.

    The readers are the old statement route's (``StatementForget.stored_readings`` calls them
    unchanged). They read the store and the request's words; a rule sees only their result.
    """

    alike: tuple[tuple[str, ...], ...] = ()
    """Groups of memories that are separate things of the person and that the request's words
    do not tell apart."""
    standing: tuple[str, ...] = ()
    """The memories the votes would take for an old value of the person's although each holds
    now, as far as the store tells."""
    followers: tuple[str, ...] = ()
    """The memories that followed what was asked for, or stand beside it: never the old one."""
    old: tuple[str, ...] = ()
    """What the request names when all it asks for are old values of the person's
    ("my old gym")."""
    meant: tuple[str, ...] = ()
    """The one bearer the request names by a tie only they have ("my cat"), where it spells a
    name no stored bearer has."""


TOLD_BESIDE: Final = "told_in_the_same_message"
"""Rule 3 by name: a memory rests on what the message tells beside the request."""


@dataclass(frozen=True, slots=True)
class Facts:
    """What the rules read. Every field is stored data or was read from it without a model."""

    record: ForgetRequestV1
    units: tuple[UnitV1, ...]
    """The record's units, each with the votes of the reading that is being bound."""
    statements: tuple[str, ...] = ()
    """The asking words of the request."""
    rows: Mapping[str, CandidateRow] = field(default_factory=dict[str, CandidateRow])
    """The stored row of each unit, by memory id."""
    take: frozenset[int] = frozenset()
    """The numbers the votes alone would take."""
    back: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    """By memory: the memories its dry plan would make readable again."""
    contradicts: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    """By memory: the standing memories it contradicts."""
    listed: frozenset[str] = frozenset()
    """The memories whose every value the request lists (``Proposal.listed``)."""
    protected: frozenset[str] = frozenset()
    """A clarification or a separately refused fact limits these rows to a smaller change."""
    once: Mapping[str, Parts] = field(default_factory=dict[str, Parts])
    """The parts of each memory read as one indivisible detail."""
    confirmed: frozenset[str] = frozenset()
    """The pick called this the fact itself and four readers asked for it whole."""
    part: frozenset[str] = frozenset()
    """The memories the pick read and did not call the asked fact itself."""
    reached: frozenset[str] = frozenset()
    """The current memories only the core's own reach found: no pick read them."""
    theirs: frozenset[str] = frozenset()
    """In a request for all of somebody it names: the memories the store ties to nobody else."""
    unrelated: frozenset[str] = frozenset()
    """The current heads no classifier linked to the requested person."""
    kind: ReadKind | None = None
    """What the readers agreed the request asks for; None when they did not agree."""
    selects: bool = False
    """The asked words say themselves which memories are meant, by a time, place or person."""
    limited: bool = False
    """A limit inside the asked words says which memories are meant (``record.selects``)."""
    alone: bool = False
    """Nobody is there to answer a question: the votes decide what is in doubt."""
    selected: frozenset[str] = frozenset()
    """The rows of which the votes asked for nothing but what the request selects by."""
    told: frozenset[str] = frozenset()
    """The rows that tell nothing the asking words do not say (``units.votes_of``)."""
    assigned: frozenset[str] = frozenset()
    """A pure naming assignment the naming plan identified as the requested fact itself."""
    all_of: bool = False
    """The pick asks for all of a subject."""
    only_asked: bool = False
    """The message says to keep something that no memory places (``limits.Limits.placed``): no
    memory goes whole."""
    stored: Stored = field(default_factory=Stored)
    """What the store's own readers say of the request."""


@dataclass(frozen=True, slots=True)
class Verdict:
    """What one rule holds of one row."""

    rule: str
    row: str
    """The unit key of the row (``UnitV1.row``)."""
    keep: bool = False
    """It stays whatever a vote or an answer in other words makes of it. Otherwise it is in
    doubt: the person's answer decides."""
    whole: bool = False
    """Only the unit that takes the row whole is held."""
    current: bool = False
    """Only what the memory says now is held. The unit of its earlier wordings alone leaves
    the memory standing: that one goes by its own votes."""
    along: str | None = None
    """The row that has to be under the same number, or this one is in doubt."""
    offer: bool = False
    """The person is shown it also when every vote refused it."""
    aside: bool = False
    """The old half it tells beside its own ("now, not seat 2490") is not held."""
    inferred: bool = False
    """An extent awaiting the original whole ballot, without an independent limit."""


type Rule = Callable[[Facts], Iterable[Verdict]]


def _whole(unit: UnitV1) -> bool:
    return unit.change in (WHOLE, SENTENCE_ONLY)


def _unit_rows(units: Iterable[UnitV1]) -> tuple[str, ...]:
    """The rows of the units, each once, in the units' order."""
    return tuple(dict.fromkeys(unit.row for unit in units))


def _leads(rows: Iterable[CandidateRow], name: str) -> set[tuple[str, ...]]:
    """The words that lead up to a name in what the person told ("my cousin" of "My cousin
    May plays cello."), one tuple per quote that says the name after something."""
    told = (token_seq(text) for row in rows for text in row.quote_texts)
    return {tuple(text[:text.index(name)]) for text in told if name in text} - {()}


def _told_apart(
    statements: Sequence[str], name: str, rows: Mapping[str, Sequence[CandidateRow]],
) -> tuple[str, set[str]] | None:
    """The one bearer of a name the request calls as the person's own message did, by more
    than the name and by a word that leads up to no other bearer's, with the bearers who are
    called otherwise. None when the request calls nobody so, or several."""
    leads = {person: _leads(theirs, name) for person, theirs in rows.items()}
    asked = [tuple(token_seq(text)) for text in statements]
    words = {person: {word for lead in theirs for word in lead}
             for person, theirs in leads.items()}
    called = {person: {word for lead in theirs if len(lead) > 1 and any(
        text[at:at + len(lead) + 1] == (*lead, name)
        for text in asked for at in range(len(text))) for word in lead}
        for person, theirs in leads.items()}
    found = [person for person, lead in called.items() if lead]
    if len(found) != 1:
        return None
    meant, = found
    others = set(rows) - {meant}
    if not called[meant] - {word for person in others for word in words[person]}:
        return None
    return meant, {person for person in others if words[person] - words[meant]}


def _one_tie(one: CandidateRow, other: CandidateRow) -> bool:
    """Whether two memories may tie one bearer to the user: one quote gives both, or the ties
    share a meaning ("brother", "older brother") or the word for whom they name."""
    if any(first.evidence_id == second.evidence_id and first.byte_start < second.byte_end
           and second.byte_start < first.byte_end for first in one.quotes
           for second in other.quotes):
        return True
    said = [user_tie(row.called) or "" for row in (one, other)]
    first, second = (chain_ties(text) for text in said)
    return bool(first & second) if first and second else (
        token_seq(said[0])[-1:] == token_seq(said[1])[-1:])


def _by_person(rows: Iterable[CandidateRow]) -> dict[str, list[CandidateRow]]:
    """Rows about one bearer beside the user, by their stored id."""
    told: dict[str, list[CandidateRow]] = {}
    for row in rows:
        mine = {row.entity_id, *row.about} - {USER, ""}
        if len(mine) == 1:
            told.setdefault(next(iter(mine)), []).append(row)
    return told


def _two_in_one(rows: Iterable[CandidateRow]) -> dict[str, tuple[str, list[str]]]:
    """For each memory about a bearer the store may have made of two people, who of them it is
    about and the names it bears.

    "Omar is the user's cousin." and "Omar is the user's teammate.", told apart from each
    other and filed under one person by an Add that never settled who bears a name
    (``CandidateRow.called``), are two until the person says otherwise. A memory that gives
    no tie ("Omar sails.") is about the one its quote calls as only his do ("My teammate Omar
    sails."), or whom alone its message tells of so. When it calls nobody so, its bearer is in
    doubt, also beside one tie alone: it may be his, or another's of that name.
    """
    found: dict[str, tuple[str, list[str]]] = {}
    for person, theirs in _by_person(rows).items():
        groups: list[list[CandidateRow]] = []
        for row in theirs:
            if user_tie(row.called) is None:
                continue
            joined = [group for group in groups if any(_one_tie(row, other) for other in group)]
            groups = [group for group in groups if group not in joined]
            groups.append([row, *(other for group in joined for other in group)])
        if not groups:
            continue
        of = {row.memory_id: number for number, group in enumerate(groups, 1) for row in group}
        names = list(dict.fromkeys(row.called[0] for group in groups for row in group
                                   if row.called is not None))
        firsts = [tokens[0] for name in names if (tokens := token_seq(name))]
        leads = [{lead for first in firsts for lead in _leads(group, first)} for group in groups]
        said = [{quote.evidence_id for row in group for quote in row.quotes} for group in groups]
        for row in theirs:
            if row.memory_id in of:
                continue
            mine = {lead for first in firsts for lead in _leads([row], first)}
            calls = [number for number, lead in enumerate(leads, 1) if mine & lead] or [
                number for number, told_in in enumerate(said, 1)
                if not mine and told_in & {quote.evidence_id for quote in row.quotes}]
            of[row.memory_id] = calls[0] if len(calls) == 1 else 0
        if len(set(of.values())) > 1:
            found.update((row.memory_id, (f"{person}#{of[row.memory_id]}", [
                name for name in names if token_contained(name, row.statement)]))
                for row in theirs)
    return found


def _name_matches(
    statements: Sequence[str], ties: Sequence[tuple[str, list[str], bool]],
) -> Iterator[tuple[str, set[str], list[set[str]]]]:
    """For each shared word, who might bear it and whom each complete name identifies.

    Read a name in order in one phrase. A short form inside a longer name supplies no
    separate identification. Without a full match the shared word remains ambiguous.
    """
    said = {tokens[0] for _, tokens, given in ties if tokens and (given or len(tokens) == 1)}
    first: dict[str, set[str]] = {}
    labels: dict[tuple[str, ...], set[str]] = {}
    for person, tokens, given in ties:
        for token in tokens[:1] if given else tokens:
            if token in said:
                first.setdefault(token, set()).add(person)
        if len(tokens) > 1:
            labels.setdefault(tuple(tokens), set()).add(person)
    matches: dict[str, list[set[str]]] = {}
    longest = sorted(labels, key=lambda name: (-len(name), name))
    for text in statements:
        phrase = tuple(token_seq(text))
        covered: set[int] = set()
        for name in longest:
            for start, word in enumerate(phrase):
                end = start + len(name)
                if (word != name[0] or phrase[start:end] != name
                        or covered.intersection(range(start, end))):
                    continue
                covered.update(range(start, end))
                for token in dict.fromkeys(name):
                    if token in first and (group := labels[name] & first[token]):
                        matches.setdefault(token, []).append(group)
        for index, token in enumerate(phrase):
            if token in first:
                groups = matches.setdefault(token, [])
                if index not in covered:
                    groups.append(first[token])
    for token, groups in matches.items():
        yield token, first[token], groups


def _mixed_up(
    statements: Sequence[str], rows: Iterable[CandidateRow], open_rows: Set[str],
) -> tuple[set[str], set[str]]:
    """The rows about several people whom the one name the request says may mean, and the rows
    about a bearer called otherwise than the one the request calls (`_told_apart`). A full
    name means who bears all of it.

    Every stored tie of a name to a person counts: a name a fact gives, and what a memory
    calls somebody no fact names (``CandidateRow.labels``).
    """
    about: dict[str, str] = {}
    told: dict[str, list[CandidateRow]] = {}
    ties: list[tuple[str, list[str], bool]] = []
    rows = list(rows)
    twins = _two_in_one(rows)
    for row in rows:
        mine = {row.entity_id, *row.about} - {USER, ""}
        if len(mine) != 1:
            continue
        about[row.memory_id], = mine
        if row.memory_id in twins:
            about[row.memory_id], names = twins[row.memory_id]
            ties += [(about[row.memory_id], token_seq(name), True) for name in names]
        told.setdefault(about[row.memory_id], []).append(row)
        ties += [(about[row.memory_id], token_seq(name), given)
                 for given, names in ((True, row.names), (False, row.labels)) for name in names]
    # A refusal rules out that row, but its full name still identifies whom the words mean.
    eligible = {person for row, person in about.items() if row in open_rows}
    people, others, identified = set[str](), set[str](), set[str]()
    excluded = set[str]()
    for token, bearers, matches in _name_matches(statements, ties):
        alike = {who for group in matches for who in group}
        identified |= alike
        excluded |= bearers - alike
        alike &= eligible
        if len(alike) < 2 or all(len(group) == 1 for group in matches):
            continue
        apart = _told_apart(statements, token, {person: told[person] for person in alike})
        if apart is None:
            people |= alike
        else:
            meant, otherwise = apart
            others |= otherwise
            people |= alike - otherwise - {meant}
    others |= excluded - identified
    return ({memory_id for memory_id, person in about.items() if person in people},
            {memory_id for memory_id, person in about.items() if person in others - people})


def _quoted_fact(facts: Facts, mixed: set[str]) -> str | None:
    """A unique full quotation identifies the fact even if the name alone is ambiguous."""
    if (facts.kind != _FACT or facts.only_asked or facts.record.limits
            or len(facts.statements) != 1):
        return None
    chosen = [unit for unit in facts.units if unit.n in facts.take]
    if len(chosen) != 1:
        return None
    unit, = chosen
    if unit.change != WHOLE or not unit.asked or unit.row not in mixed:
        return None
    row = facts.rows[unit.row]
    target = token_seq(asked_fact(facts.statements[0]))
    if (not target or not row.quote_texts or unit.row not in facts.told
            or any(token_seq(text) != target for text in row.quote_texts)
            or any(token_seq(text) == target for other in facts.rows.values()
                   if other.memory_id != unit.row for text in other.quote_texts)):
        return None
    return unit.row


def _independent_mentions(label: str, rows: Sequence[CandidateRow]) -> bool:
    """A shared person id cannot establish a tie between independent uses of a bare name."""
    # An Add can file the next statement on the same person without
    # repeating the name as a label on that row.
    name = token_seq(label)
    for group in _by_person(rows).values():
        if not any(token_seq(word)[:len(name)] == name for row in group
                   for word in itertools.chain(row.names, row.labels, *row.people)):
            continue
        said: dict[str, set[str]] = {}
        for row in group:
            if row.called or not token_contained(label, row.statement):
                continue
            for span, text in zip(row.quotes, row.quote_texts, strict=False):
                if token_contained(label, text):
                    said.setdefault(row.statement_digest, set()).add(span.evidence_id)
        # A common third citation does not join two separate introductions.
        if any(a - b and b - a for a, b in itertools.combinations(said.values(), 2)):
            return True
    return False


def _separate_calls(facts: Facts, mixed: Set[str]) -> set[str]:
    """A tie may only be written in the sentence around a fact filed under the user.

    When separate messages introduce one bare name differently, the votes on
    one message cannot decide a dispute about the other.
    """
    if not facts.take or len(facts.statements) != 1:
        return set()
    words, = facts.statements
    label = asked_fact(words)
    name = token_seq(label)
    # A missing reading leaves the person unresolved. Only an actual
    # refusal can put that row outside the dispute.
    eligible = {unit.row for unit in facts.units if unit.row in facts.rows
                and not one_mind(unit.votes, VOTE_NOT_ASKED)}
    if not name:
        return set()
    candidates = [facts.rows[key] for key in eligible]
    # When the request names only a disputed person, every change under it
    # waits for its own answer, including a fact filed under the user.
    pending = {unit.row for unit in facts.units if unit.n in facts.take}
    if any(row.memory_id in mixed and (
            (row.called and token_seq(row.called[0])[:len(name)] == name)
            or any(token_seq(label)[:len(name)] == name for label in (*row.names, *row.labels)))
           for row in candidates):
        return pending
    if not any(row.called and user_tie(row.called) and token_seq(row.called[0])[:len(name)] == name
               for row in candidates):
        return pending if _independent_mentions(label, candidates) else set()
    quotes = [(span, text) for row in candidates
              for span, text in (*row.around, *zip(row.quotes, row.quote_texts, strict=False))]
    quotes.extend((span, unit.now) for unit in facts.units if unit.item is None and unit.now
                  for span in unit.sources)
    leads: dict[QuoteSpanV1, tuple[str, ...]] = {}
    for span, text in quotes:
        tokens = token_seq(text)
        for start in range(1, len(tokens) - len(name) + 1):
            if tokens[start:start + len(name)] == name:
                leads[span] = tuple(tokens[:start])
                break
    # Shared wording elsewhere cannot reconcile two different introductions.
    # A longer form need not denote the person called by its suffix.
    by_message: dict[str, set[tuple[str, ...]]] = {}
    for span, lead in leads.items():
        by_message.setdefault(span.evidence_id, set()).add(lead)
    if not any(left != right for left in by_message.values() for right in by_message.values()):
        return set()

    def held(spans: Sequence[QuoteSpanV1]) -> bool:
        return any(span.evidence_id == quote.evidence_id and span.byte_start < quote.byte_end
                   and quote.byte_start < span.byte_end for span in spans for quote in leads)

    touched = {key for key in eligible if held(facts.rows[key].quotes)}
    touched.update(unit.row for unit in facts.units if held(unit.sources))
    # Neither a shared fact nor one filed only on the user resolves a tie.
    unassigned = {row.memory_id for row in candidates
                  if len({row.entity_id, *row.about} - {USER, ""}) != 1}
    if touched & (mixed | unassigned) or any(
            unit.row in touched and unit.n not in facts.take
            and not one_mind(unit.votes, VOTE_NOT_ASKED) for unit in facts.units):
        return touched | pending
    return set()


def _separate_mentions(facts: Facts) -> Iterator[str]:
    """A name supplied by Add can join a second use no classifier tied to this person."""
    if (not facts.unrelated or len(facts.statements) != 1 or facts.selects or facts.limited
            or facts.record.limits or facts.record.told):
        return
    taken = {unit.row for unit in facts.units if unit.n in facts.take and unit.change == WHOLE}
    for person, group in _by_person(facts.rows[key] for key in taken if key in facts.rows).items():
        direct = [row for row in group if row.entity_id == person]
        if not direct:
            continue
        cited = {span.evidence_id for row in direct for span in row.quotes}
        for row in group:
            if (row.memory_id not in facts.unrelated or row.entity_id != USER
                    or row.confirmed_person or len(row.people) != 1
                    or any(span.evidence_id in cited for span in row.quotes)):
                continue
            # A reference to a known person need not introduce the name again.
            names = row.names or {name for other in direct for name in other.names
                                  if token_contained(name, row.statement)}
            if len(names) != 1:
                continue
            name, = names
            if (not token_contained(name, facts.statements[0])
                    or not any(token_contained(name, text) for text in row.quote_texts)
                    or any(name in text for text in row.quote_texts)):
                continue
            named = [other for other in direct if name in other.names]
            uses = {person: named, USER: [row]}
            if _told_apart(facts.statements, token_seq(name)[0], uses) == (person, {USER}):
                yield row.memory_id


def one_name_two_people(facts: Facts) -> Iterator[Verdict]:
    """Rule 1. One said name, two people, and the request does not tell them apart.

    A vote sees a memory, not who else bears the name, so it calls both people's asked. The
    bearers of one said name are held as a group: when the votes would take a row of one and
    some vote did not refuse a row of another, nothing about any of them goes without the
    person's answer. The bare name in a message is neither person's: it waits for the same
    answer.

    "My cousin May" beside "My coworker May restores radios." tells them apart: the request
    calls one of them as the person's own message did. The votes decide about her, and what is
    about the other, or says the bare name alone, stays whatever a vote makes of it. A bearer
    nobody calls anything ("May likes tea.") may be her, and is in doubt.
    """
    open_ = dict.fromkeys(
        unit.row for unit in facts.units if unit.item is not None and unit.row in facts.rows
        and (unit.n in facts.take or unit.votes and not one_mind(unit.votes, VOTE_NOT_ASKED)))
    mixed, others = _mixed_up(facts.statements, facts.rows.values(), open_.keys())
    if not any(unit.n in facts.take and unit.row in mixed for unit in facts.units):
        mixed = set[str]()
    if mixed and (quoted := _quoted_fact(facts, mixed)):
        others.update(mixed - {quoted})
        mixed.clear()
    separate = _separate_calls(facts, mixed)
    separate.update(_separate_mentions(facts))
    for row in sorted(separate - mixed - others):
        yield Verdict("one_name_two_people", row)
    if not mixed and not others:
        return
    bare = {unit.row for unit in facts.units if unit.item is None}
    # A copy or summary can quote the same words without naming its bearer.
    # It cannot erase them while the person is still choosing between namesakes.
    shared = [span for unit in facts.units if unit.row in mixed for span in unit.sources]
    for unit in facts.units:
        if unit.row not in mixed and any(
                span.evidence_id == held.evidence_id and span.byte_start < held.byte_end
                and held.byte_start < span.byte_end for span in unit.sources for held in shared):
            bare.add(unit.row)
    for row in _unit_rows(facts.units):
        if row in mixed or row in others or row in bare:
            yield Verdict("one_name_two_people", row, keep=row in others or not mixed)


def nothing_comes_back(facts: Facts) -> Iterator[Verdict]:
    """Rule 2. Forgetting an ending never makes what it ended current again.

    The store keeps an ended memory past on its own row when the memory that ended it goes.
    Where a dry plan says a memory would be readable again all the same, that memory goes along
    under the same number, where its own votes decide whether it was asked for too, or the
    forget does not go by votes.
    """
    for row in _unit_rows(facts.units):
        for other in dict.fromkeys(facts.back.get(row, ())):
            yield Verdict("nothing_comes_back", row, whole=True, along=other)


def what_it_contradicts_is_settled(facts: Facts) -> Iterator[Verdict]:
    """What was asked goes, and another memory that every vote refused stays as it is.

    Two memories that contradict each other both stand in the store. One of them goes alone
    when every vote refused the other, and both go when every vote asked for both. With any
    doubt about the other one, the person says which was meant.
    """
    whole = {unit.row: unit for unit in facts.units if _whole(unit)}
    for row, others in facts.contradicts.items():
        mine = whole.get(row)
        for other in others if mine is not None and mine.n in facts.take else ():
            if other not in whole or not (one_mind(whole[other].votes, VOTE_ASKED)
                                          or one_mind(whole[other].votes, VOTE_NOT_ASKED)):
                yield Verdict("what_it_contradicts_is_settled", row, whole=True)


def told_words(record: ForgetRequestV1) -> str:
    """What the message of the request tells as true beside it (the parse's replacement)."""
    if record.told is None or record.words is None:
        return ""
    start, end = record.told
    raw = record.words.encode("utf-8")
    if not 0 <= start < end <= len(raw):
        return ""
    return raw[start:end].decode("utf-8", errors="ignore")


def _asked_places(record: ForgetRequestV1) -> tuple[tuple[int, int], ...]:
    """Where the message names what it asks for: as its reading marked it, or the object of
    each direct command. Nothing when a command's object is not known."""
    if record.named:
        return record.named
    from quotemem.forget.parse import command_objects

    words, found = record.words or "", list[tuple[int, int]]()
    for start, end in request_sentences(words):
        objects = command_objects(words[start:end])
        if len(objects) == 1 and (at := words.find(objects[0], start, end)) >= 0:
            low = len(words[:at].encode("utf-8"))
            found.append((low, low + len(objects[0].encode("utf-8"))))
        elif direct_object(words[start:end]):
            return ()
    return tuple(found)


def _asked_words(facts: Facts) -> Sequence[str]:
    """The words that name what is asked for, without the command. All of the request where
    their place is not known."""
    raw = (facts.record.words or "").encode("utf-8")
    return [raw[low:high].decode("utf-8", errors="ignore")
            for low, high in _asked_places(facts.record)] or facts.statements


def _told_and_asked(record: ForgetRequestV1) -> tuple[str, str]:
    """What the message says beside the words it asks with, and those words.

    Told are whole clauses that are no command themselves, without what they say is over ("I
    left Elm Hall"). They are read from the places of the asked words, so no reader has to mark
    them (``told_words``).
    """
    raw, marked = (record.words or "").encode("utf-8"), told_words(record)
    named = _asked_places(record)
    if not named:
        return still_told(marked), (
            record.words or "").replace(marked, " ") if marked else ""
    taken = sorted({*named, *record.limits, *record.selects, *(
        place for place in record.asked
        if not any(place[0] <= low < place[1] for low, _ in named))})
    found, at = [marked], 0
    for low, high in (*taken, (len(raw), len(raw))):
        text = raw[at:low].decode("utf-8", errors="ignore")
        marks = [i for i, char in enumerate(text) if unicodedata.category(char)[0] == "P" and (
            not char.isascii() or not text[i + 1:i + 2].strip())]
        # Beside the asked words a clause ends at a mark. "... with Duncan" tells nothing new.
        first = 0 if not at else marks[0] + 1 if marks else len(text)
        last = len(text) if low == len(raw) else marks[-1] + 1 if marks else 0
        found.append(text[first:last])
        at = max(at, high)
    told = [clause for text in found for start, end in request_sentences(text)
            if not direct_object(clause := text[start:end])]
    return " ".join(map(still_told, told)), " ".join(
        raw[low:high].decode("utf-8", errors="ignore") for low, high in named)


def _values(row: CandidateRow, others: Sequence[CandidateRow]) -> set[str]:
    """The values a memory tells. In a script that sets no word apart they are its stored
    words, but for those another memory says too: "address" is a word of every address."""
    latin = any(char.isascii() and char.isalpha() for char in row.statement)
    found = {value for value in value_candidates(row.statement) if row.statement.isascii()
             or any(map(str.isdigit, value)) or latin and not value.isascii()}
    return found | {word for word in row.keywords if not word.isascii() and len(word) > 1
                    and word in row.statement
                    and not any(word in other.statement for other in others)}


def _told_again(facts: Facts) -> Iterator[tuple[str, bool]]:
    """The rows that show a value told beside the request, and whether they tell another too."""
    told, asked = _told_and_asked(facts.record)
    if not told.strip():
        return
    for key, row in facts.rows.items():
        others = [other for at, other in facts.rows.items() if at != key]
        values = _values(row, others)
        beside = {value for value in values if value_shown(value, told)}
        # The asked value is another one too: "lavender, not turquoise" loses the turquoise.
        shown = {value for value in beside if not value_shown(value, asked)}
        rest, names = values - beside, set(row.names)
        # "Ada's new number is ...": her name says whose both numbers are.
        if shown and not (shown <= names and rest):
            yield key, bool(rest - names)


def _ended_activity(row: CandidateRow, told: str) -> bool:
    """A single quote gives the user's old activity, without the change itself."""
    if len(row.quote_texts) != 1 or tie_of(row.statement) or over(row.statement):
        return False
    quote = row.quote_texts[0].strip()
    if not token_contained(quote, told) or over(quote):
        return False
    before, _, after = told.partition(quote)
    if clause_words(after):
        return False
    words = clause_words(quote)
    denial = denial_start(before)
    if denial is not None and (by_user(before, denial, row.statement) is not True
                               or clause_words(before[:denial])):
        return False
    if verb := user_verb(row.statement):
        # A purpose or a different person's activity can follow the same verb.
        tokens = token_seq(quote)
        if not tokens or other_person(quote, tokens):
            return False
        if denial is None:
            lead, action = token_seq(before), user_verb(told)
            if (not action or not lead or verb_stem(lead[-1]) != action
                    or clause_words(" ".join(lead[:-1]))
                    or not (leads(tokens[0]) or clause_words(tokens[0]))):
                return False
        elif user_verb(told) != verb:
            return False
        return verb in words and (len(words) == 1 or words == clause_words(row.statement))
    return (denial is not None and bool(words) and words == clause_words(row.statement)
            and any(row.statement.startswith(subject + quote) for subject in HAN_USER))


def _ended_rows(facts: Facts, told: str) -> set[str]:
    """An ending can stand beside a separate assertion that the votes leave intact."""
    if facts.kind != _FACT:
        return set()
    current = still_told(told)
    if current == told:
        return set()
    other = ""
    if clause_words(current):
        raw = told.encode()
        parts = [raw[a:b].decode() for a, b in clause_pieces(told)]
        if len(parts) != 2 or token_seq(" ".join(parts)) != token_seq(told):
            return set()
        if not over(parts[0]):
            parts.reverse()
        told, other = parts
        verb = user_verb(other)
        if (not verb or over(other) or not over(told) or clause_words(still_told(told))
                or not any(unit.change == WHOLE and one_mind(unit.votes, VOTE_NOT_ASKED)
                           and (row := facts.rows.get(unit.row)) and row.entity_id == USER
                           and row.quote_texts == (other,) and user_verb(row.statement) == verb
                           for unit in facts.units)):
            return set()
    return {unit.row for unit in facts.units if unit.change == WHOLE
            and unit.n in facts.take and one_mind(unit.votes, VOTE_ASKED)
            and unit.row not in facts.part and unit.row not in facts.reached
            and (row := facts.rows.get(unit.row)) and _ended_activity(row, told)
            and not (other and clause_words(other) & clause_words(row.statement))}


def told_in_the_same_message(facts: Facts) -> Iterator[Verdict]:
    """Rule 3. Nothing the person tells as true in the message of a request is taken by it.

    A value the person tells as true in the message of the request is not a value it asks to
    forget: "Forget my old number, my new number is 555-9876." A memory that tells only that
    value stays, also one stored before. One that tells another value beside it loses that one
    by a smaller change, or is in doubt.

    "Forget my old address, I moved to 27 Birch Lane." A memory that rests, in one of its
    groups of quotes, only on words of that telling is what the person wants known from now
    on: it stays whatever a vote makes of it. An earlier wording the telling corrected in place
    ("my address", first 14 Elm Street) is what the request asks for and is not held.
    """
    for key, both in _told_again(facts):
        yield Verdict(TOLD_BESIDE, key, keep=not both, current=True, whole=both)
    told = told_words(facts.record)
    if not told.strip():
        return
    ended = _ended_rows(facts, told)
    for key in _unit_rows(facts.units):
        row = facts.rows.get(key)
        if row is None:
            continue
        texts = row.quote_texts
        if any(group and all(at < len(texts) and texts[at].strip()
                             and texts[at].strip() in told for at in group)
               for group in row.groups):
            # The old activity can be quoted inside its ending. The change itself is news.
            if key in ended:
                continue
            yield Verdict(TOLD_BESIDE, key, keep=True, current=True)


_ENTITY, _NAMES, _TIE, _ATTRIBUTE, _VALUE, _FACT = get_args(ReadKind)
_DETAIL_KINDS: Final[frozenset[ReadKind]] = frozenset((_NAMES, _ATTRIBUTE, _VALUE))
"""The kinds of request that ask for a detail of a memory, never for the memory."""


def limits_apart(asked: Sequence[tuple[int, int]], limits: Iterable[tuple[int, int]],
                 ) -> tuple[tuple[int, int], ...]:
    """The limits of a request that stand outside the words it asks for, by their places.

    "Forget the venue, keep the rest" keeps something. The month of "all events from
    December" only says which events: it stands inside the asked words and keeps nothing.
    """
    return tuple((low, high) for low, high in limits
                 if not any(start <= low and high <= end for start, end in asked))


def limits_within(asked: Sequence[tuple[int, int]], limits: Iterable[tuple[int, int]],
                  ) -> tuple[tuple[int, int], ...]:
    """The other ones: they say which things are meant, and are not what is asked for."""
    limits = tuple(limits)
    apart = limits_apart(asked, limits)
    return tuple(limit for limit in limits if limit not in apart)


def eligible_changes(
    units: tuple[UnitV1, ...], by: Mapping[str, Set[tuple[int, int]]], words: Sequence[str],
) -> tuple[UnitV1, ...]:
    """A cut of what the request only selects by or limits cannot answer it.

    Keep the votes on those details as evidence about the whole, but never offer them as a
    smaller change. A cut without marked details shows what it loses in the two statements.
    A shared number stands or falls together.
    """
    if not words:
        return units
    terms = [part for word in words if (part := content_terms(word))]
    blocked: set[int] = set()
    for unit in units:
        if unit.change != CUT:
            continue
        if unit.details:
            if any(place in by.get(unit.row, ()) for place in unit.details):
                blocked.add(unit.n)
        elif unit.now and unit.after:
            gone = content_terms(lost_words(unit.now, unit.after))
            if gone and any(gone <= part for part in terms):
                blocked.add(unit.n)
    return tuple(unit for unit in units if unit.n not in blocked)


def chosen_kind(kind: ReadKind | None, voted: Iterable[str]) -> bool:
    """Whether the store chose the kind of a request although some reader heard more than a
    detail. Such a kind says which bearer or name is meant. It is no sign that only a detail
    is: one recorded reading of "all my health information" had the votes fact,
    entity, attribute and attribute."""
    return kind not in (None, _NAMES) and not _DETAIL_KINDS.issuperset(voted)


def asks_topic(kind: ReadKind | None, whole: bool) -> bool:
    """Whether a request may be about many memories: the readers call it all of something, or
    they do not agree what it is.

    It only decides which rows are offered to the votes. It is no licence to take one whole:
    229 of 330 recorded readings called "the venue for my lantern making" an entity too, and
    only 24 of 52 called "all my health information" one.
    """
    return whole or kind is None


def may_mean_many(kind: ReadKind | None) -> bool:
    """Whether a request may take several whole memories: not one for a name, a value or an
    attribute."""
    return kind not in _DETAIL_KINDS


def several_asked(units: Sequence[UnitV1], kind: ReadKind | None, *, decided: bool,
                  alone: bool = False) -> bool:
    """Several memories go only when the request asks for several: it is not for one fact or
    for a detail of one, and every vote called at least two different memories asked whole.
    Two that fit one asked fact are a doubt, unless something has ``decided`` it: a limit in the
    asked words (``ForgetRequestV1.selects``), or the votes where nobody is there to answer.

    Counted over the recorded votes of 16 December 2026, about 135 different messages: the
    requests for a topic, a person or several facts have two or more such memories (health in
    8 of 9 draws), and 116 messages that ask for one detail or one fact never do. The few
    others name a spelling or a time, which the readers' kind tells.

    What counts as two is told in one place (``units.two_memories``).
    """
    if not may_mean_many(kind) or not (decided or kind != _FACT):
        return False
    whole = {unit.row for unit in units if unit.change == WHOLE and unit.asked}
    if alone and kind in (_FACT, None) and whole:
        # A fact may stand only in a sentence. A cut the votes refused is no alternative.
        units = [u for u in units if u.change != CUT or u.details
                 or not one_mind(u.votes, VOTE_NOT_ASKED)]
        # A sentence quoting the memory itself is not a second fact.
        sources = [s for u in units if u.change == WHOLE and u.asked for s in u.sources]
        if kind == _FACT and sources and any(
                u.change == SENTENCE_ONLY and u.asked and u.now and not any(
                    a.evidence_id == b.evidence_id and a.byte_start < b.byte_end
                    and b.byte_start < a.byte_end for a in u.sources for b in sources)
                for u in units):
            return True
    return two_memories(units, whole)


def _old_half_alone(facts: Facts) -> set[str]:
    """The rows every vote asked for whole that tell nothing but the old half of another
    memory, where every vote asked to cut that half.

    "The user's flight is Ca 1739." beside "The user's flight is Mu 5126, not Ca 1739.": each
    of its words stands in the other memory, and not all of them in what is left of it.
    """
    cuts = [(unit.row, unit.now or "", unit.after) for unit in facts.units
            if unit.change == DROP_ASIDE and unit.after is not None and unit.asked]
    return {unit.row for unit in facts.units if unit.change == WHOLE and unit.asked and unit.now
            and any(unit.row != row and says_no_more(unit.now, both)
                    and not says_no_more(unit.now, left) for row, both, left in cuts)}


def _apart_from_bearer(facts: Facts) -> set[str]:
    """Several facts about one bearer cannot settle a partial match about the user alone."""
    if not facts.all_of or not facts.part:
        return set()
    together: dict[str, set[str]] = {}
    for unit in facts.units:
        row = facts.rows.get(unit.row)
        if row is None or not _whole(unit) or not unit.asked or unit.row in facts.part:
            continue
        people = {row.entity_id, *row.about} - {USER, ""}
        if len(people) == 1:
            person, = people
            together.setdefault(person, set()).add(unit.row)
    if len(together) != 1 or not two_memories(facts.units, next(iter(together.values()))):
        return set()
    return {key for key in facts.part if (row := facts.rows.get(key)) is not None
            and row.entity_id == USER and not set(row.about) - {USER}}


def _support_texts(row: CandidateRow) -> tuple[str, ...]:
    """Read the parts of one support together, never across alternative supports."""
    texts = row.quote_texts
    together = (" ".join(texts[i] for i in group) for group in row.groups
                if len(group) > 1 and all(0 <= i < len(texts) and texts[i] for i in group))
    return tuple(dict.fromkeys((*texts, *together)))


def _bearer(row: CandidateRow) -> tuple[str, ...]:
    """The name of the one other than the user a memory is about. Outside the naming fact itself
    it merely identifies the bearer: "my sister lives in Reykjavik" says all that "The user's
    sister Ottilie lives in Reykjavik." does."""
    return row.names if (row.entity_id not in ("", USER) and len(row.names) == 1
                         and naming_value(row.statement) is None) else ()


def _partly_named(facts: Facts) -> set[str]:
    """Even a request read as a fact or a subject can ask which value a memory gives.

    The asking words repeat only part of a value from the source. A vote for the
    whole cannot settle another value indexed in the statement or told by both
    the statement and that support. Words used only to select a memory do not count,
    nor does the bearer's name (`_bearer`).
    """
    if not facts.statements or not (facts.selects or facts.kind in (_FACT, _ENTITY)):
        return set()
    asked = " ".join(facts.statements)
    terms = content_terms(asked)
    if facts.limited:
        raw = (facts.record.words or "").encode()
        for low, high in facts.record.selects:
            terms -= content_terms(raw[low:high].decode(errors="ignore"))
    held: set[str] = set()
    for unit in facts.units:
        if not _whole(unit) or unit.n not in facts.take or unit.row not in facts.rows:
            continue
        row = facts.rows[unit.row]
        if not row.readable:
            continue
        supports = _support_texts(row)
        said = " ".join((asked, *_bearer(row)))
        for value in row.keywords:
            if token_contained(value, asked) or not content_terms(value) & terms:
                continue
            found = [text for text in supports if token_contained(value, text)]
            if not found:
                continue
            other_terms = content_terms(row.statement) - content_terms(said) - content_terms(value)
            if any(other_terms & content_terms(text) for text in found) or any(
                    not token_contained(other, value) and not token_contained(value, other)
                    and token_contained(other, row.statement) and not token_contained(other, said)
                    for other in row.keywords):
                held.add(unit.row)
                break
    return held


def _ends_in_value(row: CandidateRow, asked: str, terms: frozenset[str], message: str) -> bool:
    """The named value closes both accounts. A single compound value may
    itself be named by a part that the original request identifies."""
    head = token_seq(row.statement)
    rest = content_terms(row.statement) - terms
    for value in row.keywords:
        words = token_seq(value)
        if not words or head[-len(words):] != words or not row.quote_texts:
            continue
        if not all(token_seq(text)[-len(words):] == words for text in row.quote_texts):
            continue
        if assigns_only(row.statement, value) and token_contained(value, asked) and all(
                rest.isdisjoint(content_terms(text)) for text in row.quote_texts):
            return True
        if (len(row.keywords) == 1 and len(words) > len(token_seq(asked))
                and token_contained(asked, value)
                and any(token_seq(item) == words for item in value_candidates(value))
                and any(token_seq(item) == token_seq(asked)
                        for item in request_values(message, (row.statement,)))):
            return True
    return False


def _left_over(text: str, phrases: Iterable[str]) -> frozenset[str]:
    """The content terms of what a text says outside these phrases. Writing without spaces has
    terms across the end of a phrase as well (the last character of a word with the verb after
    it), which say nothing."""
    tokens = token_spans(text, original=True)
    words = [word for word, _, _ in tokens]
    taken = {at for phrase in phrases if (target := token_seq(phrase))
             for first in range(len(words) - len(target) + 1)
             if words[first:first + len(target)] == target
             for at in range(first, first + len(target))}
    found, run = set[str](), list[int]()
    for at in range(len(tokens) + 1):
        if at < len(tokens) and at not in taken:
            run.append(at)
        elif run:
            found |= content_terms(text[tokens[run[0]][1]:tokens[run[-1]][2]])
            run.clear()
    return frozenset(found)


def _tells_more(
    text: str, row: CandidateRow, asked: Sequence[str], terms: frozenset[str],
) -> bool:
    """Whether a text says more than the request and any one value of the memory.

    An independently known name is still a value, even for a linked entity. So is a number or
    an address the memory was not indexed by, where the memory shows every word that names what
    is asked for: "The user's gym is Birch Hall." does not say that it was the first. In writing
    without spaces nothing shows where a value ends, so none is read there.
    """
    told = {word_stem(term) for said in (row.statement, *_support_texts(row))
            for term in content_terms(said)}
    shown = {word_stem(term) for words in asked
             for term in content_terms(field_words(words)) - GENERIC} <= told
    values = (value for value in value_candidates(text) if shown and not any(map(
        own_token, token_seq(value))))
    return len(_left_over(text, asked) - terms) > 1 and not any(
        _left_over(text, (*asked, value)) - terms <= content_terms(value)
        for value in (*row.keywords, *row.names, *values))


def _more_than_one_value(
    row: CandidateRow, asked: Sequence[str], terms: frozenset[str],
    once: Parts | None,
) -> bool:
    """Both accounts say more than the request and any one value. Where the parts reading found
    one detail (``once``), only what it left out and no name is another value."""
    if once:
        told = content_terms(" ".join(part.text for part in once.parts if part.kind != BEARER))
        if told and not content_terms(row.statement) - terms - told - GENERIC - content_terms(
                " ".join(row.names)):
            return False
    return _tells_more(row.statement, row, asked, terms) and any(
        _tells_more(text, row, asked, terms) for text in _support_texts(row))


def _field_of_one_value(row: CandidateRow, read: Parts, asked: str, *, by_value: bool) -> str:
    """A field can stand in the bearer or the relation. Its value can still say more."""
    if tuple(part.kind for part in read.parts) != (BEARER, RELATION, VALUE):
        return ""
    bearer, relation, value = read.parts
    if (clause_words(bearer.text) and clause_words(relation.text)
            or value.text != value.value
            or by_value and not token_contained(value.value, asked)
            or not by_value and _tells_more(value.text, row, (), frozenset())):
        return ""
    return read.statement.encode()[:value.start].decode()


def _one_value_said(row: CandidateRow, asked: Sequence[str], terms: frozenset[str]) -> bool:
    """A statement in another language shares no word with the request, so its index says
    nothing of what was left out. There the person's own words tell: each account has the words
    asked for and one value."""
    supports = _support_texts(row)
    return bool(supports) and not terms & content_terms(row.statement) and all(
        token_contained(words, text) for words in asked for text in supports) and not any(
        _tells_more(text, row, asked, terms) for text in supports)


def _unsettled_detail(facts: Facts, divided: set[str]) -> set[str]:
    """Rows where a vote for the whole does not settle what goes with a detail.

    The request can repeat the quote around one gap even when the readers gave it no kind.
    Without a split, two different values indexed in the statement and absent from the
    request have never been judged apart. Index terms can hold a row, never place a cut.
    """
    if not facts.statements:
        return set()
    # One fact can be repeated across several memories of the same
    # bearer. A vote for each is still only a vote on that one fact.
    single = (facts.kind == _FACT and not facts.record.whole and not facts.all_of
              and not facts.limited and not facts.selects and len(facts.record.named) == 1)
    if not single and facts.kind not in (_ATTRIBUTE, _VALUE, None):
        return set()
    asked = " ".join(facts.statements)
    named, terms = _asked_words(facts), content_terms(asked)
    found: set[str] = set()
    for unit in facts.units:
        if not _whole(unit) or unit.item is None:
            continue
        key = unit.row
        # A vote for a cut has already distinguished that detail from what stays.
        if key in divided and unit.n not in facts.take:
            continue
        row = facts.rows.get(key)
        if row is None or key in facts.told or not row.readable:
            continue
        quote = " ".join(dict.fromkeys(row.quote_texts))
        if quote and token_contained(quote, asked):
            continue
        if facts.kind is None:
            # Restating the fact in fewer words need not ask for the missing
            # phrase. Look for a request beyond that restatement.
            gaps = [(text, gap) for text in _support_texts(row)
                    if (gap := omitted_interval(asked, text)) is not None]
            if any(token_seq(asked_fact(asked)) == token_seq(text[:lo] + " " + text[hi:])
                   for text, (lo, hi) in gaps):
                continue
            if any(token_contained(text[lo:hi], row.statement) for text, (lo, hi) in gaps):
                found.add(key)
                continue
        if key in divided:
            continue
        if (facts.kind is None or single) and (
                facts.record.whole or not terms & content_terms(quote or row.statement)):
            continue
        # A pure naming assignment has one value. Its relation and its
        # assigned name can both be indexed without telling a second fact.
        if key in facts.assigned or _one_value_said(row, named, terms):
            continue
        bearer = _bearer(row)
        # Shared words of versions and the field of a confirmed assignment name the thing.
        later = facts.rows.get(unit.followed_by) if unit.followed_by else None
        labels = [*((later.statement,) if later else ()), *(text for _, text in row.earlier),
                  *(facts.rows[mid].statement for mid in row.replaces if mid in facts.rows)]
        once = facts.once.get(key)
        if once and key in facts.confirmed and facts.kind in (_ATTRIBUTE, _VALUE):
            if label := _field_of_one_value(row, once, asked, by_value=facts.kind == _VALUE):
                labels.append(label)
        if (facts.kind in (_ATTRIBUTE, _VALUE) and not labels
                and _more_than_one_value(row, named, terms, once)
                and not (facts.kind == _VALUE and _ends_in_value(
                    row, asked, terms, facts.record.words or asked))):
            found.add(key)
            continue
        values = [value for value in row.keywords if value not in bearer
                  and not any(token_contained(value, label) for label in labels)
                  and token_contained(value, row.statement) and not token_contained(value, asked)]
        if any(not token_contained(a, b) and not token_contained(b, a)
               for i, a in enumerate(values) for b in values[:i]):
            found.add(key)
    if found - divided and (facts.kind is None or single) and not (
            facts.record.whole or facts.all_of):
        # Several whole votes can be about one and the same unseparated
        # detail. A different statement about its bearer is no second vote
        # on what stays beside it.
        # A unanimously refused fact is outside this ambiguity. Only
        # competing whole approvals can make a second fact doubtful.
        competing = {unit.row for unit in facts.units if _whole(unit) and unit.asked}
        bearers = {who for key in (found - divided) & competing
                   for who in (facts.rows[key].entity_id, *facts.rows[key].about)} - {USER, ""}
        if single:
            indexed: dict[str, set[str]] = {}
            for key in competing - divided:
                if (row := facts.rows.get(key)) is not None:
                    for who in bearers.intersection((row.entity_id, *row.about)):
                        indexed.setdefault(who, set()).add(key)
            return {key for group in indexed.values() if len(group) > 1 for key in group}
        found.update(unit.row for unit in facts.units
                     if unit.row not in divided and _whole(unit) and unit.asked
                     and (peer := facts.rows.get(unit.row)) is not None
                     and bearers.intersection((peer.entity_id, *peer.about)))
    return found


def _shared_words(row: CandidateRow, other: CandidateRow) -> Iterator[str]:
    """The bytes both rows actually cite, even when one citation is shorter."""
    for a, text in zip(row.quotes, row.quote_texts, strict=False):
        for b, said in zip(other.quotes, other.quote_texts, strict=False):
            if a.evidence_id != b.evidence_id:
                continue
            lo, hi = max(a.byte_start, b.byte_start), min(a.byte_end, b.byte_end)
            if lo >= hi:
                continue
            common = text.encode()[lo - a.byte_start:hi - a.byte_start]
            if common == said.encode()[lo - b.byte_start:hi - b.byte_start]:
                yield common.decode(errors="replace")


def _refused_beside(facts: Facts) -> set[str]:
    """A selector does not ask for a second fact told by the same words.

    A value in the selected memory may be the entire subject of another memory on
    the same quote. If most votes refused that other fact, the two votes disagree
    on taking the value, even when no cut was offered.
    """
    asked = " ".join(facts.statements)
    refused = [facts.rows[unit.row] for unit in facts.units
               if _whole(unit) and unit.row in facts.rows and is_refused(unit.votes)]
    held: set[str] = set()
    for unit in facts.units:
        if not _whole(unit) or unit.n not in facts.take or unit.row not in facts.rows:
            continue
        row = facts.rows[unit.row]
        for other in refused:
            values = set(other.keywords) | set(other.names)
            if any(token_contained(value, other.statement) and token_contained(value, row.statement)
                   and not token_contained(value, asked) and token_contained(value, shared)
                   for shared in _shared_words(row, other) for value in values):
                held.add(unit.row)
                break
    return held


def scope_boundaries(facts: Facts) -> Iterator[Verdict]:
    """Identify limits on the scope of a proposed change.

    Clarifications, explicit exceptions, prior versions and overlapping
    citations survive a later reading. An inferred extent only marks the
    row for review until its own original ballot can be checked.

    With nobody there, a request for an old value takes such a row only where the row itself
    calls its value the old one. No ballot can tell it from the one that holds now, so the row
    stays with every piece, but for what it tells of the old one beside its own.
    """
    for row in sorted(facts.protected.intersection(unit.row for unit in facts.units)):
        yield Verdict("scope_boundaries", row, whole=True)
    # A prior with its own number says more than the spelling that replaced it.
    if facts.kind in _DETAIL_KINDS:
        spellings = {unit.row: unit.n for unit in facts.units
                     if unit.change == DROP_ASIDE and unit.after and naming_value(unit.after)}
        for unit in facts.units:
            if _whole(unit) and unit.followed_by and unit.followed_by in spellings and (
                    unit.n != spellings[unit.followed_by]):
                yield Verdict("scope_boundaries", unit.row, whole=True)
    partial = _partly_named(facts)
    if not facts.only_asked and facts.selects:
        for row in sorted((_refused_beside(facts) | partial) - facts.told - facts.listed
                          - facts.selected):
            yield Verdict("scope_boundaries", row, whole=True)
        return
    divided = {unit.row for unit in facts.units if not _whole(unit)}
    several = not facts.only_asked and several_asked(
        facts.units, facts.kind, decided=facts.limited or facts.alone, alone=facts.alone)
    # Sharing a word with an indexed phrase is not a request for that field when
    # several memories of a topic were asked for and the detail was read apart.
    if several and partial and facts.record.whole:
        partial.difference_update(unit.row for unit in facts.units if unit.details)
    unsettled = _unsettled_detail(facts, divided)
    part = unsettled | partial
    if several:
        apart = _apart_from_bearer(facts)
        for row in sorted(apart):
            yield Verdict("scope_boundaries", row, whole=True, inferred=True)
        part -= apart
        if not part:
            return
    else:
        part.update(facts.part)
        if facts.kind != _FACT:
            part.update(facts.reached)
        if facts.kind in _DETAIL_KINDS:
            # "not nine" is no detail beside "at ten" but the old value of the same field. Where
            # every vote asks for both, a person is asked, and with nobody there two more readers.
            part.update(unit.row for unit in facts.units
                        if not _whole(unit) and unit.change != DROP_ASIDE)
    alone = set[str]() if facts.only_asked else _old_half_alone(facts) - divided
    part -= facts.theirs | facts.selected | facts.told
    held = dict.fromkeys(
        unit.row for unit in facts.units
        if unit.item is not None and _whole(unit) and unit.row not in alone and (
            facts.only_asked and unit.row not in facts.told or unit.row in part - facts.listed))
    old = facts.stored.old if facts.alone else ()
    for row in held:
        # A second vote on the very same undivided statements cannot
        # separate a repeated fact from what stands beside it.
        repeated = facts.kind == _FACT and row in unsettled
        blind = bool(old) and (row not in facts.rows or not says_all(facts.rows[row], old))
        yield Verdict("scope_boundaries", row, whole=not (repeated or blind), aside=blind,
                      inferred=not (facts.only_asked or repeated or blind))
    # A row in doubt, by the pick or by the votes alone, keeps the words it rests on until the
    # person has answered: without them it would still tell what was asked. A name goes wherever
    # it stands, and a row most votes refused holds nothing.
    doubted = [row for row in dict.fromkeys(
        unit.row for unit in facts.units if unit.item is not None and _whole(unit)
        and (unit.row in held or unit.votes and not one_mind(unit.votes, VOTE_ASKED))
        and not is_refused(unit.votes))
        if row in facts.rows and row not in divided and facts.kind != _NAMES]
    quotes = [quote for row in doubted for quote in facts.rows[row].quotes]
    for unit in facts.units:
        if unit.item is None and (any(
                span.evidence_id == quote.evidence_id and span.byte_start < quote.byte_end
                and quote.byte_start < span.byte_end
                for span in unit.sources for quote in quotes) or unit.now and any(
                token_contained(unit.now, facts.rows[row].statement) for row in doubted)):
            yield Verdict("scope_boundaries", unit.row, keep=True)


def another_person_is_told_of_too(facts: Facts) -> Iterator[Verdict]:
    """Rule 10. What is told of two people does not go whole for one of them.

    "Elin and Omar share a van." and "Forget Elin.": both votes call the memory asked, and
    Omar's fact would go with it. Where the words name one of the people a memory is about and
    not another, it never goes whole by votes: a cut is the unit, or the person is asked.

    Old place: ``_bearer_choice_ids`` in service/forget_statement.py kept joint facts out of
    every choice, and the prepare asked before it hid one.
    """
    for unit in facts.units:
        row = facts.rows.get(unit.row)
        if row is None or unit.item is None or not _whole(unit) or len(row.people) < 2:
            continue
        ties = [(str(i), token_seq(name), True)
                for i, names in enumerate(row.people) for name in names]
        groups = [group for _, _, matches in _name_matches(facts.statements, ties)
                  for group in matches]
        named = {who for group in groups if len(group) == 1 for who in group}
        if groups and len(named) < len(row.people):
            yield Verdict("another_person_is_told_of_too", unit.row, whole=True)


def an_old_one_needs_a_successor(facts: Facts) -> Iterator[Verdict]:
    """Rule 6. What holds now is never taken for the person's old one.

    A vote reads "my old address" beside the only address on record and takes it, whichever
    search found that memory. What followed the old one stays, and so does what holds now when
    the votes take anything else: that is the old one. With nothing else to take, the only
    gym on record may still be the one the person calls old: the person is asked, and it stays
    when nobody is there. What it tells of the old one beside itself goes by the votes.
    """
    standing = set(facts.stored.standing)
    kept = set(facts.stored.followers)
    if any(unit.n in facts.take and unit.row not in standing for unit in facts.units):
        kept |= standing
    for row in _unit_rows(facts.units):
        if row in kept or row in standing:
            yield Verdict("an_old_one_needs_a_successor", row, keep=row in kept,
                          offer=row not in kept, aside=True)


def _alike(facts: Facts) -> frozenset[str]:
    """The rows of the groups the request's words do not tell apart, where the votes did not
    refuse one of the group: nobody asked for a group of which most votes refused each."""
    voted = {unit.row for unit in facts.units if unit.votes and not is_refused(unit.votes)}
    return frozenset(memory_id for group in facts.stored.alike
                     if len(group) > 1 and voted.intersection(group) for memory_id in group)


def two_things_one_request(facts: Facts) -> Iterator[Verdict]:
    """Rule 7. The request fits two separate things of the person and does not say which.

    Two masked mail addresses for "my email address", two former jobs for "my former job": a
    vote calls each of them asked, or picks one, which the words do not. Neither goes without
    the person's answer, and the question shows each.

    Old place: ``StatementForget._alternatives`` in service/forget_statement.py (the mail and
    the old-value branch); the prepare asked ``which_one`` on its result before any pick, and
    skips that for a request with a record.
    """
    alike = _alike(facts)
    for row in _unit_rows(facts.units):
        if row in alike:
            yield Verdict("two_things_one_request", row, offer=True)


def the_statement_itself(facts: Facts) -> Iterator[Verdict]:
    """Rule 8. A request that is word for word one memory's statement takes that memory alone.

    Its near neighbours stay whatever a vote makes of them. Several memories with that very
    statement are asked about.

    Old place: ``StatementForget.exact_ids`` in service/forget_statement.py and its caller in
    service/forget.py, now removed. The test is the same one, the
    canonical statement being equal, here over the candidates.
    """
    memories = [key for key in _unit_rows(facts.units) if key in facts.rows]
    exact = said_exactly((facts.rows[key] for key in memories),
                         (*facts.statements, facts.record.words or ""))
    if not exact:
        return
    for key in memories:
        if key not in exact:
            yield Verdict("the_statement_itself", key, keep=True)
        elif len(exact) > 1:
            yield Verdict("the_statement_itself", key)


def maybe_the_same_person(facts: Facts) -> Iterator[Verdict]:
    """Rule 9. Somebody who may be the person asked for does not go with them.

    An Add that could not settle whether "Maxx" is "Max" held the two apart and recorded it
    (``CandidateRow.maybe``). A vote sees one memory and the words, so it takes the near name
    for the asked one. The bearer the request names goes by the votes; the other is in doubt.
    When it names neither, the one that was held apart is. Only the old half that gives the
    asked name ("Stevan, not Stefan") goes by its own votes.
    """
    bearer: dict[str, str] = {}
    for key, row in facts.rows.items():
        about = {row.entity_id, *row.about} - {USER, ""}
        if len(about) == 1:
            bearer[key], = about
    linked: dict[str, dict[str, None]] = {}
    apart: dict[str, dict[str, None]] = {}
    for key, who in bearer.items():
        for other in facts.rows[key].maybe:
            apart.setdefault(who, {})[other] = None
            linked.setdefault(who, {})[other] = None
            linked.setdefault(other, {})[who] = None
    if not linked:
        return
    asked = {(who, name) for key, who in bearer.items()
             for name in (*facts.rows[key].names, *facts.rows[key].labels)
             if any(token_contained(name, text) for text in facts.statements)}
    said = {who for who, _ in asked}
    # "Stevan, not Stefan": what the old half tells is a spelling of the asked name.
    spelt = {unit.row for unit in facts.units if unit.change == DROP_ASIDE and unit.now
             and unit.after and any(token_contained(name, lost_words(unit.now, unit.after))
                                    for _, name in asked)}
    going = {bearer[unit.row] for unit in facts.units
             if unit.n in facts.take and unit.row in bearer}
    for row in _unit_rows(facts.units):
        who = bearer.get(row)
        if who is None or who in said:
            continue
        if any(other in said for other in linked.get(who, ())) or any(
                other in going for other in apart.get(who, ())):
            yield Verdict("maybe_the_same_person", row, aside=row in spelt)


def a_wrong_spelling_is_not_the_right_one(facts: Facts) -> Iterator[Verdict]:
    """Rule 11. A request that names a spelling nothing stored shows does not take the right one.

    "Forget the spelling Kathrin." over "The user's dentist is named Katrin.": a vote sees a
    memory about that name and calls it asked. When the request writes a near form of a
    bearer's name and not the name, and no candidate's statement or quote shows that form, what
    was asked for is not stored, and each row of that bearer is in doubt. It is none where the
    request settles whom it means beside the name: by a stored tie that one bearer alone has.
    """
    names: dict[str, dict[str, None]] = {}
    texts: dict[str, list[str]] = {}
    bearers: dict[str, set[str]] = {}
    for key, row in facts.rows.items():
        bearers[key] = {row.entity_id, *row.about} - {USER, ""}
        for who in bearers[key]:
            texts.setdefault(who, []).extend((row.statement, *row.quote_texts))
            if len(bearers[key]) == 1:
                names.setdefault(who, {}).update(dict.fromkeys((*row.names, *row.labels)))
    wrong: set[str] = set()
    for who, known in names.items():
        if not known or who in facts.stored.meant or any(token_contained(name, said)
                            for name in known for said in facts.statements):
            continue
        forms = {form for said in facts.statements for name in known
                 for form in misspelt_in(said, name)}
        if forms and not any(token_contained(form, text) for form in forms
                             for own in texts.values() for text in own):
            wrong.add(who)
    for row in _unit_rows(facts.units):
        if bearers.get(row, set[str]()) & wrong:
            yield Verdict("a_wrong_spelling_is_not_the_right_one", row)


RULES: Final[tuple[Rule, ...]] = (
    one_name_two_people,
    nothing_comes_back,
    what_it_contradicts_is_settled,
    told_in_the_same_message,
    scope_boundaries,
    another_person_is_told_of_too,
    an_old_one_needs_a_successor,
    two_things_one_request,
    the_statement_itself,
    maybe_the_same_person,
    a_wrong_spelling_is_not_the_right_one,
)
"""Every rule, in the order it is applied. A new rule is one more function in this tuple."""


def judge(facts: Facts, rules: Sequence[Rule] = RULES) -> tuple[Verdict, ...]:
    """What the rules hold of the rows: in the rules' order, then in the units' order."""
    return tuple(dict.fromkeys(verdict for rule in rules for verdict in rule(facts)))


def bound_votes(units: Sequence[UnitV1], votes: Votes, verdicts: Sequence[Verdict], *,
                keeps: bool = False) -> dict[tuple[int, str], tuple[EffectAnswer, ...]]:
    """The votes with every verdict written into them, so that the one table decides.

    A row that stays reads as refused. A row in doubt reads as a vote that was not sure, and a
    whole row with a smaller change beside it as one that tells more than was asked, so the
    smaller change is what the votes may take. What most readers refused is not in doubt: it
    stays by their votes, and is shown only when the person has to choose (``Verdict.offer``).

    Args:
        units: The units the votes are of.
        votes: The votes of this reading, by number and row.
        verdicts: What ``judge`` held.
        keeps: The person expressly asked to keep something beside the request.
    """
    bound = dict(votes)
    # A row with details that is still asked whole had none of its pieces refused, what is left
    # without them neither (``units.votes_of``). An explicit limit rules out the whole
    # even then, leaving the detail that every vote asked for.
    divided = {unit.row for unit in units if not _whole(unit) and (
        not unit.details or keeps and unit.asked)}
    number = {unit.row: unit.n for unit in units if _whole(unit)}
    under: dict[int, set[str]] = {}
    for unit in units:
        under.setdefault(unit.n, set()).add(unit.row)
    # A reading that asks for part of a row can agree with the others on
    # the same detail. Holding the whole must not undo that agreement.
    requested: dict[str, set[tuple[int, int]]] = {}
    for unit in units:
        if unit.details and unit.asked:
            requested.setdefault(unit.row, set()).update(unit.details)
    for verdict in verdicts:
        if verdict.along is not None and verdict.along in under.get(
                number.get(verdict.row, 0), set()):
            continue
        for unit in units:
            if unit.row != verdict.row or verdict.whole and not _whole(unit):
                continue
            if verdict.current and unit.item is not None and unit.item.part == PART_VERSIONS:
                continue
            if verdict.aside and unit.change == DROP_ASIDE:
                continue
            key = (unit.n, unit.row)
            if verdict.keep:
                if not one_mind(bound.get(key, ()), VOTE_NOT_ASKED):
                    bound[key] = as_votes(VOTE_NOT_ASKED)
            elif is_refused(bound.get(key, ())):
                if verdict.offer and _whole(unit):
                    bound[key] = as_votes(VOTE_UNSURE)
            elif VOTE_ASKED in bound.get(key, ()):
                agreed = (verdict.rule == "scope_boundaries"
                          and MORE_THAN_ASKED in unit.votes
                          and len(requested.get(unit.row, ())) == 1)
                bound[key] = beside(bound[key], MORE_THAN_ASKED if verdict.whole
                                    and (unit.row in divided or agreed) else VOTE_UNSURE)
    return bound


def by_a_rule(units: Sequence[UnitV1], votes: Votes,
              verdicts: Sequence[Verdict]) -> tuple[UnitV1, ...]:
    """The units, each saying where a rule and not its readers refused it. The reply names such
    a memory as left: what was asked may still be in it."""
    kept = {verdict.row for verdict in verdicts if verdict.keep}
    return tuple(unit.model_copy(update={"basis": unit.basis.model_copy(update={"ruled": True})})
                 if unit.basis and unit.row in kept
                 and one_mind(votes.get((unit.n, unit.row), ()), VOTE_NOT_ASKED)
                 and not at_most(unit.basis.effect, VOTE_NOT_ASKED) else unit for unit in units)


def shows_asked(statement: str, words: Iterable[str]) -> bool:
    """Whether a statement shows what was asked for: the asked words whole, or a name, a
    number, a place or a date of them in any writing.

    A memory every vote refused stays. Only one that does not show the asked thing is left out
    of the answer ("forget the old 4185" beside the new 6927). A statement that opens with a
    name is about somebody else, and one that only gives a name tells nothing of them: there
    the asked words count whole alone. "Ada studies geology." and "A person is named Ada." do
    not show "Ada runs a bakery"; "Prof. Hartigan retired." shows "Prof. Hartigan".
    """
    # Beside other letters every Latin word is offered as a value, so the opening is read alone.
    latin = "".join(itertools.takewhile(str.isascii, statement))
    opening = [value for value in value_candidates(latin or statement)
               if statement.startswith(value)]
    naming = tie_of(statement) is not None
    for text in words:
        if token_contained(asked_fact(text), statement):
            return True
        if naming or any(latin or value_shown(value, text) for value in opening):
            continue
        values = value_candidates(text)
        if not text.isascii():
            values = [value for value in values if not value.isascii() or any(
                char.isdigit() for char in value)]
        if states_fact(text):
            # A stated fact can share a name with a different fact about the same person.
            names = fact_names(text, [text])
            if bare_fact(text) and restates_fact(statement, fact_verbs(text), names):
                return True
            values = [value for value in values if value not in names]
        if any(value_shown(value, statement) for value in values):
            return True
    return False
