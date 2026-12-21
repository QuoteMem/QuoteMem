"""The armed values of confirmed forgets, withheld in every later commit of user text.

When a forget's confirmation starts (armed at its arm point, a commit sequence), its specific values
are armed in its scope for as long as the store keeps them:

- registry secrets;
- values of at least 8 characters holding a digit or an ``@``;
- whole withheld sentences of at least 24 characters, matched whole.

They are the forms the verification kernel hands on at the arm (``ArmEvent.needles``). A
value whose fold equals a name of the user's own entity is never armed: a name said again
after a forget is a matter for the review of that later Add, never a withheld word.

The values are sealed in the store (Control family ``forget_armed``) and armed again when
the store opens (`rearm`), so a restart keeps them. The port runs inside the Writer's
commit of user text (``commit_filters``) and gives the byte ranges to withhold. The egress
guard (``providers.egress_guard``) masks the same values in every provider request. Both act
everywhere except on the ``agent`` Add mode's own exception: a user message that the
service received after the arm point, by its clock, and whose own date is after it too, goes to that
mode's review unchanged (``forget.armed_values_in_agent_restatement`` =
``follow_exception``). Mode, role, the service's clock and the message date decide it; no
caller can ask for an exemption.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Final, Protocol

from pydantic import Field

from quotemem.forget_kernel.api import NeedleKind, NeedleSetV1
from quotemem.forget_kernel.needles import NeedleBuilder, open_needles
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.service.forget_hooks import (
        ArmEvent,
        CommitFilterInput,
        FilterMessage,
        ForgetHooks,
    )
    from quotemem.store.writer import Writer

ARMED_FAMILY: Final = "forget_armed"
"""The Control family of a plan's armed values: ``forget_armed:{scope}:{plan digest}``."""


class AddMode(StrEnum):
    """The Add mode a text arrives in."""

    AGENT = "agent"
    LEAN_LOCAL = "lean-local"
    FULL = "full"


class TextRole(StrEnum):
    """Who a text is from: ``request`` is a forget request and the words it quotes."""

    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"
    SYSTEM = "system"
    REQUEST = "request"


class RestatementPolicy(StrEnum):
    """``forget.armed_values_in_agent_restatement``."""

    FOLLOW_EXCEPTION = "follow_exception"
    ARMED = "armed"



class Matcher(Protocol):
    """A multi-pattern matcher: every overlapping hit, as (start, end, needle id)."""

    def find(self, text: str) -> Iterator[tuple[int, int, str]]: ...


MatcherFactory = Callable[[Sequence[tuple[str, str]]], Matcher]
"""Builds a matcher from (needle id, needle text) pairs (the kernel's automaton)."""


class MappedView(Protocol):
    """A view of a text with an offset map: view character i comes from raw characters
    ``starts[i]`` to ``ends[i]``."""

    @property
    def text(self) -> str: ...

    @property
    def starts(self) -> Sequence[int]: ...

    @property
    def ends(self) -> Sequence[int]: ...


Folder = Callable[[str], MappedView]
"""The kernel's fold view with its offset map."""


@dataclass(frozen=True, slots=True)
class ArmedValue:
    """One armed value. Its text is never shown in a representation."""

    needle_id: str
    kind: str
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ArmedPlan:
    """The armed values of one confirmed forget.

    Attributes:
        scope_id: The scope the forget owns.
        plan_ref: The plan.
        armed_seq: The commit sequence at which it was armed.
        armed_at: The service's clock at the arm point, in milliseconds.
        values: The armed values.
    """

    scope_id: str
    plan_ref: str
    armed_seq: int
    armed_at: int
    values: tuple[ArmedValue, ...]


@dataclass(frozen=True, slots=True)
class TextUnit:
    """One text a commit or a provider request carries, with what decides its scope.

    Attributes:
        unit_id: The caller's id for the text (a message, a part, a field).
        text: The text: a whole message, its parts joined, so a value across a part
            cut is found.
        role: Who the text is from.
        received_at: When the service received it, by its clock (None: unknown).
        message_at: The message's own date (None: undated).
    """

    unit_id: str
    text: str = field(repr=False)
    role: TextRole
    received_at: int | None = None
    message_at: int | None = None


