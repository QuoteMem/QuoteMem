"""The guarded Search use case: recall v4 ranking, V1 rendering and one-recompute delivery.

One Search resolves an exact singleton grant, freezes its retrieval-only
QueryBundleV1 outside every lock, ranks the pinned snapshot with ``recall_pure``
under the released policy, renders exact V1 bytes from the delivery
projections, and then, at the head of the application's FIFO delivery queue
and inside one outermost Writer critical section, rechecks authority and every
shown byte (``SnapshotReadGuard.check_search_delivery``), writes the ``recall``
delivery row with its ``latency_ms`` and enqueues the response. A changed hit,
end or quote line makes the attempt ``delivery_stale``: the Search is recomputed
once at a fresh pin, keeping its FIFO position, and a second stale attempt is
429 ``delivery_busy``. Failures are typed errors, never an apparently successful
empty answer. No provider call runs under the Writer mutex.

A plugin delivery (``PluginDelivery``, ``--concurrency interactive``) takes no Writer
mutex at all: it rechecks against the published root and enqueues under the read
model's condition (``SnapshotReadGuard.deliver_search_published``), queues its
``recall`` row for a batched write after the response (``store/search_rows.py``),
waits only in its own user's FIFO (``ScopedDeliveryQueues``) and runs with priority
over background Add work (``service/search_priority.py``). A background Add
therefore never holds up its user's Search. A knowledge read keeps the Writer path.

An attempt that ranked but could not deliver (it was not yet the FIFO head, or the
Writer was busy) unwinds and tries again from a fresh pin. The next attempt takes the
earlier ranking's locators when an exact digest of every ranking input
(``_ranking_digest``) is unchanged, instead of ranking again; everything after the
ranking, the delivery recheck included, runs as before. A large user's concurrent
Searches each ranked twice (about 71 s per Search for one large user).

With ``recorded_query`` (the agent service's, ``agent.ingest.SearchQueries.recorded``) the
``recall`` row keeps the query and answer choices with every secret value hidden, or no
query text when the hidden bundle would exceed its size; the Search ranks and answers as
before.
"""

from __future__ import annotations

import contextvars
import functools
import hashlib
import json
import threading
import time
import weakref
from _thread import LockType
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import asdict, astuple, dataclass, field, replace
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol, cast

from pydantic import ValidationError

from quotemem.api.bench import SearchDelivery, SearchRequest, SearchResult
from quotemem.api.bench_conflict_judge import ConflictJudge, conflict_noted
from quotemem.api.bench_conflicts import ConflictCandidate, lexical_pairs
from quotemem.api.bench_interval import delivered_interval
from quotemem.api.bench_premise import PremiseJudge, noted
from quotemem.api.bench_query import (
    PreparedBenchQuery,
    QueryVectorCache,
    prepare_bench_query,
    search_mode,
)
from quotemem.api.bench_reader import ReaderNote, reader_noted
from quotemem.api.bench_render import delivered_said, frozen_quote_speakers, render_projections
from quotemem.api.bench_rerank import PoolReranker
from quotemem.api.bench_temporal import temporal_note
from quotemem.api.interactive_search import DeadlineDelivery, InteractiveSearch, render_compact
from quotemem.core import privacy_epoch
from quotemem.core.add_read_view import EvidenceRecord, MessageKey, MessageRecord
from quotemem.core.controls import (
    HANDLED_PURPOSE,
    ForgetAddV1,
    ForgetKeptV1,
    ForgetMarksV1,
    ForgetShadowV1,
    ForgetWithdrawnV1,
)
from quotemem.core.delivery import DeliveryProjection, MemoryMode, QuoteKey, delivery_projections
from quotemem.core.entities import USER, QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_remainder import after_reteach
from quotemem.core.identity import integrity_digest, new_ulid, scope_id
from quotemem.core.knowledge import KnowledgeReadView
from quotemem.core.query import (
    QUERY_OMISSION,
    FrozenScopeGrantSetV1,
    QueryBundleV1,
    ReturnedItemV1,
    ScopeV1,
)
from quotemem.core.readability import Readability, VersionContent
from quotemem.core.recall import (
    AgentWithheld,
    EarlyHit,
    Hidden,
    ListedMemory,
    agent_listing,
    agent_withheld,
    carried_parts,
    context_identity,
    recall_interactive,
    recall_pure,
    warm_recall,
)
from quotemem.core.recall_agent import (
    SHADOW_PURPOSE,
    AgentContext,
    ForgetShadow,
    ParsedRange,
    Status,
)
from quotemem.core.recall_corpora import EvidenceDocument, MemoryDocument, SnapshotRecallCache
from quotemem.core.recall_snapshot import RecallSnapshot, evidence_record
from quotemem.core.run_inputs import InputMessageV1
from quotemem.core.semantic import UNTRUSTED
from quotemem.core.snapshot_memo import decoded_snapshot
from quotemem.forget.hidden import ForgetRequestHiddenV2
from quotemem.forget.recall_hide import HiddenIndex, hidden_in
from quotemem.ingestion.early_parts import EarlyParts, EarlyView, forget_stamp, known_early
from quotemem.ingestion.forget_requests import asked_part, forget_requests, request_reach
from quotemem.ingestion.relearn import asserts
from quotemem.providers.auth import AuthProvider, AuthRequest, PrincipalGrant
from quotemem.providers.contracts import EmbeddingProvider
from quotemem.service.delivery import (
    DeliveryAttempt,
    DeliveryQueue,
    DeliveryTicket,
    ScopedDeliveryQueues,
)
from quotemem.service.forget_hooks import HOOKS, recall_hidden
from quotemem.service.search_priority import SearchActivity
from quotemem.store.domain import ReplayableRecallRowV1
from quotemem.store.erasure_gate import Withheld, hold_generation, withheld_in
from quotemem.store.knowledge import read_knowledge_view
from quotemem.store.offline import ExistingStore
from quotemem.store.read_model import SearchContext, SnapshotReadGuard, StoreReadModel
from quotemem.store.search_rows import DeferredRecallRows
from quotemem.store.source_labels import source_label_view
from quotemem.store.writer import Writer

_BENCH_RANKING: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "aml_search_bench_ranking", default=False)
"""Set while a forget by statement searches (`bench_ranked`): its ``recall`` row keeps no
query words (`kept_bundle`)."""
MAX_SHADOW_DIGESTS = 200_000
"""Term digests the interactive Search keeps for its forget shadow before starting over."""
MAX_STALE_RECOMPUTES = 1
"""One recompute at a fresh pin; the next stale attempt is ``delivery_busy``."""
WARM_QUERY = "memory"
"""The keyword query of `SearchUseCase.warm`: what it builds does not depend on the query."""
WARM_AFTER_SEARCH_SECONDS = 600.0
"""How recently a scope must have been searched for an Add to build its next Search's reads."""
MAX_SEARCHED_SCOPES = 4096
"""The scopes whose last Search time `SearchUseCase` keeps; the oldest go first."""
WARM_AFTER_LISTING_SECONDS = 600.0
"""How recently a scope's memory list or graph must have been read for an Add to build its
listing again in the background (`SearchUseCase.warm`)."""
_SCOPES_VIEWED: Final = weakref.WeakKeyDictionary[StoreReadModel, dict[str, float]]()
"""When each scope's memory list or graph was last read, per read model, oldest first."""
_SCOPES_VIEWED_LOCK: Final = threading.Lock()

type Profile = Literal["product", "bench"]


def _clock_ms() -> int:
    return time.time_ns() // 1_000_000


def _check_delivery(delivery: SearchDelivery) -> None:
    if delivery.cancelled or time.monotonic() >= delivery.deadline:
        raise QuoteMemError("delivery_busy", "Search delivery is no longer available")


def _check_guarded(delivery: SearchDelivery, guard: SnapshotReadGuard) -> None:
    _check_delivery(delivery)
    if guard.is_cancelled:
        raise QuoteMemError("index_rebuilding", "Search snapshot was revoked")


def _latency_ms(delivery: SearchDelivery, now: float) -> int:
    """Whole milliseconds from the complete request bytes to this delivery."""
    return max(0, round((now - delivery.received_at) * 1000))


@dataclass(frozen=True)
class PluginDelivery:
    """The delivery of a plugin service process (no Writer mutex on Search).

    Attributes:
        rows: The deferred writer of the delivered Searches' ``recall`` rows.
        activity: The process's running Searches, which background Add work yields to.
        queues: One FIFO per user scope.
    """

    rows: DeferredRecallRows
    activity: SearchActivity
    queues: ScopedDeliveryQueues


