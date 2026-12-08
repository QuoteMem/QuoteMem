"""The closure of a forget: from the ids an ask resolved to the memories and spans it takes.

Set arithmetic over recorded structure, never a reading of text. Per kind:

- ``entity``: every memory the extraction anchored on the entity as its primary anchor, and
  every memory naming it, is taken; a memory that only mentions it is reworded (each
  mention span replaced, `forget.substitute`); the quote spans of every taken memory and
  of every mention of the entity are withheld; memories of an entity held apart from it
  are offered, never taken.
- ``names``: every mention by a name form is replaced by the entity's tie phrase or type
  noun; a memory naming the entity keeps its other words with the name replaced by the type
  noun when every recorded span of the name is certain, and is taken whole otherwise.
- ``tie``: memories stating only the user's tie to the entity are taken; a recorded tie
  span in any other memory is left out where the memory names the entity elsewhere, and
  replaced by the entity's type noun otherwise.
- ``attribute`` and ``value``: a memory showing the asked slot has its recorded span
  replaced by the value noun of its kind; without a recorded span it is taken whole when the slot
  is all it records, and bundled otherwise; for a value, every occurrence with the same
  value key too.
- ``fact``: no closure here: the pick judges it (`ClosureFor.fact`).

A tie phrase stands for an entity only when the user's tie to it is current, is not itself
in the closure, and the mention's entity is one of the memory's extraction anchors (a
binding the extraction did not make never words a placeholder). Otherwise the type noun.
A memory whose structure is absent, pending or partial, or whose mention of the entity is
not confirmed, is offered, never reworded or taken on that basis. A mention found only in
the quotes withholds those bytes and leaves the statement as it is. Mentions of the user are never
withheld unless the user's own names are asked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from quotemem.forget.placeholders import DROP, PlaceholderKey, TieKind, ValueKind, type_key
from quotemem.forget.substitute import Replace, Substitution, reword

type RequestKind = Literal["entity", "names", "tie", "attribute", "value", "fact"]
type StructureState = Literal["complete", "partial", "pending", "absent"]
type MentionForm = Literal["name", "description", "self"]
"""How a mention names its entity: by one of its stored names, by a description, or as the
user's own words for themselves."""

NAME_FORMS: frozenset[MentionForm] = frozenset({"name"})


@dataclass(frozen=True, slots=True)
class QuoteSpan:
    """Message bytes a memory quotes."""

    evidence_id: str
    byte_start: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class StatementSpan:
    """Character offsets into a memory's statement."""

    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Mention:
    """A recorded mention of an entity in a memory: in its statement, in its quotes, or
    both. ``confirmed``: the binding agrees with a stored name or naming of exactly one
    entity, the single holder of a tie, or the binding located by code; only a confirmed
    mention may drive a rewording or a take, an unconfirmed one only offers its memory."""

    entity_id: str
    form: MentionForm
    statement: StatementSpan | None
    quote: QuoteSpan | None
    confirmed: bool = False


@dataclass(frozen=True, slots=True)
class Tie:
    """A recorded tie from one entity to another (the user's tie: ``source`` is the user)."""

    source: str
    target: str
    tie: TieKind
    current: bool
    statement: StatementSpan | None
    quote: QuoteSpan | None


@dataclass(frozen=True, slots=True)
class Value:
    """A recorded value slot of an entity."""

    slot: int
    of: str
    attribute: ValueKind
    statement: StatementSpan | None
    quote: QuoteSpan | None
    value_key: str


@dataclass(frozen=True, slots=True)
class MemoryStructure:
    """What the closure reads of one current memory.

    Attributes:
        memory_id: The memory.
        revision_id: Its current revision.
        statement: Its current statement.
        primary: The extraction's primary anchor; None when it has none.
        anchors: Every entity id the extraction stored for it.
        names: The entities it is a naming memory of.
        state: Its structure state.
        quotes: The message bytes it quotes.
        mentions: Its recorded mentions.
        ties: Its recorded ties.
        values: Its recorded value slots.
    """

    memory_id: str
    revision_id: str
    statement: str
    primary: str | None
    anchors: frozenset[str]
    names: frozenset[str]
    state: StructureState
    quotes: tuple[QuoteSpan, ...] = ()
    mentions: tuple[Mention, ...] = ()
    ties: tuple[Tie, ...] = ()
    values: tuple[Value, ...] = ()


class StructureIndex(Protocol):
    """The recorded structure of one scope, as the identity index and the structure fields
    give it."""

    @property
    def user_id(self) -> str: ...

    def memories_of(self, entity_id: str) -> Sequence[MemoryStructure]:
        """Every current memory anchored on, naming, tied to or mentioning the entity."""
        ...

    def by_value_key(self, value_key: str) -> Sequence[MemoryStructure]:
        """Every current memory with a value slot of that key."""
        ...

    def entity_type(self, entity_id: str) -> str:
        """The entity's canonical type."""
        ...

    def user_tie(self, entity_id: str) -> TieKind | None:
        """The user's current tie to the entity, as a current memory states it."""
        ...

    def evidence_mentions(self, entity_id: str) -> Sequence[QuoteSpan]:
        """Recorded mentions of the entity in messages no memory quotes."""
        ...

    def held_apart(self, entity_id: str) -> frozenset[str]:
        """Entities held apart from or into the entity, both ways."""
        ...


