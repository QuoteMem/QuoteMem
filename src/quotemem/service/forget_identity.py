"""Forget by statement: the names an Add held apart and the links it minted."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence, Set
from dataclasses import replace
from typing import Any, Final

from quotemem.core.entities import (
    DESCRIPTIVE,
    USER,
    MemorySnapshotV2,
    QuoteSpanV1,
)
from quotemem.core.forget_match import opposite
from quotemem.core.forget_pick import MAX_FORGET_CANDIDATES, ForgetPickV1, named_by_one
from quotemem.core.forgotten_names import NEUTRAL, occurrences
from quotemem.core.query import ScopeV1
from quotemem.core.recall_agent import content_terms
from quotemem.core.statement import canonical_statement, token_contained, token_seq
from quotemem.core.written_names import (
    COMMON_WORDS,
    fold,
    latin_words,
    name_words,
    near_either,
    writes_near,
    written_name,
)
from quotemem.identity.index import confirmed_name_occurrences
from quotemem.identity.records import COMPLETE, IdentityFieldsV1, NameIdentityV1
from quotemem.service.forget_base import StatementForgetBase
from quotemem.store.entity_ops import TxnRows
from quotemem.store.indexed import EntityNameRows
from quotemem.store.memory_commit import readability
from quotemem.store.withheld_bytes import original_row


class StatementIdentity(StatementForgetBase):
    """What a forget reads of scoped identity records."""

    def _owned_names(
        self, scope: ScopeV1, heads: Mapping[str, MemorySnapshotV2],
        revisions: Mapping[str, str],
    ) -> dict[str, tuple[tuple[str, str, QuoteSpanV1], ...]]:
        """Read confirmed names from still-readable support groups of these heads."""
        writer = self._writer
        result: dict[str, tuple[tuple[str, str, QuoteSpanV1], ...]] = {}
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            for memory_id, head in heads.items():
                if head.erased or head.sensitivity_classes or head.structure is None:
                    continue
                current = txn.get("item", memory_id)
                if current is None or current["current_revision_id"] != revisions.get(memory_id):
                    continue
                spans = tuple(head.quote_spans[index] for group in head.support_groups
                              if read.p_group(head.quote_spans, group) for index in group)

                def quote(hit: QuoteSpanV1, *,
                          sources: Sequence[QuoteSpanV1] = spans) -> str | None:
                    if hit.byte_start >= hit.byte_end or not any(
                        span.evidence_id == hit.evidence_id and span.byte_start <= hit.byte_start
                        and hit.byte_end <= span.byte_end for span in sources
                    ):
                        return None
                    row = original_row(writer, txn.get("evidence", hit.evidence_id))
                    if row is None:
                        return None
                    raw = row["text"].encode("utf-8")
                    start = hit.byte_start - row["byte_start"]
                    end = hit.byte_end - row["byte_start"]
                    if not 0 <= start < end <= len(raw):
                        return None
                    try:
                        return raw[start:end].decode("utf-8")
                    except UnicodeDecodeError:
                        return None

                found = confirmed_name_occurrences(head, quote=quote)
                if found:
                    result[memory_id] = found
        return result

    def _with_whose_name(
        self, scope: ScopeV1, words: str, pick: ForgetPickV1, rows: Sequence[_Candidate],
    ) -> tuple[ForgetPickV1, frozenset[str]]:
        """A pick for a request for a name, with the rows that tell of whom or what it points
        at where no reading named any, and their memories.

        "Forget the name of my colleague" says neither the name nor what is told of them, so
        the readers of a page call "I share a studio with my colleague Elio" unrelated. Such a
        row shares a word of the request outside the name itself and doesn't deny it ("my
        friend Bo is not my colleague"). It only comes to the votes, in a chat and a prepare.
        """
        if named_by_one(pick):
            return pick, frozenset()
        asked = content_terms(words)
        heads = self._heads(scope, [row.memory_id for row in rows])
        found: list[int] = []
        with self._writer.write_scope():
            txn = TxnRows(self._writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            for index, row in enumerate(rows):
                head = heads.get(row.memory_id)
                bearers = set[str]() if head is None else {
                    head.entity_id, *head.about_entity_ids} - {USER}
                names = [name["name"] for bearer in sorted(bearers)
                         for name in txn.names_of(bearer) if name["name_kind"] != DESCRIPTIVE
                         and token_contained(name["name"], row.statement)]
                if names and asked & (content_terms(row.statement) - content_terms(
                        " ".join(names))) and not opposite(words, row.statement):
                    found.append(index)
        return replace(pick, also=tuple(found)), frozenset(rows[i].memory_id for i in found)

    def _former_names(
        self, scope: ScopeV1, entity_ids: Collection[str],
    ) -> tuple[tuple[str, str], ...]:
        """Read the old names of accepted renames whose evidence still supports them."""
        writer = self._writer
        found: set[tuple[str, str]] = set()
        with writer.write_scope():
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock(), "")
            read = readability(txn)
            query = EntityNameRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                                   after_commit_seq=0)
            for row in txn.pages(query):
                entity_id = row["entity_id"]
                data = row.get("identity")
                if (entity_id == USER or entity_id not in entity_ids or not data
                        or not data["former"]):
                    continue
                item = txn.get("item", row["naming_memory_id"])
                if item is None or (item["scope_kind"], item["scope_id"]) != (
                    scope.scope_kind, scope.scope_id
                ) or item["current_revision_id"] != row["naming_revision_id"]:
                    continue
                record = NameIdentityV1.model_validate(data)
                for ref in record.former:
                    revision = txn.get("revision", ref.naming_revision_id)
                    if revision is None:
                        continue
                    snapshot = MemorySnapshotV2.model_validate(revision["snapshot"])
                    if ref.annotation_index >= len(snapshot.naming) or not read.p_ver(snapshot):
                        continue
                    annotation = snapshot.naming[ref.annotation_index]
                    if annotation.entity_id == entity_id:
                        found.add((entity_id, annotation.name))
        return tuple(sorted(found))

    def _held_due(self, scope: ScopeV1, statements: Sequence[str], resolved: Set[str], *,
                  recorded: Set[str] | None = None,
                  ) -> tuple[frozenset[str], list[_Candidate]]:
        """Return directly addressed bearers and confirmed joins with their current facts.

        A written spelling can identify its own bearer only when unique. Confirmation
        keeps the prepared IDs and follows confirmed links. Neither an uncertain
        link nor a spelling shared by two bearers authorizes a deletion."""
        heads = self._current_heads(scope)
        anchored = {entity for snapshot in heads.values()
                    for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER}
        held = self._held_apart(scope, anchored)
        if recorded is not None:
            due = set(recorded)
        else:
            words = _asked_words(statements)
            # A written spelling identifies its own bearer only while unique. A separate
            # person with the same name, or two held bearers, requires disambiguation.
            bearers: dict[str, set[str]] = {}
            for entity, given in _readable_names(heads).items():
                for name in given:
                    bearers.setdefault(fold(name), set()).add(entity)
            for entity, (_, written) in held.items():
                if written is not None:
                    bearers.setdefault(fold(written), set()).add(entity)
            due = {entity for entity, (_, written) in held.items()
                   if written is not None and fold(written) in words
                   and bearers[fold(written)] == {entity}}
        due |= self._apart_from(held, set(resolved) | due)
        if not due:
            return frozenset(), []
        return frozenset(due), self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items()
            if {snapshot.entity_id, *snapshot.about_entity_ids} & due))

    def _held_offered(self, scope: ScopeV1, statements: Sequence[str], due: Set[str],
                      known: Collection[str]) -> list[_Candidate]:
        """Additional candidates from confirmed identities only.

        A possible match is never a reason to send another person's facts to the pick."""
        words = _asked_words(statements)
        if not words:
            return []
        heads = self._current_heads(scope)
        anchored = {entity for snapshot in heads.values()
                    for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER}
        held = self._held_apart(scope, anchored)
        if not held:
            return []
        names_of = _readable_names(heads)

        def names(word: str) -> bool:
            return any(word == asked or near_either(word, asked) for asked in words)

        offered = {entity for entity, (sources, written) in held.items() if entity not in due
                   and sources and ((written is not None and names(fold(written))) or any(
                       names(fold(part)) for other in sources
                       for name in names_of.get(other, ()) for part in latin_words(name)))}
        known = set(known)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items() if memory_id not in known
            and {snapshot.entity_id, *snapshot.about_entity_ids} & offered
        )[:MAX_FORGET_CANDIDATES])

    def _held_spellings(self, scope: ScopeV1, names: Set[tuple[str, str]],
                        ) -> frozenset[tuple[str, str]]:
        """Return other spellings of the names a request takes.

        Only a confirmed join can contribute another entity's spelling. Also include
        unclaimed words in a sentence already tied to the requested bearer, such as
        a quoted spelling of a fact bound to that person."""
        entities = {entity for entity, _ in names} - {USER}
        if not entities:
            return frozenset()
        heads = self._current_heads(scope)
        held = self._held_apart(scope, {
            entity for snapshot in heads.values()
            for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER})
        forgotten = [name for entity, name in names if entity in entities]
        found = {(entity, written) for entity in self._apart_from(held, entities)
                 if (written := held[entity][1]) is not None and writes_near(written, forgotten)}
        known = {fold(word) for readable in _readable_names(heads).values()
                 for name in readable for word in latin_words(name)}
        for memory_id, snapshot in heads.items():
            bearers = {snapshot.entity_id, *snapshot.about_entity_ids} & entities
            asked = {fold(word) for entity, name in names if entity in bearers
                     for word in latin_words(name)}
            if not asked:
                continue
            # The sentences its quotes lie in: a quote may leave the spelling out ("lent me his
            # drill" of "Mjke lent me his drill.").
            said = self._quote_texts([
                QuoteSpanV1(evidence_id=evidence_id, byte_start=start, byte_end=end)
                for evidence_id, start, end in sorted(self._sentence_scope(
                    scope, self._rows(scope, [memory_id])))])
            found |= {(entity, word) for text in said
                      for word in name_words(text) if fold(word) not in known
                      and any(near_either(fold(word), other) for other in asked)
                      for entity in bearers}
        return frozenset(found)

    def _spelled(self, scope: ScopeV1, names: Set[tuple[str, str]],
                 ) -> frozenset[tuple[str, str]]:
        """The pairs of ``names`` that are other spellings of the others (`_held_spellings`).
        Such a spelling is withheld where its entity's own memories quote it, and a memory
        holds it only by anchoring that entity: elsewhere the same word may be another's name
        ("Bela" of the cousin Bela, or of "I had lunch with Bela today." told of the user
        alone)."""
        return frozenset(names) & self._held_spellings(scope, names)

    def _recorded_link(self, row: Mapping[str, Any]) -> _Link | None:
        """The bearer’s own spelling and any confirmed target.

        A direct request for this spelling can reach its own bearer. An empty target
        set can never authorize a cascade, an additional offer or a rewording.
        """
        if row.get("identity") is None:
            return None
        record = IdentityFieldsV1.model_validate(row["identity"])
        held = record.confirmed_links() - {USER}
        if record.state != COMPLETE or (not held and record.held_reason is None):
            return None
        written = None
        for span in record.as_written:
            (text,) = self._quote_texts([QuoteSpanV1(
                evidence_id=span.evidence_id, byte_start=span.byte_start,
                byte_end=span.byte_end)])
            if text and (written := written_name(text)) is not None:
                break
        return (held, written) if held or written else None

# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import _Candidate, _Link, _readable_names


def said_neutrally(statement: str, spellings: Sequence[str]) -> str | None:
    """``statement`` with every occurrence of the ``spellings`` (`forgotten_names.occurrences`)
    said as "someone" (``forgotten_names.NEUTRAL``): the spelling an Add held someone apart
    under, whom no tie of the forgotten name's bearer may stand for ("Someone lent the user his
    drill." of "Mjke lent the user his drill."). None when it would show none of them no more
    or is no statement."""
    text = statement
    for spelling in spellings:
        for start, end in reversed(occurrences(spelling, text)):
            text = text[:start] + NEUTRAL + text[end:]
    text = text[:1].upper() + text[1:]
    try:
        said = canonical_statement(text)
    except ValueError:
        return None
    return None if said == statement or any(occurrences(spelling, said)
                                             for spelling in spellings) else said

def told_alike(written: str, said: Iterable[str], names: Iterable[str],
               stored: Iterable[str]) -> bool:
    """Whether a near spelling is the stored person's own: a sentence of ``said`` tells of
    ``written`` what one of ``stored`` tells of one of their ``names``, word for word ("Mjke
    lent me his drill." beside "My friend Mike lent me his drill."). A near spelling alone, or
    one possible bearer, settles nothing: "My neighbour's kitten Maxx threw up." is no fact of
    the cat Max, and a forget of Max leaves it."""
    told = {f" {' '.join(words)} " for text in stored
            if (words := _told_of(text, names)) is not None}
    return any((words := _told_of(text, [written])) is not None
               and content_terms(" ".join(words))
               and any(f" {' '.join(words)} " in other for other in told) for text in said)


def _told_of(text: str, names: Iterable[str]) -> list[str] | None:
    """The words of a text that shows one of ``names``, without them; None for any other."""
    words, shown = token_seq(text), False
    for name in sorted({tuple(token_seq(name)) for name in names}, key=len, reverse=True):
        at = 0
        while name and at + len(name) <= len(words):
            if tuple(words[at:at + len(name)]) == name:
                del words[at:at + len(name)]
                shown = True
            else:
                at += 1
    return words if shown else None


_LATIN_RUN: Final = re.compile(r"[A-Za-zß-ɏ]+")
"""A run of Latin letters, also inside Han text ("把Jhon忘掉")."""


def _asked_words(statements: Sequence[str]) -> frozenset[str]:
    """The Latin words a request writes, in any case and also inside Han text, folded, but the
    common words (``written_names.COMMON_WORDS``): "jhon" of "Forget Jhon from your memory."
    and of "把Jhon忘掉"."""
    return frozenset(fold(word) for statement in statements
                     for word in _LATIN_RUN.findall(statement)) - COMMON_WORDS
