"""Typed extension points of the forget path and of the stores and providers around it.

Each hook is a list of callables, empty by default. With every list empty the code behaves
exactly as without this module: each site builds its payload only when a hook is registered.
Modules that plug in define ``install(hooks)`` and append to these lists; the runtime calls each
``install`` once (``service/runtime.py``). No hook has an exemption or bypass parameter.

Payloads hold ids and coordinates, never stored text, unless a field says so.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, fields, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

if TYPE_CHECKING:
    from quotemem.core.identity import ContentBindingDigest
    from quotemem.store.indexed import IndexedReader
    from quotemem.store.metadata import StrictModel
    from quotemem.store.writer import CommittedRows

_log = logging.getLogger(__name__)

type Route = Literal["statement", "in_chat", "by_id"]
"""How a forget was asked: by a statement, inside a chat, or by a memory's id."""
type VerdictSite = Literal[
    "statement_confirm", "statement_spans", "statement_earlier", "statement_cascade",
    "statement_apply", "in_chat", "by_id", "service_statement", "agent_swept",
    "agent_rechecked", "agent_sweeps", "admin_withheld", "admin_secret_sweep", "rebuild",
]
"""A place that answers a forget ``verified`` or ``swept``."""
type IncompleteKind = Literal["bundled", "protected", "unchecked", "remains", "refused"]
"""Why a forget that a hook stopped answers ``incomplete``."""


# The store a hook reads -------------------------------------------------------------------
class HookStore(Protocol):
    """The store as a hook sees it: the Writer's reads and its tenant-keyed digest, and Control
    writes of the families hooks own (`CONTROL_FAMILIES`) only."""

    def bind_content(self, purpose: str, value: object) -> ContentBindingDigest: ...

    def indexed_reader(self) -> IndexedReader: ...

    def get_rows(self, kind: str, object_ids: Sequence[str]) -> list[dict[str, Any] | None]: ...

    def iter_rows(self, kind: str) -> Iterator[dict[str, Any]]: ...

    def read_logical(self, reference: str, expected_kind: str) -> StrictModel: ...

    def read_control(self, key: str) -> dict[str, Any] | None: ...

    def write_control(self, key: str, value: StrictModel) -> None:
        """Write one Control of a family in `CONTROL_FAMILIES`; any other key is refused."""
        ...

    @property
    def early_texts(self) -> Callable[[str], Iterable[tuple[str, str]]] | None:
        """(row ref, readable text) of a scope's searchable early parts; None when this store
        does not provide them (the surface is reported as not checked)."""
        ...

    @property
    def search_probe(self) -> Callable[[str, Sequence[str]], Iterable[tuple[str, str]]] | None:
        """(row ref, hit content) of a lexical-only interactive Search of the queries (no
        embedding request); None when this store does not provide it."""
        ...

    @property
    def judge_send(self) -> Callable[[Any], Any | None] | None:
        """Sends one typed judge request through the workspace's provider (its memory judge
        binding, reasoning off; every request passes the egress filters); None when the store
        has no judge."""
        ...


CONTROL_FAMILIES: set[str] = set()
"""The Control key prefixes (``<family>:``) a hook may write through `HookStore`; the runtime's
registration fills it."""


# Payloads ---------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SpanRef:
    """Bytes ``[byte_start, byte_end)`` of one Evidence part."""

    evidence_id: str
    byte_start: int
    byte_end: int


@dataclass(frozen=True, slots=True)
class Take:
    """A memory a forget plan takes: whole, or only the withheld spans of its sources."""

    memory_id: str
    revision_id: str | None
    whole: bool
    withheld: tuple[SpanRef, ...] = ()
    statement_revision_id: str | None = None
    """The revision of the taken statement the plan read, when it differs."""
    anchor_entity_id: str | None = None
    """The entity the memory is anchored to."""
    about_entity_ids: tuple[str, ...] = ()
    """The other entities the memory is about."""


@dataclass(frozen=True, slots=True)
class Kept:
    """A memory the judge kept, with the judge's reason code."""

    memory_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class PickVote:
    """The pick votes on one memory: votes for taking it, of all votes cast."""

    memory_id: str
    votes_for: int
    votes_total: int
    quote: SpanRef | None = None
    has_quote_span: bool = False


