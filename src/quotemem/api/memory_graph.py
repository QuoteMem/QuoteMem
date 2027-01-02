"""One user's memories as a graph, for the console's universe and memory web views:
``POST /memory/graph`` and ``POST /memory/graph/mark``.

`MemoryGraph` reads the scope once, at one registered Search pin, with the listing's
forget machinery (`quotemem.api.memory_list`): the memories a plain read admits
(`quotemem.core.recall.agent_listing`), each with the status Search's ``Status:`` line
gives it, less what an accepted forget withholds; a forget accepted while the graph is
built makes it build again. The answer is encoded inside the guarded callback, so a
privacy commit that revokes the pin fails the read instead of releasing withdrawn bytes.

Each memory carries what the views draw and nothing more (no ``source``):

- ``time``: the fact's own start and precision. A fact recorded without a date whose time
  words only point back at one ("at that time") shows the date admission gives such a fact
  (`quotemem.core.back_reference.referred_time`); the stored fact is unchanged. A date so
  given goes with a forget of the memory that says it (``shown_version``). Calendar
  dates are encoded as UTC, hours are instants. Absent without a resolved start. The views
  use this for placement, independently of the quote window and paging order.
- ``told_at_ms``: when the user said it, the earliest said time of the quotes the answer
  actually delivers (a withheld quote's time is never read). Said times are client
  supplied, so one outside ``[created_at_ms - 20 years, now_ms]`` counts as absent and is
  sent as null; with no usable said time the earliest receipt of those quotes stands in,
  which a rebuild of the store keeps (``told_basis`` ``said_clamped`` when said times were
  all out of the window, ``recorded`` when there was none), and without a quote the row's
  ``created_at_ms``.
- ``quotes``: the delivered quotes, each with ``message``, the index of the message it
  quotes (session, request and ordinal of its source part) within the memory, by first
  appearance; one message split into several parts is one message. No source id is sent.
- ``status_since_ms``: when a ``past`` memory stopped holding, first of: its world end
  (``ended``: its own end date, the replaced version's, or a dated update whose successor
  is itself in the graph), the earliest ``told_at_ms`` of its listed successors and listed
  replacers (``replaced``), else null (``unknown``). A ``possibly_outdated`` memory gets
  the earliest ``told_at_ms`` of its listed replacers, else null. Never a row time.
- ``relation``: the relation of its own ``supersedes`` link to its first listed target.
- ``entity_id`` and ``about_entity_ids``: its subjects in the order the listing shows them
  (`shown_subjects`): whom the statement is about, then the others as it names them. A memory
  without a subject is the user's own.

``entities`` are the anchors of the returned memories plus ``user``. A type is read at the
same pin (``RecallSnapshot.get_entity``): an active entity of the request's scope, its
stored free text mapped to `ENTITY_TYPES` (anything else, including the sensitive
``entity``, is ``other``; the stored text is never sent). Names come only from the naming
annotations of returned active memories whose presented statement contains the name, so a
name leaves exactly when its naming memory leaves the graph. A name's ``kind`` is ``name``,
``alias``, ``former`` or ``descriptive``: the phrase the statements of an entity declared
without a name use for it ("the user's neighbor", ``core/entities.StoredNameKind``), in the
statements' language (English), so every subject an ``agent`` Add makes has a label; one of
the form "the user's X" is sent as "my X" (`shown_name`). A pet carries a closed species
only when its type or the returned naming evidence identifies one.

The newest `MAX_GRAPH_MEMORIES` memories (by ``told_at_ms``, then id) told before
``before_ms`` are kept, within `MAX_GRAPH_BYTES` of encoded memories; ``truncated`` says
whether any were left out. A user the store has never seen gets a graph with only the user,
and is not registered.

``forgotten`` is how many of the user's memories completed forgets removed
(`forgotten_memories`: the distinct memory targets of the scope's succeeded ``forget``
Runs, read at the same pin). It is only that number: it names no memory, time or entity,
it is the same whatever ``limit`` and ``before_ms``, and it counts this exact user's forgets
only. A forget of sentences alone, an erasure and an ended memory add nothing; a forget
counts once it has completed. A deletion of the user starts the count at 0 again.

``/memory/graph/mark`` answers a short digest of the user's view mark
(`view_mark`), which every committed forget or erasure changes, and every forget accepted,
released or expired (the scope's hold epoch); the graph carries the same mark, read before it
is built, so a page holding a graph sees a forget that landed meanwhile, or ended. Both say
with ``pending_forget``, as the listing does, whether an accepted forget withholds something
now: a graph built meanwhile already leaves out all that forget takes.

`GraphCache` keeps the last graph built, so a page that reloads, or a second tab, does not
build it again while nothing changed. Its key is read inside the pinned read, before the
build: the scope, commit sequence, hold generation, pinned root, Search hiding identity,
request, forget mark and privacy epoch. A graph needs a comparable identity to be kept.
It is kept only when the commit sequence and hold generation are
the same after the build, and for at most `GRAPH_CACHE_TTL_MS`, since time-based statuses
move with the clock. A read with any other key drops the kept graph, and every forget,
forget confirmation and user deletion clears it, so a forgotten memory's text does not stay
in the process.
"""

from __future__ import annotations

import hashlib
import threading
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Annotated, Final, Literal, cast, get_args

from pydantic import ConfigDict, Field, field_validator

