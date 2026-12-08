"""One planner over ids: a forget request becomes a plan of ids, spans and substitutions.

`make` runs, for one request keyed by its ``request_key``:

1. **Ask** (`forget.ask`): what kind is asked and which entities, over a menu of ids.
   A kind or referent the votes do not settle answers "which one?"; nothing is taken.
2. **Contested** referents: an entity whose recorded mentions disagree on its type or on
   the user's tie to it (`PlanContext.contested`) answers "which one?".
3. **Tie uniqueness**: a whole entity is taken through a tie ("forget my sister") only when
   the request holds one of its stored names, or exactly one entity holds that tie and
   type; otherwise "which one?".
4. **Closure** (`forget.closure`): the memories taken, reworded, withheld and offered.
5. **Protection**: a protected memory is offered, never taken or reworded.
6. **Outcome**: apply; or apply and answer ``incomplete`` when a memory states the asked
   part with something else and no recorded span of it (``bundled``) or the structure in
   reach is not complete (``no_structure``).

When the ask settles the referents but not the kind, and the request parse names several
narrow kinds in doubt (names, tie, attribute, value), the plan takes the union of their
closures (``kind_union``); a whole entity or a fact is never taken on doubt.

The ``fact`` kind is the pick's (`PlanV1.outcome` ``pick``): the planner leaves it to it.
`install` registers the planner on the forget hooks.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Protocol

from pydantic import Field

from quotemem.decide.records import DecisionRecordV1, VoteV1
from quotemem.decide.typed_call import Bind, Send
from quotemem.forget.ask import AskDecision, AskRequest, Card, ask
from quotemem.forget.closure import (
    Ask,
    RequestKind,
    StructureIndex,
    TakeSet,
    close,
    close_union,
)
from quotemem.forget.placeholders import Language
from quotemem.store.metadata import StrictModel

PLAN_KIND: Final = "forget_plan_v3"
"""The record kind of `PlanV1`."""
MAX_PLAN_IDS: Final = 4096

type Outcome = Literal["apply", "which_one", "unclear", "pick", "nothing"]
APPLY: Final = "apply"
WHICH_ONE: Final = "which_one"
UNCLEAR: Final = "unclear"
PICK: Final = "pick"
NOTHING: Final = "nothing"
"""The outcomes, by name."""
ENTITY: Final = "entity"
NAMES: Final = "names"
TIE: Final = "tie"
ATTRIBUTE: Final = "attribute"
VALUE: Final = "value"
FACT: Final = "fact"
"""The request kinds, by name."""
_EN: Final = "en"
type Reason = Literal["bundled", "no_structure", "protected", "contested", "tie_not_unique",
                      "kind_union", "value_unquoted"]

_Id = Annotated[str, Field(min_length=1, max_length=256)]


class TakeV1(StrictModel):
    """A memory taken whole, at the revision read."""

    memory_id: _Id
    revision_id: _Id


class WithheldV1(StrictModel):
    """Message bytes withheld."""

    evidence_id: _Id
    byte_start: Annotated[int, Field(ge=0)]
    byte_end: Annotated[int, Field(ge=1)]


class ReplaceV1(StrictModel):
    """One replaced statement span and its placeholder key."""

    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=1)]
    key: Annotated[str, Field(min_length=1, max_length=64)]


class SubstitutionV1(StrictModel):
    """A rewording by substitution, by spans and keys only: the Writer recomputes it."""

    memory_id: _Id
    revision_id: _Id
    language: Language = _EN
    replaced: Annotated[list[ReplaceV1], Field(min_length=1, max_length=64)]


class PlanV1(StrictModel):
    """A plan over ids (module docstring); no text.

    Attributes:
        request_key: The request it answers.
        plan_seq: The commit sequence the plan read.
        kind: The asked kind; None when the ask did not settle it.
        referents: The entity ids asked.
        take: Memories taken whole.
        withheld: Message bytes withheld.
        substitutions: Memories reworded.
        offered: Memories offered, never taken.
        which_one: Entity ids to ask "which one?" about.
        outcome: What happens.
        reasons: Why the answer will be ``incomplete`` though the plan applies.
        decisions: The decision records the plan rests on.
    """

    request_key: _Id
    plan_seq: Annotated[int, Field(ge=0)]
    kind: RequestKind | None
    referents: Annotated[list[_Id], Field(max_length=64)] = []
    take: Annotated[list[TakeV1], Field(max_length=MAX_PLAN_IDS)] = []
    withheld: Annotated[list[WithheldV1], Field(max_length=MAX_PLAN_IDS)] = []
    substitutions: Annotated[list[SubstitutionV1], Field(max_length=MAX_PLAN_IDS)] = []
    offered: Annotated[list[_Id], Field(max_length=MAX_PLAN_IDS)] = []
    which_one: Annotated[list[_Id], Field(max_length=64)] = []
    outcome: Outcome
    reasons: Annotated[list[Reason], Field(max_length=8)] = []
    decisions: Annotated[list[_Id], Field(max_length=16)] = []


type Plan = PlanV1


@dataclass(frozen=True, slots=True)
class PlanRequest:
    """What the planner reads of a request.

    Attributes:
        request_key: The request's key.
        text: The user's words.
        previous: The user's message before them.
        kinds: The kinds the request parse names; several when it is in doubt.
        values: The values the request asks to forget, as its own words quote them (a
            number, an address): a stored slot with exactly these bytes is taken.
        own_names: The request parse reads a request about the user's own names (the
            user is then a menu entry).
    """

    request_key: str
    text: str
    previous: str | None = None
    kinds: tuple[RequestKind, ...] = ()
    values: tuple[str, ...] = ()
    own_names: bool = False


class PlanContext(Protocol):
    """What one plan reads, built by the wiring."""

    @property
    def store_version(self) -> int: ...

    @property
    def index(self) -> StructureIndex: ...

    @property
    def send(self) -> Send: ...

    @property
    def bind(self) -> Bind: ...

    def menu(self, request: PlanRequest) -> Sequence[Card]:
        """The ask's menu: never the user, except for a request of the user's own names."""
        ...

    def contested(self, entity_id: str) -> bool:
        """The entity's recorded mentions disagree on its type or on the user's tie."""
        ...

    def named_in(self, entity_id: str, text: str) -> bool:
        """The request holds one of the entity's stored names or as-written spellings."""
        ...

    def tie_holders(self, entity_id: str) -> int:
        """How many entities hold the user's tie and type that this entity holds."""
        ...

    def protected(self, memory_ids: Sequence[str]) -> frozenset[str]:
        """Which of these memories the protected set keeps."""
        ...

    def recorded(self, request_key: str) -> Sequence[VoteV1]:
        """The ask votes recorded for the request (a resumed operation); none otherwise."""
        ...

    def keep(self, record: DecisionRecordV1, calls: int) -> None:
        """Store a decision's record (artifact ``decision_record``) and count its calls."""
        ...

    def value_key(self, text: str) -> str:
        """The keyed digest of a value's bytes, as the index keys stored value slots."""
        ...


