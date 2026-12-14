"""The planner's view of one scope, built from stored rows only.

`ScopeView` turns the current memory versions (their snapshots and the structure field each
carries), the identity index of the scope's entity and name rows, and the entities' types
into the planner's `StructureIndex` and the reads its context needs (menu cards, contested
referents, tie holders). Nothing here reads a request to decide: the request text is only
searched for the exact stored names of an entity, which nominates a menu entry or tells
that the request names the entity.

A mention's binding is **confirmed** when its words are a stored name of the entity that no
other entity of the scope holds (a same-name pair is never confirmed by name), or when its
words describe an entity that alone holds its tie to the user. A conflicting binding is
never confirmed. Only a confirmed binding words a rewording (`forget.closure`).
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Final, Protocol, cast

from quotemem.core.controls import ForgetRewordPlanV1
from quotemem.core.entities import MemorySnapshotV2, NamingAnnotationV1, QuoteSpanV1, given_naming
from quotemem.core.statement import folded, name_norm
from quotemem.decide.book import ACTIVE, KeptBook
from quotemem.decide.records import DecisionRecordV1, VoteV1
from quotemem.decide.typed_call import Send
from quotemem.forget.ask import MAX_MENU, MAX_NAMES, MAX_SAID, Card
from quotemem.forget.closure import (
    MemoryStructure,
    Mention,
    MentionForm,
    QuoteSpan,
    RequestKind,
    StatementSpan,
    Tie,
    Value,
)
from quotemem.forget.placeholders import PlaceholderKey, TieKind, type_key
from quotemem.forget.plan import (
    APPLY,
    ATTRIBUTE,
    ENTITY,
    NAMES,
    NOTHING,
    PICK,
    TIE,
    VALUE,
    PlanRequest,
    PlanV1,
    make,
)
from quotemem.forget.substitute import Replace, hybrid, substituted
from quotemem.identity.index import IdentityIndex
from quotemem.service.forget_hooks import PlanInput
from quotemem.structure.read import Structured, resolve_hits, structure_of
from quotemem.structure.records import MemoryStructureV1

USER: Final = "user"
_log = logging.getLogger(__name__)

type Bind = Callable[[str, object], str]


@dataclass(frozen=True, slots=True)
class Head:
    """One current memory: its id, its current revision and that revision's snapshot."""

    memory_id: str
    revision_id: str
    snapshot: Structured


_CONFIRMED: Final = "confirmed"
_CONFLICT: Final = "conflict"
_TIE_BASIS: Final = "tie"
_SELF: Final = "self"
_DESCRIPTION: Final = "description"
_NAME: Final = "name"
"""The structure field's agreement and basis codes and the mention forms, by name."""
_VALUE_PURPOSE: Final = "forget-value"


def _fold(text: str) -> str:
    return folded(text)