from quotemem.api.bench_search import (
    Hiding,
    ShadowKey,
    note_listed,
    quote_speakers,
    scope_hiding,
)
from quotemem.api.memory_list import STATUSES, StatusCountsV1
from quotemem.core import privacy_epoch
from quotemem.core.back_reference import (
    QuotedTime,
    readable_ranges,
    referred_time,
    refers_back,
)
from quotemem.core.controls import ForgottenBaseV1
from quotemem.core.delivery import delivery_projections
from quotemem.core.entities import DESCRIPTIVE, MemorySnapshotV2
from quotemem.core.entity_kinds import ENTITY_TYPES as ENTITY_TYPES
from quotemem.core.entity_kinds import EntityType as EntityType
from quotemem.core.entity_kinds import graph_type as graph_type
from quotemem.core.entity_kinds import named_animals
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_match import (
    direct_user_tie,
    subject_description,
    tied_name,
    ties,
)
from quotemem.core.identity import scope_id
from quotemem.core.query import ReturnedMemoryV1, ScopeV1
from quotemem.core.readability import Readability, WorldIndex
from quotemem.core.recall import ListedMemory
from quotemem.core.recall_agent import Status
from quotemem.core.recall_corpora import MemoryDocument
from quotemem.core.recall_snapshot import EntityRowV1, RecallSnapshot
from quotemem.core.request_json import parsed
from quotemem.core.semantic import (
    PRODUCT_PIPELINE_V50,
    SourceTimeExpressionV1,
    TimeGranularity,
)
from quotemem.core.subject_order import shown_order
from quotemem.core.technical_types import ExternalId
from quotemem.core.time_zone import window_instant
from quotemem.identity.records import undo_heads
from quotemem.providers.auth import AuthProvider, AuthRequest
from quotemem.store.erasure_gate import hold_epoch, hold_generation
from quotemem.store.metadata import StrictModel
from quotemem.store.read_model import StoreReadModel
from quotemem.store.writer import Writer

MAX_GRAPH_MEMORIES: Final = 5000
MAX_GRAPH_BYTES: Final = 8 * 1024 * 1024
"""The budget of the encoded memories of one graph; the oldest go first."""
PROJECTION_CHUNK: Final = 500
"""How many memories one delivery projection presents at a time."""
MAX_ENTITY_NAMES: Final = 32
SAID_WINDOW_MS: Final = 631_152_000_000
"""Twenty years (of 365.25 days): how long before its row a said time may lie."""
USER: Final = "user"

type ToldBasis = Literal["said", "said_clamped", "recorded"]
type StatusBasis = Literal["ended", "replaced", "unknown"]
type NameKind = Literal["name", "alias", "former", "descriptive"]
_NAME_ORDER: Final[Mapping[str, int]] = {"name": 0, "alias": 1, "former": 2, "descriptive": 3}
_USERS: Final = "the user's "
_MY: Final = "my "
"""A descriptive name of the user's own ("the user's X") is sent as "my X" (`shown_name`)."""
_PAGE_ATTEMPTS = 3
"""How often a graph is built again because a forget was accepted while it was built."""
GRAPH_CACHE_TTL_MS: Final = 60_000
"""How long a kept graph may answer again (`GraphCache`)."""
type GraphKey = tuple[str, int, int, str, tuple[object, ...] | None, int, int | None,
                      str | None, int]
"""Scope id, commit sequence, hold generation, root, hiding identity, limit, ``before_ms``,
forget mark and privacy epoch."""
_MEMORIES_SLOT = '"memories":[]'


class MemoryGraphRequestV1(StrictModel):
    """``POST /memory/graph``: the graph of one user's memories."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]
    limit: Annotated[int, Field(ge=1, le=MAX_GRAPH_MEMORIES)] = MAX_GRAPH_MEMORIES
    before_ms: Annotated[int, Field(ge=-(2**63), le=2**63 - 1)] | None = None

    @field_validator("user_id")
    @classmethod
    def valid_user(cls, value: str) -> str:
        """Keep the exact user id after checking it is valid Unicode."""
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("The user id must contain valid Unicode") from None
        return value

    @property
    def scope(self) -> ScopeV1:
        """The caller's exact user scope."""
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", self.user_id))


class MemoryGraphMarkRequestV1(StrictModel):
    """``POST /memory/graph/mark``: the forget mark of one user."""

    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    schema_version: Literal[1]
    user_id: Annotated[ExternalId, Field(repr=False)]

    @field_validator("user_id")
    @classmethod
    def valid_user(cls, value: str) -> str:
        """Keep the exact user id after checking it is valid Unicode."""
        return MemoryGraphRequestV1.valid_user(value)


class MemoryGraphMarkV1(StrictModel):
    """``POST /memory/graph/mark`` response: null when the store has no scope for the user."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    mark: str | None
    pending_forget: bool = False


class GraphQuoteV1(StrictModel):
    """One delivered quote: who said it, when (null when unknown or out of the window),
    what, and which of the memory's messages it quotes."""

    model_config = ConfigDict(frozen=True)
    role: str | None
    speaker: str | None
    said_at_ms: int | None
    text: str
    message: int


class GraphTimeV1(StrictModel):
    """The start of a memory on the timeline, without source words or message metadata."""

    model_config = ConfigDict(frozen=True)
    valid_from_ms: int
    granularity: TimeGranularity


class GraphMemoryV1(StrictModel):
    """One memory of the graph (see the module docstring)."""

    model_config = ConfigDict(frozen=True)
    memory_id: str
    statement: str
    status: Status
    kind: Literal["state", "event"]
    created_at_ms: int
    updated_at_ms: int
    told_at_ms: int
    told_basis: ToldBasis
    time: GraphTimeV1 | None = Field(default=None, exclude_if=lambda value: value is None)
    quotes: list[GraphQuoteV1]
    entity_id: str
    about_entity_ids: list[str]
    supersedes: list[str]
    superseded_by: str | None
    relation: Literal["update", "correct", "retract"] | None
    status_since_ms: int | None
    status_basis: StatusBasis | None
    source_removed: bool = Field(default=False, exclude_if=lambda value: not value)
    """A forget withheld words the memory quotes: it keeps its statement and ``quotes`` hold
    what is left of them, perhaps nothing. Sent only then."""