def acts_on(unit: TextUnit, *, mode: AddMode, armed_at: int,
            policy: RestatementPolicy = RestatementPolicy.FOLLOW_EXCEPTION) -> bool:
    """Whether a plan armed at ``armed_at`` withholds and masks its values in ``unit``.

    It does everywhere except in the ``agent`` mode's exception: a user message received
    after the arming by the service's clock and dated after it too.
    """
    excepted = (
        policy == RestatementPolicy.FOLLOW_EXCEPTION and mode == AddMode.AGENT
        and unit.role == TextRole.USER
        and unit.received_at is not None and unit.received_at > armed_at
        and unit.message_at is not None and unit.message_at > armed_at
    )
    return not excepted


def _merged(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for start, end in sorted(ranges):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def _byte_offsets(text: str, ranges: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Map character ranges of ``text`` to UTF-8 byte ranges."""
    marks = sorted({point for pair in ranges for point in pair})
    at: dict[int, int] = {}
    done, offset = 0, 0
    for mark in marks:
        offset += len(text[done:mark].encode("utf-8"))
        at[mark], done = offset, mark
    return [(at[start], at[end]) for start, end in ranges]


MAX_SEGMENTS: Final = 2
"""Segments a scope may hold before they are merged into one in the background."""


@dataclass(frozen=True, slots=True)
class _Armed:
    """One arming of a plan: a plan armed again gets a new generation."""

    generation: int
    plan: ArmedPlan


class _Segment:
    """The matchers of some armings' values, over the raw text and its fold."""

    def __init__(self, armings: Sequence[_Armed], build: MatcherFactory,
                 fold: Folder) -> None:
        self.generations = frozenset(arming.generation for arming in armings)
        keyed = [(f"{arming.generation}:{index}", value.text)
                 for arming in armings for index, value in enumerate(arming.plan.values)]
        self.raw = build(keyed)
        self.folded = build([(key, fold(text).text) for key, text in keyed])

    def hits(self, text: str, view: MappedView) -> Iterator[tuple[int, int, int]]:
        """(raw start, raw end, generation) of every hit in either view."""
        for start, end, key in self.raw.find(text):
            yield start, end, int(key.partition(":")[0])
        for start, end, key in self.folded.find(view.text):
            if end > start:
                yield view.starts[start], view.ends[end - 1], int(key.partition(":")[0])


@dataclass(slots=True)
class _Scope:
    live: dict[str, _Armed] = field(default_factory=dict[str, _Armed])
    segments: list[_Segment] = field(default_factory=list[_Segment])
    merging: bool = False


class ForgottenNeedles:
    """The armed values of a store's scopes, held in this process.

    Arming builds a small matcher for the plan alone, so it costs what the plan holds.
    When a scope holds more than `MAX_SEGMENTS` matchers, they are merged into one in a
    background thread; the scope is matched with the old ones until the merge is in.
    Disarming takes effect at once.

    Args:
        build: The matcher factory (the kernel's automaton).
        fold: The fold view (the kernel's ``views.fold_mapped``).
        policy: ``forget.armed_values_in_agent_restatement``.
    """

    def __init__(self, build: MatcherFactory, fold: Folder,
                 policy: RestatementPolicy = RestatementPolicy.FOLLOW_EXCEPTION) -> None:
        self._build = build
        self._fold = fold
        self._policy: RestatementPolicy = policy
        self._lock = threading.Lock()
        self._scopes: dict[str, _Scope] = {}
        self._generation = 0

    def arm(self, plan: ArmedPlan) -> None:
        """Arm a plan's values in its scope (again: replaces them)."""
        with self._lock:
            self._generation += 1
            arming = _Armed(self._generation, plan)
        segment = _Segment([arming], self._build, self._fold)
        with self._lock:
            scope = self._scopes.setdefault(plan.scope_id, _Scope())
            scope.live[plan.plan_ref] = arming
            scope.segments.append(segment)
            merge = len(scope.segments) > MAX_SEGMENTS and not scope.merging
            if merge:
                scope.merging = True
        if merge:
            threading.Thread(target=self.compact, args=(plan.scope_id,),
                             name="quotemem-armed-merge", daemon=True).start()

    def disarm(self, scope_id: str, plan_ref: str) -> None:
        """Disarm a plan whose tombstones are gone."""
        with self._lock:
            scope = self._scopes.get(scope_id)
            if scope is not None and scope.live.pop(plan_ref, None) is not None:
                live = {arming.generation for arming in scope.live.values()}
                scope.segments = [segment for segment in scope.segments
                                  if not segment.generations.isdisjoint(live)]
                if not scope.live:
                    del self._scopes[scope_id]

    def compact(self, scope_id: str) -> None:
        """Merge a scope's matchers into one (run in the background by `arm`)."""
        try:
            with self._lock:
                scope = self._scopes.get(scope_id)
                armings = [] if scope is None else list(scope.live.values())
            if not armings:
                return
            merged = _Segment(armings, self._build, self._fold)
            with self._lock:
                scope = self._scopes.get(scope_id)
                if scope is None:
                    return
                scope.segments = [merged] + [segment for segment in scope.segments
                                             if not segment.generations <= merged.generations]
        finally:
            with self._lock:
                scope = self._scopes.get(scope_id)
                if scope is not None:
                    scope.merging = False

    def armed(self, scope_id: str) -> tuple[ArmedPlan, ...]:
        """The scope's armed plans, by plan ref."""
        with self._lock:
            scope = self._scopes.get(scope_id)
            live = {} if scope is None else scope.live
            return tuple(live[key].plan for key in sorted(live))

    def scope_ids(self) -> tuple[str, ...]:
        """The scopes with an armed plan."""
        with self._lock:
            return tuple(sorted(self._scopes))

    def char_ranges(self, scope_id: str, unit: TextUnit,
                    mode: AddMode) -> list[tuple[int, int]]:
        """The merged character ranges of ``unit`` that the scope's armed values cover,
        from every plan that acts on the unit."""
        with self._lock:
            scope = self._scopes.get(scope_id)
            if scope is None or not unit.text:
                return []
            segments = list(scope.segments)
            armed_at = {arming.generation: arming.plan.armed_at
                        for arming in scope.live.values()}
        view = self._fold(unit.text)
        ranges: list[tuple[int, int]] = []
        for segment in segments:
            for start, end, generation in segment.hits(unit.text, view):
                at = armed_at.get(generation)
                if at is not None and acts_on(unit, mode=mode, armed_at=at,
                                              policy=self._policy):
                    ranges.append((start, end))
        return _merged(ranges)

    def withhold(self, scope_id: str, units: Sequence[TextUnit],
                 mode: AddMode) -> Mapping[str, list[tuple[int, int]]]:
        """The UTF-8 byte ranges to withhold in each unit of a commit of user text.

        Args:
            scope_id: The commit's scope.
            units: The texts the commit writes (each a whole message, parts joined).
            mode: The Add mode the texts arrive in.

        Returns:
            Unit id to merged byte ranges, for the units with something to withhold.
        """
        out: dict[str, list[tuple[int, int]]] = {}
        for unit in units:
            ranges = self.char_ranges(scope_id, unit, mode)
            if ranges:
                out[unit.unit_id] = _byte_offsets(unit.text, ranges)
        return out




# The store's armed values, sealed ------------------------------------------------------

_log = logging.getLogger(__name__)


class ArmedValuesV1(StrictModel):
    """A plan's armed values as the store keeps them: sealed as the kernel seals needles.

    Attributes:
        arm_seq: The commit sequence at which they were armed.
        armed_at: The service's clock at the arm point, in milliseconds.
        needles: The values, sealed under the store's key for the plan.
    """

    arm_seq: Annotated[int, Field(ge=0)]
    armed_at: Annotated[int, Field(ge=0)]
    needles: NeedleSetV1


def armed_key(scope_id: str, plan_ref: str) -> str:
    """The Control key of a plan's armed values: the plan by digest, since a plan reference
    may hold the key's separator."""
    return f"{ARMED_FAMILY}:{scope_id}:{hashlib.sha256(plan_ref.encode()).hexdigest()}"


def armable(texts: Iterable[str], user_names: Iterable[str], fold: Folder) -> list[str]:
    """The texts to arm: each once, none whose fold equals one of the user's names."""
    names = {fold(name).text for name in user_names}
    found: list[str] = []
    for text in texts:
        if text and fold(text).text not in names and text not in found:
            found.append(text)
    return found


_PORT: list[ForgottenNeedles] = []
_PORT_LOCK = threading.Lock()


def port() -> ForgottenNeedles:
    """The process's armed values, matched with the kernel's automaton and fold view."""
    with _PORT_LOCK:
        if not _PORT:
            from quotemem.forget_kernel import automaton, views

            _PORT.append(ForgottenNeedles(automaton.build, views.fold_mapped))
        return _PORT[0]


def _armed_plan(scope_id: str, record: ArmedValuesV1, needles: Iterable[tuple[str, str]],
                ) -> ArmedPlan:
    return ArmedPlan(scope_id, record.needles.plan_ref, record.arm_seq, record.armed_at,
                     tuple(ArmedValue(needle_id, NeedleKind.VALUE.value, text)
                           for needle_id, text in needles))


def on_arm(event: ArmEvent) -> None:
    """Arm the specific forms the kernel opened at the arm point, seal them in the store, keep
    them."""
    from quotemem.forget_kernel import views

    if event.store is None:
        return None
    texts = armable(event.needles, event.user_folded_names, views.fold_mapped)
    if not texts:
        return None
    builder = NeedleBuilder(event.plan_ref, event.scope_id, event.arm_seq)
    for text in texts:
        builder.add(text, NeedleKind.VALUE, event.plan_ref)
    record = ArmedValuesV1(arm_seq=event.arm_seq, armed_at=event.clock_ms,
                           needles=builder.sealed(event.store.bind_content))
    try:
        event.store.write_control(armed_key(event.scope_id, event.plan_ref), record)
    except Exception:  # the forget goes on; this process keeps them armed
        _log.warning("The armed values of a forget were not stored", exc_info=True)
    port().arm(_armed_plan(event.scope_id, record,
                           ((needle.id, needle.text) for needle in builder.needles)))
    return None


def rearm(writer: Writer) -> int:
    """Arm again, when a store opens, every plan's values the store keeps.

    A record that does not open is skipped (logged); it never stops the start.

    The process's armed values are exactly the opened store's: what another store armed in
    this process (an earlier service, a test) is disarmed first.

    Returns:
        How many plans were armed.
    """
    for scope in port().scope_ids():
        for plan in port().armed(scope):
            port().disarm(scope, plan.plan_ref)
    armed = 0
    for row in writer.iter_rows("control"):
        if str(row["key"]).partition(":")[0] != ARMED_FAMILY:
            continue
        try:
            record = ArmedValuesV1.model_validate(row["value"], strict=False)
            scope = record.needles.scope
            if (row["key"] != armed_key(scope, record.needles.plan_ref)
                    or record.arm_seq != record.needles.read_seq):
                _log.warning("An armed-values record did not match its scope, plan or sequence")
                continue
            needles = open_needles(record.needles, writer.bind_content)
        except Exception:  # an unreadable record arms nothing and never blocks the start
            _log.warning("An armed-values record did not open and was skipped", exc_info=True)
            continue
        port().arm(_armed_plan(scope, record,
                               ((needle.id, needle.text) for needle in needles)))
        armed += 1
    return armed


def _mode(value: str | None) -> AddMode:
    try:
        return AddMode(value)
    except ValueError:
        return AddMode.FULL


def _role(value: str) -> TextRole:
    try:
        return TextRole(value)
    except ValueError:
        return TextRole.SYSTEM


def _message_ranges(scope_id: str, message: FilterMessage,
                    mode: AddMode) -> dict[str, list[tuple[int, int]]]:
    unit = TextUnit("", message.text, _role(message.role), message.received_at,
                    message.received_at if message.message_date is None
                    else message.message_date)
    return _part_ranges(message, port().char_ranges(scope_id, unit, mode))


def _part_ranges(
    message: FilterMessage, ranges: Sequence[tuple[int, int]],
) -> dict[str, list[tuple[int, int]]]:
    """Map matched characters to exactly the bytes they occupy in each part."""
    if not ranges:
        return {}
    spans = [(message.byte_start + start, message.byte_start + end)
             for start, end in _byte_offsets(message.text, ranges)]
    found: dict[str, list[tuple[int, int]]] = {}
    for ref, (low, high) in zip(message.row_refs, message.part_bytes, strict=True):
        inside = [(max(start, low), min(stop, high)) for start, stop in spans
                  if start < high and stop > low]
        if inside:
            found[ref] = inside
    return found


def tool_repetitions(
    writer: Writer, scope_id: str, messages: Sequence[FilterMessage],
) -> dict[str, tuple[tuple[int, int], ...]]:
    """Withhold an external result repeating a forgotten value, never a user's restatement.

    A tool cannot reassert a fact on the user's behalf. Check the whole message
    before storing any part, using the same written forms as the forget verdict.
    A matching sentence is held across part boundaries. Independent sentences
    of the same result stay available.
    """
    from quotemem.core.recall_agent import request_sentences
    from quotemem.forget_kernel.api import NeedleClass, Surface
    from quotemem.forget_kernel.matcher import Matcher as ValueMatcher
    from quotemem.forget_kernel.needles import short_values, text_values
    from quotemem.forget_kernel.surfaces import Row
    from quotemem.store.entity_ops import TxnRows
    from quotemem.store.indexed import TombstoneRows
    from quotemem.store.withheld_bytes import opened_tombstones

    query = TombstoneRows(scope_kind="user", scope_id=scope_id, after_tombstone_seq=0)
    rows = TxnRows(writer, query.scope_kind, scope_id, 0, 0, "").pages(query)
    builder = NeedleBuilder(scope_id, scope_id, 0)
    for stone in opened_tombstones(writer, rows):
        ref, statement = stone["object_id"], stone["statement"]
        builder.add(statement, NeedleKind.STATEMENT, ref, strict=True)
        for kind, value in text_values(statement):
            builder.add(value, kind, ref)
        for value in short_values(stone):
            builder.add(value, NeedleKind.VALUE, ref, strict=True)
    if not builder.needles:
        return {}
    matcher = ValueMatcher(builder.needles)
    found: dict[str, tuple[tuple[int, int], ...]] = {}
    for message in messages:
        row = Row(Surface.EVIDENCE, message.row_refs[0], 0, message.text)
        matches = _merged((hit.start, hit.end) for hit in matcher.scan(row)
                          if hit.needle_class is NeedleClass.S)
        if not matches:
            continue
        held = list(matches)
        at = 0
        for start, end in request_sentences(message.text):
            while at < len(matches) and matches[at][1] <= start:
                at += 1
            if at == len(matches):
                break
            if matches[at][0] < end:
                held.append((start, end))
        for key, ranges in _part_ranges(message, _merged(held)).items():
            found[key] = tuple(ranges)
    return found


def withheld_ranges(request: CommitFilterInput) -> dict[str, list[tuple[int, int]]]:
    """By Evidence row, the message-coordinate byte ranges of armed values to withhold in a
    commit of user text (``commit_filters``): each message whole, its parts joined."""
    mode = _mode(request.add_mode)
    found: dict[str, list[tuple[int, int]]] = {}
    for message in request.messages:
        found.update(_message_ranges(request.scope_id, message, mode))
    return found


def _egress(path: str, body: dict[str, object]) -> dict[str, object]:
    """Mask every armed value in a provider request body (``egress_filters``)."""
    del path
    from quotemem.providers.egress_guard import mask_payload

    masked, _ = mask_payload(body, port())
    return masked


def install(hooks: ForgetHooks) -> None:
    """Register the armed values at the arm, in every commit of user text and on every provider
    request."""
    hooks.on_arm.append(on_arm)
    hooks.commit_filters.append(withheld_ranges)
    hooks.egress_filters.append(_egress)