@dataclass(frozen=True, slots=True)
class Ask:
    """What a resolved ask names: its kind and ids."""

    kind: RequestKind
    entities: tuple[str, ...]
    attribute: ValueKind | None = None
    value_keys: tuple[str, ...] = ()
    tie: TieKind | None = None


@dataclass(frozen=True, slots=True)
class TakeSet:
    """A closure's result, by ids.

    Attributes:
        take: (memory id, revision id) of every memory taken whole.
        reword: The substitutions of the memories reworded.
        withheld: Message bytes withheld.
        offered: Memories offered to the user, never taken.
        bundled: Memories that state the asked part with something else and have no
            recorded span of it: not taken whole, the answer is incomplete.
        unstructured: Memories in reach whose structure is not complete.
    """

    take: tuple[tuple[str, str], ...] = ()
    reword: tuple[Substitution, ...] = ()
    withheld: tuple[QuoteSpan, ...] = ()
    offered: tuple[str, ...] = ()
    bundled: tuple[str, ...] = ()
    unstructured: tuple[str, ...] = ()


@dataclass
class _Builder:
    take: dict[str, str] = field(default_factory=dict[str, str])
    pending: dict[str, tuple[MemoryStructure, dict[tuple[int, int], PlaceholderKey]]] = field(
        default_factory=dict[str, tuple[MemoryStructure, dict[tuple[int, int], PlaceholderKey]]])
    withheld: dict[QuoteSpan, None] = field(default_factory=dict[QuoteSpan, None])
    offered: dict[str, None] = field(default_factory=dict[str, None])
    bundled: dict[str, None] = field(default_factory=dict[str, None])
    unstructured: dict[str, None] = field(default_factory=dict[str, None])

    def taken(self, memory: MemoryStructure) -> None:
        self.take[memory.memory_id] = memory.revision_id
        self.pending.pop(memory.memory_id, None)
        self.offered.pop(memory.memory_id, None)
        self.withheld.update(dict.fromkeys(memory.quotes))

    def offer(self, memory: MemoryStructure) -> None:
        if memory.memory_id not in self.take and memory.memory_id not in self.pending:
            self.offered[memory.memory_id] = None

    def replace(self, memory: MemoryStructure,
                spans: Sequence[tuple[StatementSpan, PlaceholderKey]]) -> None:
        """Add spans to replace in a memory, beside any another ask of the union added."""
        if memory.memory_id in self.take or not spans:
            return
        self.offered.pop(memory.memory_id, None)
        found = self.pending.setdefault(memory.memory_id, (memory, {}))[1]
        for span, key in spans:
            found.setdefault((span.start, span.end), key)

    def result(self) -> TakeSet:
        reworded: list[Substitution] = []
        for key in sorted(self.pending):
            memory, spans = self.pending[key]
            found = reword(memory.memory_id, memory.revision_id, memory.statement,
                           [Replace(start, end, k) for (start, end), k in sorted(spans.items())])
            if found is None:
                # Spans that overlap or cannot be replaced: offered, never reworded.
                self.offered[key] = None
            else:
                reworded.append(found)
        return TakeSet(
            tuple(sorted(self.take.items())),
            tuple(reworded),
            tuple(sorted(self.withheld, key=lambda q: (q.evidence_id, q.byte_start,
                                                       q.byte_end))),
            tuple(sorted(key for key in self.offered if key not in self.take)),
            tuple(sorted(key for key in self.bundled if key not in self.take)),
            tuple(sorted(self.unstructured)))


def stand_in(index: StructureIndex, memory: MemoryStructure, entity_id: str, *,
             tie_closed: bool) -> PlaceholderKey:
    """The placeholder for a mention of an entity (module docstring): its tie phrase when
    the user's tie to it is current and not in the closure (``tie_closed``) and the
    extraction anchored the memory on it; its type noun otherwise."""
    tie = index.user_tie(entity_id)
    if tie is not None and not tie_closed and entity_id in memory.anchors:
        return f"tie:{tie}"
    return type_key(index.entity_type(entity_id))


def close(ask: Ask, index: StructureIndex) -> TakeSet:
    """The closure of one resolved ask (module docstring)."""
    return close_union((ask,), index)


def close_union(asks: Sequence[Ask], index: StructureIndex) -> TakeSet:
    """The union of the closures of several asks (a kind the request parse left in doubt):
    a memory any of them takes is taken; the spans they replace in one memory are replaced
    together, and spans that overlap leave the memory offered."""
    out = _Builder()
    for ask in asks:
        if ask.kind != "fact":
            _close_ask(ask, index, out)
    return out.result()