class GraphNameV1(StrictModel):
    """One name of an entity, given by a memory of the graph."""

    model_config = ConfigDict(frozen=True)
    name: str
    kind: NameKind


type Species = Literal["dog", "cat", "rabbit", "bird"]


class GraphEntityV1(StrictModel):
    """One entity the graph's memories are anchored to."""

    model_config = ConfigDict(frozen=True)
    entity_id: str
    entity_type: EntityType
    names: list[GraphNameV1]
    undo: Literal["merge", "part"] | None = Field(default=None, exclude_if=lambda v: v is None)
    species: Annotated[Species | None, Field(exclude_if=lambda value: value is None)] = None
    possible_matches: Annotated[list[str], Field(exclude_if=lambda value: not value)] = []


class MemoryGraphV1(StrictModel):
    """``POST /memory/graph`` response."""

    model_config = ConfigDict(frozen=True)
    schema_version: Literal[1] = 1
    now_ms: int
    forget_mark: str | None
    pending_forget: bool = False
    truncated: bool
    scope_seq: int = 0
    counts: StatusCountsV1
    forgotten: Annotated[int, Field(ge=0)] = 0
    """How many of the user's memories completed forgets removed (`forgotten_memories`)."""
    memories: list[GraphMemoryV1]
    entities: list[GraphEntityV1]


def parse_graph_request(body: bytes) -> MemoryGraphRequestV1:
    """Parse one ``/memory/graph`` body; ``invalid_request`` for any body it does not accept
    (a duplicate key included)."""
    return parsed(MemoryGraphRequestV1, body, "Memory graph")


def parse_graph_mark_request(body: bytes) -> MemoryGraphMarkRequestV1:
    """Parse one ``/memory/graph/mark`` body; ``invalid_request`` for any body it does not
    accept (a duplicate key included)."""
    return parsed(MemoryGraphMarkRequestV1, body, "Memory graph mark")


type ViewMark = tuple[int, int, int, str]
"""A scope's erase epoch, tombstone sequence, consent epoch and hold epoch (`view_mark`)."""


def view_mark(writer: Writer, scope_id: str, *, now: int) -> ViewMark | None:
    """What a view of a scope's memories and original text was read under: its erase epoch,
    tombstone sequence and consent epoch (every committed forget or erasure advances one)
    and its hold epoch (`quotemem.store.erasure_gate.hold_epoch`: a forget accepted, released
    with or without its erasure, or expired changes it, and it names the gate instance, so it
    never recurs after a restart). A view read under another mark may show what a forget took
    or withholds, or withhold what a released forget shows again. None for a scope the store
    does not hold."""
    if writer.get_control(f"scope:{scope_id}") is None:
        return None
    erase, tombstones, consent = (
        writer.get_counter(f"{name}:{scope_id}")
        for name in ("erase_epoch", "tombstone_seq", "consent_epoch"))
    epoch = hold_epoch(writer, scope_id)
    return erase, tombstones, consent, epoch


def mark_digest(mark: tuple[int | str, ...] | None, *, hidden: bool) -> str | None:
    """The opaque digest of a view mark (`view_mark`); None stays None.

    A read that hides kept secrets (``hidden``) has a digest of its own, so a graph, page
    or assistant transcript a browser kept while they showed is dropped when the switch
    hides them, as after a forget.
    """
    if mark is None:
        return None
    text = "graph-mark:" + ":".join(str(value) for value in mark) + (
        ":hidden" if hidden else "")
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


def forgotten_memories(writer: Writer, scope: ScopeV1) -> int:
    """How many of the scope's memories a completed forget removed since the user was last
    deleted.

    The distinct memory targets of the scope's ``forget`` Runs that succeeded: content-free
    rows that outlive the memory they forget, counted in one aggregate over the exact
    scope's Run index (`IndexedReader.forgotten_memory_count`). A deletion of the user
    records how many there were then (``forgotten_base:{s}``, `ForgottenBaseV1`), and only
    the targets beyond those count, so a deleted user, or the same user id told again,
    starts at 0. A forget of sentences alone (a scope target), an erasure and a retirement
    remove no memory this counts; a forget still queued, running, failed or waiting for
    repair is not counted yet. Only the number leaves: no target id, time or entity.
    """
    counted = writer.indexed_reader().forgotten_memory_count(scope)
    stored = writer.get_control(f"forgotten_base:{scope.scope_id}")
    base = 0 if stored is None else ForgottenBaseV1.model_validate(stored["value"]).memories
    return max(counted - base, 0)  # Runs are never deleted, so the count never drops below.


# Pure rules ---------------------------------------------------------------------------

def said_window(created_at: int, now: int) -> tuple[int, int]:
    """The inclusive range a said time of a memory recorded at ``created_at`` may take."""
    return created_at - SAID_WINDOW_MS, now


def told_at(said: Sequence[int | None], received: Sequence[int], created_at: int,
            now: int) -> tuple[int, ToldBasis]:
    """When a memory was told, from the said times and the receipts of its delivered quotes
    (see the module docstring)."""
    low, high = said_window(created_at, now)
    known = [value for value in said if value is not None]
    usable = [value for value in known if low <= value <= high]
    if usable:
        return min(usable), "said"
    return min(received, default=created_at), "said_clamped" if known else "recorded"


def in_window(value: int | None, created_at: int, now: int) -> int | None:
    """A said time as the graph sends it: null outside the memory's window."""
    low, high = said_window(created_at, now)
    return value if value is not None and low <= value <= high else None