@dataclass
class _SearchState:
    """Request-owned continuation; it retains no guard, row or rendered hit.

    ``grant`` and ``query_time`` belong to the current computation: contention
    keeps both, while the single stale recompute resolves a fresh grant and
    time. ``prepared`` keeps only the frozen query and exact provider outcomes;
    ``premise`` keeps the premise judge's note under the digest of its exact
    input, so a recompute reuses it only when it delivers the same hit text;
    ``reader`` keeps the reader note the same way.
    """

    grant: PrincipalGrant
    query_time: int
    prepared: PreparedBenchQuery | None = None
    recomputes: int = 0
    premise: tuple[str, str | None] | None = None
    """The premise judge's input digest and note; the recompute reuses it for the same input."""
    conflict: tuple[str, ConflictCandidate | None] | None = None
    """The conflict check's input digest and confirmed pair; reused for the same input."""
    reader: tuple[str, str | None] | None = None
    """The reader note's input digest and note; the recompute reuses it for the same input."""
    ranked: tuple[str, tuple[ReturnedItemV1, ...], Mapping[str, Status]] | None = None
    """The ranking inputs' digest, the locators ranked for them and (interactive) the
    delivered memories' statuses.

    Content-free: ids, revisions, content hashes, ranks, scores and statuses.
    """
    lexical_only: bool = False
    """An interactive Search whose query embedding missed its deadline ranks by keywords."""


def _ranking_digest(
    root: RecallSnapshot,
    scope: ScopeV1,
    bundle: QueryBundleV1,
    allowed: FrozenScopeGrantSetV1,
    mode: MemoryMode,
    withdrawn: frozenset[str],
    *,
    reranked: bool,
    agent: AgentContext | None = None,
) -> str:
    """The exact digest of every input of one ``recall_pure`` call but its cache.

    The pinned root is named by its generation and root identity (a pure function of
    its rows), with its scope fence, embedding binding and policy; a forget or any
    other change of the scope therefore changes the digest. The bundle is complete
    (query, options, clock, vector, policy, routes, exclusions and carried parts).
    The cache only memoizes the root, and a knowledge read is never reused, so its
    rows are no input here. Floats encode in their shortest round-trip form, so equal
    digests mean equal inputs. An interactive ranking (``agent``) adds the scope's marks
    and recorded forget shadow, as keys only.
    """
    value: dict[str, object] = {
        "generation": root.generation,
        "root_identity": root.root_identity,
        "fence": asdict(root.scope_fence(scope.scope_id)),
        "embedding": [root.embedding_space, root.embedding_token],
        "policy": root.recall_policy.policy_snapshot_digest,
        "allowed_scopes": allowed.model_dump(mode="json"),
        "mode": mode,
        "bundle": bundle.model_dump(mode="json"),
        "withdrawn": sorted(withdrawn),
        "rerank": reranked,
    }
    if agent is not None:
        recorded = agent.recorded
        shadow: dict[str, object] = {
            "marks": [list(mark) for mark in agent.marks],
            "names": sorted(recorded.names),
            "topics": sorted(sorted(topic) for topic in recorded.topics),
        }
        if agent.unmatched:
            # Adds whose requests' words hide nothing more (`AgentContext.unmatched`).
            shadow["unmatched"] = sorted(agent.unmatched)
        if recorded.name_times or recorded.topic_times:
            # A complete forget's stamps, only where it wrote them.
            shadow["times"] = [
                sorted(recorded.name_times.items()),
                sorted((sorted(topic), when) for topic, when in recorded.topic_times.items()),
            ]
        value["agent"] = shadow
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()


def quote_speakers(
    writer: Writer,
    root: RecallSnapshot,
    scope: ScopeV1,
    versions: Sequence[VersionContent],
    *,
    now: int,
) -> dict[QuoteKey, str | None]:
    """Resolve the shown spans' speakers from the frozen labels at one pin.

    The label view is built from the durable decisions alone
    (``store.source_labels.source_label_view``): no provider is called and no
    label is classified here. Every part of each quoted message is read, so a
    label-bearing neighbour part still attributes its turn.

    Args:
        writer: The sole Writer, read only.
        root: The pinned root whose Evidence the spans name.
        scope: The exact authorized scope.
        versions: The delivered memory versions whose quotes may be shown.
        now: Trusted readability clock of the same pin.

    Returns:
        One speaker or None per quoted span (A missing key renders null).
    """
    wanted: set[MessageKey] = set()
    for version in versions:
        for span in version.quote_spans:
            row = root.get_source(span.evidence_id)
            if row is not None and (row.scope_kind, row.scope_id) == (
                scope.scope_kind, scope.scope_id,
            ):
                wanted.add(MessageKey(row.session_id, row.request_id, row.ordinal))
    if not wanted:
        return {}
    parts: dict[MessageKey, list[EvidenceRecord]] = {}
    for row in root.scope_sources(scope.scope_id):
        key = MessageKey(row.session_id, row.request_id, row.ordinal)
        if key in wanted:
            parts.setdefault(key, []).append(evidence_record(row))
    records = [
        MessageRecord(key, tuple(sorted(found, key=lambda part: part.part_no)))
        for key, found in sorted(
            parts.items(), key=lambda item: (item[0].session_id, item[0].request_id,
                                             item[0].ordinal),
        )
    ]
    by_id = {part.object_id: part for record in records for part in record.parts}
    labels = source_label_view(
        writer, Readability(scope.scope_kind, scope.scope_id, now, by_id.get), records,
    )
    return frozen_quote_speakers(
        versions, parts=[part for record in records for part in record.parts],
        labels=labels, scope=scope,
    )


class ControlReader(Protocol):
    """Reads one Control by key: the Writer, or a stopped store (``ExistingStore``)."""

    def get_control(self, key: str) -> dict[str, Any] | None: ...


def recorded_query(query: str, whole: str, hide: Callable[[str], str]) -> str:
    """A Search query as its ``recall`` row keeps it, ``hide`` applied: a bounded ``query``
    (``api/bench_query._bounded_query``, its head and tail codepoints around
    `QUERY_OMISSION`) is ``whole``, the query as sent, hidden first and then bounded the
    same way, so no piece of a value the bound splits stays readable."""
    if query == whole or QUERY_OMISSION not in query:
        return hide(query)
    hidden = hide(whole)
    keep = len(query) - len(QUERY_OMISSION)
    if len(hidden) <= keep:
        return hidden
    head = keep // 4
    tail = keep - head
    return hidden[:head] + QUERY_OMISSION + (hidden[-tail:] if tail else "")


def scope_marks(writer: ControlReader, scope: ScopeV1) -> tuple[QuoteSpanV1, ...]:
    """The scope's marked sentences (``forget_marks:{s}``); another scope's are never read."""
    stored = writer.get_control(f"forget_marks:{scope.scope_id}")
    return () if stored is None else tuple(ForgetMarksV1.model_validate(stored["value"]).spans)


def note_listed(publisher: StoreReadModel, scope_id: str) -> None:
    """Record that a scope's memory list or graph is read (``api.memory_list``,
    ``api.memory_graph``): an Add of the scope in the next `WARM_AFTER_LISTING_SECONDS`
    builds its listing again (`SearchUseCase.warm`)."""
    with _SCOPES_VIEWED_LOCK:
        listed = _SCOPES_VIEWED.setdefault(publisher, {})
        listed.pop(scope_id, None)
        listed[scope_id] = time.monotonic()
        while len(listed) > MAX_SEARCHED_SCOPES:
            del listed[next(iter(listed))]


def _listed_recently(publisher: StoreReadModel, scope_id: str) -> bool:
    with _SCOPES_VIEWED_LOCK:
        at = _SCOPES_VIEWED.get(publisher, {}).get(scope_id)
    return at is not None and time.monotonic() - at <= WARM_AFTER_LISTING_SECONDS


@dataclass(frozen=True, slots=True, weakref_slot=True)
class ShadowKey:
    """The keyed digest of a forget-shadow term (``Writer.bind_content`` under
    `SHADOW_PURPOSE`), each term keyed once. Equal for the same binder: a listing and a
    graph are each built per request, and a Search and the listing an Add builds
    (`SearchUseCase.warm`) read the same forget context, so each reads the scope's
    listing the root's recall cache keeps (``core.recall.agent_listing``)."""

    bind: Callable[[str, object], str]
    known: dict[str, str] = field(default_factory=dict[str, str], compare=False,
                                  repr=False)

    _lock: LockType = field(
        default_factory=threading.Lock, init=False, compare=False, repr=False,
    )

    def __post_init__(self) -> None:
        privacy_epoch.owned(self._clear)

    def _clear(self) -> None:
        with self._lock:
            self.known.clear()

    def __call__(self, term: str) -> str:
        with self._lock:
            key = self.known.get(term)
            if key is None:
                if len(self.known) >= MAX_SHADOW_DIGESTS:
                    self.known.clear()
                key = self.known[term] = self.bind(SHADOW_PURPOSE, term)
            return key


def scope_withdrawn(writer: ControlReader, scope: ScopeV1) -> frozenset[str]:
    """The summary-only memories an in-chat forget withdrew (``forget_withdrawn:{s}``)."""
    stored = writer.get_control(f"forget_withdrawn:{scope.scope_id}")
    return frozenset() if stored is None else frozenset(
        ForgetWithdrawnV1.model_validate(stored["value"]).memory_ids)