@dataclass(frozen=True, slots=True)
class UserName:
    """One of the user's names, by its name row: an opaque key, never the name."""

    name_row_id: str
    name_key: str
    naming_memory_id: str | None = None


@dataclass(frozen=True, slots=True)
class PrepareFacts:
    """What a forget's prepare decided, at the commit it read (``read_seq``, the read point)."""

    scope_kind: str
    scope_id: str
    route: Route
    plan_ref: str
    request_key: str | None
    read_seq: int
    referent_entity_ids: tuple[str, ...] = ()
    user_entity_id: str | None = None
    take: tuple[Take, ...] = ()
    withheld: tuple[SpanRef, ...] = ()
    """The sentences the plan withholds apart from any memory it takes."""
    kept: tuple[Kept, ...] = ()
    part_marked: tuple[str, ...] = ()
    pick_votes: tuple[PickVote, ...] = ()
    name_row_ids: tuple[str, ...] = ()
    secret_refs: tuple[str, ...] = ()
    user_names: tuple[UserName, ...] = ()
    forgets_own_name: bool = False
    """Whether the request forgets one of the user's own names: the request's reading
    (`OwnNameReading`), never what the plan takes."""
    store: HookStore | None = None


@dataclass(frozen=True, slots=True)
class OwnNameReading:
    """Whether a request asks to forget one of the user's own names (a names request about
    the user). The old readers give it (``core/forget_match.own_name_request``); a
    ``parse_override`` hook returns its own reading when a settled parse decides
    (`parsed`)."""

    forgets_own_name: bool


@dataclass(frozen=True, slots=True)
class ArmEvent:
    """A confirmation started: under the scope's erasure turn, at commit ``arm_seq`` (the arm
    point)."""

    scope_kind: str
    scope_id: str
    route: Route
    plan_ref: str
    arm_seq: int
    clock_ms: int
    """The trusted clock at the arm point."""
    needles: tuple[str, ...] = ()
    """The plan's forgotten forms opened at the arm point (text), as the hooks registered earlier
    found them (`ArmResult.needles`)."""
    user_folded_names: tuple[str, ...] = ()
    """The user's names, folded (text)."""
    store: HookStore | None = None


@dataclass(frozen=True, slots=True)
class RowRef:
    """One stored row: its table, id and the commit that wrote it."""

    table: str
    object_id: str
    seq: int


@dataclass(frozen=True, slots=True)
class GHit:
    """A row of the delta that holds a forgotten form of the general class (``needle_id``)."""

    needle_id: str
    row_ref: str
    row_seq: int


@dataclass(frozen=True, slots=True)
class ReferenceFact:
    """A fact of the plan's reference set, by id, with its vector when there is one."""

    fact_id: str
    statement_digest: str
    embedding: tuple[float, ...] | None = None
    embedding_space: str | None = None


class Masker(Protocol):
    """Masks the forgotten forms in a row's text (the kernel's views), for a masked judge."""

    def __call__(self, row_ref: str, text: str) -> str: ...

    def shows(self, text: str) -> bool:
        """Whether ``text`` still shows a forgotten form: such a text is never sent."""
        ...


@dataclass(frozen=True, slots=True)
class ArmResult:
    """What an ``on_arm`` hook found at the arm point, passed on to ``prejudge``."""

    g_hits: tuple[GHit, ...] = ()
    reference_facts: tuple[ReferenceFact, ...] = ()
    delta_rows: tuple[RowRef, ...] = ()
    masker: Masker | None = None
    needles: tuple[str, ...] = ()
    """The forgotten forms this hook opened (text), passed to the hooks after it."""
    applied: bool = False
    """Whether the plan's apply already ran (a confirmation sent again)."""


@dataclass(frozen=True, slots=True)
class PrejudgeInput:
    """Everything a judgment between the arm point and the apply reads."""

    facts: PrepareFacts | None
    """The prepare's facts, when this process kept them (`facts_of`)."""
    arm_seq: int
    store_version: int
    entity_closure: tuple[str, ...]
    """The referent entities with the ones merged into them or held apart from them."""
    pick_rows: tuple[str, ...]
    g_hits: tuple[GHit, ...]
    masker: Masker | None
    reference_facts: tuple[ReferenceFact, ...]
    delta_rows: tuple[RowRef, ...]
    """The rows written after the read point, up to the arm point."""
    applied: bool
    """Whether the apply already ran (a resent confirmation)."""
    store: HookStore | None = None


