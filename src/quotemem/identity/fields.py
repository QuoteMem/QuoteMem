"""Build the identity records of one commit before its transaction (pure).

The commit already holds what the Add decided: each written position's proposal (its anchor
choices and quote spans), the entity each anchor slot resolved to, the entities it minted, the
name rows it derives, any accepted former name refs and the name checks the extraction recorded.
`build` turns that into the records the entity and name rows carry. It reads nothing but its
inputs and decides nothing a commit does: a commit whose build fails writes its rows with a
``partial`` record.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, cast, get_args

from quotemem.core.entities import (
    USER,
    EntityChoiceV1,
    ExistingChoiceV1,
    QuoteSpanV1,
    UnresolvedChoiceV1,
)
from quotemem.core.name_check import Current, NameCheckEntryV3, Verdict
from quotemem.core.written_names import kept_as_written
from quotemem.identity.records import (
    MAX_FORMER,
    MAX_HELD_APART,
    MAX_REPLACED,
    MAX_SPANS,
    HeldReason,
    IdentityFieldsV1,
    NameIdentityV1,
    NameRefV1,
    ReplacedRefV1,
    WrittenSpanV1,
)

QuoteBytes = Callable[[QuoteSpanV1], bytes | None]
"""The readable bytes of a quote span, read before the transaction; None when unreadable."""

_VERDICTS: Final[frozenset[str]] = frozenset(get_args(Verdict))


@dataclass(frozen=True, slots=True)
class WrittenPositionV1:
    """One position the commit writes, as its identity decisions need it.

    Attributes:
        anchors: The proposal's anchor choices, in slot order.
        entities: The entity each slot resolved to, in slot order; None for an unresolved slot.
        quote_spans: The proposal's quote spans.
        naming: The proposal's naming annotations as ``(slot, name)``, in annotation order.
        revision_id: The revision the commit writes for it.
        replaced: The versions its write ends (``supersedes``).
        checks: The name checks the extraction recorded for this position.
    """

    anchors: tuple[EntityChoiceV1, ...]
    entities: tuple[str | None, ...]
    quote_spans: tuple[QuoteSpanV1, ...]
    revision_id: str
    naming: tuple[tuple[int, str], ...] = ()
    replaced: tuple[ReplacedRefV1, ...] = ()
    checks: tuple[NameCheckEntryV3, ...] = ()


@dataclass(frozen=True, slots=True)
class NameRowInputV1:
    """One name row the commit writes."""

    object_id: str
    entity_id: str
    name: str
    naming_revision_id: str
    annotation_index: int
    check: Verdict | None = None
    check_current: Current | None = None


@dataclass(frozen=True, slots=True)
class FieldValuesV1:
    """The records `build` returns: by entity id and by name row object id."""

    entities: Mapping[str, IdentityFieldsV1] = field(
        default_factory=lambda: dict[str, IdentityFieldsV1]())
    names: Mapping[str, NameIdentityV1] = field(
        default_factory=lambda: dict[str, NameIdentityV1]())


def locate(needle: str, spans: Sequence[QuoteSpanV1], quote: QuoteBytes,
           ) -> list[WrittenSpanV1]:
    """Where the quote spans hold ``needle`` byte for byte, in span order, at most `MAX_SPANS`.

    The needle is text an extraction named (a mention or a name); this finds its byte
    coordinates and reads nothing else of the text.
    """
    found: set[tuple[str, int, int]] = set()
    target = needle.encode("utf-8")
    if not target:
        return []
    for span in spans:
        data = quote(span)
        if not data:
            continue
        start = data.find(target)
        while start >= 0 and len(found) < MAX_SPANS:
            begin = span.byte_start + start
            found.add((span.evidence_id, begin, begin + len(target)))
            start = data.find(target, start + len(target))
    return [WrittenSpanV1(evidence_id=evidence, byte_start=start, byte_end=end)
            for evidence, start, end in sorted(found)[:MAX_SPANS]]


@dataclass
class _Entity:
    held: set[str] = field(default_factory=set[str])
    reason: HeldReason | None = None
    written: set[tuple[str, int, int]] = field(default_factory=set[tuple[str, int, int]])
    replaced: dict[tuple[str, str], ReplacedRefV1] = field(
        default_factory=dict[tuple[str, str], ReplacedRefV1])


def _spans(values: Collection[tuple[str, int, int]]) -> list[WrittenSpanV1]:
    return [WrittenSpanV1(evidence_id=evidence, byte_start=start, byte_end=end)
            for evidence, start, end in sorted(values)[:MAX_SPANS]]


def _key(span: WrittenSpanV1) -> tuple[str, int, int]:
    return span.evidence_id, span.byte_start, span.byte_end


def build(
    *,
    positions: Sequence[WrittenPositionV1],
    written: Collection[str],
    minted: Collection[str],
    names: Sequence[NameRowInputV1] = (),
    spellings: Mapping[str, Sequence[str]] | None = None,
    former_by_name_row: Mapping[str, Sequence[NameRefV1]] | None = None,
    mentions: Mapping[tuple[int, int], str] | None = None,
    quote: QuoteBytes = lambda _span: None,
    existing: Mapping[str, IdentityFieldsV1] | None = None,
) -> FieldValuesV1:
    """The identity records of the entity and name rows one commit writes.

    Args:
        positions: Every position the commit writes.
        written: The entity rows the commit writes (minted or updated).
        minted: Of them, the entities this commit minted under a ``mint_key``.
        names: The name rows the commit writes.
        spellings: For a stored entity a review held a fact apart from, the spellings the
            fact writes for it (``written_names.spelled_apart``, as the Add read them).
        former_by_name_row: Accepted former name refs by new written name row object id.
        mentions: The mention text of an unresolved slot kept as written, by
            ``(position index, slot)``; the choice's own mention when absent.
        quote: The readable bytes of a quote span.
        existing: The records the written entity rows already hold; a commit keeps them and
            adds what it decided.

    Returns:
        A complete record for every written entity row and every written name row.
    """
    decided: dict[str, _Entity] = {entity: _Entity() for entity in written}
    for index, position in enumerate(positions):
        for slot, choice in enumerate(position.anchors):
            entity = position.entities[slot] if slot < len(position.entities) else None
            if entity is None or entity not in decided:
                continue
            record = decided[entity]
            if kept_as_written(choice):
                mention = (mentions or {}).get((index, slot)) or \
                    _mention(choice)
                held = {other for other in _candidates(choice) if other != USER}
                if held and entity in minted:
                    record.held |= held
                    record.reason = "as_written"
                if mention:
                    record.written |= {_key(span) for span in locate(
                        mention, position.quote_spans, quote)}
            elif isinstance(choice, ExistingChoiceV1) and entity != choice.entity_id \
                    and entity in minted and choice.entity_id != USER:
                record.held.add(choice.entity_id)
                record.reason = "as_written"
                for spelling in (spellings or {}).get(choice.entity_id, ()):
                    record.written |= {_key(span) for span in locate(
                        spelling, position.quote_spans, quote)}
        for ref in position.replaced:
            for entity in {e for e in position.entities if e is not None and e in decided}:
                decided[entity].replaced[(ref.memory_id, ref.revision_id)] = ref
    entities: dict[str, IdentityFieldsV1] = {}
    for entity, record in decided.items():
        before = (existing or {}).get(entity)
        if before is not None and before.state == "complete":
            record.held |= set(before.held_apart_from)
            record.reason = record.reason or before.held_reason
            record.written |= {_key(span) for span in before.as_written}
            record.replaced.update({(ref.memory_id, ref.revision_id): ref
                                    for ref in before.replaced})
        held = sorted(record.held)[:MAX_HELD_APART]
        entities[entity] = IdentityFieldsV1(
            state="complete", held_apart_from=held,
            same_as=None if before is None else before.same_as,
            manual_link=before is not None and before.manual_link,
            decisions=[] if before is None else before.decisions,
            parted_from=None if before is None else before.parted_from,
            held_reason=record.reason if held else None,
            as_written=_spans(record.written),
            not_names=[] if before is None else list(before.not_names),
            replaced=[record.replaced[key] for key in sorted(record.replaced)][:MAX_REPLACED],
        )
    return FieldValuesV1(
        entities=entities, names=_names(positions, names, former_by_name_row or {}, quote),
    )


def _mention(choice: EntityChoiceV1) -> str | None:
    return choice.mention if isinstance(choice, UnresolvedChoiceV1) else None


def _candidates(choice: EntityChoiceV1) -> list[str]:
    if not isinstance(choice, UnresolvedChoiceV1):
        return []
    return [other for other in choice.candidates if isinstance(other, str)]


def _names(positions: Sequence[WrittenPositionV1], names: Sequence[NameRowInputV1],
           former_by_name_row: Mapping[str, Sequence[NameRefV1]], quote: QuoteBytes,
           ) -> dict[str, NameIdentityV1]:
    by_revision = {position.revision_id: position for position in positions}
    result: dict[str, NameIdentityV1] = {}
    for row in names:
        position = by_revision.get(row.naming_revision_id)
        found: list[WrittenSpanV1] = []
        verdict: Verdict | None = None
        current: Current | None = None
        if position is not None:
            found = locate(row.name, position.quote_spans, quote)
            verdict, current = _check(position, row.annotation_index)
        if row.check is not None:
            verdict, current = row.check, row.check_current
        former = {
            (ref.naming_revision_id, ref.annotation_index): ref
            for ref in former_by_name_row.get(row.object_id, ())
        }
        result[row.object_id] = NameIdentityV1(
            state="complete", as_written=found[0] if found else None,
            check=verdict, check_current=current,
            former=[former[key] for key in sorted(former)[:MAX_FORMER]],
        )
    return result


def _check(position: WrittenPositionV1, annotation: int,
           ) -> tuple[Verdict | None, Current | None]:
    for entry in position.checks:
        if entry.source != "naming" or entry.index != annotation:
            continue
        verdict, _confidence = entry.answer
        if verdict not in _VERDICTS:
            return None, None
        currents: set[Current] = {vote.current for vote in entry.votes
                                  if vote.current is not None}
        current: Current = next(iter(currents)) if len(currents) == 1 else "unsure"
        return cast(Verdict, verdict), current
    return None, None