def _ask(decision: AskDecision) -> Ask | None:
    if decision.outcome in (WHICH_ONE, UNCLEAR) or decision.kind is None:
        return None
    return Ask(decision.kind, decision.entities, decision.attribute, (), decision.tie)


def _plan(request: PlanRequest, ctx: PlanContext, decision: AskDecision, outcome: Outcome,
          *, which: Sequence[str] = (), closure: TakeSet | None = None,
          reasons: Sequence[Reason] = (), protected: frozenset[str] = frozenset()) -> PlanV1:
    taken = closure or TakeSet()
    keep = [(memory, revision) for memory, revision in taken.take if memory not in protected]
    reworded = [s for s in taken.reword if s.memory_id not in protected]
    offered = sorted({*taken.offered, *taken.bundled, *protected})
    return PlanV1(
        request_key=request.request_key, plan_seq=ctx.store_version, kind=decision.kind,
        referents=list(decision.entities),
        take=[TakeV1(memory_id=m, revision_id=r) for m, r in keep],
        withheld=[WithheldV1(evidence_id=q.evidence_id, byte_start=q.byte_start,
                             byte_end=q.byte_end) for q in taken.withheld],
        substitutions=[SubstitutionV1(
            memory_id=s.memory_id, revision_id=s.revision_id, language=s.language,
            replaced=[ReplaceV1(start=r.start, end=r.end, key=r.key) for r in s.replaced])
            for s in reworded],
        offered=offered, which_one=list(which), outcome=outcome, reasons=list(reasons),
        decisions=[] if decision.decision_id is None else [decision.decision_id])