@dataclass(frozen=True, slots=True)
class Judgment:
    """One prejudge answer about one delta row."""

    row_ref: str
    row_seq: int
    needle_id: str
    outcome: Literal["clear", "remain"]
    remain_kind: str | None = None


@dataclass(frozen=True, slots=True)
class RemainRef:
    """What keeps a forget from being complete: ids and counts, never text."""

    surface: str
    row_ref: str
    kind: str
    count: int = 1


@dataclass(frozen=True, slots=True)
class ApplyEffects:
    """What one transaction of a forget's apply is about to commit (``phase``: the erasure
    phase it records)."""

    facts: PrepareFacts | None
    scope_id: str
    intent_key: str
    phase: str
    taken_memory_ids: tuple[str, ...]
    withheld: tuple[SpanRef, ...]
    revisions_written: tuple[str, ...]
    name_rows_removed: tuple[str, ...]
    entity_changes: tuple[str, ...]
    judgments: tuple[Judgment, ...] = ()
    store: HookStore | None = None


class Refusal(Exception):
    """Raised by an ``on_apply_txn`` hook: the apply does not commit and the forget answers a
    terminal ``incomplete`` of ``kind`` (never a retryable code)."""

    def __init__(self, kind: IncompleteKind, remains: Sequence[RemainRef] = ()) -> None:
        super().__init__(kind)
        self.kind: IncompleteKind = kind
        self.remains: tuple[RemainRef, ...] = tuple(remains)


@dataclass(frozen=True, slots=True)
class Veto:
    """A hook's verdict on a ``verified`` or ``swept`` answer."""

    clear: bool = True
    remains: tuple[RemainRef, ...] = ()
    kind: IncompleteKind | None = None


VETO_CLEAR = Veto()


@dataclass(frozen=True, slots=True)
class VerdictInput:
    """A site about to answer ``verified`` or ``swept``."""

    site: VerdictSite
    route: Route | None
    scope_id: str | None
    plan_ref: str | None
    memory_ids: tuple[str, ...]
    facts: PrepareFacts | None = None
    fence_seq: int | None = None
    """The commit the plan's fence recorded, when the plan has one."""
    store: HookStore | None = None


@dataclass(frozen=True, slots=True)
class Rewording:
    """A memory's statement replaced by a substitution, by id."""

    memory_id: str
    substitution: str
    """The new statement (text)."""


@dataclass(frozen=True, slots=True)
class ApplyRequest:
    """What a plan executor asks the apply to do, all by id."""

    take: tuple[str, ...] = ()
    withheld: tuple[SpanRef, ...] = ()
    rewordings: tuple[Rewording, ...] = ()
    asks: tuple[str, ...] = ()
    which_one: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanInput:
    """The forget request a planner plans."""

    scope_id: str
    route: Route
    request_ref: str
    """The request's own reference: ``<client session>:<request id>``."""
    read_seq: int
    statements: tuple[str, ...]
    """The request's statements (text)."""
    store: HookStore | None = None


@dataclass(frozen=True, slots=True)
class AnchorSlot:
    """A slot of a row about to be written that names an entity, with the resolved one."""

    row_ref: str
    slot: str
    entity_id: str | None


@dataclass(frozen=True, slots=True)
class CandidateSlots:
    """An extraction candidate a component commit writes: where the extraction reply put it,
    and the entity each anchor slot of its proposal resolved to, in slot order."""

    position_key: tuple[str, int, int]
    """(owner run id, unit number, position)."""
    extraction_ref: str
    position: int
    anchors: tuple[str | None, ...]


@dataclass(frozen=True, slots=True)
class CommitFieldsInput:
    """The rows a commit is about to write, for field builders (run before the transaction)."""

    scope_id: str
    rows: tuple[RowRef, ...]
    anchors: tuple[AnchorSlot, ...]
    quote_text: Callable[[SpanRef], str]
    """Reads the text of a quote span (text, for builders that need it)."""
    user_names: Callable[[], tuple[str, ...]]
    """Reads the user's names (text), when a builder needs them."""
    candidates: tuple[CandidateSlots, ...] = ()
    """The candidates of a component commit (empty for any other commit)."""
    revision_positions: Mapping[str, tuple[str, int, int]] = field(
        default_factory=dict[str, tuple[str, int, int]])
    """By revision row ref, the position of the candidate it writes, when that candidate's row
    is in the same commit."""
    written: tuple[tuple[str, Mapping[str, object]], ...] = ()
    """The post-image of every row the commit writes, by kind, in write order (entity and
    entity_name rows with their mint keys, items, revisions, candidates with their proposal
    refs)."""
    store: HookStore | None = None
    """The store, for reads (a builder writes nothing itself)."""


