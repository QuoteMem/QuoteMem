"""Forget by statement: every name the store itself ties to the person a request asks for.

A name forget reads the current memories' naming annotations. The store records more: the
annotations of a superseded memory, or of an earlier version of one, and the name a pending
fact was written under when it tells what the store tells of that person (`told_alike`). This
module reads those records. The request resolves by them, the plan withholds each name's own
bytes, and the confirmation never answers ``verified`` while one is still readable.

A forget of a whole person also withholds what their own sentences say besides the name, where
no stored memory quotes it ("她在出版社当编辑" of "我表姐叫沈知微，她在出版社当编辑。").
"""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, field

from quotemem.core import forget_match, judge_structure
from quotemem.core.descriptor_repair import descriptor_change
from quotemem.core.ended_parts import _CLAUSE_START  # pyright: ignore[reportPrivateUsage]
from quotemem.core.entities import (
    FORMER,
    USER,
    ExistingChoiceV1,
    MemorySnapshotV2,
    QuoteSpanV1,
    UnresolvedChoiceV1,
    given_naming,
)
from quotemem.core.forget_match import given_request, name_request, nickname_request, ties
from quotemem.core.forget_reword import _member_lists
from quotemem.core.forgotten_names import occurrences
from quotemem.core.proposal import ProposalV2
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import request_sentences
from quotemem.core.relearn import _names
from quotemem.core.statement import name_norm, own_token, token_seq
from quotemem.core.written_names import writes_near, written_name
from quotemem.forget.parse import command_objects
from quotemem.forget.request_record import LeftV1, left_span
from quotemem.ingestion.forget_requests import (
    _WHOLE_ZH,
    _named_alone,
    _said_object,
    is_request,
    whole_referent,
    whole_words,
)
from quotemem.service.forget_base import StatementForgetBase
from quotemem.service.forget_evidence import _active_original
from quotemem.store.entity_ops import TxnRows
from quotemem.store.forget_admission import CONJUNCTS
from quotemem.store.indexed import CandidateRows, EvidenceRows, MemoryTableRows, RevisionRows

_OPEN = ("pending", "expired", "unchanged")
"""A candidate no memory states: one still open, or one a later fact of its Add took over. Its
proposal still holds the names it gave."""


@dataclass
class PersonRecord:
    """What the store's memories record of one entity, in any version, current or past.

    Attributes:
        names: The names they give it, and the ones a pending fact wrote for it alone.
        ties: The user's ties their statements name it by.
        quotes: The sources of every memory about it and of every such pending fact.
        memories: Those memories.
        possible: The messages of pending facts that write a near spelling of a name of it, which
            nothing the store holds ties to it: the kitten Maxx beside the cat Max. No forget of
            it takes them, and none says it is done.
        shared: Whether the store made one entity of two people (`_ambiguous`): no name of it
            can be told to be the asked one's, so nothing here reads it.
    """

    names: set[str] = field(default_factory=set[str])
    ties: set[str] = field(default_factory=set[str])
    quotes: set[tuple[str, int, int]] = field(default_factory=set[tuple[str, int, int]])
    memories: set[str] = field(default_factory=set[str])
    possible: set[str] = field(default_factory=set[str])
    shared: bool = False


@dataclass(frozen=True, slots=True)
class ToldSentence:
    """A sentence of a message that names someone asked as a whole.

    Attributes:
        span: Its bytes.
        quoted: What each stored memory quotes of it: the memory's id and the byte range. One
            that a forget rewords quotes less afterwards, and what it left out is no fact of its
            own.
        beside: None when it names nobody else. Else whether the names stand in one list with
            somebody else's and the sentence says nothing in a clause of its own: what is left
            of it without them is told of the others.
    """

    span: QuoteSpanV1
    quoted: tuple[tuple[str, int, int], ...]
    beside: bool | None