def agent_context(
    writer: ControlReader, scope: ScopeV1, digest: Callable[[str], str],
    bind: Callable[[str, Any], str],
) -> AgentContext:
    """An agent read's forget inputs: marks, the recorded shadow, the request finder, what
    the complete forgets kept and the Adds whose in-chat forget matched nothing.

    Each is read from its own Control (another scope's is never read); the shadow holds
    keyed digests only, and ``digest`` keys candidate terms the same way
    (``Writer.bind_content`` under `SHADOW_PURPOSE`); ``bind`` is ``Writer.bind_content``,
    which keys an Add as ``forget_add:{s}`` does (`HANDLED_PURPOSE`).
    """
    stored = writer.get_control(f"forget_shadow:{scope.scope_id}")
    recorded = ForgetShadow(digest=digest)
    if stored is not None:
        value = ForgetShadowV1.model_validate(stored["value"])
        names: list[str] = list(value.names)
        topics: tuple[frozenset[str], ...] = tuple(frozenset(topic) for topic in value.topics)
        # A complete forget (the ``agent`` Add mode) stamps its terms.
        name_times: dict[str, int] = dict(zip(names, value.name_times, strict=True)) if (
            value.name_times) else {}
        topic_times: dict[frozenset[str], int] = dict(zip(
            topics, value.topic_times, strict=True)) if value.topic_times else {}
        # A stamped topic keyword's forget read the scope when it stamped it: a hit stored
        # before is what it left. A name is not: only what its forget judged and kept
        # is (``forget_kept:{s}``).
        recorded = ForgetShadow(
            frozenset(names), topics, digest=digest,
            name_times=name_times, topic_times=topic_times, topic_seen=topic_times)
    return AgentContext(
        tuple((span.evidence_id, span.byte_start, span.byte_end)
              for span in scope_marks(writer, scope)),
        recorded, _asked, asserts, scope_kept(writer, scope), scope_unmatched(writer, scope),
        _AddKey(bind, scope.scope_id), _reach, scope_parsed(writer, scope))


def scope_parsed(
    writer: ControlReader, scope: ScopeV1,
) -> Mapping[str, Mapping[int, tuple[ParsedRange, ...]]]:
    """The request parse's ranges in the scope's recent Adds' user messages
    (``forget_add:{s}``, ``AgentContext.parsed``), by Add and message ordinal."""
    stored = writer.get_control(f"forget_add:{scope.scope_id}")
    if stored is None:
        return MappingProxyType({})
    return MappingProxyType({
        entry.add: MappingProxyType({part.ordinal: tuple(
            (found.start, found.end, found.stop, tuple((low, high) for low, high in found.asked))
            for found in part.requests)
            for part in entry.parts})
        for entry in ForgetAddV1.model_validate(stored["value"]).entries if entry.parts})


def add_parsed(
    writer: ControlReader, scope: ScopeV1, bind: Callable[[str, Any], str],
) -> Callable[[str], Mapping[int, tuple[ParsedRange, ...]]]:
    """`scope_parsed` by an Add's request id: the ranges of its user messages by ordinal."""
    recorded, key = scope_parsed(writer, scope), _AddKey(bind, scope.scope_id)
    return lambda request_id: recorded.get(key(request_id), {}) if recorded else {}


@dataclass(frozen=True, slots=True)
class _AddKey:
    """The keyed digest of one of a scope's Adds, as ``forget_add:{s}`` keys it
    (`HANDLED_PURPOSE`); equal for the same binder and scope, so the interactive ranking
    keeps one scope reading for every Search of a root (``core/recall._scope_reading``)."""

    bind: Callable[[str, Any], str]
    scope_id: str

    def __call__(self, request_id: str) -> str:
        return self.bind(HANDLED_PURPOSE, {"scope": self.scope_id, "add": request_id})


def scope_unmatched(writer: ControlReader, scope: ScopeV1) -> frozenset[str]:
    """The keyed digests of the scope's Adds whose in-chat forget ran and matched nothing for
    any of their requests (``forget_add:{s}``); a pending or forgotten request leaves its Add
    out."""
    stored = writer.get_control(f"forget_add:{scope.scope_id}")
    if stored is None:
        return frozenset()
    return frozenset(entry.add for entry in ForgetAddV1.model_validate(stored["value"]).entries
                     if entry.requests
                     and all(row.status == "nothing_matched" for row in entry.requests))


def scope_kept(
    writer: ControlReader, scope: ScopeV1,
) -> dict[tuple[str, str], tuple[tuple[int, int], ...]]:
    """What the scope's complete forgets judged and kept (``forget_kept:{s}``): each kept
    memory and Evidence part with the clock windows of the forgets that kept it. Only the
    record's ``entries`` are read: its pending plans, each with the user's words and their
    vector, are never parsed by a Search."""
    stored = writer.get_control(f"forget_kept:{scope.scope_id}")
    if stored is None:
        return {}
    found: dict[tuple[str, str], tuple[tuple[int, int], ...]] = {}
    entries = cast(Mapping[str, Any], stored["value"]).get("entries", [])
    for entry in ForgetKeptV1.model_validate({"entries": entries}).entries:
        window = ((entry.start, entry.end),)
        for key in (*(("memory", memory_id) for memory_id in entry.memories),
                    *(("evidence", part_id) for part_id in entry.parts)):
            found[key] = found.get(key, ()) + window
    return found


def _unheld(
    root: RecallSnapshot, returned: tuple[ReturnedItemV1, ...], held: Withheld,
) -> tuple[ReturnedItemV1, ...]:
    """``returned`` without what an accepted forget withholds (`quotemem.store.erasure_gate`): a
    memory it names or one quoting a withheld sentence, an Evidence part holding one; the
    rest keep their order and are ranked again from 1."""
    if not held:
        return returned
    kept: list[ReturnedItemV1] = []
    for target in returned:
        if target.kind == "memory":
            row = root.get_memory(target.object_id)
            quotes = () if row is None else MemoryDocument.of(row).snapshot.quote_spans
            if held.touches(target.object_id, quotes):
                continue
        elif held.evidence(target.object_id):
            continue
        kept.append(target.model_copy(update={"rank": len(kept) + 1}))
    return tuple(kept)


@dataclass(frozen=True, slots=True)
class _Unreviewed:
    """The stored parts of a user who forgot something that wait for their review.

    Attributes:
        parts: Their ids.
        version: The scope's completed-prefix Control version they were read at (-1 when
            absent); a delivery after it moved computes again.
        vouched: Whether a stored part that waits for its review is let through on the early
            check's word (it is not in ``parts``), which the review may still take back.
    """

    parts: frozenset[str] = frozenset()
    version: int = -1
    vouched: bool = False


def _unreviewed(
    writer: Writer | ExistingStore, root: RecallSnapshot, scope: ScopeV1,
    early: EarlyParts | None, now_ms: int,
) -> _Unreviewed:
    """A fenced scope's stored parts above its completed prefix (not reviewed yet), less the
    user parts of Adds the early check cleared (``ingestion/early_parts.EarlyParts.cleared``;
    none without ``early``).

    First, a part the check cleared that the review withheld as a restatement fuses the scope
    (``EarlyParts.missed``). A scope with no tombstone, or without a completed prefix (no Add
    completed, or a store written before the prefix existed), hides nothing here.
    """
    key = scope.scope_id
    tombstones = writer.get_control(f"tombstone_seq:{key}")
    if tombstones is None:
        return _Unreviewed()
    seq = (int(tombstones["value"]["seq"]) if isinstance(writer, ExistingStore)
           else writer.get_counter(f"tombstone_seq:{key}"))
    if seq <= 0:
        return _Unreviewed()
    if early is not None:
        early.missed(key, seq, lambda evidence_id: (
            row := root.get_source(evidence_id)) is not None and any(
                span.reason == "restated_forgotten" for span in row.withheld_spans), now_ms)
    prefix = writer.get_control(f"completed_prefix:{key}")
    if prefix is None:
        return _Unreviewed()
    reviewed = int(prefix["value"]["accepted_prefix_commit_seq"])
    waiting = [row for row in root.scope_sources(key) if row.ingested_commit_seq > reviewed]
    cleared = frozenset[str]() if early is None else early.cleared(key, seq)
    parts = frozenset(row.object_id for row in waiting
                      if not (row.role == "user" and row.object_id in cleared))
    return _Unreviewed(parts, int(prefix["version"]), len(parts) < len(waiting))


def _prefix_version(writer: Writer, scope: ScopeV1) -> int:
    prefix = writer.get_control(f"completed_prefix:{scope.scope_id}")
    return -1 if prefix is None else int(prefix["version"])


def _joined(
    hidden: Hidden | None, parts: frozenset[str], memories: frozenset[str],
    *, exclude_untrusted: bool = False,
) -> Hidden | None:
    """Include the unreviewed Evidence and the memories covered by unsettled requests."""
    if not parts and not memories and not exclude_untrusted:
        return hidden

    def joined(document: MemoryDocument | EvidenceDocument) -> bool:
        if exclude_untrusted:
            item = document.snapshot if isinstance(document, MemoryDocument) else document.row
            if item.trust_tier == UNTRUSTED:
                return True
        identity = document.row.object_id
        if identity in (parts if isinstance(document, EvidenceDocument) else memories):
            return True
        return hidden is not None and hidden(document)

    return joined


def _without(
    returned: tuple[ReturnedItemV1, ...], parts: frozenset[str],
) -> tuple[ReturnedItemV1, ...]:
    """``returned`` without the Evidence parts ``parts`` names, ranked again from 1."""
    if not parts:
        return returned
    kept = [target for target in returned
            if target.kind == "memory" or target.object_id not in parts]
    return tuple(target.model_copy(update={"rank": rank})
                 for rank, target in enumerate(kept, start=1))


