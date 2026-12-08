"""The protected set of a forget: what its apply may not take under ``verified``.

A forget's prepare records, by ids only, the memories its take must not lose silently
(`ProtectSetV1`):

- every readable naming memory of the user's primary name (a name row of kind ``name``),
  grouped by the name it supports; an alias, a code name, a nickname or a former name (kinds
  ``alias`` and ``former``) is no protected name, and a forget takes it like any other fact;
- every memory the prepare's judge kept, with the judge's reason code;
- every memory the prepare marked as only partly about the request (``part``);
- the plan's own takes and the entities they are about (its referents).

The forget is then checked twice:

- when its confirmation starts (``on_arm``), before anything is admitted or armed: a plan
  whose takes would remove every naming memory of the user's primary name, when the
  request does not forget the user's own name, is refused. Nothing changes, and the answer is a
  terminal ``incomplete`` of kind ``protected``: never a code a client retries or prepares
  again on. A forget by a memory's id names its memory itself and is not refused;
- in every transaction of its apply (``on_apply_txn``), on what it actually takes: a
  ``part`` memory taken whole remains ``bundled``; a judge-kept memory or a memory about
  none of the plan's referents remains ``protected``. A memory a unanimous pick vote named
  with a quote span is not off the referents.

Remains change no take: what the forget takes stays taken, and its answer is ``incomplete``
instead of ``verified``: the remains of a committed apply transaction reach every verdict.
Every decision reads ids, anchors and recorded votes; no text is read.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Final

from pydantic import Field

from quotemem.service import forget_hooks
from quotemem.service.forget_hooks import (
    ArmEvent,
    ForgetHooks,
    HookStore,
    Refusal,
    RemainRef,
    facts_of,
)
from quotemem.service.forget_switches import switches
from quotemem.store.metadata import StrictModel

KEPT_PLANS: Final = 4096
"""Plans whose protected sets this process keeps, newest first."""

_log = logging.getLogger(__name__)


class RuleMode(StrEnum):
    """Whether a rule's remains answer ``incomplete`` (``enforce``) or are only logged by
    count (``shadow``)."""

    ENFORCE = "enforce"
    SHADOW = "shadow"


class ProtectKind(StrEnum):
    """The kinds of remain this module reports (the kernel's remain kinds of those names)."""

    BUNDLED = "bundled"
    PROTECTED = "protected"


class ProtectSurface(StrEnum):
    """The surfaces this module reports on (the kernel's surfaces of those names)."""

    MEMORY_HEAD = "memory_head"
    ENTITY_NAME = "entity_name"


# The record ------------------------------------------------------------------------

_Id = Annotated[str, Field(min_length=1, max_length=128)]


class NameSupportV1(StrictModel):
    """One name row and the naming memory it derives from (None: not known)."""

    row_id: _Id
    memory_id: _Id | None = None


class ProtectedNameV1(StrictModel):
    """One name of the user's own entity and the rows that support it."""

    name_key: _Id
    supports: Annotated[list[NameSupportV1], Field(min_length=1)]


class KeptMemoryV1(StrictModel):
    """A memory the prepare's judge kept, with the judge's reason code."""

    memory_id: _Id
    reason: Annotated[str, Field(min_length=1, max_length=64)]


class ProtectSetV1(StrictModel):
    """The protected set of one forget, recorded at its prepare (ids only).

    Attributes:
        plan_ref: The plan it belongs to.
        read_seq: The prepare's read point.
        user_entity_id: The user's own entity, if the scope has one.
        forgets_own_name: Whether the request forgets a name of the user's own.
        user_names: The user's primary names at the read point, each with its rows and naming
            memories.
        kept: The memories the prepare's judge kept.
        bundled: The memories the prepare marked as only partly about the request.
        taken: The memories the plan takes whole.
        referents: The entities the plan is about: its referents and its takes' anchors.
        voted: The memories a unanimous pick vote named with a quote span.
    """

    plan_ref: Annotated[str, Field(min_length=1, max_length=512)]
    read_seq: Annotated[int, Field(ge=0)]
    user_entity_id: _Id | None = None
    forgets_own_name: bool = False
    user_names: list[ProtectedNameV1] = []
    kept: list[KeptMemoryV1] = []
    bundled: list[_Id] = []
    taken: list[_Id] = []
    referents: list[_Id] = []
    voted: list[_Id] = []


# Outputs ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ProtectRemain:
    """One protected memory or name the apply loses: the answer is ``incomplete``."""

    surface: ProtectSurface
    row_ref: str
    kind: ProtectKind
    count: int = 1

    def ref(self) -> RemainRef:
        """As the hooks carry it."""
        return RemainRef(self.surface.value, self.row_ref, self.kind.value, self.count)


@dataclass(frozen=True, slots=True)
class Anchors:
    """What one taken memory's head is about: its primary anchor and its other entities."""

    anchor: str | None
    about: tuple[str, ...] = ()


# Build and check -------------------------------------------------------------------


def _unanimous(votes: Iterable[forget_hooks.PickVote]) -> set[str]:
    return {vote.memory_id for vote in votes
            if vote.votes_total > 0 and vote.votes_for == vote.votes_total
            and (vote.has_quote_span or vote.quote is not None)}


PROTECTED_NAME_KIND: Final = "name"
"""The kind of name row the refusal guards: the user's primary name, not an alias or a
former name."""


def _name_kinds(facts: forget_hooks.PrepareFacts) -> dict[str, str]:
    """The kind of each of the user's name rows, by row id, as the store holds it; empty when
    the facts have no store (every row then counts as a primary name)."""
    if facts.store is None or not facts.user_names:
        return {}
    ids = [name.name_row_id for name in facts.user_names]
    return {row_id: str(row["name_kind"]) for row_id, row in zip(
        ids, facts.store.get_rows("entity_name", ids), strict=True) if row is not None}


def build(facts: forget_hooks.PrepareFacts) -> ProtectSetV1:
    """Record the protected set of a prepare, ids only, in a stable order: of the user's names
    only the primary name's rows (`PROTECTED_NAME_KIND`)."""
    kinds = _name_kinds(facts)
    names: dict[str, set[tuple[str, str | None]]] = {}
    for name in facts.user_names:
        if kinds.get(name.name_row_id, PROTECTED_NAME_KIND) != PROTECTED_NAME_KIND:
            continue
        names.setdefault(name.name_key, set()).add((name.name_row_id, name.naming_memory_id))
    taken = {take.memory_id for take in facts.take if take.whole}
    referents = {*facts.referent_entity_ids,
                 *(take.anchor_entity_id for take in facts.take
                   if take.anchor_entity_id is not None)}
    kept = {item.memory_id: item.reason for item in facts.kept}
    return ProtectSetV1(
        plan_ref=facts.plan_ref, read_seq=facts.read_seq,
        user_entity_id=facts.user_entity_id, forgets_own_name=facts.forgets_own_name,
        user_names=[ProtectedNameV1(name_key=key, supports=[
            NameSupportV1(row_id=row, memory_id=memory)
            for row, memory in sorted(rows, key=lambda pair: pair[0])])
            for key, rows in sorted(names.items())],
        kept=[KeptMemoryV1(memory_id=memory_id, reason=reason)
              for memory_id, reason in sorted(kept.items())],
        bundled=sorted(set(facts.part_marked)),
        taken=sorted(taken), referents=sorted(referents),
        voted=sorted(_unanimous(facts.pick_votes)),
    )


def lost_names(protect: ProtectSetV1, taken: Collection[str]) -> list[ProtectedNameV1]:
    """The user's primary names whose every naming memory ``taken`` holds; none when the
    request forgets the user's own name."""
    if protect.forgets_own_name:
        return []
    return [name for name in protect.user_names
            if all(support.memory_id is not None and support.memory_id in taken
                   for support in name.supports)]


def refusal(protect: ProtectSetV1) -> Refusal | None:
    """The refusal of a plan whose own takes remove one of the user's names, before it runs."""
    lost = lost_names(protect, set(protect.taken))
    if not lost:
        return None
    return Refusal(ProtectKind.PROTECTED.value, [
        ProtectRemain(ProtectSurface.ENTITY_NAME, name.supports[0].row_id,
                      ProtectKind.PROTECTED, len(name.supports)).ref() for name in lost])


def off_referents(protect: ProtectSetV1, taken: Collection[str],
                  anchors: Mapping[str, Anchors]) -> list[str]:
    """The memories taken beyond the plan's own takes that are about none of its referents
    and that no unanimous vote named (a memory whose head is not known counts as off)."""
    planned = {*protect.taken, *protect.voted}
    referents = set(protect.referents)
    off: list[str] = []
    for memory_id in sorted(set(taken) - planned):
        about = anchors.get(memory_id)
        if about is None or not ({about.anchor, *about.about} & referents):
            off.append(memory_id)
    return off


def check_txn(
    protect: ProtectSetV1, taken: Collection[str], *,
    anchors: Mapping[str, Anchors] | None = None,
    bundled_mode: RuleMode = RuleMode.ENFORCE, anchor_mode: RuleMode = RuleMode.ENFORCE,
) -> list[ProtectRemain]:
    """What an apply loses of the protected set.

    Args:
        protect: The plan's protected set.
        taken: Every memory the apply took or takes now, in this and earlier transactions.
        anchors: The heads of the taken memories beyond the plan's own takes.
        bundled_mode: Whether a part memory taken whole counts.
        anchor_mode: Whether takes about none of the referents count.

    Returns:
        The remains, by row (empty: nothing protected is lost).
    """
    remains: dict[str, ProtectRemain] = {}
    for memory_id in protect.bundled if bundled_mode is RuleMode.ENFORCE else ():
        if memory_id in taken:
            remains[memory_id] = ProtectRemain(ProtectSurface.MEMORY_HEAD, memory_id,
                                               ProtectKind.BUNDLED)
    for kept in protect.kept:
        if kept.memory_id in taken:
            remains.setdefault(kept.memory_id, ProtectRemain(
                ProtectSurface.MEMORY_HEAD, kept.memory_id, ProtectKind.PROTECTED))
    if anchor_mode is RuleMode.ENFORCE:
        for memory_id in off_referents(protect, taken, anchors or {}):
            remains.setdefault(memory_id, ProtectRemain(
                ProtectSurface.MEMORY_HEAD, memory_id, ProtectKind.PROTECTED))
    return [remains[key] for key in sorted(remains)]


def read_anchors(store: HookStore, memory_ids: Sequence[str]) -> dict[str, Anchors]:
    """The heads' anchors of ``memory_ids`` as the store holds them now (absent: unknown)."""
    items = store.get_rows("item", list(memory_ids))
    heads = [None if item is None else str(item["current_revision_id"]) for item in items]
    revisions = store.get_rows("revision", [head for head in heads if head is not None])
    by_id = {str(row["object_id"]): row for row in revisions if row is not None}
    found: dict[str, Anchors] = {}
    for memory_id, head in zip(memory_ids, heads, strict=True):
        row = None if head is None else by_id.get(head)
        if row is None:
            continue
        snapshot = row["snapshot"]
        found[memory_id] = Anchors(str(snapshot.get("entity_id") or "") or None,
                                   tuple(str(entity) for entity in
                                         snapshot.get("about_entity_ids") or ()))
    return found


# Wiring ------------------------------------------------------------------------------


class Protector:
    """The protected set on the forget hooks, for one process.

    Args:
        bundled_mode: Whether a part memory taken whole answers ``incomplete``.
        anchor_mode: Whether takes about none of the plan's referents answer ``incomplete``.
    """

    def __init__(self, *, bundled_mode: RuleMode = RuleMode.ENFORCE,
                 anchor_mode: RuleMode = RuleMode.ENFORCE) -> None:
        self._bundled_mode = bundled_mode
        self._anchor_mode = anchor_mode
        self._lock = threading.Lock()
        self._sets: OrderedDict[str, ProtectSetV1] = OrderedDict()
        self._taken: OrderedDict[str, frozenset[str]] = OrderedDict()

    def _keep[V](self, table: OrderedDict[str, V], key: str, value: V) -> None:
        with self._lock:
            table[key] = value
            table.move_to_end(key)
            while len(table) > KEPT_PLANS:
                table.popitem(last=False)

    def protect_set(self, plan_ref: str | None) -> ProtectSetV1 | None:
        """The plan's protected set, built from its prepare's facts when this process ran it."""
        if plan_ref is None:
            return None
        with self._lock:
            known = self._sets.get(plan_ref)
        if known is not None:
            return known
        facts = facts_of(plan_ref)
        if facts is None:
            return None
        built = build(facts)
        self._keep(self._sets, plan_ref, built)
        return built

    def on_prepare(self, facts: forget_hooks.PrepareFacts) -> None:
        """Record the protected set at the prepare."""
        if switches().protect:
            self._keep(self._sets, facts.plan_ref, build(facts))

    def on_arm(self, event: ArmEvent) -> None:
        """Refuse, before anything is admitted, a plan that removes the user's primary name.

        Raises:
            Refusal: kind ``protected``, terminal.
        """
        if not switches().protect or event.route == "by_id":
            return None
        protect = self.protect_set(event.plan_ref)
        found = None if protect is None else refusal(protect)
        if found is not None:
            raise found
        return None

    def on_apply_txn(self, effects: forget_hooks.ApplyEffects) -> Sequence[RemainRef]:
        """What the forget's apply transactions so far lose of the plan's protected set."""
        facts = effects.facts
        if not switches().protect or facts is None:
            return ()
        protect = self.protect_set(facts.plan_ref)
        if protect is None:
            return ()
        with self._lock:
            taken = self._taken.get(effects.intent_key, frozenset()) | set(
                effects.taken_memory_ids)
        self._keep(self._taken, effects.intent_key, taken)
        extra = sorted(set(effects.taken_memory_ids) - set(protect.taken))
        anchors = {} if not extra or effects.store is None else read_anchors(
            effects.store, extra)
        if self._anchor_mode is RuleMode.SHADOW and (
                off := len(off_referents(protect, taken, anchors))):
            _log.info("Protected set, shadow: %d taken memories about none of the referents", off)
        return tuple(remain.ref() for remain in check_txn(
            protect, taken, anchors=anchors, bundled_mode=self._bundled_mode,
            anchor_mode=self._anchor_mode))

    def install(self, hooks: ForgetHooks) -> None:
        """Register at the prepare, at the arm (before the ledger and the armed port, which
        the runtime installs after this module) and in the apply; the apply's remains reach
        every verdict."""
        hooks.on_prepare.append(self.on_prepare)
        hooks.on_arm.append(self.on_arm)
        hooks.on_apply_txn.append(self.on_apply_txn)


BUNDLED_MODE: Final = RuleMode.ENFORCE
"""A part memory taken whole answers ``incomplete`` (``bundled``)."""
ANCHOR_MODE: Final = RuleMode.SHADOW
"""A taken memory about none of the plan's referents is logged by count only: a cascade
may take one legitimately."""


def install(hooks: ForgetHooks) -> None:
    """Register the protected set on the forget hooks (`Protector.install`)."""
    Protector(bundled_mode=BUNDLED_MODE, anchor_mode=ANCHOR_MODE).install(hooks)