class StatementPerson(StatementForgetBase):
    """What a forget reads of the store's records of a person."""

    def _person_records(self, scope: ScopeV1) -> dict[str, PersonRecord]:
        """Each entity's record but the user's, from every version of the scope's memories."""
        writer = self._writer
        found: dict[str, PersonRecord] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for memory_id, snapshot in self._versions(txn, scope):
                tie = _head_naming(snapshot)
                for entity in _anchored(snapshot):
                    record = found.setdefault(entity, PersonRecord())
                    record.memories.add(memory_id)
                    record.quotes.update(_key(span) for span in snapshot.quote_spans)
                    record.names.update(entry.name for entry in given_naming(snapshot.naming)
                                        if entry.entity_id == entity)
                    if tie is not None and {entity} == _anchored(snapshot):
                        record.ties.update(tie[0])
                        record.names.add(tie[1])
            # A spelling someone of their own is stored under is never another's.
            borne = {entity: {name_norm(name) for name in record.names}
                     for entity, record in found.items()}
            for entity, (_, held_as) in self._held_apart(scope, found.keys()).items():
                borne[entity] |= set() if held_as is None else {name_norm(held_as)}
            for proposal in self._open_proposals(txn, scope):
                for entry in proposal.naming:
                    bearer = proposal.anchors[entry.anchor_index]
                    if isinstance(bearer, ExistingChoiceV1) and (
                        target := txn.person(bearer.entity_id)
                    ) in found:
                        found[target].names.add(entry.name)
                        found[target].quotes.update(map(_key, proposal.quote_spans))
                for choice in proposal.anchors:
                    if not isinstance(choice, UnresolvedChoiceV1) or len(choice.candidates) != 1:
                        continue
                    (candidate,) = choice.candidates
                    if not isinstance(candidate, str):
                        continue
                    entity = txn.person(candidate)
                    written = written_name(choice.mention)
                    if (entity not in found or written is None
                            or not writes_near(written, sorted(found[entity].names))):
                        continue
                    record, spelled = found[entity], name_norm(written)
                    own = spelled in map(name_norm, record.names)
                    if not any(spelled in names for bearer, names in borne.items()
                               if bearer != entity) and (own or told_alike(
                            written, self._sentences_at(scope, map(_key, proposal.quote_spans)),
                            record.names, self._sentences_at(scope, record.quotes))):
                        record.names.add(written)
                        record.quotes.update(map(_key, proposal.quote_spans))
                    else:
                        record.possible.update(span.evidence_id for span in proposal.quote_spans)
        for entity in self._ambiguous(scope) & found.keys():
            found[entity].shared = True
        return found

    def _versions(self, txn: TxnRows, scope: ScopeV1, *, heads: bool = False,
                  ) -> Iterator[tuple[str, MemorySnapshotV2]]:
        """Every version of the scope's memories that no forget erased, by memory; the current
        ones alone with ``heads``."""
        for item in txn.pages(MemoryTableRows(scope_kind=scope.scope_kind,
                                              scope_id=scope.scope_id)):
            head = txn.get("revision", item["current_revision_id"])
            if head is None:
                continue
            versions = [head] if heads or head["previous_revision_id"] is None else list(
                txn.pages(RevisionRows(memory_id=item["object_id"])))
            # A person decision carries the same words and support with corrected owners.
            rebound = {v["previous_revision_id"] for v in versions if v["reason_code"] == "person"}
            for version in versions:
                if version["object_id"] in rebound:
                    continue
                snapshot = MemorySnapshotV2.model_validate(version["snapshot"])
                if not snapshot.erased:
                    yield item["object_id"], snapshot

    def _open_proposals(self, txn: TxnRows, scope: ScopeV1) -> Iterator[ProposalV2]:
        """The proposals of the scope's candidates that stored no memory."""
        for status in _OPEN:
            for row in txn.pages(CandidateRows(scope_kind=scope.scope_kind,
                                               scope_id=scope.scope_id, status=status)):
                if txn.get("artifact", row["proposal_ref"]) is None:
                    continue
                proposal = self._writer.read_logical(row["proposal_ref"], "proposal_snapshot")
                if isinstance(proposal, ProposalV2):
                    yield proposal

    def _open_renames(self, scope: ScopeV1, asked: Set[str]) -> set[str]:
        """Read both directions of a pending name correction before its source is cut.

        A former-name proposal can put either spelling on its new anchor. Its
        statement must mention both names. Never use this relation to erase.
        """
        if not asked:
            return set()
        wanted = {name_norm(name) for name in asked}
        heads = self._current_heads(scope)
        known = {entry.name for head in heads.values() for entry in given_naming(head.naming)}
        alternatives: set[str] = set()
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for proposal in self._open_proposals(txn, scope):
                if not proposal.naming:
                    continue
                # A correction can annotate only the new name. Bind the old
                # one to the memory the proposal explicitly revises.
                change = descriptor_change(proposal.statement)
                if (change and change.naming and change.old in known
                        and any(n.name == change.new for n in proposal.naming)
                        and any(n.name == change.old for ref in proposal.revises
                                if ref.memory_id in heads
                                for n in given_naming(heads[ref.memory_id].naming))):
                    for name, other in ((change.old, change.new), (change.new, change.old)):
                        if name_norm(name) in wanted and name_norm(other) not in wanted:
                            alternatives.add(other)
                for entry in proposal.naming:
                    if entry.name_kind != FORMER:
                        continue
                    named = {row.name for row in proposal.naming
                             if row.anchor_index == entry.anchor_index}
                    names = {name for name in known | named | asked
                             if occurrences(name, proposal.statement)}
                    if entry.name in names and any(name_norm(n) in wanted for n in names):
                        alternatives.update(n for n in names if name_norm(n) not in wanted)
        return alternatives

    def _recorded_person(self, scope: ScopeV1, statements: Sequence[str]) -> frozenset[str]:
        """The one entity each request for a person as a whole names by a name the store
        records for it, when no current memory says so ("my colleague 林晓" once every current
        memory calls her 林夏). Its recorded ties must allow the asked one."""
        asked = [found for statement in statements
                 if (found := whole_referent(statement)) is not None]
        if not asked:
            return frozenset()
        records = self._person_records(scope)
        resolved: set[str] = set()
        for found in asked:
            who, alone = found[1], person_name_alone(found) is not None
            ties = set[str]() if alone else {tie for request in name_request(
                f"forget {who}'s name" if who.isascii() else f"忘掉{who}的名字")
                for tie in request.ties}
            bearers = {
                entity for entity, record in records.items() if not record.shared
                and any(_asks(who, name, alone=alone) for name in record.names)
                and (not ties or not record.ties or ties & record.ties)}
            resolved |= bearers if len(bearers) == 1 else set[str]()
        return frozenset(resolved)

    def _with_records(
        self, scope: ScopeV1, statements: Sequence[str], rows: Sequence[_Candidate],
        resolved: frozenset[str],
    ) -> tuple[list[_Candidate], frozenset[str], frozenset[str]]:
        """What the whole-person rule found (`_whole_of`), with what the store records besides:
        the person it could not resolve from the current memories (`_recorded_person`) and
        every past memory about them. The last set holds the people taken as a whole."""
        if not statements:
            return list(rows), resolved, frozenset()
        found = resolved or self._recorded_person(scope, statements)
        # A resolved one whose memories the rule left is a place or a thing of that name, unless
        # the store calls it a person.
        whole = found if rows or not resolved else frozenset(filter(self._person, found))
        if not whole:
            return list(rows), found, whole
        known = {row.memory_id for row in rows}
        more = self._person_rows(scope, self._person_records(scope), whole)
        return [*rows, *(row for row in more if row.memory_id not in known)], found, whole

    def _people_taken(self, bound: Set[str],
                      planned: Mapping[str, MemorySnapshotV2]) -> frozenset[str]:
        """The ones of ``bound`` (whom a plan's request named as a whole) it takes: a person,
        or whoever else a memory it ``planned`` to forget is about."""
        about = {entity for head in planned.values() for entity in _anchored(head)}
        return frozenset(entity for entity in bound if entity in about
                         or self._person(entity))

    def _still_whole(self, scope: ScopeV1, people: Set[str],
                     kept: Iterable[str]) -> frozenset[str]:
        """The ones of ``people`` a request takes as a whole when its votes ``kept`` these
        memories, as they are or reworded: a person always; a thing not when one of them is
        about it. "Forget Shorebird" takes the old name of a newsletter, and what it is called
        now stays."""
        about = {entity for head in self._heads(scope, sorted(kept)).values()
                 for entity in _anchored(head)}
        return frozenset(entity for entity in people
                         if entity not in about or self._person(entity))

    def _people_named(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                      entities: Set[str], spans: Sequence[QuoteSpanV1]) -> frozenset[str]:
        """The ones of ``entities`` whose name a plan takes: it withholds a recorded name's own
        bytes (``spans``) only of whom the request asked, never of another a target names ("my
        daughter's school" asks no name of hers)."""
        planned = {_key(span) for span in spans}
        return frozenset(entity for entity in entities if any(
            _key(span) in planned for span in self._person_spans(scope, records, {entity})))

    def _asked_records(self, scope: ScopeV1, whole: Set[str],
                       named: Set[str]) -> list[QuoteSpanV1]:
        """`_person_spans` of the people a plan takes as a whole or by their name."""
        people = whole | named
        return self._person_spans(scope, self._person_records(scope), people) if people else []

    def _person_rows(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                     entities: Set[str]) -> list[_Candidate]:
        """The memories about ``entities`` and nobody else, current and past: one that names
        another person is theirs too."""
        if not entities:
            return []
        mine = {name_norm(name) for entity in entities & records.keys()
                for name in records[entity].names}
        others = {name for entity, record in records.items() if entity not in entities
                  for name in record.names if name_norm(name) not in mine}
        rows = self._memories(scope, past=True)
        heads = self._heads(scope, [row.memory_id for row in rows])
        return [row for row in rows if (head := heads.get(row.memory_id)) is not None
                and (anchored := _anchored(head)) & entities and anchored <= entities
                and not any(occurrences(name, head.statement) for name in others)]

    def _person_names(self, records: Mapping[str, PersonRecord],
                      entities: Set[str]) -> frozenset[tuple[str, str]]:
        """The recorded names of ``entities`` that nobody else bears."""
        borne = {name_norm(name) for bearer, record in records.items()
                 if bearer not in entities for name in record.names}
        return frozenset((entity, name) for entity in entities & records.keys()
                         if not records[entity].shared for name in records[entity].names
                         if name_norm(name) not in borne)

    def _person_spans(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                      entities: Set[str]) -> list[QuoteSpanV1]:
        """The readable bytes of every recorded name of ``entities``: in what any version of a
        memory about them, or a fact pending on them, quotes, and wherever else the name rule
        finds it (`_name_token_spans`)."""
        names = self._person_names(records, entities)
        if not names:
            return []
        wanted = [(QuoteSpanV1(evidence_id=evidence_id, byte_start=start, byte_end=end), name)
                  for entity, name in sorted(names)
                  for evidence_id, start, end in sorted(records[entity].quotes)]
        # The plan reads the current memories' ties itself; only past ones are added here.
        memories = {memory_id for entity, _ in names for memory_id in records[entity].memories}
        rows = self._rows(scope, sorted(
            memories - {row.memory_id for row in self._memories(scope)}))
        return list({_key(span): span for span in (
            *self._shown_names(scope, wanted),
            *self._name_token_spans(scope, [row.memory_id for row in rows], names,
                                    self._sessions(scope, rows, "")))}.values())

    def _unrecorded_name(self, scope: ScopeV1, statement: str) -> str | None:
        """The name a request asks for by itself when no memory ever gave it to anyone: it is
        in the user's messages alone."""
        if nickname_request(statement):
            return None
        given = given_request(statement)
        found = whole_referent(statement)
        name = given.given if given is not None else person_name_alone(found)
        if name is None and found is None:
            # A whole request may supply a surname outside the closed grammar.
            # Require a standalone subject followed by a personal pronoun in
            # the same turn. Neither a bare token nor a prefix suffices.
            match = _WHOLE_ZH.fullmatch(_said_object(statement))
            if match and 2 <= len(who := match["who"]) <= 4 and _han(who) and not ties(who):
                told = self._told_sentences(scope, {}, frozenset(), who)
                for first, following in zip(told, told[1:], strict=False):
                    if (first.beside is not None or following.beside is not None
                            or first.span.evidence_id != following.span.evidence_id
                            or first.span.byte_end != following.span.byte_start):
                        continue
                    left, right = self._quote_texts([first.span, following.span])
                    if left.strip().startswith(who + "是") and who not in right:
                        # Only a subject pronoun can continue this name without
                        # writing it in the second clause.
                        name = who
                        break
        if name is None and (described := found or whole_referent(whole_words(statement, True))):
            # Keep the tie in the matched text. The last name by itself may
            # belong to another person in the very same message.
            who = described[1]
            if any(_named_alone(who[i:]) and (
                    forget_match.chain_ties(who[:i]) or any(
                        link.end() == i for link in forget_match._ZH_LINK.finditer(who, 0, i)))
                   for i in range(1, len(who)) if who[i - 1].isspace() or _han(who[i:])):
                name = who.casefold()
        if name is None or any(occurrences(name, row.statement) for row in self._memories(
                scope, past=True)) or any(
                _asks(name, other, alone=False) or _asks(other, name, alone=False)
                for record in self._person_records(scope).values() for other in record.names):
            return None
        return name

    def _unrecorded_spans(self, scope: ScopeV1, statement: str) -> list[QuoteSpanV1]:
        """The readable bytes of such a name (`_unrecorded_name`) in the scope's messages."""
        name = self._unrecorded_name(scope, statement)
        if name is None:
            # An explicit spelling targets the written form alone, never its bearer.
            form = spelling_target(statement)
            if form is None:
                return []
            parts = [(span, form) for _, span, text in self._said(scope)
                     if occurrences(form, text) and spelling_target(text) is None
                     and not is_request(text, complete=True)]
            return self._unquoted_names(scope, parts)
        return self._shown_names(scope, [(span, name) for _, span, _ in self._said(scope)])

    def _said(self, scope: ScopeV1) -> Iterator[tuple[tuple[str, ...], QuoteSpanV1, str]]:
        """Sentences in message order, with their Add and speaker for local references."""
        writer = self._writer
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            parts = sorted(((str(part["session_id"]), str(part["request_id"])),
                            int(part["ordinal"]), int(part["byte_start"]),
                            str(part["object_id"]), str(part["role"]),
                            str(part["speaker_entity"]), str(part["text"]))
                           for part in _evidence_pages(txn, EvidenceRows(
                               scope_kind=scope.scope_kind, scope_id=scope.scope_id)))
        for turn, _, base, evidence_id, role, speaker, text in parts:
            for start, end in request_sentences(text):
                yield ((*turn, role, speaker), _part(evidence_id, base, text, start, end),
                       text[start:end])

    def _naming_source(self, scope: ScopeV1, rows: Iterable[_Candidate],
                       statements: Sequence[str]) -> list[QuoteSpanV1]:
        """Find an asked name just outside the quote of a naming fact with no bearer.

        The quote must identify the requested tie in the very clause giving the
        name. Searching the entire message could take a namesake's words too.
        """
        wanted = [(quote, name, ties(description)) for row in rows
                  if (pair := forget_match.tied_name(row.statement)) is not None
                  for description, name in [pair]
                  if any(ties(words) == ties(description) for words in statements)
                  for quote in row.quotes]
        if not wanted:
            return []
        parts: list[tuple[QuoteSpanV1, str]] = []
        for _, span, text in self._said(scope):
            for quote, name, roles in wanted:
                if quote.evidence_id != span.evidence_id:
                    continue
                for start, end in _clauses(text):
                    clause = _part(span.evidence_id, span.byte_start, text, start, end)
                    if (clause.byte_start <= quote.byte_start < quote.byte_end <= clause.byte_end
                            and roles and roles == ties(text[start:end])
                            and len(occurrences(name, text[start:end])) == 1):
                        parts.append((clause, name))
        return self._unquoted_names(scope, parts)

    def _unquoted_names(self, scope: ScopeV1,
                        parts: Sequence[tuple[QuoteSpanV1, str]]) -> list[QuoteSpanV1]:
        """Only extra occurrences outside every memory's support.

        A spelling in a kept quote needs a rewording plan. Removing its bytes
        alone can make the entire fact unreadable.
        """
        shown = self._shown_names(scope, parts)
        if not shown:
            return []
        support = [quote for _, head in self._stored(scope) for quote in head.quote_spans]
        return [span for span in shown if not _overlaps(span, support)]

    def _sentences_at(self, scope: ScopeV1, quotes: Iterable[tuple[str, int, int]]) -> list[str]:
        """The sentences the ``quotes`` lie in."""
        wanted = list(quotes)
        return [text for _, span, text in self._said(scope) if any(
            span.evidence_id == evidence_id and span.byte_start < end and start < span.byte_end
            for evidence_id, start, end in wanted)]

    def _told_sentences(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                        whole: Set[str], raw: str | None = None) -> list[ToldSentence]:
        """The sentences that name one of ``whole`` the store calls a person, by any name it
        records of them, or the one asked by a name in the messages alone (``raw``), but the
        user's requests to forget. Read before a forget runs, as their names go with it."""
        people = {entity for entity in whole if self._person(entity)}
        mine = {name for _, name in self._person_names(records, people)} | (
            set[str]() if raw is None else {raw})
        if not mine:
            return []
        if raw and not records:
            records = self._person_records(scope)
        others = {name for entity, record in records.items() if entity not in people
                  and (self._person(entity) or not self._kind(entity)) for name in record.names}
        words = _vocabulary(row.statement for row in self._memories(scope))
        quotes = [(memory_id, quote) for memory_id, head in self._stored(scope)
                  for quote in head.quote_spans]
        found: list[ToldSentence] = []
        # Per gender, True means the nearest possible subject is ours,
        # False means someone else, and None leaves a shared subject open.
        pronouns = judge_structure._SUBJECT_PRONOUNS
        prior: dict[str, bool | None] = {}
        previous = None
        for turn, sentence, said in self._said(scope):
            if previous != turn:
                prior.clear()
                previous = turn
            if is_request(said, complete=True):
                prior.clear()
                continue
            for start, end in _clauses(said):
                text = said[start:end]
                span = _part(sentence.evidence_id, sentence.byte_start, said, start, end)
                hits = [(low, high) for name in mine for low, high in occurrences(name, text)
                        if not _han(name) or _whole(name, text, low, high, words)]
                # A direct command before a replacement tells no further fact
                # about the named person once the name itself is withheld.
                if hits and turn[2] == "user" and len(hits) == 1 and (
                        command_objects(text) == (text[slice(*hits[0])],)):
                    prior.clear()
                    continue
                beside = _beside(text, hits, mine, others)
                if start and beside and _member_lists(text):
                    beside = False  # The lead before the list may still describe them.
                tokens = token_seq(text)
                start_word = judge_structure._lead(tokens)
                gender = pronouns.get(tokens[start_word]) if start_word < len(tokens) else None
                if _CLAUSE_OPENER.match(text.lstrip()):
                    gender = "f" if tokens[0] == "她" else "m" if tokens[0] == "他" else None
                if gender and not hits:
                    if prior.get(gender, False) is False:
                        continue
                    if prior[gender] is None:
                        beside = False
                else:
                    roles = ties(text)
                    if hits or beside is not None or roles:
                        kinds = {person[0] for t in roles
                                 if (person := judge_structure._PEOPLE.get(t))}
                        for key in pronouns.values():
                            if not kinds or key in kinds or "u" in kinds:
                                prior[key] = None if hits and beside is not None else bool(hits)
                    if not hits:
                        continue
                quoted = tuple((mid, max(q.byte_start, span.byte_start),
                                min(q.byte_end, span.byte_end)) for mid, q in quotes
                               if q.evidence_id == span.evidence_id
                               and q.byte_start < span.byte_end and span.byte_start < q.byte_end)
                found.append(ToldSentence(span, quoted, beside))
        return found

    def _stored(self, scope: ScopeV1) -> list[tuple[str, MemorySnapshotV2]]:
        """The scope's memories that no forget erased, each at its current version."""
        writer = self._writer
        with writer.write_scope():
            return list(self._versions(TxnRows(
                writer, scope.scope_kind, scope.scope_id, 0, self._clock(), ""), scope, heads=True))

    def _person(self, entity: str) -> bool:
        return (self._kind(entity) or "").strip().casefold() == "person"

    def _told_rest(self, told: Sequence[ToldSentence],
                   gone: Set[str]) -> tuple[list[QuoteSpanV1], list[str]]:
        """What a forget of the people ``told`` names withholds of those sentences besides the
        names: every readable part that no stored memory but the ones ``gone`` quotes. One that
        names somebody else and that no memory quotes loses the names alone, so the other stays;
        its message is returned when what is left may still tell of the forgotten one."""
        rest: list[QuoteSpanV1] = []
        unsure: list[str] = []
        for sentence in told:
            span = sentence.span
            kept = sorted((low, high) for memory_id, low, high in sentence.quoted
                          if memory_id not in gone)
            if sentence.beside is not None and (not kept or sentence.beside):
                # One word alone between withheld ones ("'s", "的") tells nothing of anybody.
                if not sentence.beside and self._tells(span, words=2):
                    unsure.append(span.evidence_id)
                continue
            at = span.byte_start
            for low, high in [*kept, (span.byte_end, span.byte_end)]:
                if at < low and self._tells(part := span.model_copy(
                        update={"byte_start": at, "byte_end": low})):
                    rest.append(part)
                at = max(at, high)
        return rest, list(dict.fromkeys(unsure))

    def _tells(self, span: QuoteSpanV1, words: int = 1) -> bool:
        """Whether a readable piece of a range still shows this many words."""
        return any(len(token_seq(piece)) >= words for piece in self._quote_pieces([span]))

    def _told_left(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                   people: Set[str], told: Sequence[ToldSentence]) -> list[str]:
        """The messages a forget that ran left with words that tell, or may tell, of someone it
        took (`_told_rest`), and those that write a name only possibly theirs
        (``PersonRecord.possible``)."""
        stored = {memory_id for memory_id, _ in self._stored(scope)} if told else set[str]()
        rest, unsure = self._told_rest(told, {
            memory_id for sentence in told for memory_id, _, _ in sentence.quoted} - stored)
        possible = {message for entity in people & records.keys()
                    for message in records[entity].possible}
        return sorted({*(span.evidence_id for span in rest), *unsure, *possible})

    def _shown_names(self, scope: ScopeV1,
                     wanted: Sequence[tuple[QuoteSpanV1, str]]) -> list[QuoteSpanV1]:
        """Where quotes still show a name, the name's bytes alone: never a piece of a longer
        Han word ("芝麻汤圆" for a cat named 芝麻, `_whole`)."""
        writer = self._writer
        words = _vocabulary(row.statement for row in self._memories(scope))
        found: dict[tuple[str, int, int], QuoteSpanV1] = {}
        with writer.write_scope():
            for quote, name in wanted:
                part = _active_original(writer, quote.evidence_id)
                if part is None:
                    continue
                text = part["text"]
                held = [(span["byte_start"], span["byte_end"]) for span in part["withheld_spans"]]
                for start, end in occurrences(name, text):
                    low = part["byte_start"] + len(text[:start].encode("utf-8"))
                    high = part["byte_start"] + len(text[:end].encode("utf-8"))
                    if (quote.byte_start <= low and high <= quote.byte_end
                            and not any(first < high and low < last for first, last in held)
                            and (not _han(name) or _whole(name, text, start, end, words))):
                        span = quote.model_copy(update={"byte_start": low, "byte_end": high})
                        found[_key(span)] = span
        return list(found.values())

    def _person_left(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                     whole: Set[str], named: Set[str]) -> list[LeftV1]:
        """Where a forget left readable what the store recorded (``records``, read before it
        ran) of the people it took: a memory about one of ``whole`` and nobody else, or a name
        of one of ``whole`` or ``named`` in a message their memories quoted or in a memory
        about them."""
        people = whole | named
        return [*(LeftV1(memory_id=memory_id) for memory_id in dict.fromkeys((
            *(row.memory_id for row in self._person_rows(scope, records, whole)),
            *self._naming_people(scope, records, people)))),
            *map(left_span, self._person_spans(scope, records, people))]

    def _naming_people(self, scope: ScopeV1, records: Mapping[str, PersonRecord],
                       people: Set[str]) -> list[str]:
        """The readable memories about one of ``people`` that state a recorded name of them."""
        names = self._person_names(records, people)
        heads = self._heads(scope, [row.memory_id for row in self._memories(
            scope, past=True)]) if names else {}
        return [memory_id for memory_id, head in heads.items() if any(
            entity in _anchored(head) and occurrences(name, head.statement)
            for entity, name in names)]