def _filtered(
    returned: tuple[ReturnedItemV1, ...], scope_id: str, held_memories: frozenset[str],
) -> tuple[ReturnedItemV1, ...]:
    """``returned`` without the memories the ``recall_filters`` hooks hide, ranked again
    from 1."""
    gone = held_memories | recall_hidden(scope_id, tuple(
        target.object_id for target in returned if target.kind == "memory"))
    if not gone:
        return returned
    kept = [target for target in returned
            if target.kind != "memory" or target.object_id not in gone]
    return tuple(target.model_copy(update={"rank": rank})
                 for rank, target in enumerate(kept, start=1))


def _hidden(held: Withheld) -> Hidden | None:
    """What the ranking leaves out while an accepted forget waits or runs (`_unheld`'s
    rule); None when nothing is withheld."""
    if not held:
        return None

    def hidden(document: MemoryDocument | EvidenceDocument) -> bool:
        if isinstance(document, MemoryDocument):
            return held.touches(document.row.object_id, document.snapshot.quote_spans)
        return held.evidence(document.row.object_id)

    return hidden


@dataclass(frozen=True, slots=True)
class Hiding:
    """Everything Search hides for one user at one moment (`scope_hiding`).

    Attributes:
        withdrawn: The summary-only memories an in-chat forget withdrew (`scope_withdrawn`).
        agent: An agent read's forget inputs (`agent_context`); None for the bench ranking.
        held: What an accepted forget withholds until its erasure ends (`withheld_in`).
        unsettled: The memories an unsettled forget request covers (`hidden_in`), but one that
            names the user.
        unreviewed: The stored parts that wait for their review (`_unreviewed`).
        hidden: What a ranking leaves out for ``held``, ``unsettled`` and ``unreviewed``; None
            when that is nothing.
    """

    withdrawn: frozenset[str]
    agent: AgentContext | None
    held: Withheld
    unsettled: frozenset[str]
    unreviewed: _Unreviewed
    hidden: Hidden | None
    projected: RecallSnapshot | None = None
    """A read-only view of replies whose matching tombstones were taught again."""

    @property
    def identity(self) -> tuple[object, ...] | None:
        """What it hides of a pinned root, compared by value, for a caller that keeps what it let
        through: equal identities let the same through. Each read gathers it afresh, so the
        parts hidden until their review are the ones that wait now: a new message and a
        review's end each change it. None, so nothing is kept, while an accepted forget
        withholds something, while a part shows on the early check's word alone (the review
        may withhold it, and then no copy of it stays), while a ``recall_filters`` hook is
        set, and for a context that cannot be compared."""
        forgets = None if self.agent is None else context_identity(self.agent)
        if self.projected is not None or forgets is None or self.held or (
                self.unreviewed.vouched or HOOKS.recall_filters):
            return None
        return forgets, self.withdrawn, self.unsettled, self.unreviewed

    def listing(
        self, root: RecallSnapshot, scope: ScopeV1, *, now: int, cache: SnapshotRecallCache,
        replacers: dict[str, tuple[str, ...]] | None = None,
    ) -> tuple[ListedMemory, ...]:
        """Read visible memories before deriving counts, links, names or pagination."""
        if self.agent is None:
            raise QuoteMemError("service_unhealthy", "A listing needs an agent read")
        listed = agent_listing(
            root, scope_kind=scope.scope_kind, scope_id=scope.scope_id, now=now,
            context=self.agent, cache=cache, withdrawn=self.withdrawn, replacers=replacers,
            hidden=self.hidden, hiding_key=self.identity if self.hidden is not None else None)
        if not HOOKS.recall_filters:
            return listed
        gone = recall_hidden(scope.scope_id, tuple(row.document.memory_id for row in listed))
        return tuple(row for row in listed if row.document.memory_id not in gone)

    def excluded(self, scope: ScopeV1, cache: SnapshotRecallCache) -> frozenset[str]:
        """Excluded memory ids even for versions outside the ranked population.

        History and Add results need no Search ranking to read these exclusions.
        """
        if not HOOKS.recall_filters:
            return self.unsettled
        return self.unsettled | recall_hidden(scope.scope_id, tuple(
            memory.memory_id for memory in cache.memory(scope.scope_id).documents))

    def withheld(
        self, root: RecallSnapshot, scope: ScopeV1, *, now: int, cache: SnapshotRecallCache,
    ) -> AgentWithheld:
        """The memories and parts of the scope an agent Search of ``root`` hides whatever it
        asks: read from the reading it ranks (`agent_withheld`), with the parts waiting for
        their review that no Search reads yet and what the ``recall_filters`` hooks hide."""
        if self.agent is None:
            raise QuoteMemError("service_unhealthy", "A view needs an agent read's forget inputs")
        found = agent_withheld(root, scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                               now=now, context=self.agent, cache=cache, hidden=self.hidden,
                               withdrawn=self.withdrawn)
        return AgentWithheld(
            found.memories | self.excluded(scope, cache),
            found.parts | self.unreviewed.parts)


def scope_hiding(
    writer: Writer | ExistingStore, root: RecallSnapshot, scope: ScopeV1, *, now: int,
    digest: Callable[[str], str] | None, shown: RecallSnapshot | None = None,
    reviewed_only: bool = False, bind: Callable[[str, Any], str] | None = None,
) -> Hiding:
    """What Search hides for the scope's user now: the one place its hiding rules are gathered.

    `SearchUseCase` ranks with it, and the view of the original text (``api/memory_source.py``)
    shows no more than it lets through (`Hiding.withheld`). A rule that hides something of a
    user from Search belongs here, or in the reading of the scope both use
    (``core.recall._agent_scope``), never in one of the two alone.

    Args:
        writer: The sole Writer, read only.
        root: The read pin's snapshot.
        scope: The authorized scope.
        now: The read's trusted clock.
        digest: The keyed digest of a shadow term (`ShadowKey`); None for the bench ranking,
            which reads no forget inputs and leaves unreviewed parts in.
        shown: The snapshot whose memories are shown (a knowledge read's); ``root`` by default.
        bind: Content binding of a stopped store. A live Writer supplies its own.
        reviewed_only: Hide a part that waits for its review also where no early check runs
            (``QUOTEMEM_EARLY_SEARCH=0``), where a Search may show it.
    """
    if isinstance(writer, ExistingStore):
        if bind is None:
            raise QuoteMemError("binding_mismatch", "A stopped store needs its digest")
        covered = HiddenIndex((ForgetRequestHiddenV2.model_validate(row["value"])
                               for row in writer.controls(f"forget_hidden:{scope.scope_id}:")),
                              now=now).hidden(scope.scope_id)
    else:
        bind = writer.bind_content
        covered = hidden_in(writer, scope.scope_id, now=now)
    withdrawn = scope_withdrawn(writer, scope)
    agent = None if digest is None else agent_context(writer, scope, digest, bind)
    held = withheld_in(writer, scope.scope_id)
    unsettled = frozenset(
        memory for memory in covered
        if (row := (root if shown is None else shown).get_memory(memory)) is not None
        and not any(name.entity_id == USER
                    for name in decoded_snapshot(row.snapshot_json).naming or ()))
    early = None if agent is None else known_early(writer)
    unreviewed = _Unreviewed() if agent is None or (early is None and not reviewed_only) else (
        _unreviewed(writer, root, scope, early, now))
    projected = None
    if (agent is not None and not held and not unsettled and not unreviewed.parts
            and not unreviewed.vouched and (shown is None or shown is root)):
        view, retaught = after_reteach(root, scope.scope_id, now)
        if retaught:
            projected = view
            agent = replace(agent, retaught=retaught)
    return Hiding(withdrawn, agent, held, unsettled, unreviewed,
                  _joined(_hidden(held), unreviewed.parts, unsettled), projected)


def review_version(writer: Writer, scope: ScopeV1) -> int:
    """The scope's completed-prefix Control version while `_unreviewed` can hide a part of it;
    -1 for a user who forgot nothing.

    An answer showing stored parts is read under one version and delivered under the same one
    (`SearchUseCase`, ``AgentStore.source_current``): a review that ended in between may have
    withheld a part the early check let through."""
    tombstones = writer.get_control(f"tombstone_seq:{scope.scope_id}")
    return -1 if tombstones is None or writer.get_counter(
        f"tombstone_seq:{scope.scope_id}") <= 0 else _prefix_version(writer, scope)


def _delivered_versions(
    root: RecallSnapshot, returned: Sequence[ReturnedItemV1],
) -> tuple[VersionContent, ...]:
    """The shown memory versions; delivery_projections rechecks their identity."""
    versions: list[VersionContent] = []
    for target in returned:
        if target.kind != "memory":
            continue
        row = root.get_memory(target.object_id)
        if row is None or row.current_revision_id != target.revision_id:
            raise QuoteMemError("delivery_stale", "A ranked memory changed before rendering")
        versions.append(MemoryDocument.of(row).snapshot)
    return tuple(versions)