def make(request: PlanRequest, ctx: PlanContext) -> PlanV1:
    """Plan one request (module docstring). A resumed operation reads its recorded ask
    votes back (`PlanContext.recorded`) and asks nothing again."""
    menu = ctx.menu(request)
    decision = ask(menu, AskRequest(request.text, request.previous),
                   ctx.recorded(request.request_key), send=ctx.send,
                   bind=ctx.bind, operation=request.request_key,
                   store_version=ctx.store_version, user_id=ctx.index.user_id,
                   keep=ctx.keep)
    if decision.outcome == UNCLEAR:
        union = _union(request, decision)
        if not union or any(ctx.contested(entity) for entity in decision.entities):
            return _plan(request, ctx, decision, "unclear", which=decision.candidates)
        return _applied(request, ctx, decision, close_union(union, ctx.index), ["kind_union"])
    if decision.outcome == "which_one":
        return _plan(request, ctx, decision, "which_one", which=decision.candidates)
    asked = _ask(decision)
    if asked is None:
        return _plan(request, ctx, decision, "unclear")
    if asked.kind == FACT:
        return _plan(request, ctx, decision, PICK)
    if asked.kind == VALUE:
        keys = tuple(dict.fromkeys(ctx.value_key(value) for value in request.values if value))
        if not keys:
            return _plan(request, ctx, decision, "unclear", reasons=["value_unquoted"])
        asked = Ask("value", asked.entities, asked.attribute, keys)
    elif not asked.entities:
        return _plan(request, ctx, decision, "nothing")
    contested = [entity for entity in asked.entities if ctx.contested(entity)]
    if contested:
        return _plan(request, ctx, decision, "which_one", which=contested,
                     reasons=["contested"])
    if asked.kind == ENTITY:
        unnamed = [entity for entity in asked.entities
                   if not ctx.named_in(entity, request.text) and ctx.tie_holders(entity) != 1]
        if unnamed:
            return _plan(request, ctx, decision, "which_one", which=unnamed,
                         reasons=["tie_not_unique"])
    return _applied(request, ctx, decision, close(asked, ctx.index), [])


UNION_KINDS: Final[frozenset[RequestKind]] = frozenset({NAMES, TIE, ATTRIBUTE, VALUE})
"""Kinds whose closures may be united when the ask leaves the kind in doubt: never a whole
entity, never a fact."""


def _union(request: PlanRequest, decision: AskDecision) -> list[Ask]:
    """The asks of a kind the ask did not settle, from the request parse's kinds in doubt:
    only when the referents are settled and every kind in doubt is a narrow one."""
    kinds = set(request.kinds)
    if not decision.entities or len(kinds) < 2 or not kinds <= UNION_KINDS:
        return []
    if kinds & {ATTRIBUTE, VALUE} and decision.attribute is None:
        return []
    return [Ask(kind, decision.entities, decision.attribute) for kind in sorted(kinds)]


def _applied(request: PlanRequest, ctx: PlanContext, decision: AskDecision,
             closure: TakeSet, reasons: list[Reason]) -> PlanV1:
    reach = [memory for memory, _ in closure.take] + [s.memory_id for s in closure.reword]
    protected = ctx.protected(reach)
    reasons = list(reasons)
    if closure.bundled:
        reasons.append("bundled")
    if closure.unstructured:
        reasons.append("no_structure")
    if protected:
        reasons.append("protected")
    return _plan(request, ctx, decision, "apply", closure=closure, reasons=reasons,
                 protected=protected)


def install(hooks: object) -> None:
    """Register the planner on the forget hooks (``service/forget_hooks.py``): its
    ``plan_override`` (`forget.view.plan_override`) and its ``plan_executor``
    (`forget.execute.executor`). Nothing is registered while the ``planner`` switch is off:
    the old path plans every forget and no executor stays on the hooks."""
    from quotemem.forget.execute import executor
    from quotemem.forget.view import plan_override
    from quotemem.service.forget_hooks import ForgetHooks
    from quotemem.service.forget_switches import switches

    if isinstance(hooks, ForgetHooks) and switches().planner:
        hooks.plan_override.append(plan_override)
        hooks.plan_executor.append(executor)