@dataclass(frozen=True, slots=True)
class FilterMessage:
    """One message an Add is about to store, whole: its parts joined across part cuts."""

    row_refs: tuple[str, ...]
    """The rows that hold its parts, in order."""
    text: str
    """The whole message (text)."""
    role: str
    received_at: int
    message_date: int | None
    """The date the message carries, when it differs from its receipt."""
    byte_start: int = 0
    """The message byte where ``text`` starts (its first part's ``byte_start``)."""
    part_bytes: tuple[tuple[int, int], ...] = ()
    """Each part's ``[byte_start, byte_end)`` in the message, in ``row_refs`` order."""


@dataclass(frozen=True, slots=True)
class CommitFilterInput:
    """The user text a commit is about to write (text), by row and by whole message."""

    scope_id: str
    texts: Mapping[str, str]
    messages: tuple[FilterMessage, ...] = ()
    add_mode: str | None = None
    """The Add's mode (``agent``, ``lean-local`` or ``full``): the workspace's configured one."""
    run_id: str | None = None
    """The Add's run, which withholds what the filters return."""
    store: HookStore | None = None
    """The store, for reads (a filter writes nothing itself)."""


@dataclass(frozen=True, slots=True)
class LocalInput:
    """The forget answer whose ``local`` field a hook fills."""

    route: Route
    scope_id: str
    plan_ref: str | None


type LocalValue = Literal["checked", "unchecked", "hits"]


@dataclass(frozen=True, slots=True)
class SentenceParse:
    """What an Add does with the facts of one sentence the request readers picked in a fresh
    user source: none stored (``refuses``: a settled request), stored hidden from recall
    (``hidden``: an unsettled parse), or stored (neither)."""

    start: int
    end: int
    """The sentence's characters in its source's text."""
    refuses: bool = False
    hidden: bool = False
    decision_id: str | None = None


@dataclass(frozen=True, slots=True)
class AddParseInput:
    """The fresh user sources of one Add's unit, before its admission (text)."""

    scope_id: str
    sources: tuple[tuple[str, str, Callable[[int, int], Sequence[object] | None]], ...]
    """(source id, text, span map) of each fresh source the user wrote; the span map gives
    the stored message spans of a range of the text (None where it covers withheld text)."""
    send: Callable[[Any], Any | None] | None = None
    """The judge transport of one typed call; None when the unit has none."""
    bind: Callable[[str, object], str] | None = None
    """The workspace's keyed digest; None when the unit has none."""


# Hook signatures ----------------------------------------------------------------------------
type OnPrepare = Callable[[PrepareFacts], None]
type ParseOverride = Callable[[str, object, HookStore | None, str | None], object | None]
"""(the request text, the old reader's result, the store, the user's previous message) -> None
for the old value, or a value of the old reader's own result type."""
type AddParse = Callable[[AddParseInput], Mapping[str, tuple[SentenceParse, ...]] | None]
"""-> by source id, the parsed sentences of a unit's fresh user sources; None for none."""
type PlanOverride = Callable[[PlanInput], object | None]
type PlanExecutor = Callable[[object], ApplyRequest]
type OnArm = Callable[[ArmEvent], ArmResult | None]
type Prejudge = Callable[[PrejudgeInput], Sequence[Judgment]]
type OnApplyTxn = Callable[[ApplyEffects], Sequence[RemainRef]]
type VerdictVeto = Callable[[VerdictInput], Veto]
type VerdictAuthority = Callable[[VerdictInput, bool], Veto]
type RowUpdates = Mapping[str, Mapping[str, object]]
"""By row ref (``<kind>:<object id>``), field values to write with that row."""
type CommitFields = Callable[[CommitFieldsInput], RowUpdates]
"""-> the optional field values of the rows; a value the row's model refuses is dropped."""
type WithheldRanges = Mapping[str, Sequence[tuple[int, int]]]
"""By row ref (``evidence:<object id>``), message byte ranges ``[start, end)`` to withhold."""
type CommitFilter = Callable[[CommitFilterInput], WithheldRanges]
"""-> the message bytes to withhold, by row. The commit withholds them beside the row's own
withheld spans (their union, as ``memory_commit.withhold_spans`` keeps them) as
``restated_forgotten`` under the Add's run, filled and sealed in the same commit."""
type PublishedListener = Callable[[CommittedRows], None]
type EgressFilter = Callable[[str, dict[str, object]], dict[str, object]]
"""(request path, request body) -> the body to send."""
type RecallFilter = Callable[[str, tuple[str, ...]], frozenset[str]]
"""(scope id, the memory ids a read path is about to return) -> the ones to leave out."""
type LocalState = Callable[[LocalInput], LocalValue | None]