def spelling_target(statement: str) -> str | None:
    """A single spelling asked for, in either the request or its parsed object."""
    words = forget_match._ASKING.sub("", statement.strip()).rstrip(".!?")
    prefix, _, form = words.partition("spelling ")
    return form if prefix.strip().casefold() == "the" and _named_alone(form) else None


def person_name_alone(found: tuple[str, str] | None) -> str | None:
    """The name of a request for a whole person by the name alone (`whole_referent`)."""
    return found[1] if found is not None and found[0] == "name" else None


def _asks(who: str, name: str, *, alone: bool) -> bool:
    """Whether the asked words ``who`` are a recorded name (``alone``) or end with it after the
    tie they name its bearer by ("my friend Cristina", "我同事林晓")."""
    if alone:
        return name_norm(who) == name_norm(name)
    if len(token_seq(name)) == 1 and own_token(name):
        return False  # One Han character is a part of many words.
    found = occurrences(name, who)
    return bool(found) and found[-1][1] == len(who)


def _anchored(head: MemorySnapshotV2) -> set[str]:
    """Everyone but the user a memory is about or names."""
    return {head.entity_id, *head.about_entity_ids,
            *(entry.entity_id for entry in given_naming(head.naming))} - {USER}


def _key(span: QuoteSpanV1) -> tuple[str, int, int]:
    return span.evidence_id, span.byte_start, span.byte_end