class ScopeView:
    """The scope's memories and entities as the planner reads them (module docstring)."""

    def __init__(self, heads: Iterable[Head], identity: IdentityIndex,
                 entity_types: Mapping[str, str], *, bind: Bind,
                 user_id: str = USER) -> None:
        self._identity = identity
        self._types = dict(entity_types)
        self._bind = bind
        self._user = user_id
        heads = list(heads)
        self._ties: dict[str, Counter[TieKind]] = {}
        self._conflicts: set[str] = set()
        self._norms: dict[str, frozenset[str]] = {}
        for head in heads:
            found = structure_of(head.snapshot)
            if isinstance(found, MemoryStructureV1):
                for tie in found.ties:
                    self._ties.setdefault(str(tie.entity_id), Counter[TieKind]())[tie.tie] += 1
                self._conflicts.update(str(m.entity_id) for m in found.mentions
                                       if m.agreement == _CONFLICT)
        self._memories = [self._memory(head) for head in heads]
        self._by_entity: dict[str, list[MemoryStructure]] = {}
        self._by_value: dict[str, list[MemoryStructure]] = {}
        for memory in self._memories:
            reach = {*memory.anchors, *memory.names, *(m.entity_id for m in memory.mentions),
                     *(t.target for t in memory.ties)}
            for entity in reach:
                self._by_entity.setdefault(entity, []).append(memory)
            for key in dict.fromkeys(v.value_key for v in memory.values if v.value_key):
                self._by_value.setdefault(key, []).append(memory)

    # StructureIndex ------------------------------------------------------------
    @property
    def user_id(self) -> str:
        return self._user

    def memories_of(self, entity_id: str) -> Sequence[MemoryStructure]:
        return tuple(self._by_entity.get(entity_id, ()))

    def memories_of_id(self, memory_id: str) -> Sequence[MemoryStructure]:
        """The memory of that id, when it is current."""
        return tuple(m for m in self._memories if m.memory_id == memory_id)

    def by_value_key(self, value_key: str) -> Sequence[MemoryStructure]:
        return tuple(self._by_value.get(value_key, ()))

    def entity_type(self, entity_id: str) -> str:
        return self._types.get(entity_id, "thing")

    def user_tie(self, entity_id: str) -> TieKind | None:
        """The tie current memories state for the entity, when they all state one tie."""
        found = self._ties.get(entity_id)
        if not found or len(found) != 1:
            return None
        return next(iter(found))

    def evidence_mentions(self, entity_id: str) -> Sequence[QuoteSpan]:
        del entity_id
        return ()

    def held_apart(self, entity_id: str) -> frozenset[str]:
        return self._identity.confirmed_links(entity_id)

    def value_key(self, text: str) -> str:
        """The keyed digest of a value's bytes, as the value slots are keyed."""
        return self._bind(_VALUE_PURPOSE, folded(text))

    # The planner's context reads -------------------------------------------------
    def names_of(self, entity_id: str) -> tuple[str, ...]:
        """The entity's current and earlier names."""
        return self._identity.history(entity_id)

    def contested(self, entity_id: str) -> bool:
        """Current memories state different ties for the entity, or bind it in conflict with
        what they store."""
        return len(self._ties.get(entity_id, ())) > 1 or entity_id in self._conflicts

    def named_in(self, entity_id: str, text: str) -> bool:
        """Whether ``text`` holds one of the entity's stored names."""
        folded = _fold(text)
        return any(_fold(name) in folded for name in self.names_of(entity_id) if name)

    def tie_holders(self, entity_id: str) -> int:
        """How many entities hold the entity's tie to the user and its type."""
        tie = self.user_tie(entity_id)
        if tie is None:
            return 0
        kind = self.entity_type(entity_id)
        return sum(1 for other in self._ties
                   if self.user_tie(other) == tie and self.entity_type(other) == kind)

    def cards(self, text: str, *, own_names: bool = False) -> list[Card]:
        """The ask's menu for a request: entities the request names first, then entities tied
        to the user, then the rest by how many memories mention them; the user only for a
        request of the user's own names."""
        entities = {entity for entity in self._by_entity if entity != self._user}
        ranked = sorted(entities, key=lambda entity: (
            not self.named_in(entity, text), self.user_tie(entity) is None,
            -len(self._by_entity[entity]), entity))
        if own_names:
            ranked.insert(0, self._user)
        return [self._card(entity) for entity in ranked[:MAX_MENU]]

    def _card(self, entity_id: str) -> Card:
        said: dict[str, None] = {}
        for memory in self.memories_of(entity_id):
            for mention in memory.mentions:
                if (mention.entity_id == entity_id and mention.form == _DESCRIPTION
                        and mention.statement is not None):
                    said[memory.statement[mention.statement.start:mention.statement.end]] = None
        return Card(entity_id, self.entity_type(entity_id), self.names_of(entity_id)[:MAX_NAMES],
                    self.user_tie(entity_id), len(self.memories_of(entity_id)),
                    tuple(said)[:MAX_SAID])

    # Building ---------------------------------------------------------------------
    def _name_norms(self, entity_id: str) -> frozenset[str]:
        found = self._norms.get(entity_id)
        if found is None:
            found = frozenset(name_norm(name) for name in self.names_of(entity_id) if name)
            self._norms[entity_id] = found
        return found

    def _single_holder(self, entity_id: str, words: str) -> bool:
        return self._identity.by_name(name_norm(words)) == frozenset({entity_id})

    def _memory(self, head: Head) -> MemoryStructure:
        snapshot = head.snapshot
        anchors = frozenset({snapshot.entity_id, *snapshot.about_entity_ids}
                            if snapshot.entity_id else ())
        names = frozenset(entry.entity_id for entry in given_naming(snapshot.naming))
        quotes = tuple(QuoteSpan(q.evidence_id, q.byte_start, q.byte_end)
                       for q in snapshot.quote_spans)
        found = structure_of(snapshot)
        if not isinstance(found, MemoryStructureV1):
            return MemoryStructure(head.memory_id, head.revision_id, snapshot.statement,
                                   snapshot.entity_id or None, anchors, names, "absent", quotes)
        statement = snapshot.statement
        mentions: list[Mention] = []
        for mention in found.mentions:
            # The structure field says how far each binding may be trusted: confirmed by a
            # stored name of exactly one entity (basis name) or by the only holder of the stated
            # tie (basis tie); unconfirmed bindings only nominate (read as a possible name); a
            # conflict is never used.
            entity = str(mention.entity_id)
            confirmed = mention.agreement == _CONFIRMED
            form: MentionForm = (_SELF if entity == self._user else
                                 _DESCRIPTION if mention.basis == _TIE_BASIS else _NAME)
            for start, end in mention.statement:
                mentions.append(Mention(entity, form, StatementSpan(start, end), None,
                                        confirmed))
            for span in resolve_hits(snapshot, mention.quotes):
                mentions.append(Mention(
                    entity, form, None,
                    QuoteSpan(span.evidence_id, span.byte_start, span.byte_end), confirmed))
        ties = tuple(Tie(self._user, str(tie.entity_id), tie.tie, True, None, None)
                     for tie in found.ties)
        values: list[Value] = []
        for slot, value in enumerate(found.values):
            owner = snapshot.entity_id or self._user
            for start, end in value.statement:
                key = self.value_key(statement[start:end])
                values.append(Value(slot, owner, value.kind, StatementSpan(start, end), None,
                                    key))
            for span in resolve_hits(snapshot, value.quotes):
                values.append(Value(slot, owner, value.kind, None, QuoteSpan(
                    span.evidence_id, span.byte_start, span.byte_end), ""))
        return MemoryStructure(
            head.memory_id, head.revision_id, statement, snapshot.entity_id or None, anchors,
            names, "complete" if found.complete else "partial", quotes, tuple(mentions), ties,
            tuple(values))