@dataclass(slots=True)
class ForgetHooks:
    """The registry: one list per hook, empty by default."""

    on_prepare: list[OnPrepare] = field(default_factory=list[OnPrepare])
    parse_override: list[ParseOverride] = field(default_factory=list[ParseOverride])
    add_parse: list[AddParse] = field(default_factory=list[AddParse])
    plan_override: list[PlanOverride] = field(default_factory=list[PlanOverride])
    plan_executor: list[PlanExecutor] = field(default_factory=list[PlanExecutor])
    on_arm: list[OnArm] = field(default_factory=list[OnArm])
    prejudge: list[Prejudge] = field(default_factory=list[Prejudge])
    on_apply_txn: list[OnApplyTxn] = field(default_factory=list[OnApplyTxn])
    verdict_veto: list[VerdictVeto] = field(default_factory=list[VerdictVeto])
    verdict_authority: list[VerdictAuthority] = field(default_factory=list[VerdictAuthority])
    commit_fields: list[CommitFields] = field(default_factory=list[CommitFields])
    commit_filters: list[CommitFilter] = field(default_factory=list[CommitFilter])
    published_listeners: list[PublishedListener] = field(
        default_factory=list[PublishedListener])
    egress_filters: list[EgressFilter] = field(default_factory=list[EgressFilter])
    recall_filters: list[RecallFilter] = field(default_factory=list[RecallFilter])
    local_state: list[LocalState] = field(default_factory=list[LocalState])

    def empty(self) -> bool:
        """Whether no hook is registered."""
        return not any(getattr(self, hook.name) for hook in fields(self))


HOOKS = ForgetHooks()
"""The process's registry. Sites read it; ``install`` functions append to it."""


# Dispatch used by the sites -------------------------------------------------------------------
_FACTS: OrderedDict[str, PrepareFacts] = OrderedDict()
_FACTS_KEPT = 4096
_FACTS_LOCK = threading.Lock()
_COMPONENT: ContextVar[tuple[CandidateSlots, ...]] = ContextVar("forget_component", default=())


@contextmanager
def component_slots(slots: tuple[CandidateSlots, ...]) -> Iterator[None]:
    """Make ``slots`` the candidates of the commits made in the ``with`` body
    (`CommitFieldsInput.candidates`)."""
    token = _COMPONENT.set(slots)
    try:
        yield
    finally:
        _COMPONENT.reset(token)


def component_candidates() -> tuple[CandidateSlots, ...]:
    """The candidates `component_slots` set for this context."""
    return _COMPONENT.get()


_RUNNING: ContextVar[tuple[PrepareFacts | None, tuple[Judgment, ...]]] = ContextVar(
    "forget_running", default=(None, ()))


def prepared(facts: PrepareFacts) -> None:
    """Tell every ``on_prepare`` hook what a prepare decided, and keep the facts for the
    confirmation in this process (`facts_of`)."""
    with _FACTS_LOCK:
        _FACTS[facts.plan_ref] = facts
        _FACTS.move_to_end(facts.plan_ref)
        while len(_FACTS) > _FACTS_KEPT:
            _FACTS.popitem(last=False)
    for hook in HOOKS.on_prepare:
        hook(facts)


def wants_facts() -> bool:
    """Whether a registered hook reads a prepare's facts (sites build them only then)."""
    return bool(HOOKS.on_prepare or HOOKS.on_arm or HOOKS.prejudge or HOOKS.on_apply_txn
                or HOOKS.verdict_veto or HOOKS.verdict_authority)


