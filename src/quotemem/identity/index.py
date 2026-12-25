"""Read a scope's identity records and its revisions' confirmed name occurrences."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final

from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1, given_naming
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.statement import is_name, name_norm
from quotemem.identity.records import (
    COMPLETE,
    UNKNOWN,
    IdentityFieldsV1,
    IdentityState,
)
from quotemem.structure.read import StructureAbsent, confirmed, resolve_hits, structure_of
from quotemem.structure.records import ADMITTED_BASIS, NAMED_BASIS

_ERASED: Final = "erased"


def _record(value: object, model: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, model):
        return value
    return model.model_validate(value)


class IdentityIndex:
    """The identity records of one scope, by entity."""

    def __init__(self, entities: Iterable[Mapping[str, Any]]) -> None:
        """Index the scope's entity rows."""
        self._records: dict[str, IdentityFieldsV1 | None] = {}
        self._minted: set[str] = set()
        self._erased: set[str] = set()
        for row in entities:
            entity = str(row["object_id"])
            self._records[entity] = _record(row.get("identity"), IdentityFieldsV1)
            if row.get("mint_key") is not None:
                self._minted.add(entity)
            if row.get("state") == _ERASED:
                self._erased.add(entity)

    def entity(self, entity_id: str) -> IdentityFieldsV1 | None:
        """The record on an entity's row; None for an unknown entity or a row without one."""
        return self._records.get(entity_id)

    def state(self, entity_id: str) -> IdentityState:
        """How much of an entity's identity is recorded.

        An entity no Add minted under a ``mint_key`` (the user, a participant, an SDK or a
        declared entity bound by the extraction) has nothing to hold apart, so a row without a
        record is ``complete``; a minted entity without one is ``unknown``.
        """
        record = self._records.get(entity_id)
        if record is not None:
            return record.state
        return UNKNOWN if entity_id in self._minted else COMPLETE

    def unknown(self) -> frozenset[str]:
        """The active entities whose identity is not recorded (`state` ``unknown``)."""
        return frozenset(entity for entity in self._records
                         if entity not in self._erased and self.state(entity) == UNKNOWN)

    def undecided(self, anchored: Iterable[str]) -> frozenset[str]:
        """The minted entities among ``anchored`` (those a current memory still anchors) whose
        held-apart record is not complete: ``partial`` (its commit could not build it) or
        ``unknown`` (no record). A forget that leaves one readable cannot
        tell whether it held a fact apart from what it took, so it answers ``incomplete``."""
        return frozenset(entity for entity in anchored
                         if entity in self._minted and entity not in self._erased
                         and self.state(entity) != COMPLETE)


def confirmed_name_occurrences(
    snapshot: MemorySnapshotV2,
    *,
    quote: Callable[[QuoteSpanV1], str | None],
) -> tuple[tuple[str, str, QuoteSpanV1], ...]:
    """Return confirmed bearer IDs, source spellings and their exact Evidence spans.

    The caller's quote reader checks live scope and support-group readability.
    The source words of a mention confirmed by name must match the located statement words
    or a naming annotation for the bearer.
    """
    structure = structure_of(snapshot)
    if isinstance(structure, StructureAbsent):
        return ()
    anchors = set(snapshot.anchors)
    names = {(entry.entity_id, name_norm(entry.name)) for entry in given_naming(snapshot.naming)}
    occurrences: dict[tuple[str, str, int, int], tuple[str, str, QuoteSpanV1]] = {}
    for mention in structure.mentions:
        bearer = mention.entity_id
        if (
            bearer not in anchors or not confirmed(mention)
            or mention.basis not in (ADMITTED_BASIS, NAMED_BASIS)
        ):
            continue
        for span in resolve_hits(snapshot, mention.quotes):
            text = quote(span)
            if (
                text is None or WITHHELD_MARKER in text or not is_name(text)
                or len(text.encode("utf-8")) != span.byte_end - span.byte_start
            ):
                continue
            if mention.basis == NAMED_BASIS:
                norm = name_norm(text)
                if (bearer, norm) not in names and not any(
                    end <= len(snapshot.statement)
                    and name_norm(snapshot.statement[start:end]) == norm
                    for start, end in mention.statement
                ):
                    continue
            key = (bearer, span.evidence_id, span.byte_start, span.byte_end)
            occurrences.setdefault(key, (bearer, text, span))
    return tuple(occurrences.values())