@dataclass(frozen=True, slots=True)
class ScopePlan:
    """The planner's context (`forget.plan.PlanContext`) over a `ScopeView`.

    Attributes:
        view: The scope's view.
        store_version: The commit sequence the view was read at.
        send: The transport of the ask's calls.
        bind: The workspace's keyed content binder.
        protect: Which of some memories the forget's protected set keeps.
        votes: The ask votes recorded for a request key (a resumed operation).
        sink: Stores a decision's record and counts its calls.
    """

    view: ScopeView
    store_version: int
    send: Send
    bind: Bind
    protect: Callable[[Sequence[str]], frozenset[str]]
    votes: Callable[[str], Sequence[VoteV1]]
    sink: Callable[[DecisionRecordV1, int], None]

    @property
    def index(self) -> ScopeView:
        return self.view

    def menu(self, request: PlanRequest) -> Sequence[Card]:
        return self.view.cards(request.text, own_names=request.own_names)

    def contested(self, entity_id: str) -> bool:
        return self.view.contested(entity_id)

    def named_in(self, entity_id: str, text: str) -> bool:
        return self.view.named_in(entity_id, text)

    def tie_holders(self, entity_id: str) -> int:
        return self.view.tie_holders(entity_id)

    def protected(self, memory_ids: Sequence[str]) -> frozenset[str]:
        return self.protect(memory_ids)

    def recorded(self, request_key: str) -> Sequence[VoteV1]:
        return self.votes(request_key)

    def keep(self, record: DecisionRecordV1, calls: int) -> None:
        self.sink(record, calls)

    def value_key(self, text: str) -> str:
        return self.view.value_key(text)


# Reading a scope from the store -----------------------------------------------------------------
class ScopeRows(Protocol):
    """The store reads a scope's view needs."""

    def iter_rows(self, kind: str) -> Iterable[Mapping[str, Any]]: ...

    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, Any] | None]: ...

    def bind_content(self, purpose: str, value: object) -> str: ...


@dataclass(frozen=True, slots=True)
class _Snapshot:
    """A stored snapshot as `Structured` reads it (its structure field when it has one)."""

    statement: str
    entity_id: str
    about_entity_ids: list[str]
    naming: list[NamingAnnotationV1]
    quote_spans: list[QuoteSpanV1]
    structure: MemoryStructureV1 | None


def _head(memory_id: str, revision: Mapping[str, Any]) -> Head:
    snapshot = MemorySnapshotV2.model_validate(revision["snapshot"])
    structure = getattr(snapshot, "structure", None)
    return Head(memory_id, str(revision["object_id"]), _Snapshot(
        snapshot.statement, snapshot.entity_id, list(snapshot.about_entity_ids),
        list(snapshot.naming), list(snapshot.quote_spans),
        structure if isinstance(structure, MemoryStructureV1) else None))


def scope_view(store: ScopeRows, scope_id: str, *, user_id: str = USER) -> ScopeView:
    """The view of one scope as the store holds it: its active memories' heads, its entity
    and name rows and its entities' types."""
    items = [row for row in store.iter_rows("item")
             if row.get("scope_id") == scope_id and row.get("lifecycle_state") == ACTIVE]
    revisions = store.get_rows("revision", [str(row["current_revision_id"]) for row in items])
    heads = [_head(str(item["object_id"]), revision)
             for item, revision in zip(items, revisions, strict=True) if revision is not None]
    entities = [row for row in store.iter_rows("entity") if row.get("scope_id") == scope_id]
    names = [row for row in store.iter_rows("entity_name") if row.get("scope_id") == scope_id]
    types = {str(row["object_id"]): str(row.get("entity_type") or "thing") for row in entities}
    return ScopeView(heads, IdentityIndex(entities, names), types,
                     bind=store.bind_content, user_id=user_id)