def _part(evidence_id: str, base: int, text: str, start: int, end: int) -> QuoteSpanV1:
    return QuoteSpanV1(evidence_id=evidence_id, byte_start=base + len(text[:start].encode()),
                       byte_end=base + len(text[:end].encode()))


def _clauses(text: str) -> Iterator[tuple[int, int]]:
    """Keep enumerations intact when splitting independent clauses."""
    lists = _member_lists(text)
    start = 0
    for mark in _CLAUSE_START.finditer(text):
        if mark.end() < len(text) and not any(
                group[0].start <= mark.start() < group[-1].end for group in lists):
            yield start, mark.end()
            start = mark.end()
    yield start, len(text)


def _beside(text: str, hits: Sequence[tuple[int, int]], mine: Set[str],
            others: Set[str]) -> bool | None:
    """How a sentence naming the forgotten one at ``hits`` names somebody else
    (``ToldSentence.beside``): one of ``others``, or a member of a list with them."""
    rest = text
    for start, end in hits:
        rest = rest[:start] + " " * (end - start) + rest[end:]
    folded = {name_norm(name) for name in mine}
    lists = [members for members in _member_lists(text)
             if 0 < sum(name_norm(member.name) in folded for member in members) < len(members)]
    for members in lists:
        first, last = members[0].start, members[-1].end
        if all(first <= start and end <= last for start, end in hits):
            around = (text[:first].lstrip(), text[last:].rstrip(" .!?;"))
            return all(map(one_clause, around))
    # A shared subject can include an unrecorded person. Read the original
    # spelling on both sides of the join, even when neither has an entity.
    if hits and any(_han(text[start:end]) for start, end in hits):
        for start, end in hits:
            if any(text[at:at + 1] == "、" or CONJUNCTS.match(text, at)
                   for at in (end, start - 1) if at >= 0):
                return True
    if lists or any(occurrences(name, rest) for name in others) or _names(rest, frozenset()):
        return False
    # A second name can follow the verb, even without a stored entity.
    if any(_han(rest[at:at + 2]) and _named_alone(rest[at:at + 2])
           for at in range(len(rest) - 1) if hits or not at):
        return False
    return None


# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import (
    _CLAUSE_OPENER,
    _Candidate,
    _evidence_pages,
    _han,
    _head_naming,
    _overlaps,
    _vocabulary,
    _whole,
    one_clause,
)

# isort: split
from quotemem.service.forget_identity import told_alike