def message_indexes(keys: Sequence[tuple[str, str, int]]) -> list[int]:
    """Each quote's message index within one memory: messages numbered by first appearance."""
    seen: dict[tuple[str, str, int], int] = {}
    return [seen.setdefault(key, len(seen)) for key in keys]


def _folded(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


@dataclass(frozen=True, slots=True)
class Naming:
    """One naming annotation of a returned memory, with what the names rule reads."""

    entity_id: str
    name: str
    kind: str
    statement: str
    told_at_ms: int
    active: bool


def shown_name(name: str, kind: str) -> str:
    """A name as the graph sends it: a ``descriptive`` name of the form "the user's X" as
    "my X" ("the user's neighbor": "my neighbor"), since the console shows the user their own
    memories; any other name as stored. Only that exact possessive form is rewritten."""
    folded = name.casefold().replace("\u2019", "'")
    if kind == DESCRIPTIVE and folded.startswith(_USERS) and len(name) > len(_USERS):
        return _MY + name[len(_USERS):]
    return name


def entity_names(namings: Sequence[Naming]) -> dict[str, list[GraphNameV1]]:
    """The forget-safe names of each entity: from active memories whose presented statement
    contains the name, deduplicated per (entity, name, kind), name before alias before
    former before descriptive, then by when told, at most `MAX_ENTITY_NAMES` each. A
    descriptive name that passed is sent as `shown_name` gives it."""
    kept: dict[str, dict[tuple[str, str], tuple[int, int]]] = {}
    for naming in namings:
        if (not naming.active or naming.kind not in _NAME_ORDER
                or _folded(naming.name) not in _folded(naming.statement)):
            continue
        found = kept.setdefault(naming.entity_id, {})
        key = (shown_name(naming.name, naming.kind), naming.kind)
        order = (_NAME_ORDER[naming.kind], naming.told_at_ms)
        if key not in found or order < found[key]:
            found[key] = order
    return {entity: [GraphNameV1(name=name, kind=cast(NameKind, kind)) for (name, kind), _ in
                     sorted(names.items(), key=lambda item: (*item[1], item[0]))[
                         :MAX_ENTITY_NAMES]]
            for entity, names in kept.items()}


def shown_subjects(
    statement: str, snapshot: MemorySnapshotV2, names: Mapping[str, Sequence[GraphNameV1]],
) -> tuple[str, ...]:
    """A memory's subjects in the order the listing and the graph show them (`shown_order`), by
    its own names of them and those that ``names`` (`entity_names`) gives each."""
    return shown_order(statement, [(anchor, [
        *(naming.name for naming in snapshot.naming if naming.entity_id == anchor),
        *(name.name for name in names.get(anchor, ()))]) for anchor in snapshot.anchors])


def status_since(
    status: Status, *, ended: int | None, replaced: Sequence[int],
) -> tuple[int | None, StatusBasis | None]:
    """When a memory's status began: ``ended`` (a world end), else ``replaced`` (the
    earliest told time of what replaces it), else ``unknown``; nothing for ``current``.
    Only a ``past`` memory has a world end."""
    if status == "current":
        return None, None
    if status == "past" and ended is not None:
        return ended, "ended"
    if replaced:
        return min(replaced), "replaced"
    return None, "unknown"


def kept_range(
    told: Sequence[int], sizes: Sequence[int], *, before_ms: int | None, limit: int,
    budget: int = MAX_GRAPH_BYTES,
) -> tuple[int, int, bool]:
    """Which slice ``[start, end)`` of memories ordered by told time a graph keeps, and
    whether any were left out: those told before ``before_ms``, the newest ``limit`` of
    them, then the oldest dropped until their encoded ``sizes`` (each plus a separator)
    fit ``budget``."""
    end = len(told) if before_ms is None else sum(1 for value in told if value < before_ms)
    start = max(0, end - limit)
    total = sum(sizes[start:end]) + max(0, end - start - 1)
    while start < end and total > budget:
        total -= sizes[start] + (1 if end - start > 1 else 0)
        start += 1
    return start, end, (start, end) != (0, len(told))


# The builder --------------------------------------------------------------------------

@dataclass(slots=True)
class _Told:
    """One listed memory after its projection: what the graph sends before the status time."""

    memory: ListedMemory
    statement: str
    kind: Literal["state", "event"]
    told_at_ms: int
    told_basis: ToldBasis
    quotes: list[GraphQuoteV1]
    source_removed: bool
    undated: bool
    shared_time: GraphTimeV1 | None = None
    shared_offset: int | None = None


def _share_event_dates(root: RecallSnapshot, entries: Sequence[_Told]) -> None:
    """Date the facts recorded unanchored whose time words only point back at a date.

    `referred_time` decides, as at admission, over the listed memories' stored expressions
    and the quotes this answer delivers. A memory whose words this answer does not show
    whole can raise a doubt, never give a date (`QuotedTime.shown`), and a reference
    admission itself left undated stays so (``AnchorV1.reference_undated``). Only the shown
    time is set, never a recorded fact or a said time.
    """
    referring = {id(entry) for entry in entries
                 if (snapshot := entry.memory.document.snapshot).time_granularity == "unanchored"
                 and refers_back(snapshot.time_expr)
                 and not snapshot.anchored_from.reference_undated}
    wanted = {span.evidence_id for entry in entries if id(entry) in referring
              for span in entry.memory.document.snapshot.quote_spans}
    if not wanted:
        return
    read: dict[tuple[str, str | None, str | None], list[QuotedTime]] = {}
    unshown: dict[str, list[QuotedTime]] = {}
    waiting: list[tuple[_Told, tuple[str, str | None, str | None], QuotedTime]] = []
    for entry in entries:
        snapshot = entry.memory.document.snapshot
        expression = snapshot.time_expr
        if not isinstance(expression, SourceTimeExpressionV1):
            continue
        ranges: dict[tuple[str, str | None, str | None], list[tuple[int, int]]] = {}
        for span in snapshot.quote_spans:
            source = root.get_source(span.evidence_id) if span.evidence_id in wanted else None
            if source is None:
                continue
            data = source.text.encode("utf-8")
            low = span.byte_start - source.byte_start
            words = data[low:span.byte_end - source.byte_start].decode("utf-8")
            start = len(data[:low].decode("utf-8"))
            place = (start, start + len(words))
            shown = None if entry.source_removed else next(
                (quote for quote in entry.quotes if quote.text == words), None)
            if shown is None:
                unshown.setdefault(span.evidence_id, []).append(
                    QuotedTime(expression, (place,), shown=False))
            else:
                ranges.setdefault((span.evidence_id, shown.role, shown.speaker), []).append(place)
        for part, quotes in ranges.items():
            time = QuotedTime(expression, tuple(quotes))
            read.setdefault(part, []).append(time)
            if id(entry) in referring and len(ranges) == 1 and all(
                    span.evidence_id == part[0] for span in snapshot.quote_spans):
                waiting.append((entry, part, time))
    for entry, part, time in waiting:
        source = root.get_source(part[0])
        window = None if source is None else referred_time(
            time, [*read[part], *unshown.get(part[0], ())], source.text, readable_ranges(source),
            source_observed_at=source.source_observed_at, pipeline_version=PRODUCT_PIPELINE_V50,
            utc_offset_minutes=source.utc_offset_minutes,
        )
        if window is not None and window.start is not None:
            entry.shared_time = GraphTimeV1(valid_from_ms=window.start,
                                            granularity=window.granularity)
            entry.shared_offset = None if source is None else source.utc_offset_minutes


def _end_instant(memory: ListedMemory, read: Readability, corpus: WorldIndex, *, now: int,
                 owners: Mapping[str, str]) -> int | None:
    """A past memory's world end, or None: a state's own ``valid_to`` once reached, and the
    end of its last world interval unless that is an event's own ``valid_to`` (which does
    not end it) or an update whose successor is not in the graph (``owners`` maps each
    listed memory's link ids to it)."""
    snapshot = memory.document.snapshot
    ends: list[int] = []
    if snapshot.kind == "state" and snapshot.valid_to is not None and snapshot.valid_to <= now:
        ends.append(window_instant(snapshot.valid_to, snapshot.time_granularity,
                                   snapshot.anchored_from.utc_offset_minutes))
    intervals = read.world_intervals(memory.document.world, corpus)
    end = intervals[-1].end if intervals else None
    if end is not None and not (
            end.source == "valid_to" and snapshot.kind == "event"
            or end.source == "witness" and end.link_id is not None
            and end.link_id not in owners):
        ends.append(end.instant)
    return min(ends, default=None)


def graph_document(
    root: RecallSnapshot,
    listed: tuple[ListedMemory, ...],
    replacers: Mapping[str, tuple[str, ...]],
    request: MemoryGraphRequestV1,
    *,
    now: int,
    mark: str | None,
    pending_forget: bool = False,
    forgotten: int,
    corpus: WorldIndex,
    speakers: Callable[[tuple[ListedMemory, ...]], dict[tuple[str, int, int], str | None]],
) -> bytes:
    """The encoded graph of a scope's listing (see the module docstring).

    Args:
        root: The pin's snapshot the listing read.
        listed: Every listed memory with its status.
        replacers: What replaces or may replace each listed memory (`Standing.replacers`).
        request: The graph request.
        now: The read's trusted clock.
        mark: The forget mark digest read before the build.
        pending_forget: Whether an accepted forget withholds something from ``listed``.
        forgotten: The scope's `forgotten_memories` at the pin, sent as it is whatever
            the request's ``limit`` and ``before_ms``.
        corpus: The scope's memory corpus at ``root``.
        speakers: Resolves the quoted spans' speakers of some memories.

    Returns:
        The ``MemoryGraphV1`` JSON bytes.

    Raises:
        QuoteMemError: The projection's refusals.
    """
    scope = request.scope
    counts = {status: 0 for status in STATUSES}
    for memory in listed:
        counts[memory.status] += 1
    told = _told(root, listed, scope, now=now, speakers=speakers)
    _share_event_dates(root, told)
    told.sort(key=lambda entry: (entry.told_at_ms, entry.memory.document.memory_id))
    by_id = {entry.memory.document.memory_id: entry for entry in told}
    owners = {link.object_id: memory_id for memory_id, entry in by_id.items()
              for link in entry.memory.document.row.links}
    successors: dict[str, list[str]] = {}
    for memory_id, entry in by_id.items():
        for link in entry.memory.document.row.links:
            if link.link_type == "supersedes" and link.target_key in by_id:
                successors.setdefault(link.target_key, []).append(memory_id)
    read = Readability(scope.scope_kind, scope.scope_id, now, root.get_source)
    names = entity_names(_namings(told))
    encoded = [_memory(entry, by_id, successors, replacers, read, corpus, now=now,
                       owners=owners, names=names).model_dump_json().encode("utf-8")
               for entry in told]
    start, end, truncated = kept_range(
        [entry.told_at_ms for entry in told], [len(item) for item in encoded],
        before_ms=request.before_ms, limit=request.limit, budget=MAX_GRAPH_BYTES)
    kept = told[start:end]
    envelope = MemoryGraphV1(
        now_ms=now, forget_mark=mark, pending_forget=pending_forget, truncated=truncated,
        scope_seq=root.scope_fence(scope.scope_id).scope_seq,
        counts=StatusCountsV1(**counts), forgotten=forgotten, memories=[],
        entities=_entities(root, kept, scope),
    ).model_dump_json()
    filled = envelope.replace(_MEMORIES_SLOT, '"memories":[' + ",".join(
        item.decode("utf-8") for item in encoded[start:end]) + "]", 1)
    return filled.encode("utf-8")


def _told(
    root: RecallSnapshot, listed: tuple[ListedMemory, ...], scope: ScopeV1, *, now: int,
    speakers: Callable[[tuple[ListedMemory, ...]], dict[tuple[str, int, int], str | None]],
) -> list[_Told]:
    """Every listed memory's presentation, projected `PROJECTION_CHUNK` at a time."""
    found: list[_Told] = []
    for start in range(0, len(listed), PROJECTION_CHUNK):
        chunk = listed[start:start + PROJECTION_CHUNK]
        projections = delivery_projections(
            root, scope=scope, returned=tuple(ReturnedMemoryV1(
                kind="memory", object_id=memory.document.memory_id,
                revision_id=memory.document.row.current_revision_id,
                content_hash=memory.document.row.content_hash, rank=rank, score=0.0,
            ) for rank, memory in enumerate(chunk, 1)),
            mode="plain", at_time=now, speakers=speakers(chunk), replaced=True,
        )
        for memory, projection in zip(chunk, projections, strict=True):
            presented = projection.memory
            if presented is None:
                raise QuoteMemError("service_unhealthy", "A listed memory has no presentation")
            created = memory.document.row.created_at
            lines: list[tuple[str | None, str | None, int | None, str]] = []
            keys: list[tuple[str, str, int]] = []
            received: list[int] = []
            for line in presented.quotes.lines:
                source = root.get_source(line.evidence_id)
                if source is None or not line.quote:
                    continue
                lines.append((line.role, line.speaker, source.source_observed_at, line.quote))
                keys.append((source.session_id, source.request_id, source.ordinal))
                received.append(source.ingested_at)
            at, basis = told_at([said for _, _, said, _ in lines], received, created, now)
            found.append(_Told(
                memory, presented.statement, presented.kind, at, basis,
                [GraphQuoteV1(role=role, speaker=speaker,
                              said_at_ms=in_window(said, created, now), text=text,
                              message=message)
                 for (role, speaker, said, text), message in zip(
                     lines, message_indexes(keys), strict=True)], presented.source_removed,
                presented.undated))
    return found


@dataclass(frozen=True, slots=True)
class ShownMemory:
    """One listed memory by the graph's own rules, without its text.

    Attributes:
        document: The memory as the read pin holds it.
        subjects: Entity ids in the graph's order: whom it is about, then the others.
        kind: A lasting state or a dated event.
        time: Its own or shared event date, as the graph sends it.
        own: Whether the user's own message states it, rather than somebody the user quotes.
        utc_offset_minutes: The sender's UTC offset under which ``time`` was anchored.
    """

    document: MemoryDocument
    subjects: tuple[str, ...]
    kind: Literal["state", "event"]
    time: GraphTimeV1 | None
    own: bool
    utc_offset_minutes: int | None = None


def shown_memories(
    root: RecallSnapshot, listed: tuple[ListedMemory, ...], scope: ScopeV1, *, now: int,
    speakers: Callable[[tuple[ListedMemory, ...]], dict[tuple[str, int, int], str | None]],
) -> tuple[list[ShownMemory], dict[str, GraphEntityV1]]:
    """Current vectorized memories in the graph's window, with subjects, dates and entities
    derived over the full listing as `graph_document` derives them."""
    told = _told(root, listed, scope, now=now, speakers=speakers)
    _share_event_dates(root, told)
    told.sort(key=lambda entry: (entry.told_at_ms, entry.memory.document.memory_id))
    names = entity_names(_namings(told))
    kept = told[-MAX_GRAPH_MEMORIES:]
    kept_names = names if len(kept) == len(told) else entity_names(_namings(kept))
    shown: list[ShownMemory] = []
    about: dict[str, list[_Told]] = {USER: []}
    for entry in kept:
        document = entry.memory.document
        subjects = shown_subjects(entry.statement, document.snapshot, names) or (USER,)
        for subject in subjects:
            about.setdefault(subject, []).append(entry)
        if entry.memory.status == "current" and document.vector is not None:
            time, offset = _time_offset(entry)
            shown.append(ShownMemory(
                document, subjects, entry.kind, time,
                any(quote.role == USER and not quote.speaker for quote in entry.quotes), offset))
    return shown, {entity: _entity(root, entity, scope, kept_names.get(entity, []), about, [])
                   for entity in about}


def _time_offset(entry: _Told) -> tuple[GraphTimeV1 | None, int | None]:
    """A memory's own or shared event date, with the UTC offset it was anchored in."""
    snapshot = entry.memory.document.snapshot
    if (snapshot.valid_from is None or entry.undated
            or snapshot.time_granularity == "unanchored"):
        return entry.shared_time, (None if entry.shared_time is None else entry.shared_offset)
    return (GraphTimeV1(valid_from_ms=snapshot.valid_from, granularity=snapshot.time_granularity),
            snapshot.anchored_from.utc_offset_minutes)


def _time(entry: _Told) -> GraphTimeV1 | None:
    """A memory's own date, or the one it shares with the event its time words point at."""
    return _time_offset(entry)[0]


def _memory(
    entry: _Told, by_id: Mapping[str, _Told], successors: Mapping[str, Sequence[str]],
    replacers: Mapping[str, tuple[str, ...]], read: Readability, corpus: WorldIndex, *,
    now: int, owners: Mapping[str, str], names: Mapping[str, Sequence[GraphNameV1]],
) -> GraphMemoryV1:
    document = entry.memory.document
    row, snapshot, status = document.row, document.snapshot, entry.memory.status
    memory_id = document.memory_id
    targets = [link for link in row.links
               if link.link_type == "supersedes" and link.target_key in by_id]
    newer = successors.get(memory_id, ())
    replacing = [key for key in replacers.get(memory_id, ()) if key in by_id]
    ended = None
    if status == "past":
        end = _end_instant(entry.memory, read, corpus, now=now, owners=owners)
        ended = None if end is None else in_window(end, row.created_at, now)
    since, basis = status_since(status, ended=ended, replaced=[
        by_id[key].told_at_ms for key in (*newer, *replacing)
        if status == "past" or key in replacing])
    newest = max(newer, key=lambda key: (by_id[key].memory.document.row.updated_at, key),
                 default=None)
    subjects = shown_subjects(entry.statement, snapshot, names) or (USER,)
    return GraphMemoryV1(
        memory_id=memory_id, statement=entry.statement, status=status, kind=entry.kind,
        created_at_ms=row.created_at, updated_at_ms=row.updated_at,
        told_at_ms=entry.told_at_ms, told_basis=entry.told_basis, quotes=entry.quotes,
        time=_time(entry),
        entity_id=subjects[0], about_entity_ids=list(subjects[1:]),
        supersedes=sorted(link.target_key for link in targets),
        superseded_by=newest, relation=targets[0].relation if targets else None,
        status_since_ms=since, status_basis=basis, source_removed=entry.source_removed,
    )


def _namings(entries: Sequence[_Told]) -> list[Naming]:
    """Every naming annotation of some memories."""
    return [Naming(naming.entity_id, naming.name, naming.name_kind, entry.statement,
                   entry.told_at_ms, entry.memory.document.row.lifecycle_state == "active")
            for entry in entries for naming in entry.memory.document.snapshot.naming]


def _species(stored: str, names: list[GraphNameV1], entries: list[_Told]) -> Species | None:
    """Only a type or a description tied to this animal names its species."""
    animals = ties("pet")
    found = set(named_animals(stored))
    proper = {n.name for n in names if n.kind != "descriptive"}
    for name in names:
        if name.kind == "descriptive":
            found.update(named_animals(name.name))
    for entry in entries:
        if entry.memory.status != "current" or entry.source_removed:
            continue
        tied = tied_name(entry.statement)
        if tied and tied[1] in proper:
            found.update(named_animals(tied[0]))
        for text in proper:
            role = subject_description(entry.statement, text)
            if role:
                found.update(named_animals(role))
            for quote in entry.quotes:
                if quote.role != USER or quote.speaker:
                    continue
                prefix, match, rest = quote.text.partition(text)
                if match and not (rest and rest[0].isascii() and rest[0].isalnum()):
                    direct = direct_user_tie(prefix)
                    if direct and len(direct) == 1:
                        found.update(direct & animals)
    if len(found) != 1:
        return None
    species = found.pop()
    return cast(Species, species) if species in get_args(Species.__value__) else None


def _entities(root: RecallSnapshot, kept: Sequence[_Told], scope: ScopeV1,
              ) -> list[GraphEntityV1]:
    """``user``, then every anchor of the kept memories by first told time, then id."""
    about: dict[str, list[_Told]] = {}
    for entry in kept:  # Oldest first: the first anchoring memory sets the order.
        for anchor in entry.memory.document.snapshot.anchors or (USER,):
            about.setdefault(anchor, []).append(entry)
    names = entity_names(_namings(kept))
    about.pop(USER, None)
    ordered = sorted(about, key=lambda entity: (about[entity][0].told_at_ms, entity))
    possible = root.possible_matches(
        scope.scope_id, (anchor for entry in kept
                         if entry.memory.document.row.retired_at is None
                         for anchor in entry.memory.document.snapshot.anchors))
    return [_entity(root, entity, scope, names.get(entity, []), about,
                    possible.get(entity, [])) for entity in (USER, *ordered)]


def _undo(root: RecallSnapshot, row: EntityRowV1,
          about: Mapping[str, list[_Told]]) -> Literal["merge", "part"] | None:
    """Offer undo only while both people and all surviving revisions still match."""
    if not row.decision or not row.partner or not root.get_entity(row.partner):
        return None
    current = {entry.memory.document.memory_id: entry.memory.document.row.current_revision_id
               for key in (row.object_id, row.partner) for entry in about.get(key, ())}
    if undo_heads(row.decided_heads, current, lambda mid: root.get_memory(mid) is None):
        return row.decision
    return None


def _entity(root: RecallSnapshot, entity_id: str, scope: ScopeV1, names: list[GraphNameV1],
            about: Mapping[str, list[_Told]], matches: list[str]) -> GraphEntityV1:
    """Read the type only from an active entity of the scope."""
    row = None if entity_id == USER else root.get_entity(entity_id)
    stored = row.entity_type if row and (row.scope_kind, row.scope_id) == (
        scope.scope_kind, scope.scope_id) else ""
    kind = "user" if entity_id == USER else graph_type(stored)
    species = _species(stored, names, about.get(entity_id, [])) if kind == "pet" else None
    undo = _undo(root, row, about) if row and kind == "person" else None
    return GraphEntityV1(entity_id=entity_id, entity_type=kind, names=names,
                         possible_matches=matches, species=species, undo=undo)


@dataclass(frozen=True, slots=True)
class _Kept:
    key: GraphKey
    body: bytes
    at_ms: int


class GraphCache:
    """The last graph built, answered again under the same key (see the module docstring).

    Args:
        clock: Trusted wall clock in epoch milliseconds.
        ttl_ms: How long a kept graph may answer.
    """

    def __init__(self, clock: Callable[[], int], ttl_ms: int = GRAPH_CACHE_TTL_MS) -> None:
        self._clock, self._ttl_ms = clock, ttl_ms
        self._lock = threading.Lock()
        self._kept: _Kept | None = None
        privacy_epoch.owned(self.clear)

    def get(self, key: GraphKey) -> bytes | None:
        """The graph kept under ``key`` while it is fresh; any other key drops it."""
        with self._lock:
            kept = self._kept
            if kept is None:
                return None
            if (kept.key != key or key[-1] != privacy_epoch.current()
                    or self._clock() - kept.at_ms >= self._ttl_ms):
                self._kept = None
                return None
            return kept.body

    def put(self, key: GraphKey, body: bytes) -> None:
        """Keep ``body`` under ``key`` in place of any kept graph."""
        with self._lock:
            if key[-1] == privacy_epoch.current():
                self._kept = _Kept(key, body, self._clock())

    def clear(self) -> None:
        """Drop the kept graph (a forget, its confirmation or a user deletion)."""
        with self._lock:
            self._kept = None

    @property
    def keeps(self) -> bool:
        """Whether a graph is kept."""
        with self._lock:
            return self._kept is not None


class MemoryGraph:
    """Build one user's memory graph through the registered Search pin (see the module
    docstring).

    Args:
        writer: The sole Writer, read only.
        publisher: The read model registered for ``writer``.
        auth: Resolves the caller's exact scope.
        clock: Trusted wall clock in epoch milliseconds.
        cache: The kept graph to answer from and to fill; None builds every time.
    """

    def __init__(
        self, writer: Writer, publisher: StoreReadModel, auth: AuthProvider, *,
        clock: Callable[[], int], cache: GraphCache | None = None,
    ) -> None:
        if StoreReadModel.get(writer) is not publisher:
            raise QuoteMemError("binding_mismatch",
                                "The graph requires the Writer's registered publisher")
        self._writer, self._publisher, self._auth, self._clock = writer, publisher, auth, clock
        self._cache = cache

    @cached_property
    def _shadow_key(self) -> ShadowKey:
        return ShadowKey(self._writer.bind_content)

    def encoded(self, request: MemoryGraphRequestV1, mark: str | None) -> bytes:
        """The graph as the JSON bytes ``/memory/graph`` answers, encoded under the pin.

        Args:
            request: The graph request.
            mark: The forget mark digest read before the build.

        Raises:
            QuoteMemError: The authorization, pin and projection refusals of a Search
                (``index_rebuilding`` while a forget or erasure is unfinished);
                ``delivery_busy`` when forgets kept changing the graph.
        """
        scope = request.scope
        if self._writer.get_control(f"scope:{scope.scope_id}") is None:
            # Never registered: only the user, and a graph registers nothing.
            return MemoryGraphV1(
                now_ms=self._clock(), forget_mark=mark, truncated=False,
                counts=StatusCountsV1(), forgotten=0, memories=[],
                entities=[GraphEntityV1(entity_id=USER, entity_type="user", names=[])],
            ).model_dump_json().encode("utf-8")
        grant = self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))
        context = self._publisher.begin_search(grant, query_time=self._clock())
        now = context.query_time
        note_listed(self._publisher, scope.scope_id)
        body: list[bytes] = []
        with self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                # What an accepted forget withholds is left out, as its erasure will leave
                # it out; a forget accepted while the graph is built makes it build again.
                # The cache key is read here, under the pin and before the build; a graph
                # is kept only when no commit and no hold changed during its build.
                cache = self._cache
                for _ in range(_PAGE_ATTEMPTS):
                    holds = hold_generation(self._writer, scope.scope_id)
                    hiding = scope_hiding(self._writer, root, scope, now=now,
                                          digest=self._shadow_key)
                    hides = hiding.identity
                    if hides is None and cache is not None:
                        cache.clear()
                    key: GraphKey = (scope.scope_id, self._writer.get_counter("commit_seq"),
                                     holds, root.root_identity, hides, request.limit,
                                     request.before_ms, mark, privacy_epoch.current())
                    kept = None if cache is None or hides is None else cache.get(key)
                    built = kept if kept is not None else self._build(
                        root, request, now, mark, hiding)
                    if hold_generation(self._writer, scope.scope_id) == holds:
                        if kept is None and cache is not None and hides is not None and (
                                self._writer.get_counter("commit_seq") == key[1]):
                            cache.put(key, built)
                        body.append(built)
                        return
                raise QuoteMemError("delivery_busy", "Forgets kept changing the graph")

            guard.consume_search(context, operation)
        if len(body) != 1:
            raise QuoteMemError("service_unhealthy", "The graph was not delivered once")
        return body[0]

    def _build(self, root: RecallSnapshot, request: MemoryGraphRequestV1, now: int,
               mark: str | None, hiding: Hiding) -> bytes:
        """The scope's graph at ``root``, without withheld memories."""
        scope = request.scope
        cache = self._publisher.recall_corpora(root)
        replacers: dict[str, tuple[str, ...]] = {}
        listed = hiding.listing(root, scope, now=now, cache=cache, replacers=replacers)
        all_speakers = quote_speakers(
            self._writer, root, scope, [memory.document.snapshot for memory in listed], now=now)
        return graph_document(
            root, listed, replacers, request, now=now, mark=mark,
            pending_forget=bool(hiding.held),
            forgotten=forgotten_memories(self._writer, scope),
            corpus=cache.memory(scope.scope_id),
            speakers=lambda _chunk: all_speakers,
        )