# The planner on the forget hooks ---------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Planned:
    """A planner's plan with its rewordings' new statements, for the plan executor."""

    plan: PlanV1
    statements: Mapping[str, str]


SWITCHED_KINDS: Final[frozenset[RequestKind]] = frozenset({ENTITY, NAMES, TIE, ATTRIBUTE, VALUE})
"""The kinds the planner decides; a fact stays the pick's."""


def _switched(kind: RequestKind | None) -> bool:
    from quotemem.service.forget_switches import switches

    return switches().planner and (kind is None or kind in SWITCHED_KINDS)


def plan_override(request: PlanInput) -> Planned | None:
    """The ``plan_override`` hook: plan a request over ids, or None to keep the old path (no
    store or judge, the switch off, a fact for the pick, or a kind not switched)."""
    store = request.store
    send = getattr(store, "judge_send", None)
    if (store is None or send is None or not any(text.strip() for text in request.statements)
            or not _switched(None)):
        return None
    view = scope_view(cast(ScopeRows, store), request.scope_id)
    book = KeptBook(cast(Any, store))
    votes: dict[str, list[VoteV1]] = {}

    def sink(record: DecisionRecordV1, calls: int) -> None:
        del calls
        book.keep_decision(request.scope_id, record)
        votes[record.operation] = list(record.votes)

    context = ScopePlan(view, request.read_seq, cast(Send, send), store.bind_content,
                        lambda ids: frozenset(), lambda key: votes.get(key, ()), sink)
    try:
        plan = make(PlanRequest(request.request_ref, " ".join(request.statements)), context)
    except Exception:  # the planner never fails a forget: the old path plans it
        _log.warning("The forget planner failed; the old path plans the request", exc_info=True)
        return None
    if plan.outcome == PICK or not _switched(plan.kind):
        return None
    if plan.outcome in (APPLY, NOTHING) and not (
            plan.take or plan.withheld or plan.substitutions):
        # A plan that would change nothing is no answer: the old path plans the request.
        return None
    texts: dict[str, str] = {}
    for rewording in plan.substitutions:
        for memory in view.memories_of_id(rewording.memory_id):
            found = substituted(memory.statement, [
                Replace(r.start, r.end, r.key) for r in rewording.replaced], rewording.language)
            if found is not None:
                texts[rewording.memory_id] = found
    return Planned(plan, texts)


# The hybrid: the old planner's rewordings written by span substitution -------------------------
class EntityRows(Protocol):
    def write_scope(self) -> AbstractContextManager[None]: ...

    def get_row(self, kind: str, object_id: str) -> Mapping[str, Any] | None: ...


def hybrid_plans(plans: Mapping[str, ForgetRewordPlanV1], heads: Mapping[str, Structured],
                 rows: EntityRows) -> tuple[dict[str, ForgetRewordPlanV1],
                                             dict[str, tuple[tuple[int, int, str], ...]]]:
    """With the ``structure_reword`` switch on, each old-path rewording whose left-out names
    are confirmed mentions in its head's structure field becomes the span substitution
    (`forget.substitute.hybrid`); every other plan, and every take and withholding, stays the
    old path's. Returns the plans and, by memory, the substitution the Writer recomputes."""
    from quotemem.service.forget_switches import switches

    found = dict(plans)
    replaced: dict[str, tuple[tuple[int, int, str], ...]] = {}
    if not getattr(switches(), "structure_reword", False):
        return found, replaced
    with rows.write_scope():
        for memory_id, plan in plans.items():
            _hybrid_one(memory_id, plan, heads.get(memory_id), rows, found, replaced)
    return found, replaced


def _hybrid_one(memory_id: str, plan: ForgetRewordPlanV1, head: Structured | None,
                rows: EntityRows, found: dict[str, ForgetRewordPlanV1],
                replaced: dict[str, tuple[tuple[int, int, str], ...]]) -> None:
    """One plan of `hybrid_plans`: its substitution when its head's structure allows one."""
    structure = None if head is None else structure_of(head)
    if head is None or not isinstance(structure, MemoryStructureV1):
        return
    ties = {str(tie.entity_id): tie.tie for tie in structure.ties}
    mentions = [(str(m.entity_id), start, end, m.agreement == _CONFIRMED)
                for m in structure.mentions if m.entity_id != USER
                for start, end in m.statement]

    def key_of(entity: str) -> PlaceholderKey:
        if entity in ties:
            return f"tie:{ties[entity]}"
        row = rows.get_row("entity", entity)
        return type_key(str((row or {}).get("entity_type") or "thing"))

    made = hybrid(head.statement, plan.statement, mentions, key_of)
    if made is not None:
        found[memory_id] = plan.model_copy(update={"statement": made[0]})
        replaced[memory_id] = tuple((r.start, r.end, r.key) for r in made[1])