def _close_ask(ask: Ask, index: StructureIndex, out: _Builder) -> None:
    closed = frozenset(ask.entities)
    user = index.user_id
    for entity_id in ask.entities:
        if entity_id == user and ask.kind != "names":
            continue
        for memory in index.memories_of(entity_id):
            if memory.state != "complete":
                out.unstructured[memory.memory_id] = None
                out.offer(memory)
                continue
            _close_one(ask, index, entity_id, memory, out)
        if ask.kind == "entity":
            out.withheld.update(dict.fromkeys(index.evidence_mentions(entity_id)))
            for other in sorted(index.held_apart(entity_id) - closed):
                for memory in index.memories_of(other):
                    out.offer(memory)
    for key in ask.value_keys:
        for memory in index.by_value_key(key):
            if memory.state != "complete":
                out.unstructured[memory.memory_id] = None
                out.offer(memory)
                continue
            _close_slots(memory, [v for v in memory.values if v.value_key == key], out)


def _close_one(ask: Ask, index: StructureIndex, entity_id: str, memory: MemoryStructure,
               out: _Builder) -> None:
    if ask.kind == "entity":
        if memory.primary == entity_id or entity_id in memory.names:
            out.taken(memory)
            return
        own = [m for m in memory.mentions if m.entity_id == entity_id]
        _reword_mentions(index, memory, own, out, tie_closed=True)
        out.withheld.update(dict.fromkeys(
            m.quote for m in own if m.quote is not None and m.confirmed))
    elif ask.kind == "names":
        named = [m for m in memory.mentions
                 if m.entity_id == entity_id and m.form in NAME_FORMS]
        if entity_id in memory.names:
            # A naming memory keeps what else it says of the entity ("Sofia is the user's
            # wife." keeps the wife) when every recorded span of the name is certain: the name
            # becomes the entity's type noun. Otherwise it is taken whole.
            if any(m.statement is not None for m in named) and all(m.confirmed for m in named):
                _reword_mentions(index, memory, named, out, tie_closed=True)
                out.withheld.update(dict.fromkeys(m.quote for m in named if m.quote is not None))
            else:
                out.taken(memory)
            return
        _reword_mentions(index, memory, named, out, tie_closed=False)
        out.withheld.update(dict.fromkeys(
            m.quote for m in named if m.quote is not None and m.confirmed))
    elif ask.kind == "tie":
        ties = [t for t in memory.ties if t.source == index.user_id and t.target == entity_id
                and (ask.tie is None or t.tie == ask.tie)]
        if not ties:
            return
        if memory.primary == entity_id and not memory.values and len(memory.ties) == len(ties):
            out.taken(memory)
            return
        if any(t.statement is None for t in ties):
            out.bundled[memory.memory_id] = None
            return
        out.replace(memory, [(t.statement, _tie_stand_in(index, memory, entity_id, t))
                             for t in ties if t.statement is not None])
        out.withheld.update(dict.fromkeys(t.quote for t in ties if t.quote is not None))
    else:
        slots = [v for v in memory.values if v.of == entity_id
                 and (ask.attribute is None or v.attribute == ask.attribute)]
        _close_slots(memory, slots, out)


def _tie_stand_in(index: StructureIndex, memory: MemoryStructure, entity_id: str,
                  tie: Tie) -> PlaceholderKey:
    """A tie span is left out when the memory names the entity elsewhere (the name
    stays to carry the fact); otherwise the entity's type noun takes its place."""
    span = tie.statement
    named = any(m.entity_id == entity_id and m.form in NAME_FORMS and m.statement is not None
                and span is not None and (m.statement.end <= span.start
                                          or m.statement.start >= span.end)
                for m in memory.mentions)
    return DROP if named else type_key(index.entity_type(entity_id))


def _close_slots(memory: MemoryStructure, slots: Sequence[Value], out: _Builder) -> None:
    if not slots or memory.memory_id in out.take:
        return
    if any(v.statement is None and v.quote is None for v in slots):
        # An unlocated slot: taken whole only when the slot is all the memory records.
        if len(slots) == len(memory.values) and not memory.ties and all(
                m.entity_id == slots[0].of or m.form == "self" for m in memory.mentions):
            out.taken(memory)
        else:
            out.bundled[memory.memory_id] = None
        return
    out.replace(memory, [(v.statement, f"value:{v.attribute}")
                         for v in slots if v.statement is not None])
    out.withheld.update(dict.fromkeys(v.quote for v in slots if v.quote is not None))


def _reword_mentions(index: StructureIndex, memory: MemoryStructure,
                     mentions: Sequence[Mention], out: _Builder, *, tie_closed: bool) -> None:
    if not mentions or memory.memory_id in out.take:
        return
    if any(not m.confirmed for m in mentions):
        # An unconfirmed binding never words a rewording: the memory is offered, and the
        # verification judges what it still shows.
        out.offer(memory)
        return
    spans = [m.statement for m in mentions if m.statement is not None]
    if spans:
        key = stand_in(index, memory, mentions[0].entity_id, tie_closed=tie_closed)
        out.replace(memory, [(span, key) for span in spans])