def facts_of(plan_ref: str | None) -> PrepareFacts | None:
    """The facts of the plan's prepare, when this process ran it."""
    if plan_ref is None:
        return None
    with _FACTS_LOCK:
        return _FACTS.get(plan_ref)


def running() -> tuple[PrepareFacts | None, tuple[Judgment, ...]]:
    """The facts and the prejudge judgments of the forget this context runs
    (`forget_sequence`)."""
    return _RUNNING.get()


@contextmanager
def run_of(facts: PrepareFacts | None, judgments: tuple[Judgment, ...]) -> Iterator[None]:
    """Make ``facts`` and ``judgments`` this context's (`running`) while the forget runs."""
    token = _RUNNING.set((facts, judgments))
    try:
        yield
    finally:
        _RUNNING.reset(token)


def parsed[T](request: str, old: T, *, store: HookStore | None = None,
              previous: str | None = None) -> T:
    """The request reading to use: the first override's value, else the old reader's."""
    for hook in HOOKS.parse_override:
        value = hook(request, old, store, previous)
        if value is not None:
            return cast(T, value)  # an override returns the old reader's own type
    return old


def add_parsed(request: AddParseInput) -> dict[str, tuple[SentenceParse, ...]]:
    """By source id, the parsed sentences of a unit's fresh user sources; empty with no hook."""
    for hook in HOOKS.add_parse:
        value = hook(request)
        if value is not None:
            return dict(value)
    return {}


_PLANS: OrderedDict[str, ApplyRequest] = OrderedDict()


def planned(request: PlanInput) -> ApplyRequest | None:
    """The executor's request for the first plan an override returns; None keeps the old
    path. A plan with no registered executor keeps the old path too. A planned forget by
    statement is kept for its confirmation (`plan_for`)."""
    if not HOOKS.plan_executor:
        return None
    for hook in HOOKS.plan_override:
        plan = hook(request)
        if plan is not None:
            applied = HOOKS.plan_executor[0](plan)
            if request.route == "statement":
                with _FACTS_LOCK:
                    _PLANS[f"{request.scope_id}:{request.request_ref}"] = applied
                    while len(_PLANS) > _FACTS_KEPT:
                        _PLANS.popitem(last=False)
            return applied
    return None


def plan_for(scope_id: str, request_ref: str) -> ApplyRequest | None:
    """The executor's request a prepare of this request kept (`planned`)."""
    with _FACTS_LOCK:
        return _PLANS.get(f"{scope_id}:{request_ref}")


def armed(event: ArmEvent) -> tuple[ArmResult, ...]:
    """Tell every ``on_arm`` hook, in registration order, that a confirmation started; what
    they found at the arm point. Each hook sees the forms the hooks before it opened."""
    found: list[ArmResult] = []
    for hook in HOOKS.on_arm:
        result = hook(event)
        if result is not None:
            found.append(result)
            if result.needles:
                event = replace(event, needles=(*event.needles, *result.needles))
    return tuple(found)


def prejudged(request: PrejudgeInput) -> tuple[Judgment, ...]:
    """Every ``prejudge`` hook's judgments, in registration order."""
    return tuple(judgment for hook in HOOKS.prejudge for judgment in hook(request))


def in_apply(effects: ApplyEffects) -> tuple[RemainRef, ...]:
    """Run the ``on_apply_txn`` hooks inside the apply transaction. A hook may raise
    `Refusal`; the remains the others return are collected."""
    return tuple(remain for hook in HOOKS.on_apply_txn for remain in hook(effects))


_APPLIED: ContextVar[list[RemainRef] | None] = ContextVar("forget_applied", default=None)


@contextmanager
def applying() -> Iterator[None]:
    """Keep the remains the ``on_apply_txn`` hooks return for the forgets of the ``with`` body
    (`applied`): the verdicts given in it see them (`verdict`)."""
    token = _APPLIED.set([])
    try:
        yield
    finally:
        _APPLIED.reset(token)


def applied(remains: Sequence[RemainRef]) -> None:
    """Keep the remains of an apply transaction that committed, for this context's verdicts."""
    kept = _APPLIED.get()
    if kept is not None:
        kept.extend(remain for remain in remains if remain not in kept)


def applied_remains() -> tuple[RemainRef, ...]:
    """The remains this context's committed apply transactions returned (`applying`)."""
    kept = _APPLIED.get()
    return () if kept is None else tuple(kept)