class SearchUseCase:
    """Compose the registered Search authority, recall v4 ranking and guarded delivery.

    Args:
        writer: The sole initialized Writer.
        publisher: That Writer's registered snapshot publisher.
        auth: The exact-scope authorization boundary, resolved outside QuoteMem locks.
        embedding: The bound embedding boundary for the frozen query vector.
        queue: The application-owned FIFO shared by every Search delivery.
        profile: The serving profile; bench Search without ``as_of`` reads plain.
        clock: Trusted wall clock in integer milliseconds.
        vector_cache: Optional service-owned query-vector cache of ``embedding``.
        premise: Optional premise judge (``bench_premise``) of plain Searches.
        rerank: Optional pool re-rank (``bench_rerank``) of plain Searches of very
            large scopes (``core/pool_rerank.py``).
        conflicts: Optional conflict check (``bench_conflict_judge``) of plain Searches.
        reader: Optional reader note (``bench_reader``) of plain Searches.
        interactive: The interactive Search profile (``interactive_search``): compact
            hits, a deadline and a keyword fallback for a late query embedding. It
            takes none of the four model notes.
        plugin_delivery: Optional plugin delivery (``--concurrency
            interactive``); None keeps the bench delivery under the Writer mutex. A
            knowledge read always delivers under the Writer through ``queue``.
        recorded_query: Optional hiding of a query text and its user id for the
            ``recall`` row (module documentation); None keeps them as ranked.
        keeps_query: Whether a ``recall`` row keeps the query's words (`kept_bundle`); False
            for the Searches a forget makes with the words of its request.

    Construction starts no worker and establishes no readiness.

    Raises:
        QuoteMemError: ``schema_invalid`` for an unreleased profile, or for an interactive
            Search given a model note.
    """

    def __init__(
        self,
        writer: Writer,
        publisher: StoreReadModel,
        auth: AuthProvider,
        embedding: EmbeddingProvider,
        queue: DeliveryQueue,
        *,
        profile: Profile,
        clock: Callable[[], int] = _clock_ms,
        vector_cache: QueryVectorCache | None = None,
        premise: PremiseJudge | None = None,
        rerank: PoolReranker | None = None,
        conflicts: ConflictJudge | None = None,
        reader: ReaderNote | None = None,
        interactive: InteractiveSearch | None = None,
        plugin_delivery: PluginDelivery | None = None,
        recorded_query: Callable[[str, str], str] | None = None,
        keeps_query: bool = True,
    ) -> None:
        if StoreReadModel.get(writer) is not publisher:
            raise QuoteMemError("binding_mismatch",
                                "Search requires the Writer's registered publisher")
        if profile not in ("product", "bench"):
            raise QuoteMemError("schema_invalid", "Search profile is not released")
        if interactive is not None and any(
            note is not None for note in (premise, rerank, conflicts, reader)
        ):
            raise QuoteMemError("schema_invalid", "An interactive Search takes no model note")
        self._writer = writer
        self._publisher = publisher
        self._auth = auth
        self._embedding = embedding
        self._queue = queue
        self._profile: Profile = profile
        self._clock = clock
        self._vectors = vector_cache
        self._premise = premise
        self._rerank = rerank
        self._conflicts = conflicts
        self._reader = reader
        self._interactive = interactive
        self._plugin_delivery = plugin_delivery
        self._recorded_query = recorded_query
        self._keeps_query = keeps_query
        # Interactive query embeddings run here, so a late one is left to finish on its
        # own provider timeout (and fill the vector cache) while the Search moves on.
        self._embeddings = None if interactive is None else ThreadPoolExecutor(
            max_workers=8, thread_name_prefix="quotemem-search-embedding",
        )
        # When each scope was last searched (monotonic seconds), oldest first.
        self._searched: dict[str, float] = {}
        self._searched_lock = threading.Lock()
        # The listings an Add builds after it answers (`warm`), one at a time, and the
        # scopes waiting for one.
        self._listings = None if interactive is None else ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="quotemem-listing-warm",
        )
        self._listings_due: set[str] = set()

    @functools.cached_property
    def _shadow_key(self) -> ShadowKey:
        return ShadowKey(self._writer.bind_content)

    def __call__(self, request: SearchRequest, delivery: SearchDelivery) -> None:
        """Run ``search``; the controller's Search operation takes this object."""
        self.search(request, delivery)

    def search(self, request: SearchRequest, delivery: SearchDelivery) -> None:
        """Deliver one Search exactly once at the final guarded enqueue.

        Args:
            request: The admitted exact-user request; query and options serve
                retrieval only.
            delivery: Transport deadline, cancellation and the atomic enqueue.

        Returns:
            None after the response and its ``recall`` row are committed in one
            Writer critical section; a plugin delivery returns once the
            response is enqueued, with its row queued for the batched write.

        Raises:
            QuoteMemError: Search failures: authorization, read-model, corpus, cache or
                embedding failures (429), ``delivery_busy`` after the
                single stale recompute or when the delivery budget ends.
        """
        if (
            not isinstance(cast(object, request), SearchRequest)
            or type(request.user_id) is not str or not request.user_id
        ):
            raise QuoteMemError("invalid_request", "Search requires an exact user identity")
        scope = ScopeV1(scope_kind="user", scope_id=scope_id("user", request.user_id))
        with self._searched_lock:
            self._searched.pop(scope.scope_id, None)
            self._searched[scope.scope_id] = time.monotonic()
            while len(self._searched) > MAX_SEARCHED_SCOPES:
                del self._searched[next(iter(self._searched))]
        mode = search_mode(self._profile, request.as_of)
        if self._interactive is not None:
            delivery = DeadlineDelivery(
                delivery, delivery.received_at + self._interactive.deadline_seconds,
            )
        _check_delivery(delivery)
        plugin_delivery = self._plugin_delivery
        with ExitStack() as stack:
            queue = self._queue
            if plugin_delivery is not None:
                stack.enter_context(plugin_delivery.activity.searching())
                if mode != "knowledge":
                    queue = stack.enter_context(plugin_delivery.queues.queue(scope.scope_id))
            published = queue is not self._queue
            self._search(request, scope, mode, delivery, queue, published=published)

    def warm(self, user_id: str) -> None:
        """Build now what the next Search of a user reads from its scope that no query changes.

        An Add changes its user's scope, so the next Search reads a new view of it whose
        corpora, and for the interactive profile whose scope reading, it builds first: on a
        long history, most of its time. The Add's reception calls this once the Add is
        stored, outside the Writer: under a Search pin of its own, as a Search pins, it
        builds them (`warm_recall`) in the view's cache, where the next Search of the same
        view finds them. Only a scope searched in the last `WARM_AFTER_SEARCH_SECONDS` is
        built (a user who searches between Adds; Adds with no Search between them build
        nothing), and nothing is built while an accepted forget withholds part of the
        scope, which such a Search never keeps. It calls no provider, ranks nothing and
        delivers nothing; an unregistered scope registers nothing.

        The interactive profile also builds the scope's listing (`agent_listing`) when its
        memory list or graph was read in the last `WARM_AFTER_LISTING_SECONDS`
        (`note_listed`), in the background after the Add answers: a 5k-memory listing takes
        seconds, and a console left open then finds it built.

        Args:
            user_id: The exact external user whose Add was stored.

        Raises:
            QuoteMemError: As a Search's pin and preparation; the caller ignores them, and
                the next Search builds what is missing.
        """
        scope = ScopeV1(scope_kind="user", scope_id=scope_id("user", user_id))
        if self._listings is not None and _listed_recently(self._publisher, scope.scope_id):
            with self._searched_lock:
                due = scope.scope_id not in self._listings_due
                self._listings_due.add(scope.scope_id)
            if due:
                self._listings.submit(self._warm_listing, scope)
        with self._searched_lock:
            searched = self._searched.get(scope.scope_id)
        if searched is None or time.monotonic() - searched > WARM_AFTER_SEARCH_SECONDS:
            return
        mode = search_mode(self._profile, None)
        context = self._publisher.begin_search(self._resolve(scope), query_time=self._clock())
        bundle = prepare_bench_query(
            SearchRequest(query=WARM_QUERY, user_id=user_id, top_k=1),
            policy=context.recall_policy, mode=mode, embedding_space=context.embedding_space,
            embedding_epoch=context.embedding_token, query_time=context.query_time,
            embedding=self._embedding, lexical_only=True,
        ).bundle
        with self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                query = guard.search_bundle(context, bundle)
                agent = None
                if self._interactive is not None and _hidden(
                        withheld_in(self._writer, scope.scope_id)) is None:
                    agent = self._agent_context(scope)
                warm_recall(
                    root, query, query.policy_snapshot, allowed_scopes=context.allowed_scopes,
                    mode=mode, cache=self._publisher.recall_corpora(root), context=agent,
                )

            guard.consume_search(context, operation)

    def _search(
        self,
        request: SearchRequest,
        scope: ScopeV1,
        mode: MemoryMode,
        delivery: SearchDelivery,
        queue: DeliveryQueue,
        *,
        published: bool,
    ) -> None:
        """Run one Search's attempts in ``queue``; ``published`` delivers without the Writer."""
        state = _SearchState(self._resolve(scope), self._clock())
        _check_delivery(delivery)
        with queue.ticket(delivery.deadline) as ticket:
            with delivery.on_cancel(lambda: queue.cancel(ticket)):
                queue.wait_for_prefetch(ticket)
                while True:
                    _check_delivery(delivery)
                    try:
                        outcome, generation = self._attempt(
                            request, scope, mode, delivery, queue, ticket, state,
                            published=published,
                        )
                    except QuoteMemError as error:
                        if error.code != "delivery_stale":
                            raise
                        # The attempt's guard and content have already unwound.
                        state.recomputes += 1
                        if state.recomputes > MAX_STALE_RECOMPUTES:
                            raise QuoteMemError(
                                "delivery_busy", "Search state changed again before delivery",
                            ) from None
                        state.grant = self._resolve(scope)
                        state.query_time = self._clock()
                        continue
                    if outcome == "delivered":
                        return
                    if outcome == "queued":
                        queue.wait_for_turn(ticket)
                    elif not self._writer.mutex.wait_for_progress(
                        generation, deadline=delivery.deadline, cancellation=delivery,
                    ):
                        raise QuoteMemError("delivery_busy", "Search delivery wait ended")

    def _marks(self, scope: ScopeV1) -> tuple[QuoteSpanV1, ...]:
        """The scope's marked sentences (``forget_marks:{s}``).

        Marks only grow (``StatementForget.chat_forget``), so the latest set is the one to
        show; another scope's marks are never read.
        """
        return scope_marks(self._writer, scope)

    def _warm_listing(self, scope: ScopeV1) -> None:
        """Build the scope's listing at the published view, as its memory list reads it
        (`warm`); a failure builds nothing, and the next page builds it."""
        with self._searched_lock:
            # An Add stored from here on builds it again, at its own view.
            self._listings_due.discard(scope.scope_id)
        try:
            context = self._publisher.begin_search(self._resolve(scope),
                                                   query_time=self._clock())
            with self._publisher.pin_search(context) as guard:

                def operation(root: RecallSnapshot) -> None:
                    hiding = scope_hiding(self._writer, root, scope, now=context.query_time,
                                          digest=self._shadow_key)
                    hiding.listing(root, scope, now=context.query_time,
                                   cache=self._publisher.recall_corpora(root))

                guard.consume_search(context, operation)
        except Exception:  # noqa: BLE001 - the next page builds what is missing
            pass

    def _agent_context(self, scope: ScopeV1) -> AgentContext:
        """The interactive ranking's forget inputs: marks, the recorded shadow, requests.

        Each is read from its own Control (another scope's is never read); the shadow
        holds keyed digests only, and candidate terms are keyed the same way.
        """
        return agent_context(self._writer, scope, self._shadow_key, self._writer.bind_content)

    def _resolve(self, scope: ScopeV1) -> PrincipalGrant:
        return self._auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock()))

    def _attempt(
        self,
        request: SearchRequest,
        scope: ScopeV1,
        mode: MemoryMode,
        delivery: SearchDelivery,
        queue: DeliveryQueue,
        ticket: DeliveryTicket,
        state: _SearchState,
        *,
        published: bool,
    ) -> tuple[DeliveryAttempt, int]:
        """One guarded computation and at most one head delivery attempt."""
        context = self._publisher.begin_search(
            state.grant, query_time=state.query_time, raw_user_id=request.user_id,
            clock=self._clock,
        )
        # The provider call runs here: after the content-free pin metadata,
        # before any guard, reservation or Writer critical section.
        state.prepared = self._prepare(request, mode, context, delivery, state)
        prepared = state.prepared
        _check_delivery(delivery)
        # Only the ready FIFO head carries ticket priority for the Writer; a
        # published delivery never takes the Writer.
        reservation: AbstractContextManager[None] = (
            self._writer.mutex.delivery_reservation()
            if not published and queue.is_head(ticket) else nullcontext()
        )
        outcome: DeliveryAttempt = "queued"
        generation = 0
        with reservation, self._publisher.pin_search(context) as guard:

            def operation(root: RecallSnapshot) -> None:
                nonlocal outcome, generation
                outcome, generation = self._compute_and_deliver(
                    request, scope, mode, delivery, queue, ticket, guard, context, root,
                    guard.search_bundle(context, prepared.bundle), state, published=published,
                )

            try:
                guard.consume_search(context, operation)
            except QuoteMemError as error:
                if cast(DeliveryAttempt, outcome) == "delivered":
                    # Revoked after its delivery committed: the response stands.
                    return outcome, generation
                if error.code == "index_rebuilding" and guard.is_cancelled:
                    # A Search reads its own scope's view, so another scope's drain
                    # never revokes it. A revocation left (an embedding
                    # change, a failed publication, a finalize phase change of its
                    # own scope) is its one recompute; its own scope's fence answers
                    # that recompute's pin with 429 ``index_rebuilding``.
                    raise QuoteMemError("delivery_stale", "Search snapshot was revoked") from None
                raise
        # No guard, row or rendered body leaves the attempt.
        return outcome, generation

    def _prepare(
        self,
        request: SearchRequest,
        mode: MemoryMode,
        context: SearchContext,
        delivery: SearchDelivery,
        state: _SearchState,
    ) -> PreparedBenchQuery:
        """Freeze the query bundle; an interactive Search waits for its embedding only so long.

        An interactive Search whose embedding has not answered `InteractiveSearch.embedding_seconds`
        after the request, or failed with ``provider_unavailable``, freezes the keyword
        routes alone for the rest of the Search (``state.lexical_only``). The late call
        still finishes on its pool thread and fills the query-vector cache.
        """
        frozen = context.allowed_scopes

        def freeze(lexical_only: bool) -> PreparedBenchQuery:
            return prepare_bench_query(
                request, policy=context.recall_policy, mode=mode,
                embedding_space=context.embedding_space, embedding_epoch=context.embedding_token,
                query_time=context.query_time, embedding=self._embedding,
                previous=state.prepared, vector_cache=self._vectors,
                vector_isolation=None if self._vectors is None else integrity_digest({
                    "principal_id": frozen.principal_id,
                    "requested_scope": frozen.requested_scope.model_dump(mode="json"),
                    "grants": [grant.model_dump(mode="json") for grant in frozen.grants],
                }),
                lexical_only=lexical_only,
            )

        if self._interactive is None or self._embeddings is None:
            return freeze(False)
        if not state.lexical_only:
            wait = delivery.received_at + self._interactive.embedding_seconds - time.monotonic()
            future = self._embeddings.submit(contextvars.copy_context().run, freeze, False)
            try:
                return future.result(timeout=max(0.0, wait))
            except FutureTimeout:
                pass
            except QuoteMemError as error:
                if error.code != "provider_unavailable":
                    raise
            state.lexical_only = True
        return freeze(True)

    def _compute_and_deliver(
        self,
        request: SearchRequest,
        scope: ScopeV1,
        mode: MemoryMode,
        delivery: SearchDelivery,
        queue: DeliveryQueue,
        ticket: DeliveryTicket,
        guard: SnapshotReadGuard,
        context: SearchContext,
        root: RecallSnapshot,
        bundle: QueryBundleV1,
        state: _SearchState,
        *,
        published: bool,
    ) -> tuple[DeliveryAttempt, int]:
        """Rank, render and attempt the delivery inside the registered guard callback."""
        writer = self._writer
        # A forget accepted after this note makes the delivery recompute (`_unheld`).
        holds = hold_generation(writer, scope.scope_id)
        as_of = None if request.as_of is None else request.as_of.at
        knowledge: KnowledgeReadView | None = None
        if mode == "knowledge":
            assert as_of is not None
            knowledge = read_knowledge_view(
                writer, root, scope, recorded_as_of=as_of, query_time=context.query_time,
                check_active=lambda: _check_guarded(delivery, guard),
                baseline=guard.reads_baseline,
            )
        shown = root if knowledge is None else knowledge.root
        carried = carried_parts(
            request.query, bundle.query, root.source_corpus(scope.scope_id),
        ) if bundle.query != request.query else []
        if carried:
            # The recorded bundle keeps the parts the omitted query middle carried.
            bundle = QueryBundleV1.model_validate(
                {**bundle.model_dump(mode="json"), "carried": carried},
            )
        allowed = context.allowed_scopes
        # What this user's forgets hide from it (`scope_hiding`, the original text's rules too).
        # What an accepted forget withholds, an unsettled request covers or waits for its
        # review is ranked out, so the top k are filled without it; such a ranking is never
        # reused. The interactive profile ranks every read for an agent plugin, as-of reads too.
        hiding = scope_hiding(
            writer, root, scope, now=context.query_time, shown=shown, digest=self._shadow_key if (
                self._interactive is not None and not _BENCH_RANKING.get()) else None)
        withdrawn, agent = hiding.withdrawn, hiding.agent
        if hiding.projected is not None:
            root = shown = hiding.projected
        # A request may leave untrusted tool text out of its own answer: that hides nothing
        # from the user, so it is no rule of `scope_hiding`.
        hidden = _joined(hiding.hidden, frozenset(), frozenset(),
                         exclude_untrusted=request.exclude_untrusted)
        # What the user's saved Adds say before they are stored (``ingestion/early_parts``),
        # for an agent's plain or current read; a ranking with any is never reused.
        present = agent is not None and knowledge is None and mode in {"plain", "current"}
        early = known_early(writer) if present else None
        view = EarlyView() if early is None else early.readable(
            scope.scope_id, fence=context.fence,
            stamp=lambda: forget_stamp(writer, scope.scope_id),
            token=str(context.embedding_token), now_ms=context.query_time,
            stored=lambda evidence_id: root.get_source(evidence_id) is not None)
        # A knowledge read ranks its selected projections; it is never reused.
        key = None if knowledge is not None or hidden is not None or view.rows else _ranking_digest(
            root, scope, bundle, allowed, mode, withdrawn, reranked=self._rerank is not None,
            agent=agent,
        )
        statuses: Mapping[str, Status] = {}
        possible: frozenset[str] = frozenset()
        early_hits: tuple[EarlyHit, ...] = ()
        selected = None if knowledge is None else {
            row.object_id: row for row in knowledge.root.memory_rows(scope.scope_id)
        }
        if key is not None and state.ranked is not None and state.ranked[0] == key:
            returned = tuple(item.model_copy() for item in state.ranked[1])
            statuses = state.ranked[2]
        elif agent is not None and self._interactive is not None:
            ranking = recall_interactive(
                root, bundle, bundle.policy_snapshot, allowed_scopes=allowed, mode=mode,
                context=agent, depth=self._interactive.max_top_k,
                cache=self._publisher.recall_corpora(root),
                withdrawn=withdrawn, lexical_only=state.lexical_only, hidden=hidden,
                knowledge=selected, early=view.rows,
            )
            returned, statuses, early_hits = ranking.returned, ranking.statuses, ranking.early
            possible = ranking.possible
            if possible:
                key = None
        else:
            returned = recall_pure(
                root, bundle, bundle.policy_snapshot, allowed_scopes=allowed,
                mode=mode, cache=self._publisher.recall_corpora(root),
                knowledge=selected,
                rerank=self._rerank,
                withdrawn=withdrawn,
                lexical_only=state.lexical_only,
                hidden=hidden,
            )
        state.ranked = None if key is None else (key, returned, statuses)
        returned = _without(_unheld(shown, returned, withheld_in(writer, scope.scope_id)),
                            hiding.unreviewed.parts)
        if hiding.unsettled or HOOKS.recall_filters:
            returned = _filtered(returned, scope.scope_id, hiding.unsettled)
        _check_guarded(delivery, guard)
        versions = _delivered_versions(shown, returned)
        speakers = quote_speakers(writer, shown, scope, versions, now=context.query_time)
        projections = delivery_projections(
            shown, scope=scope, returned=returned, mode=mode, at_time=context.query_time,
            speakers=speakers, as_of=as_of,
            remainders=agent is not None and self._interactive is not None,
            join_parts=self._interactive is not None,
        )
        result = render_projections(
            projections, scope=scope, query=request.query, marks=self._marks(scope),
        ) if self._interactive is None else render_compact(
            projections, scope=scope, query=request.query, marks=self._marks(scope),
            lexical_only=state.lexical_only,
            statuses=None if agent is None else statuses, early=early_hits, possible=possible,
        )
        reader = None
        if self._reader is not None and mode in {"plain", "current"}:
            # Started first so that its call overlaps the conflict and premise checks.
            reader = self._reader_begin(result, request.query, root, scope, delivery, guard,
                                        state)
        if self._conflicts is not None and mode in {"plain", "current"}:
            result = self._conflict_noted(result, projections, state)
        premised = result
        if self._premise is not None and mode in {"plain", "current"} and not request.options:
            # A Search with answer choices asks to pick one, not to recall a premise.
            premised = self._premise_noted(
                result, request.query, projections, root, scope, delivery, guard, state,
                context.query_time,
            )
        if reader is not None and (note := reader()) is not None and premised is result:
            # A premise note says the record lacks what the question asks; the reader
            # note's facts would read as support for it, so a premise note replaces it.
            premised = reader_noted(premised, note)
        result = premised
        _check_guarded(delivery, guard)
        # Hidden here, outside every Writer section: the row's bundle (`_recorded`).
        recorded = self._recorded(bundle, request.user_id, request.query)
        # Fresh authority for the delivery instant, resolved outside QuoteMem locks.
        fresh = self._resolve(scope)
        _check_guarded(delivery, guard)
        generation = writer.mutex.progress_generation
        stale = False

        def unshown() -> bool:
            """Whether an early part this result shows stopped being shown since, or a review
            of the scope completed since its unreviewed parts were read."""
            return (bool(early_hits) and early is not None and (
                early.generation(scope.scope_id) != view.generation)) or (
                hiding.unreviewed.version >= 0
                and _prefix_version(writer, scope) != hiding.unreviewed.version)

        def commit() -> bool:
            nonlocal stale
            if not writer.mutex.acquire(blocking=False):
                return False
            try:
                if hold_generation(writer, scope.scope_id) != holds or unshown():
                    stale = True
                    return False
                try:
                    self._deliver_locked(
                        guard, context, fresh, projections, mode=mode, as_of=as_of,
                        knowledge=knowledge, shown=shown, versions=versions, bundle=recorded,
                        returned=returned, result=result, delivery=delivery,
                    )
                except QuoteMemError as error:
                    if error.code != "delivery_stale":
                        raise
                    # A stale attempt keeps this FIFO position for its recompute.
                    stale = True
                    return False
            finally:
                writer.mutex.release()
            return True

        def commit_published() -> bool:
            nonlocal stale
            assert self._plugin_delivery is not None
            rows = self._plugin_delivery.rows
            now = self._clock()
            _check_delivery(delivery)
            row = self._recall_row(context, recorded, returned, delivery, now)

            def enqueue() -> None:
                _check_delivery(delivery)
                if hold_generation(writer, scope.scope_id) != holds or unshown():
                    raise QuoteMemError("delivery_stale", "A forget was accepted during the Search")
                rows.enqueue(row, erase_epoch=context.fence.erase_epoch,
                             consent_epoch=context.fence.consent_epoch)
                delivery.deliver(result)

            try:
                guard.deliver_search_published(
                    context, fresh, projections, mode=mode, at_time=now, speakers=speakers,
                    as_of=as_of, enqueue=enqueue,
                )
            except QuoteMemError as error:
                if error.code != "delivery_stale":
                    raise
                stale = True
                return False
            return True

        outcome = queue.attempt(ticket, commit_published if published else commit)
        if stale:
            raise QuoteMemError("delivery_stale", "Search requires its one fresh recompute")
        return outcome, generation

    def _conflict_noted(
        self,
        result: SearchResult,
        projections: tuple[DeliveryProjection, ...],
        state: _SearchState,
    ) -> SearchResult:
        """Add a model-confirmed conflict note; the lexical rule only nominates pairs.

        The check reads only delivered user statements (``bench_conflict_judge``)
        and runs in the guard callback, outside every Writer section, like the
        premise judge; its note opens the negated hit after the fixed notice, and
        the premise note, added later, still opens the first hit. Without a
        confirmed pair, the first lexical nomination gets the note showing both
        statements as possibly conflicting (``possible_conflict_note``), never the
        conflict note.
        """
        assert self._conflicts is not None
        items = [delivered_said(projection) for projection in projections]
        candidates = self._conflicts.candidates(items)
        if not candidates:
            return result
        digest = hashlib.sha256(json.dumps(
            [astuple(candidate) for candidate in candidates], ensure_ascii=False,
        ).encode("utf-8")).hexdigest()
        if state.conflict is None or state.conflict[0] != digest:
            state.conflict = (digest, self._conflicts.choose(candidates))
        chosen = state.conflict[1]
        if chosen is not None:
            return conflict_noted(result, items, chosen)
        nominated = lexical_pairs(items)
        return conflict_noted(result, items, nominated[0], confirmed=False) if nominated else result

    def _complete(
        self,
        root: RecallSnapshot,
        scope: ScopeV1,
        delivery: SearchDelivery,
        guard: SnapshotReadGuard,
    ) -> bool:
        """Whether the scope's whole record is readable and indexed at this pin.

        A model note reads only delivered hits, and only over a complete record (no
        withheld, held, erased or unindexed part), so it never rests on or echoes
        forgotten text.
        """
        evidence = self._publisher.recall_corpora(root).evidence(
            scope.scope_id, check=lambda: _check_guarded(delivery, guard),
        )
        return len(evidence.documents) == len(root.scope_sources(scope.scope_id))

    def _reader_begin(
        self,
        result: SearchResult,
        query: str,
        root: RecallSnapshot,
        scope: ScopeV1,
        delivery: SearchDelivery,
        guard: SnapshotReadGuard,
        state: _SearchState,
    ) -> Callable[[], str | None] | None:
        """Start the reader note of a Search over a complete record; None when it gets none.

        The note reads the hits as rendered, before any model note joins them. Its call
        runs in the guard callback, outside every Writer section, beside the conflict
        and premise checks; a forget or revocation meanwhile cancels the guard, and the
        attempt's next check recomputes. A recompute that delivers the same hit text
        reuses the note. Should the attempt end before the returned wait runs, the call
        still finishes on its own read timeout and nothing waits for it.

        Returns:
            The wait for the note body (None on any failure or a late answer), or
            None when the query is not read or the record is not complete.
        """
        assert self._reader is not None
        message = self._reader.message(query, [hit.content for hit in result.hits])
        if message is None or not self._complete(root, scope, delivery, guard):
            return None
        digest = hashlib.sha256(message.encode("utf-8")).hexdigest()
        if state.reader is not None and state.reader[0] == digest:
            kept = state.reader[1]
            return lambda: kept
        wait = self._reader.begin(message, len(result.hits))

        def finish() -> str | None:
            note = wait()
            state.reader = (digest, note)
            return note

        return finish

    def _premise_noted(
        self,
        result: SearchResult,
        query: str,
        projections: tuple[DeliveryProjection, ...],
        root: RecallSnapshot,
        scope: ScopeV1,
        delivery: SearchDelivery,
        guard: SnapshotReadGuard,
        state: _SearchState,
        query_time: int,
    ) -> SearchResult:
        """Add the premise judge's note to a gated recall Search over a complete record.

        The judge reads only delivered hits, and only while the scope's whole
        record is readable and indexed (no withheld, held, erased or unindexed
        part), so its note never rests on or echoes forgotten text. Its call runs
        in the guard callback, outside every Writer section; a forget or revocation
        meanwhile cancels the guard, and the attempt's next check recomputes.

        A read that gets the temporal note (``bench_temporal``) or the interval
        note (``bench_interval``) is a computation over delivered dates, which
        the judge misreads: it is not judged.
        The premise note opens the first hit right after its fixed notice, so it
        precedes that hit's conflict and temporal notes.
        """
        assert self._premise is not None
        corpora = self._publisher.recall_corpora(root)
        # The user's own readable names (``p_name`` at the Search clock): a question
        # that names the user is judged like a first-person one.
        user = corpora.entity(
            scope.scope_id, check=lambda: _check_guarded(delivery, guard),
        ).retrieval(
            Readability(scope.scope_kind, scope.scope_id, query_time, root.get_source),
        ).entity(USER)
        message = self._premise.message(
            query, [hit.content for hit in result.hits],
            () if user is None else tuple(name.name for name in user.names),
        )
        if message is None or (
            temporal_note(query, projections) is not None
            or delivered_interval(query, projections) is not None
        ):
            return result
        if not self._complete(root, scope, delivery, guard):
            return result
        digest = hashlib.sha256(message.encode("utf-8")).hexdigest()
        if state.premise is None or state.premise[0] != digest:
            state.premise = (digest, self._premise.note(message))
        note = state.premise[1]
        return result if note is None else noted(result, note)

    def _deliver_locked(
        self,
        guard: SnapshotReadGuard,
        context: SearchContext,
        fresh: PrincipalGrant,
        projections: tuple[DeliveryProjection, ...],
        *,
        mode: MemoryMode,
        as_of: int | None,
        knowledge: KnowledgeReadView | None,
        shown: RecallSnapshot,
        versions: Sequence[VersionContent],
        bundle: QueryBundleV1,
        returned: tuple[ReturnedItemV1, ...],
        result: SearchResult,
        delivery: SearchDelivery,
    ) -> None:
        """Recheck, persist the delivery row and enqueue in one Writer critical section."""
        writer = self._writer
        now = self._clock()
        scope = context.allowed_scopes.requested_scope
        # Labels are re-derived at the delivery pin; check_search_delivery then
        # proves the fences unchanged, so ``shown`` still holds these parts.
        speakers: Mapping[QuoteKey, str | None] = quote_speakers(
            writer, shown, scope, versions, now=now,
        )
        guard.check_search_delivery(
            context, fresh, projections, mode=mode, at_time=now, speakers=speakers,
            as_of=as_of, knowledge=knowledge,
        )
        _check_delivery(delivery)
        writer.record_search_delivery(self._recall_row(context, bundle, returned, delivery, now))
        delivery.deliver(result)

    def _recorded(self, bundle: QueryBundleV1, user_id: str, whole: str) -> QueryBundleV1:
        """The bundle a Search's ``recall`` row keeps: its query (bounded from ``whole``, the
        query as sent, after hiding: `recorded_query`) and answer choices as
        ``recorded_query`` hides them, and neither query text nor choices when the hidden
        bundle exceeds its size; ``bundle`` itself without ``recorded_query`` or when nothing
        is hidden."""
        hide = self._recorded_query
        if hide is None:
            return bundle
        raw = bundle.model_dump(mode="json")
        options = cast(object, raw["options"])
        envelope: dict[str, object] | None = None
        choices: object = options
        if isinstance(options, dict):
            envelope = cast(dict[str, object], options)
            choices = envelope.get("choices")
        hidden: object = choices
        if isinstance(choices, list):
            hidden = [hide(choice, user_id) if isinstance(choice, str) else choice
                      for choice in cast(list[object], choices)]
        query = recorded_query(bundle.query, whole, lambda text: hide(text, user_id))
        if query == bundle.query and hidden == choices:
            return bundle
        try:
            return QueryBundleV1.model_validate({
                **raw, "query": query,
                "options": hidden if envelope is None else {**envelope, "choices": hidden}})
        except ValidationError:
            # A hidden text longer than the value it hides may exceed the bundle's size.
            return QueryBundleV1.model_validate({
                **raw, "query": "",
                "options": [] if envelope is None else {**envelope, "choices": []}})

    def _recall_row(
        self,
        context: SearchContext,
        bundle: QueryBundleV1,
        returned: tuple[ReturnedItemV1, ...],
        delivery: SearchDelivery,
        now: int,
    ) -> ReplayableRecallRowV1:
        """The ``recall`` delivery row of one Search delivered at ``now``: its query's words
        only for a user who forgot nothing (`kept_bundle`)."""
        writer = self._writer
        frozen = context.allowed_scopes
        scope = frozen.requested_scope
        bench = self._profile == "bench"
        return ReplayableRecallRowV1(
            object_id=new_ulid(), tenant_id=writer.tenant_id,
            scope_kind=scope.scope_kind, scope_id=scope.scope_id,
            environment="benchmark" if bench else "production",
            principal_id=frozen.principal_id, security_level="restricted",
            created_at=now, latency_ms=_latency_ms(delivery, time.monotonic()),
            record_class="replayable_delivery",
            trigger="benchmark_adapter" if bench else "manual",
            query_digest=writer.bind_content("recall-query", {
                "query": bundle.query, "options": bundle.options,
                "requested_scope": scope.model_dump(mode="json"),
                "as_of": None if bundle.as_of is None else bundle.as_of.model_dump(mode="json"),
                "top_k": bundle.top_k,
                **({"exclude_untrusted": True} if bundle.exclude_untrusted else {}),
            }),
            query_bundle=kept_bundle(
                writer, scope.scope_id, bundle, own=not self._keeps_query),
            allowed_scopes=frozen,
            snapshot_generation=context.metadata.generation,
            returned=list(returned), delivered_kind="rendered_evidence",
        )


