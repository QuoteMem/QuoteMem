"""Forget by statement: the names an Add held apart and the links it minted."""

# ruff: noqa: E402
# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence, Set
from typing import Any, Final

from quotemem.core.entities import (
    USER,
    QuoteSpanV1,
)
from quotemem.core.forget_pick import MAX_FORGET_CANDIDATES
from quotemem.core.query import ScopeV1
from quotemem.core.written_names import (
    COMMON_WORDS,
    fold,
    latin_words,
    near_either,
    written_name,
)
from quotemem.identity.records import COMPLETE, IdentityFieldsV1
from quotemem.service.forget_base import StatementForgetBase
from quotemem.store.entity_ops import TxnRows


class StatementIdentity(StatementForgetBase):
    """What a forget reads of the names an Add held apart."""

    def _held_due(self, scope: ScopeV1, statements: Sequence[str], resolved: Set[str], *,
                  recorded: Set[str] | None = None,
                  ) -> tuple[frozenset[str], list[_Candidate]]:
        """The entities an ``agent`` Add minted to hold facts apart that a request takes by the
        link it recorded, with their current memories (``agent`` mode; no word list).

        They are those whose stored name (`_held_apart`) is, folded, a Latin word the request
        writes in any case (`_asked_words`: "Forget Jhon from your memory.", "forget jhon",
        "把Jhon忘掉"), whoever else bears that word, and those held apart from one of them or from
        an entity the whole-person rule resolves the request to (``resolved``, `_whole_of`:
        "everything about John", "everything about my brother"), transitively. Every current
        memory anchoring one of them goes, whoever else it anchors. A confirmation passes the
        ids its prepare recorded (``recorded``): they are kept, joined by what is held apart from
        them since, never read again from the request. Nothing a memory says is read."""
        heads = self._current_heads(scope)
        anchored = {entity for snapshot in heads.values()
                    for entity in (snapshot.entity_id, *snapshot.about_entity_ids)} - {USER}
        held = self._held_apart(scope, anchored)
        if recorded is not None:
            due = set(recorded)
        else:
            words = _asked_words(statements)
            due = {entity for entity, (_sources, written) in held.items()
                   if written is not None and fold(written) in words}
        due |= self._apart_from(held, set(resolved) | due)
        if not due:
            return frozenset(), []
        return frozenset(due), self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items()
            if {snapshot.entity_id, *snapshot.about_entity_ids} & due))

    def _held_offered(self, scope: ScopeV1, statements: Sequence[str], due: Set[str],
                      known: Collection[str]) -> list[_Candidate]:
        """The memories an ``agent`` Add held apart from someone a request names, which the
        forget's pick reads beside its own candidates (``agent`` mode).

        A held-apart entity the request does not take by its link (``due``, `_held_due`) is
        offered when a Latin word the request writes (`_asked_words`) is, or spells a letter or
        two off (``written_names.near_either``), the name it was stored under or a word of a
        readable name of an entity it was held apart from ("Forget that John is a chef.",
        "forget max"). Its current memories not among ``known`` go, at most
        ``MAX_FORGET_CANDIDATES``, by memory id; the pick decides each as it decides any
        memory."""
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
                   and ((written is not None and names(fold(written))) or any(
                       names(fold(part)) for other in sources
                       for name in names_of.get(other, ()) for part in latin_words(name)))}
        known = set(known)
        return self._rows(scope, sorted(
            memory_id for memory_id, snapshot in heads.items() if memory_id not in known
            and {snapshot.entity_id, *snapshot.about_entity_ids} & offered
        )[:MAX_FORGET_CANDIDATES])

    def _minted_link(self, txn: TxnRows, candidate: Mapping[str, Any], key: str,
                     ) -> _Link | None:
        """The link the identity record of the entity minted under ``key`` holds: the stored
        entities its Add held a fact apart from and the name it was stored under, or None when
        the candidate's position names no such entity or it held nothing apart
        (`_recorded_link`). Nothing is recomputed from the Add's proposal."""
        del txn
        recorded = self._recorded_link(candidate, key)
        if recorded is None or not recorded[0]:
            return None
        return recorded[0], recorded[1]

    def _recorded_link(self, candidate: Mapping[str, Any], key: str,
                       ) -> tuple[frozenset[str], str | None, str] | None:
        """What the identity record of the entity minted under ``key`` says it was held apart
        from, with the name its first written span reads as and the entity, or None when the
        candidate's position names no such entity or it has no complete record."""
        writer = self._writer
        found: list[object] = [candidate.get("entity_id")]
        if candidate.get("revision_id"):
            revision = writer.get_row("revision", candidate["revision_id"])
            if revision is not None:
                found += list(revision["snapshot"].get("about_entity_ids", ()))
        for entity in found:
            if not isinstance(entity, str):
                continue
            row = writer.get_row("entity", entity)
            if row is None or row["mint_key"] != key or row.get("identity") is None:
                continue
            record = IdentityFieldsV1.model_validate(row["identity"])
            if record.state != COMPLETE:
                return None
            written = None
            for span in record.as_written:
                (text,) = self._quote_texts([QuoteSpanV1(
                    evidence_id=span.evidence_id, byte_start=span.byte_start,
                    byte_end=span.byte_end)])
                if text and (written := written_name(text)) is not None:
                    break
            return frozenset(record.held_apart_from) - {USER}, written, entity
        return None

# The module's own helpers, imported after the class: the module imports this one
# just before it defines its class (an import cycle that runs in either order).
from quotemem.service.forget_statement import _Candidate, _Link, _readable_names

_LATIN_RUN: Final = re.compile(r"[A-Za-zß-ɏ]+")
"""A run of Latin letters, also inside Han text ("把Jhon忘掉")."""


def _asked_words(statements: Sequence[str]) -> frozenset[str]:
    """The Latin words a request writes, in any case and also inside Han text, folded, but the
    common words (``written_names.COMMON_WORDS``): "jhon" of "Forget Jhon from your memory."
    and of "把Jhon忘掉"."""
    return frozenset(fold(word) for statement in statements
                     for word in _LATIN_RUN.findall(statement)) - COMMON_WORDS