PER_TARGET_SITES: frozenset[VerdictSite] = frozenset({
    "statement_apply", "statement_spans", "statement_earlier", "statement_cascade"})
"""Verdict sites that answer one target of a plan, not the plan: they keep their own answer,
and the remains of the plan's apply transactions answer only the plan's site (a target's own
outcome never turns ``left_readable`` for them, so they never change what the plan takes)."""


def verdict_wanted(site: VerdictSite) -> bool:
    """Whether a verdict site asks `verdict`: a verdict hook is registered, or an apply
    transaction of this context returned remains and the site answers the whole plan."""
    return bool(HOOKS.verdict_veto or HOOKS.verdict_authority
                or (site not in PER_TARGET_SITES and applied_remains()))


def verdict(request: VerdictInput, old: bool) -> Veto:
    """The final verdict of a site that would answer ``verified``/``swept`` when ``old``.

    With no hook it is ``old``. A registered authority replaces ``old``; every veto is ANDed
    after it. The remains of every hook that did not clear are returned together, with the
    remains this context's apply transactions returned (`applied_remains`): any stops it."""
    left = () if request.site in PER_TARGET_SITES else applied_remains()
    if not HOOKS.verdict_veto and not HOOKS.verdict_authority:
        if left:
            return Veto(clear=False, remains=left)
        return VETO_CLEAR if old else Veto(clear=False)
    answers = [authority(request, old) for authority in HOOKS.verdict_authority[:1]]
    if not answers:
        answers.append(VETO_CLEAR if old else Veto(clear=False))
    answers += [veto(request) for veto in HOOKS.verdict_veto]
    if left:
        answers.append(Veto(clear=False, remains=left))
    stopped = [answer for answer in answers if not answer.clear]
    if not stopped:
        return VETO_CLEAR
    kinds: list[IncompleteKind] = [answer.kind for answer in stopped if answer.kind is not None]
    kind = kinds[0] if kinds else None
    return Veto(clear=False, remains=tuple(r for answer in stopped for r in answer.remains),
                kind=kind)


def commit_fields(request: CommitFieldsInput) -> dict[str, dict[str, object]]:
    """The field values the builders give, by row. A builder that raises gives none; the
    commit goes on without its fields."""
    fields: dict[str, dict[str, object]] = {}
    for builder in HOOKS.commit_fields:
        try:
            built = builder(request)
        except Exception:  # a builder never aborts the commit
            _log.warning("A commit field builder failed; its fields are dropped", exc_info=True)
            continue
        for row_ref, values in built.items():
            fields.setdefault(row_ref, {}).update(values)
    return fields


def commit_filtered(request: CommitFilterInput) -> dict[str, tuple[tuple[int, int], ...]]:
    """The message byte ranges every ``commit_filters`` hook withholds, by row: their union,
    sorted; an empty range is dropped."""
    found: dict[str, set[tuple[int, int]]] = {}
    for hook in HOOKS.commit_filters:
        for row_ref, ranges in hook(request).items():
            found.setdefault(row_ref, set()).update(
                (start, end) for start, end in ranges if end > start)
    return {row_ref: tuple(sorted(ranges)) for row_ref, ranges in found.items() if ranges}


def published(rows: CommittedRows) -> None:
    """Tell every listener what a commit published. A listener's error never reaches the
    publisher."""
    for listener in HOOKS.published_listeners:
        try:
            listener(rows)
        except Exception:  # a listener cannot raise into the publisher
            _log.warning("A published-rows listener failed", exc_info=True)


def egress(path: str, body: dict[str, object]) -> dict[str, object]:
    """The request body after every egress filter (no exemption)."""
    for hook in HOOKS.egress_filters:
        body = hook(path, body)
    return body


def recall_hidden(scope_id: str, memory_ids: tuple[str, ...]) -> frozenset[str]:
    """The memory ids the ``recall_filters`` leave out of a read path's answer."""
    return frozenset(memory_id for hook in HOOKS.recall_filters
                     for memory_id in hook(scope_id, memory_ids))


def local(request: LocalInput) -> LocalValue | None:
    """The ``local`` field of a forget answer; None (absent) with no hook registered."""
    return HOOKS.local_state[0](request) if HOOKS.local_state else None