def kept_bundle(writer: Writer, scope_id: str, bundle: QueryBundleV1, *,
                own: bool = False) -> QueryBundleV1:
    """The QueryBundle a Search's ``recall`` row keeps: as searched, or without its words
    (`QueryBundleV1.without_words`) once the scope has a tombstone, while a forget of it waits
    or runs, or for a forget's own Search (``own``, `bench_ranked`). A later query can name
    what the user forgot, and a forget's own query names it always ("Mike's name", searched
    before the forget's first tombstone); the row keeps the query's keyed digest, its time
    order, its vector and what it returned. The rows of the Searches before the scope's
    forget lose their words in the background after it (``store.records_scrub``)."""
    stored = writer.get_control(f"tombstone_seq:{scope_id}")
    if not (own or _BENCH_RANKING.get()) and (
            stored is None or writer.get_counter(f"tombstone_seq:{scope_id}") <= 0) and not (
            withheld_in(writer, scope_id)):
        return bundle
    return bundle.without_words()


@privacy_epoch.memo(maxsize=16_384)
def _asked(text: str) -> tuple[str, ...]:
    """What a text, read as one user message, asks to forget (the in-chat forget's finder,
    with the forms the ``agent`` mode's plugins' users write: an interactive Search serves
    those plugins, whose in-chat forget reads them too).

    Memoized: every interactive Search of a scope reads the same parts again.
    """
    return tuple(asked_part(request.statement) for request in forget_requests(
        [InputMessageV1(role="user", content=text)], complete=True))


@privacy_epoch.memo(maxsize=16_384)
def _reach(sentence: str) -> int | None:
    """Where the request of a request sentence ends (``forget_requests.request_reach``, with
    the ``agent`` mode's forms, as `_asked` reads them). Memoized as `_asked` is."""
    return request_reach(sentence, complete=True)


def bench_ranked(
    search: Callable[[SearchRequest, SearchDelivery], None],
) -> Callable[[SearchRequest, SearchDelivery], None]:
    """A Search operation whose Searches use the bench ranking in every profile.

    A forget by statement searches for what to forget; the interactive ranking withholds
    what forget requests name, which is exactly what the forget must find. Delivery,
    rendering and the deadline stay the profile's.

    Args:
        search: The controller's Search operation (it runs the use case on its caller's
            thread).

    Returns:
        The operation, ranking as bench.
    """
    def ranked(request: SearchRequest, delivery: SearchDelivery) -> None:
        token = _BENCH_RANKING.set(True)
        try:
            search(request, delivery)
        finally:
            _BENCH_RANKING.reset(token)

    return ranked
