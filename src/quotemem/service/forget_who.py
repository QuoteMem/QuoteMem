"""Who a forget was about, by everything the store records of them, and what still says so.

A request for a whole person or for a name ends as "forgotten" only when nobody can still read
them: not under another recorded spelling, not in a message that tells of them, not in a fact
an Add kept apart under the same name. What names them goes with the forget, so it is read
before the write (`who_was_asked`) and looked for after it (`names_left`).

Both only read, call no model and take nothing. What they find is named in the reply. A name
somebody else may bear is offered and never counted as this person's. What the person told
only after the request (`told_later`) is none of it.

``service.forget_rescan`` calls both around every carry-out (``service.forget_after``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, field
from itertools import batched
from typing import TYPE_CHECKING, Any

from quotemem.core.entities import given_naming
from quotemem.core.forget_match import asks_name, command_body, nickname_request
from quotemem.core.forget_reword import shows
from quotemem.core.recall_agent import request_sentences
from quotemem.core.run_inputs import MESSAGE_ROLE_USER
from quotemem.core.statement import token_contained, token_seq
from quotemem.core.written_names import misspelt_in
from quotemem.decide.policy import is_refused
from quotemem.forget.parse import command_objects
from quotemem.forget.request_record import (
    DROP_ASIDE,
    PERSON,
    REWORD,
    ForgetRequestV1,
    rows_refused,
)
from quotemem.forget.seams import OutcomeRow
from quotemem.forget_kernel.api import Surface
from quotemem.service.forget_after import STILL_MENTIONS
from quotemem.service.forget_core import asked_words
from quotemem.service.forget_evidence import readable_pieces
from quotemem.service.forget_messages import MESSAGE
from quotemem.store.indexed import MAX_PAGE_SIZE

if TYPE_CHECKING:
    from quotemem.core.entities import QuoteSpanV1
    from quotemem.core.query import ScopeV1
    from quotemem.service.forget_person import PersonRecord, ToldSentence
    from quotemem.service.forget_statement import StatementForget

# The readers are the statement forget's own: one look at a person for every route.
# pyright: reportPrivateUsage=false


@dataclass(frozen=True, slots=True)
class Asked:
    """Whom a request took, as the store knew them before the write."""

    statements: tuple[str, ...] = field(default=(), repr=False)
    whole: frozenset[str] = frozenset()
    """The people taken as a whole."""
    named: frozenset[str] = frozenset()
    """The people whose name alone was asked."""
    apart: frozenset[str] = frozenset()
    """Who an Add stored apart under the asked name and by its link belongs to them."""
    records: Mapping[str, PersonRecord] = field(default_factory=dict["str", "PersonRecord"],
                                                repr=False)
    told: tuple[ToldSentence, ...] = field(default=(), repr=False)
    names: frozenset[tuple[str, str]] = field(default=frozenset(), repr=False)
    """(entity, name) of what the taken memories gave."""
    ties: Mapping[str, frozenset[str]] = field(default_factory=dict["str", frozenset["str"]])
    spellings: frozenset[str] = field(default=frozenset(), repr=False)
    renames: frozenset[str] = field(default=frozenset(), repr=False)
    """The other ends of name corrections that are still open."""
    maybe: Mapping[str, str] = field(default_factory=dict["str", "str"])
    """A memory of each bearer who may be the same person, and that bearer."""
    unrecorded: tuple[str, ...] = field(default=(), repr=False)
    """Requests for a name that only the messages say."""
    read_as: tuple[str, ...] = field(default=(), repr=False)
    """The stored names of what is taken that the request spells another way."""


@dataclass(frozen=True, slots=True)
class NamesLeft:
    """What still tells of them after the write."""

    left: tuple[OutcomeRow, ...] = ()
    """Memories by their ids, messages as ``service.forget_messages`` names them."""
    matches: tuple[str, ...] = field(default=(), repr=False)
    """Spellings that may be theirs: offered, never taken."""


NOBODY = Asked()


def told_later(forget: StatementForget, scope: ScopeV1,
               record: ForgetRequestV1) -> dict[str, tuple[QuoteSpanV1, ...]]:
    """The standing memories that the person told only after a request, each with its quotes: in
    a later message, or in a later sentence of the one that asks. They stay, and so does every
    word of them; a sentence that no memory quotes tells nothing of its own."""
    bound, place = record.said.received_seq, record.said.evidence
    asked_to = max((end for _, end in record.in_message(record.asked)), default=None)
    if record.origin != PERSON or not bound or place is None or asked_to is None:
        return {}

    def later(quote: QuoteSpanV1, part: Mapping[str, Any] | None) -> bool:
        if part is None or part["role"] != MESSAGE_ROLE_USER:
            return False
        if (part["session_id"], part["request_id"]) != place[:2]:
            return part["ingested_commit_seq"] > bound
        if part["ordinal"] != place[2]:
            return part["ordinal"] > place[2]
        text, base = part["text"], part["byte_start"]
        ends = (base + len(text[:end].encode()) for _, end in request_sentences(text))
        return quote.byte_start >= next((end for end in ends if end >= asked_to), asked_to)

    stored = forget._stored(scope)
    quoted: dict[str, list[QuoteSpanV1]] = {}
    for _, head in stored:
        for quote in head.quote_spans:
            quoted.setdefault(quote.evidence_id, []).append(quote)

    writer = forget._writer
    after: set[QuoteSpanV1] = set()
    for page in batched(quoted, MAX_PAGE_SIZE):
        parts = writer.scope_messages().rows(writer, page)
        for key, part in zip(page, parts, strict=True):
            after.update(quote for quote in quoted[key] if later(quote, part))
    return {memory_id: tuple(head.quote_spans) for memory_id, head in stored
            if head.quote_spans and after.issuperset(head.quote_spans)}


def outside(spans: Iterable[QuoteSpanV1],
            later: Mapping[str, Sequence[QuoteSpanV1]]) -> list[QuoteSpanV1]:
    """The ``spans`` that lie in no quote of what was told ``later``."""
    return [span for span in spans if not any(
        quote.evidence_id == span.evidence_id and quote.byte_start <= span.byte_start
        and span.byte_end <= quote.byte_end for quotes in later.values() for quote in quotes)]


def who_was_asked(
    forget: StatementForget, scope: ScopeV1, record: ForgetRequestV1, taken: Iterable[int],
) -> Asked:
    """Everybody and every name the store records of the people a request is about to take.

    Args:
        forget: The workspace's statement forget, whose readers this calls.
        scope: The person's scope.
        record: The request's record with its units, its texts open.
        taken: The numbers that will be carried out.
    """
    numbers = frozenset(taken)
    if record.admin_kind is not None or not numbers:
        return NOBODY
    statements = asked_words(record)
    chosen = [unit for unit in record.units if unit.n in numbers]
    rows = list(dict.fromkeys(unit.row for unit in chosen if unit.item is not None))
    nick = any(nickname_request(text) for text in statements)
    naming = not nick and (any(unit.change == REWORD for unit in chosen)
                           or any(asks_name(text) for text in statements))
    resolved, whole, apart = frozenset[str](), frozenset[str](), frozenset[str]()
    if not naming and not nick:
        _, resolved, people = forget._with_records(
            scope, statements, *forget._whole_of(scope, statements))
        apart, _ = forget._held_due(scope, statements, resolved)
        whole = forget._still_whole(
            scope, people & forget._people_taken(people, forget._heads(scope, rows)),
            {unit.row for unit in record.units if unit.item is not None and (
                unit.after is not None if unit.n in numbers else unit.row not in rows
                and is_refused(unit.votes))})
    names = forget._forgotten_names(scope, frozenset(), forget._names(
        scope, rows, ties=not nick, aliases=nick, every=not nick), uncertain=False)
    if naming:
        names -= names_kept(forget, scope, record, numbers, names)
    named = frozenset(entity for entity, _ in names) if naming else frozenset[str]()
    records = forget._person_records(scope) if whole | named else {}
    named = forget._people_named(
        scope, records, named, [span for unit in chosen for span in unit.sources])
    unrecorded = () if rows else tuple(
        text for text in statements if forget._unrecorded_spans(scope, text))
    # The sentence that only gives the command tells nothing of the one it names.
    things = [token_seq(command_body(text) or text) for text in statements]
    told = [sentence for sentence in forget._told_sentences(scope, records, whole) if not (
        (objects := command_objects(" ".join(forget._quote_texts([sentence.span]))))
        and all(token_seq(thing) in things for thing in objects))]
    for text in () if naming else unrecorded:
        told += forget._told_sentences(
            scope, {}, frozenset(), forget._unrecorded_name(scope, text))
    spellings = {name for _, name in names}.union(
        *(forget._asked_spellings(text) for text in statements))
    return Asked(
        statements, whole, named, apart, records, tuple(told), names,
        forget._tie_words(scope, rows) if names else {}, frozenset(spellings),
        frozenset() if nick else frozenset(forget._open_renames(scope, spellings)),
        # Whether somebody else was meant is asked of a request for the person, not for a fact.
        forget._possible_people(scope, whole | apart, set(rows), naming=naming)
        if whole or naming or any(map(forget._asked_spellings, statements)) else {}, unrecorded,
        tuple(dict.fromkeys(
            name for _, name in sorted(names)
            if not any(token_contained(name, text) for text in statements)
            and any(misspelt_in(text, name) for text in statements))))


def names_kept(
    forget: StatementForget, scope: ScopeV1, record: ForgetRequestV1, taken: Set[int],
    names: Set[tuple[str, str]],
) -> frozenset[tuple[str, str]]:
    """The names a request for another name leaves ("Ruby" of "the name of Ruby's school"):
    every vote refused a memory that gives the name, or it loses only what it denies ("Max, not
    my son Max"), and nothing that goes takes the name from its bearer."""
    gone = [unit for unit in record.units if unit.n in taken and unit.item is not None]
    kept = rows_refused(record.units, {unit.row for unit in gone}) | {
        unit.row for unit in gone if unit.change == DROP_ASIDE}
    heads = forget._heads(scope, sorted({
        unit.row for unit in record.units if unit.item is not None}))
    given = {(entry.entity_id, entry.name) for row in kept if row in heads
             for entry in given_naming(heads[row].naming)}
    bearers = {row: {head.entity_id, *head.about_entity_ids} for row, head in heads.items()}
    return frozenset((entity, name) for entity, name in given & names if not any(
        entity in bearers.get(unit.row, ()) and shows(unit.now or "", name)
        and not shows(unit.after or "", name) for unit in gone))


def names_left(forget: StatementForget, scope: ScopeV1, asked: Asked,
               later: Mapping[str, Sequence[QuoteSpanV1]]) -> NamesLeft:
    """What a reader still finds of the people a request took, after the write, but for what the
    person told ``later``."""
    people = asked.whole | asked.named
    memories = [row.memory_id for row in forget._person_rows(scope, asked.records, asked.whole)]
    messages = [span.evidence_id for span in outside(
        forget._person_spans(scope, asked.records, people), later)]
    messages += forget._told_left(scope, asked.records, people, [
        told for told in asked.told
        if not told.quoted or any(memory_id not in later for memory_id, _, _ in told.quoted)])
    if asked.apart:
        memories += [row.memory_id for row in forget._held_due(
            scope, (), asked.whole, recorded=asked.apart)[1]]
    memories += forget._naming_people(scope, asked.records, people)
    for text in asked.unrecorded:
        messages += [span.evidence_id for span in forget._unrecorded_spans(scope, text)]
    if asked.named:
        for row in forget._namesake_left(scope, asked.names, asked.ties):
            (memories if row.surface == Surface.MEMORY_HEAD.value else messages).append(
                row.row_ref)
    matches = dict.fromkeys(asked.read_as)
    heads = forget._current_heads(scope)
    for memory_id, entity in asked.maybe.items():
        head = heads.get(memory_id)
        if head is not None and entity in head.anchors:
            memories.append(memory_id)
            matches |= dict.fromkeys(forget._written_match(entity) or sorted(
                {entry.name for other in heads.values() for entry in other.naming
                 if entry.entity_id == entity}))
    for message, words in forget._spelling_evidence(
            scope, asked.spellings, set(asked.renames)).items():
        messages.append(message)
        matches |= dict.fromkeys(words)
    return NamesLeft((*_memories(forget, scope, [
        memory_id for memory_id in memories if memory_id not in later]),
        *_messages(forget, messages)), tuple(matches))


def _memories(forget: StatementForget, scope: ScopeV1,
              memory_ids: Sequence[str]) -> tuple[OutcomeRow, ...]:
    wanted = list(dict.fromkeys(memory_ids))
    if not wanted:
        return ()
    rows = forget._candidate_rows.heads(scope, wanted)
    return tuple(OutcomeRow(0, memory_id, row.revision_id, "whole", statement=row.statement,
                            reason=STILL_MENTIONS)
                 for memory_id in wanted if (row := rows.get(memory_id)) is not None
                 and row.readable)


def _messages(forget: StatementForget, message_ids: Sequence[str]) -> tuple[OutcomeRow, ...]:
    found: list[OutcomeRow] = []
    with forget._writer.write_scope():
        for message in dict.fromkeys(message_ids):
            part = forget._writer.get_row("evidence", message)
            text = "" if part is None else " ".join(
                piece.strip() for _, piece in readable_pieces(part) if piece.strip())
            if text:
                found.append(OutcomeRow(0, "", "", MESSAGE, statement=text,
                                        reason=STILL_MENTIONS, message=message))
    return tuple(found)
