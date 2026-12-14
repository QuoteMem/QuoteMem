"""The structure field of a memory version written by an Add.

The extraction call names each fact's structure; its reply is stored without it (the stored
reply keeps the extract-v12 shape), so the names live in this process until the version that
the fact becomes is committed. `remember` keeps them per stored reply (``llm_output``
reference); `structure_for` builds the field for one version from its candidate's reply and
position. A version whose reply this process no longer holds (a restart between extraction
and commit, an evicted entry) gets no field and takes the conservative path; the backfill
gives it one later.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Final, cast

from quotemem.core import privacy_epoch
from quotemem.core.entities import MemorySnapshotV2, QuoteSpanV1
from quotemem.core.extraction_structure import RawStructure, ReplyStructure
from quotemem.structure.build import FactSlots, ScopeSignals, build
from quotemem.structure.records import MemoryStructureV1

MAX_REPLIES: Final = 1024
"""Replies kept at once; the oldest is dropped first."""


@dataclass(frozen=True, slots=True)
class NamedFact:
    """What one reply named for one fact, with the fact's anchor handles in slot order, and
    the words the whole reply bound to two different handles."""

    handles: tuple[str, ...]
    named: RawStructure
    contested: frozenset[str] = frozenset()


class _Replies:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.kept: OrderedDict[str, tuple[NamedFact, ...]] = OrderedDict()


_REPLIES = _Replies()


def remember(reference: str, reply: ReplyStructure) -> None:
    """Keep what a stored extraction reply named for each of its facts.

    Args:
        reference: The stored reply's ``llm_output`` reference, which its candidates cite.
        reply: The reply's facts with their named structure.
    """
    refs_of: dict[str, set[str]] = {}
    for fact in reply.facts:
        for item in fact.structure.mentions:
            if not isinstance(item, dict):
                continue
            fields = cast(dict[str, object], item)
            for key in ("source_text", "statement_text"):
                text, ref = fields.get(key), fields.get("ref")
                if isinstance(text, str) and text and isinstance(ref, str):
                    refs_of.setdefault(text.casefold(), set()).add(ref)
    contested = frozenset(text for text, refs in refs_of.items() if len(refs) > 1)
    facts = tuple(NamedFact(fact.anchors, fact.structure, contested) for fact in reply.facts)
    with _REPLIES.lock:
        _REPLIES.kept[reference] = facts
        _REPLIES.kept.move_to_end(reference)
        while len(_REPLIES.kept) > MAX_REPLIES:
            _REPLIES.kept.popitem(last=False)


def named_fact(reference: str, position: int) -> NamedFact | None:
    """What a kept reply named for the fact at ``position``, or None."""
    with _REPLIES.lock:
        facts = _REPLIES.kept.get(reference)
    if facts is None or not 0 <= position < len(facts):
        return None
    return facts[position]


def forget_all() -> None:
    """Drop every kept reply (a store closing, or a test)."""
    with _REPLIES.lock:
        _REPLIES.kept.clear()


privacy_epoch.owned(forget_all)


def structure_for(
    snapshot: MemorySnapshotV2,
    *,
    extraction_ref: str,
    position: int,
    slot_entities: Sequence[str],
    quote_text: Callable[[QuoteSpanV1], str | None],
    signals: ScopeSignals,
) -> MemoryStructureV1 | None:
    """The structure field of one version an Add's candidate writes, or None.

    Args:
        snapshot: The version's snapshot, without a structure.
        extraction_ref: The candidate's stored reply.
        position: The candidate's position in that reply.
        slot_entities: The entity each of the candidate's anchor slots resolved to.
        quote_text: The text a quote span shows, or None when it cannot be read.
        signals: What the scope already stores (names, the user's names, tie holders).

    Returns:
        MemoryStructureV1 | None: The field; None when this process does not hold the reply,
            or `build` gives none.
    """
    fact = named_fact(extraction_ref, position)
    if fact is None:
        return None
    given = replace(signals, contested=signals.contested | fact.contested)
    return build(snapshot, fact.named, FactSlots(fact.handles, tuple(slot_entities)),
                 [quote_text(span) for span in snapshot.quote_spans], given)
