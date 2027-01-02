"""Operations on an open agent store: details, quarantine repair and user deletion.

``AgentStore`` holds the serving runtime's own objects (its Writer, read model,
authorization, Add controller and request lifetime), captured through the
controller factory the agent composition hands the bench runtime; it adds no
second owner of anything. Every operation runs on a worker thread inside the
runtime's request lifetime, as an HTTP request does, so a shutdown drains it.

- ``details``: the store section of ``/agent/status`` (registered users,
  quarantined users, active Add owners, the embedding canary state, the scopes whose
  records the background scrub still deletes); cached for a
  few seconds, from bounded control pages, never content.
- ``users`` and ``erasures``: the user ids of the registered user scopes and how often
  each was erased, for the console's user picker and the words its page sends; read fresh
  each time, from the same control pages.
- ``list_memories`` and ``memory_graph``: one page of a user's memories
  (``api.memory_list``) and the graph of all of them (``api.memory_graph``), each
  read at one pinned Search root. The last graph is kept (``GraphCache``) while the
  store is unchanged, and so is the last conversation list of ``source_sessions``
  (``api.memory_source.SourceCache``); ``forget_graphs`` drops both after every forget and
  deletion.
- ``repair``: the explicit recovery of a stopped owner that recovers neither by itself nor
  by being set aside (``store.set_aside``): ``resume`` re-runs the owner its receipt names
  (``CompletionResumeRequestV3``), which helps once the fault's cause is cleared.
- ``completed_adds``: which of some Add requests already have their completed
  result, so the gateway can let a client read one back while new Adds are
  deferred, and count an Add sent with ``Prefer: respond-async`` as in flight
  until its extraction finished.
- ``forgets_on_record``: whether a user has any forget on record, which the gateway
  tells a plugin with each Search answer (``x-quotemem-forgets``).
- ``retire``: ends, without a successor, the active memories most of whose
  quoted words are given ranges (``api.memory_retire``); a rebuild's replay of
  the memories its journal names as ``retired``.
- ``forget_withheld``: withholds the withheld markers of a user's Evidence by a forget
  of sentences seeded with a forgotten statement; a rebuild's replay of a forget whose
  words its journal withholds.
- ``forgetting``: the runtime's forget operations; in a folder that keeps or kept secrets
  each in-chat forget run that asks to forget something runs inside the kept values' watch
  (``agent.value_sweeps``). The sweeps read and remove through ``held_values``,
  ``memory_values``, ``secret_values``, ``sentences_read``, ``memory_heads``,
  ``sentence_values``, ``value_holders``, ``writer_turn`` and ``sweep_values``.
- ``delete_user``: erases one user's memories and sources. Their Adds are held
  off; consent is withdrawn, which ends their Add cycle (``store.consent_withdrawal``),
  so an Add received before the deletion is never stored; the user's forget plans
  are closed (``ForgetLedger.drop_scope``); every memory is forgotten by the store's
  forget alone (``ForgetService.forget_deleted``: the memory, its revisions, links,
  names and candidates are deleted) and every source is erased (privacy erase:
  the Evidence text, the judge records, extraction replies, proposals,
  embeddings and reception payloads citing it, and the forget tombstones whose
  sources are all erased). The report counts what remains, which should be
  nothing readable. A Control (``UserDeletionV1``) stands from before the first of these steps
  to the answer: a deletion that a crash, a stop or a failing disk broke off is gone on with
  (``left_deletions``), and the user counts as being deleted until it ends.
- ``privacy_marks``, ``cloud_fingerprint_seq``, ``cloud_snapshot`` and ``user_of``: the cloud
  copy's reads (``quotemem.cloud``); the snapshot runs inside the request admission and
  writes nothing to the store.

Every connection of the store's database runs with ``secure_delete`` on (deleted
content is zeroed; ``store.hb_runtime``), each forget ends with a checkpoint that
empties the write-ahead log (``store.log_checkpoint``), and ``delete_user`` ends
with a truncating checkpoint that waits for readers, so the log no longer holds
pages from before the erase. ``details`` reports whether a checkpoint is pending.
"""

from __future__ import annotations

import hmac
import json
import math
import re
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import partial
from itertools import chain, groupby
from operator import itemgetter
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, cast

from quotemem.agent.exact_values import ExactValues
from quotemem.agent.journal import ForgottenVectors, JournalAddV1, held_digest
from quotemem.agent.person_replay import (
    MissedPersonV1,
    person_request,
    replay_person,
    replayed_decision,
)
from quotemem.agent.pii import contacts_said, may_say
from quotemem.agent.privacy import KnownAdd
from quotemem.agent.secrets import ValueKey
from quotemem.agent.users import dataset_name, record_main_scope
from quotemem.agent.value_port import (
    FactCheck,
    KeptValues,
    Message,
    MessageKey,
    ScopeMarks,
    check_fact,
    messages,
    said_before,
    value_places,
    written,
)
from quotemem.agent.waiting import told, waiting_adds
from quotemem.api.bench_recovery import BenchRecoveryService
from quotemem.api.bench_search import review_version, scope_marks
from quotemem.api.completion_recovery import (
    CompletionRecoveryRequestV3,
    CompletionRecoveryResponseV3,
    CompletionResumeRequestV3,
)
from quotemem.api.entities import EntityService
from quotemem.api.memory_graph import (
    GraphCache,
    MemoryGraph,
    MemoryGraphRequestV1,
    ViewMark,
    mark_digest,
    view_mark,
)
from quotemem.api.memory_list import MemoryListing, MemoryListRequestV1
from quotemem.api.memory_match import MatchCache, MemoryMatch, MemoryMatcher, TextVectors
from quotemem.api.memory_neighbourhood import MemoryNeighbourhoodRequestV1
from quotemem.api.memory_retire import MemoryRetire, QuotedRange, memories_held, memories_quoting
from quotemem.api.memory_source import (
    HeldRequest,
    MemoryMessagesRequestV1,
    MemorySessionsRequestV1,
    SourceAnswer,
    SourceCache,
    SourceReading,
    ToolsOf,
)
from quotemem.api.memory_system import (
    DerivedCache,
    SystemData,
    SystemRowsRequestV1,
    SystemStatsRequestV1,
    SystemTablesRequestV1,
)
from quotemem.api.moment_reads import LiveMoments, MomentPlan
from quotemem.api.remove_kept import KeptRemoval
from quotemem.api.subject_reads import LiveSubject, SubjectReads
from quotemem.core import privacy_epoch
from quotemem.core.admission import session_request_family
from quotemem.core.bootstrap import InitializedWorkspace
from quotemem.core.clock import now_ms
from quotemem.core.controls import ActiveEmbeddingSpaceV1, ForgottenBaseV1
from quotemem.core.entities import EndedV1, QuoteSpanV1, SupersedeRelation, taken_whole
from quotemem.core.errors import QuoteMemError, StoreClosed
from quotemem.core.forget_consent import ConsentV1
from quotemem.core.forget_state import MAX_FORGET_CHAIN, MAX_RESTATING_SPANS, ForgetSeedV1
from quotemem.core.identity import scope_id
from quotemem.core.ingestion_limits import MAX_EVIDENCE_PART_BYTES
from quotemem.core.privacy_persistence import ConsentWithdrawalInputV1
from quotemem.core.query import ScopeV1
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.readmission import admitted_request_ids
from quotemem.core.statement import MAX_TOMBSTONE_SOURCES, canonical_statement
from quotemem.core.storage_faults import is_passing
from quotemem.core.tool_names import NameCheck, unchecked
from quotemem.forget.request_record import AdminFacts
from quotemem.forget.units import subtract_spans
from quotemem.ingestion.authorization import check_add_grant
from quotemem.ingestion.early_parts import known_early
from quotemem.ingestion.privacy_cleanup import PrivacyCleanup
from quotemem.providers.auth import AuthRequest
from quotemem.providers.egress_guard import texts_of
from quotemem.publication.history import MemoryReads, MemoryRows
from quotemem.service.auth import BenchExactUserAuth
from quotemem.service.lifecycle import ServiceLifetime, ServiceUnavailable
from quotemem.service.runtime import BenchController, ControllerFactory, ForgetFactory
from quotemem.store.add_outcome import read_waiting_add, stored_adds
from quotemem.store.consent_withdrawal import is_held, withdraw_consent, withdrawn_since
from quotemem.store.cycle_cancel import live_cycle
from quotemem.store.entity_ops import TxnRows
from quotemem.store.erasure_gate import (
    gate_for,
    hold_epoch,
    known_gate,
    unplaced_vector,
    withheld_in,
)
from quotemem.store.forget_ledger import counter, ledger_of
from quotemem.store.forget_request import (
    administering,
    end,
    expire_all,
    request_key,
    requests_of,
)
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    CandidateRows,
    EvidenceRows,
    IndexedQuery,
    MemoryTableRows,
    RevisionRows,
    ScopedRunRows,
    ScopeNamespace,
    TombstoneRows,
)
from quotemem.store.read_model import StoreReadModel
from quotemem.store.session_labels import history_forms, history_wordings, stored_labels
from quotemem.store.withheld_bytes import original_rows

if TYPE_CHECKING:
    from quotemem.cloud.snapshot import CloudCapture
    from quotemem.core.forget_forms import FormIndexV1
    from quotemem.core.forget_outcome import Status
    from quotemem.core.forgotten_values import ForgottenValues
    from quotemem.ingestion.boundary import AddRequestV1
    from quotemem.service.forget import ChatWatch
    from quotemem.store.finished import SampleData
    from quotemem.store.forget_run import ForgetOwner
    from quotemem.store.writer import Writer

type RepairAction = Literal["inspect", "resume"]
type AddPeople = dict[int, tuple[str, str, str | None]]
"""The participant, source conversation and speaker name of a message, by its place."""


@dataclass(frozen=True)
class PrivacyMarks:
    """Every user scope's (erase epoch, tombstone sequence, consent epoch), when the store
    was last compacted (``records_scrub.compacted_at``) and how many scrub transactions have
    deleted records (``records_scrub.scrub_seq``); every committed forget, erasure or deletion
    of a user advances one of the counters, and so does each deletion of what a forget left."""

    scopes: dict[str, tuple[int, int, int]]
    compacted_at_ms: int | None
    scrubbed: int


DETAILS_TTL_MS = 5_000
FORGET_CONTROLS = ("forget_shadow", "forget_marks", "forget_withdrawn", "forget_kept",
                   "forget_add", "forget_handled")
"""The Controls of a scope that only a forget writes (`AgentStore.forgets_on_record`)."""
MAX_ERASE_SOURCES = 512
"""Sources per privacy erase: ``_PrivacyEraseInputV1``'s bound."""
DELETE_PAGE = MAX_FORGET_CHAIN
"""Memories one forget of a user deletion takes (``ForgetIntentV1.deletes``): its chain bound,
so a deletion reads the scope once for each such page, not once for each memory."""
DRAIN_TIMEOUT_SECONDS = 120.0
"""How long ``delete_user`` waits for the user's forgets, and a sweep of values for their Adds
too, to finish."""
CHECKPOINT_TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class ValueSweepResult:
    """What one sweep of kept values did and found after (``AgentStore.sweep_values``).

    Attributes:
        forgotten: Each memory forgotten, with its statement (it may hold a value: never
            logged).
        sentences: How many places of the Evidence were withheld.
        left: How many memories or places of the Evidence still hold a marked value said
            before its mark.
        kept_said_after: How many places hold a marked value said after its mark.
        unlabeled: How many places of what was said before a mark, and current memories,
            hold a marked short value's characters outside its labeled places (in any
            decoded view, inside other words too).
        scrubbing: The records scrub of the user's Adds is still queued
            (``store.records_scrub``): the records that showed what the sweep withheld may
            still be stored.
    """

    forgotten: tuple[tuple[str, str], ...] = ()
    sentences: int = 0
    left: int = 0
    kept_said_after: int = 0
    unlabeled: int = 0
    scrubbing: bool = False
    records: int = 0
    """How many model records of the user's Adds still hold a marked long value said before
    its mark (`AgentStore._records_left`)."""


class _ValuePlace(NamedTuple):
    """Where a kept value stands: its message, and its characters in it."""

    message: MessageKey
    start: int
    end: int
    value: str


@dataclass
class _Read:
    """The messages one reading of kept values read whole (`AgentStore._ranges`): each
    message's parts with their original bytes, and its values (``KeptValues.hits``)."""

    messages: dict[MessageKey, Message] = field(default_factory=dict[MessageKey, Message])
    hits: dict[MessageKey, list[tuple[int, int, str]]] = field(
        default_factory=dict[MessageKey, list[tuple[int, int, str]]])
    adds: dict[tuple[str, str], list[dict[str, Any]]] = field(
        default_factory=dict[tuple[str, str], list[dict[str, Any]]])


def _carried(writer: Writer, statement: str, vectors: ForgottenVectors | None) -> tuple[
        tuple[tuple[float, ...], str], tuple[str, tuple[tuple[float, ...], ...]] | None]:
    """The vector, in this store's space, and the value vectors a rebuild's tombstone of
    ``statement`` keeps: the old store's (``vectors``) when they are in this store's space;
    else a vector near no text (`unplaced_vector`) and no values, so the relearn check reads the
    statement by words and the judge alone. Nothing is embedded."""
    stored = writer.get_control("policy:embedding_space")
    space = "" if stored is None else ActiveEmbeddingSpaceV1.model_validate(
        stored["value"]).embedding_space
    if vectors is None or vectors.space != space or len(vectors.vector) != writer.dimension \
            or not any(vectors.vector):
        return (unplaced_vector(statement, writer.dimension), space), None
    values = vectors.values if vectors.values_space == space and all(
        len(value) == writer.dimension for value in vectors.values) else ()
    return (vectors.vector, space), (space, values) if values else None


def _span_pages(spans: Sequence[QuoteSpanV1]) -> Iterator[tuple[QuoteSpanV1, ...]]:
    """Keep each consent and its one tombstone within both of the owner's limits."""
    page: list[QuoteSpanV1] = []
    sources: set[str] = set()
    for span in spans:
        if len(page) == MAX_RESTATING_SPANS or (
                span.evidence_id not in sources and len(sources) == MAX_TOMBSTONE_SOURCES):
            yield tuple(page)
            page.clear()
            sources.clear()
        sources.add(span.evidence_id)
        page.append(span)
    if page:
        yield tuple(page)


@dataclass
class _Captured:
    ready: InitializedWorkspace
    publisher: StoreReadModel
    auth: BenchExactUserAuth
    controller: BenchController


def _conversation_cut(row: Mapping[str, Any]) -> bool:
    return any(span.get("whole_conversation") for span in row["withheld_spans"])


def _active_evidence(rows: Iterable[dict[str, Any] | None]) -> list[dict[str, Any]]:
    """Only evidence still active at the time of the read."""
    return [row for row in rows if row is not None and row["state"] == "active"]


@dataclass(frozen=True)
class _HistoryCheck:
    """What a scope's history check reads from the store, opened once per store state.

    Attributes:
        commit: The store's commit sequence it was read at. Any later commit retires it.
        expires: Monotonic time after which it is dropped unused.
        stored: The keyed digest of the stored rows it was read from (`_history_rows`).
        forms: Patterns for the values of the sealed statements and their source wordings.
        translations: Each statement's sealed index of translated forms.
    """

    commit: int
    expires: float
    stored: str
    forms: list[re.Pattern[str]] = field(repr=False)
    translations: list[tuple[FormIndexV1, str]] = field(repr=False)


_HISTORY_CHECK_SECONDS = 30.0
"""How long an opened history check waits for its request, from the plugin's prepare step
through a slow recall and the host's model start, and between the steps of one turn."""
_HISTORY_CHECK_USERS = 8


@dataclass(frozen=True)
class _ScopeLabels:
    """One user's label projection (`stored_labels`), kept while the user's ``forget_mark`` is
    the same, until a monotonic time."""

    mark: tuple[int, int, int]
    until: float
    shown: Callable[[str], str | None] = field(repr=False)


_LABELS_SECONDS = 30.0


@dataclass(frozen=True)
class HistoryAnswer:
    """What a history check answers for one request.

    Attributes:
        ranges: Character ranges per text, in request order.
        generation: The user's history generation (`AgentStore.history_generation`).
        complete: Whether every part of the check ran for every text
            (`history_check_complete`); when not, a later check can mask more.
    """

    ranges: list[list[tuple[int, int]]]
    generation: str
    complete: bool


HISTORY_TEXT_LIMIT = 8192
"""The longest text whose dictionary and part checks run in a history check: a longer one is
skipped by `translated_ranges` and `history_gate_ranges` (``ingestion.late_message``)."""


def history_check_complete(texts: Sequence[str],
                           translations: Sequence[tuple[FormIndexV1, str]],
                           deadline: float) -> bool:
    """Whether `locate_history_values` ran every check on ``texts``, read after it returned.

    The exact-value masks always run to the end. The dictionary and part checks run only
    when there are ``translations``; they skip a text over `HISTORY_TEXT_LIMIT` and stop at
    ``deadline``. The clock only moves forward, so if it is still before the deadline now,
    no check inside saw it pass.
    """
    return not translations or (time.monotonic() < deadline
                                and all(len(text) <= HISTORY_TEXT_LIMIT for text in texts))


_GENERATION_COUNTERS = ("erase_epoch", "tombstone_seq", "consent_epoch")
"""Scope counters that only grow: a forget, an erase and a deletion each advance one, so a
history generation is never given again once what it covered has changed."""


@dataclass(frozen=True)
class _HistoryRows:
    """The committed rows a scope's history check reads, before any statement is opened.

    Attributes:
        tombstones: The scope's tombstone rows (`IndexedReader.history_tombstones`).
        controls: Each tombstone's value Control row, in the same order, or None.
        wordings: The phrases its sources withhold (`history_wordings`).
        stored: The keyed digest of all three (`_history_rows`).
    """

    tombstones: list[dict[str, Any]]
    controls: list[dict[str, Any] | None]
    wordings: set[str] = field(repr=False)
    stored: str


def _history_rows(writer: Writer, scope: ScopeV1) -> _HistoryRows:
    """Read what the history check reads from the store, and bind it under the store's key."""
    from quotemem.core.identity import control_id
    from quotemem.store.forget_values import values_key

    rows = writer.indexed_reader().history_tombstones(scope)
    keys = [control_id(values_key(scope.scope_id, row["object_id"])) for row in rows]
    controls = writer.get_rows("control", keys) if keys else []
    words = history_wordings(writer, scope.scope_id, rows)
    stored = writer.bind_content("history-generation-stored", {
        "scope_id": scope.scope_id,
        "counters": [counter(writer, f"{name}:{scope.scope_id}")
                     for name in _GENERATION_COUNTERS],
        # Only what decides a mask: a statement by its digest, and whether it has a forms
        # index (written once, in its tombstone's commit, so the tombstone pins its content).
        "tombstones": sorted(
            [row["object_id"], row["statement_digest"], sorted(row["source_evidence_ids"]),
             row["forget_run_id"], control is not None and bool(control["value"].get("forms"))]
            for row, control in zip(rows, controls, strict=True)),
        "wordings": sorted(words),
    })
    return _HistoryRows(rows, controls, words, stored)


def _history_generation(writer: Writer, scope_id: str, stored: str) -> str:
    """The history generation: the stored rows' digest with the scope's armed plans, read now.

    A forget arms its values in this process before its tombstone is written; the check
    applies them at once, so they are read on every answer, never kept with the rows.
    """
    from quotemem.store.forgotten_needles import port

    armed = [[plan.plan_ref, plan.armed_seq, plan.armed_at,
              sorted((*(value.needle_id for value in plan.values),
                      *(guard.digest for guard in plan.guards)))]
             for plan in port().armed(scope_id)]
    return writer.bind_content("history-generation", {"stored": stored, "armed": armed})


def locate_history_values(
    scope_id: str, texts: list[str], stones: Iterable[Mapping[str, Any]],
    wordings: Iterable[str] = (), translations: Sequence[tuple[FormIndexV1, str]] = (),
    *, deadline: float = math.inf, forms: Sequence[re.Pattern[str]] | None = None,
) -> list[list[tuple[int, int]]]:
    """Apply the store's armed checks and the values of this scope's sealed statements.

    ``forms`` are the patterns of ``stones`` and ``wordings`` when a caller already has them.
    """
    from quotemem.agent.exact_values import merge_spans
    from quotemem.ingestion.late_message import history_gate_ranges, translated_ranges
    from quotemem.store.forgotten_needles import AddMode, TextRole, TextUnit, port

    if forms is None:
        forms = history_forms(stones, wordings)
    result: list[list[tuple[int, int]]] = []
    for text in texts:
        hits = port().char_ranges(scope_id, TextUnit("", text, TextRole.TOOL), AddMode.AGENT)
        hits.extend(match.span() for form in forms for match in form.finditer(text))
        result.append(merge_spans(hits))

    # Never let dictionary work on a long chat crowd out an exact mask.
    if translations:
        for i, text in enumerate(texts):
            if time.monotonic() >= deadline:
                break
            spans = list(translated_ranges(translations, text, history_deadline=deadline))
            if spans:
                result[i] = merge_spans([*result[i], *spans])
        grounded = [(index, statement) for index, statement in translations if index.gate]
        if grounded:
            for i, text in enumerate(texts):
                if time.monotonic() >= deadline:
                    break
                extra = list(history_gate_ranges(grounded, text, deadline))
                if extra:
                    result[i] = merge_spans([*result[i], *extra])
    return result


class AgentStore:
    """The open store's operations for the agent gateway.

    Args:
        clock_ms: The trusted wall clock in epoch milliseconds.
        sleep: Waits between polls (tests replace it).
    """

    def __init__(
        self, *, clock_ms: Callable[[], int] = now_ms,
        sleep: Callable[[float], None] = time.sleep, demo: bool = False,
    ) -> None:
        self._demo = demo
        self._clock_ms = clock_ms
        self._sleep = sleep
        self.capped: Callable[[], bool] = lambda: False
        """Whether the day's spending cap holds the model calls back."""
        self._captured: _Captured | None = None
        self._lifetime: ServiceLifetime | None = None
        self._details: tuple[int, dict[str, object]] | None = None
        self._history_checks: dict[str, _HistoryCheck] = {}
        self._labels: dict[str, _ScopeLabels] = {}
        self._lock = threading.Lock()
        privacy_epoch.owned(self._clear_projections)
        self._deleting: set[str] = set()
        """The users whose deletion has not ended, run by somebody now or broken off."""
        self._running: set[str] = set()
        """Those of `_deleting` whose deletion somebody runs now."""
        self._checkpoints: dict[str, dict[str, object]] = {}
        """Completed deletions awaiting only a WAL checkpoint. Opening retries it after a crash."""
        self.taking_out: Callable[[], bool] = lambda: False
        """Whether a removal of kept privacy data changes rows now (``agent.privacy_removal``):
        no cloud copy is begun meanwhile."""
        self.finish_add: Callable[[AddRequestV1], bool] = lambda _: False
        """Has the forget work of a saved Add done; whether anybody does it
        (``BenchRuntime.finish_add``)."""
        self.port: ForgottenValues | None = None
        """The store's checks of forgotten kept values (``core.forgotten_values``), set on its
        Writer before the runtime builds anything on it; ``on_open`` then runs."""
        self.on_open: Callable[[], None] | None = None
        self._writer: Writer | None = None
        """The store's Writer, from the moment ``on_open`` runs."""
        self._graphs = GraphCache(clock_ms)
        self._system = DerivedCache(clock_ms)
        self._conversations = SourceCache(clock_ms)
        self._texts = TextVectors()
        self._matches = MatchCache()

    # Composition -----------------------------------------------------------------
    def capturing(self, factory: ControllerFactory) -> ControllerFactory:
        """Wrap the runtime's controller factory to keep its objects; nothing else changes."""
        def build(
            ready: InitializedWorkspace, publisher: StoreReadModel, auth: BenchExactUserAuth,
            /, **kwargs: Any,
        ) -> BenchController:
            if self.port is not None:
                # Before any Add of this run is ordered or committed.
                ready.writer.forgotten_values = self.port
                self._writer = ready.writer
                if self.on_open is not None:
                    self.on_open()
            controller = factory(ready, publisher, auth, **kwargs)
            self._captured = _Captured(ready, publisher, auth, controller)
            return controller

        return cast(ControllerFactory, build)

    def pending_work(self) -> bool:
        """Read live Add owners and queued forgets without the status cache."""
        from quotemem.store.records_scrub import queued_scopes

        def pending(captured: _Captured) -> bool:
            writer = captured.ready.writer
            return bool(queued_scopes(writer)
                        or writer.indexed_reader().active_finalize_leases(limit=1))

        return self._admitted(pending)

    def pause_if_idle(self) -> bool:
        """Reserve the store and its Add workers together for a change of release."""
        from quotemem.ingestion.add_scheduler import AddController

        captured, lifetime = self._captured, self._lifetime
        return (lifetime is not None and captured is not None and not self.deleting_any()
                and isinstance(captured.controller, AddController)
                and lifetime.pause_if_idle(captured.controller.pool.pause_if_idle))

    def read_waiting_again(self) -> None:
        """Read the messages set aside again now, with other models. A store that is not open
        yet does so when it opens."""
        self._texts.clear()
        self._matches.clear()
        if self._captured is not None:
            self._captured.controller.read_waiting_again()

    def attach(self, lifetime: ServiceLifetime, *, main_user: str | None = None) -> None:
        """Discard expired requests and learn of the deletions an earlier run left before the
        first read, then bind the runtime lifetime."""
        from quotemem.cloud.snapshot import user_of

        if (captured := self._captured) is not None:
            writer = captured.ready.writer
            expire_all(writer, now=self._clock_ms(), starting=True)
            left = [user_of(writer, str(row["key"]).split(":", 1)[1])
                    for row in self._controls(captured, "user_deletion")]
            with self._lock:
                self._deleting.update(user for user in left if user is not None)
            record_main_scope(writer, main_user)
        self._lifetime = lifetime

    @property
    def open(self) -> bool:
        """Whether the runtime has started and is bound."""
        return self._captured is not None and self._lifetime is not None

    def _admitted[T](self, operation: Callable[[_Captured], T], user_id: str | None = None) -> T:
        """Run one operation on the open store. ``user_id`` says whose texts its provider
        requests carry; an operation that sends none needs no user."""
        captured, lifetime = self._captured, self._lifetime
        if captured is None or lifetime is None:
            raise StoreClosed("The store is not open")
        whose = nullcontext() if user_id is None else texts_of(scope_id("user", user_id))
        try:
            with lifetime.admission(), whose:
                return operation(captured)
        except ServiceUnavailable:
            raise StoreClosed("The store is stopping") from None

    def _scope(self, captured: _Captured, user_id: str) -> ScopeV1:
        if not user_id:
            raise QuoteMemError("invalid_request", "A user id is required")
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", user_id))

    def _grant(self, captured: _Captured, scope: ScopeV1) -> Any:
        return captured.auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock_ms()))

    # Details ---------------------------------------------------------------------
    @contextmanager
    def replying_to_add(self, user_id: str) -> Iterator[None]:
        """Keep the Add's place until its public answer is ready to send."""
        captured = self._captured
        gate = None if captured is None else known_gate(captured.ready.writer)
        with gate.adding(scope_id("user", user_id)) if gate is not None else nullcontext():
            yield

    def on_erasure_end(
        self, user_id: str, wake: Callable[[], None],
    ) -> AbstractContextManager[bool]:
        """Wake an Add when this user's erasure turns end, if any are active."""
        captured = self._captured
        gate = None if captured is None else known_gate(captured.ready.writer)
        return nullcontext(False) if gate is None else gate.on_idle(scope_id("user", user_id), wake)

    def deleting_any(self) -> bool:
        """Whether any user is being deleted (the gateway then reads each Add's user)."""
        with self._lock:
            return bool(self._deleting)

    def deleting(self, user_id: str) -> bool:
        """Whether ``user_id`` is being deleted; its Adds are refused meanwhile."""
        with self._lock:
            return user_id in self._deleting

    def details(self) -> dict[str, object]:
        """The store section of ``/agent/status``; content-free and cached briefly."""
        now = self._clock_ms()
        with self._lock:
            cached = self._details
            if cached is not None and now - cached[0] < DETAILS_TTL_MS:
                return cached[1]
        document = self._admitted(self._read_details)
        with self._lock:
            self._details = (now, document)
            document = {**document, "deleting_users": len(self._deleting)}
        return document

    def _controls(self, captured: _Captured, namespace: ScopeNamespace,
                  ) -> Iterator[dict[str, Any]]:
        reader = captured.ready.writer.indexed_reader()
        after: str | None = None
        while True:
            page = reader.scope_controls(namespace, after=after, limit=MAX_PAGE_SIZE)
            yield from page
            if len(page) < MAX_PAGE_SIZE:
                return
            after = cast(str, page[-1]["key"]).split(":", 1)[1]

    def _read_details(self, captured: _Captured) -> dict[str, object]:
        writer = captured.ready.writer
        users: dict[str, str] = {}
        scopes = 0
        for row in self._controls(captured, "scope"):
            scopes += 1
            value = cast(dict[str, Any], row["value"])
            if value.get("scope_kind") == "user" and isinstance(value.get("raw_external_id"), str):
                users[cast(str, row["key"]).split(":", 1)[1]] = cast(str, value["raw_external_id"])
        quarantined: list[dict[str, object]] = []
        for row in self._controls(captured, "scope_quarantine"):
            scope = cast(str, row["key"]).split(":", 1)[1]
            value = cast(dict[str, Any], row["value"])
            quarantined.append({
                "user_id": users.get(scope), "scope_id": scope, "stage": value.get("stage"),
                "error_code": value.get("error_code"), "since_ms": row.get("updated_at"),
            })
        from quotemem.store.records_scrub import scrub_status

        reader = writer.indexed_reader()
        owners: list[tuple[str, str]] = []
        after: str | None = None
        while True:
            page = reader.active_finalize_leases(after=after, limit=MAX_PAGE_SIZE)
            owners.extend((cast(str, row["key"]).removeprefix("lease:finalize:"),
                           cast(str, row["value"]["owner_run_id"])) for row in page)
            if len(page) < MAX_PAGE_SIZE:
                break
            after = owners[-1][0]
        ready = captured.ready
        log = writer.runtime.log
        checkpoint = None if log is None else log.state()
        datasets = sum(dataset_name(user) is not None for user in users.values())
        return {
            "registered_scopes": scopes, "users": len(users) - datasets, "datasets": datasets,
            "active_add_owners": len(owners), "quarantined_users": quarantined,
            "waiting": [entry.report() for entry in waiting_adds(
                writer, owners, capped=self.capped())],
            # A refused forget ends and releases its user, so none waits for a repair.
            "forget_attention_users": [],
            "embedding": {
                "canary_state": ready.drift_state,
                "mean_cosine_deviation": round(ready.mean_cosine_deviation, 6),
            },
            "log_checkpoint": None if checkpoint is None else {
                "pending": checkpoint.pending, "truncations": checkpoint.truncations},
            "records_scrub": scrub_status(writer),
            "measured_at_ms": self._clock_ms(),
        }

    def users(self) -> dict[str, int]:
        """The store's registered users by id, sorted, and how often each was erased
        (`erasures`); never content.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        def read(captured: _Captured) -> dict[str, int]:
            found = {
                cast(str, value["raw_external_id"]): cast(str, row["key"]).split(":", 1)[1]
                for row in self._controls(captured, "scope")
                if (value := cast(dict[str, Any], row["value"])).get("scope_kind") == "user"
                and isinstance(value.get("raw_external_id"), str)}
            writer = captured.ready.writer
            return {user: writer.get_counter(f"consent_epoch:{found[user]}")
                    for user in sorted(found)}

        return self._admitted(read)

    def count_mark(self, user_id: str) -> str | None:
        """The published view behind a count, including a held Add and temporary forgets."""
        def read(captured: _Captured) -> str | None:
            scope = self._scope(captured, user_id)
            fence = captured.publisher.published_scope_fence(scope.scope_id)
            if fence is None:
                return None
            # Listings during finalization see the retained baseline until release.
            held = fence.finalize_barrier
            return mark_digest((
                held.baseline_root_identity if held else fence.scope_seq,
                fence.erase_epoch, fence.consent_epoch, int(fence.quarantined),
                hold_epoch(captured.ready.writer, scope.scope_id),
            ), hidden=False)

        return self._admitted(read)

    def erasures(self, user_id: str) -> int:
        """How often the user was erased (``delete_user``), which only grows; 0 for one the
        store never registered.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        def read(captured: _Captured) -> int:
            scope = self._scope(captured, user_id)
            epoch = captured.ready.writer.get_control(f"consent_epoch:{scope.scope_id}")
            return 0 if epoch is None else cast(int, epoch["value"]["seq"])

        return self._admitted(read)

    # Listing ---------------------------------------------------------------------
    def load_sample(
        self, data: SampleData, *, selected: frozenset[str] | None = None,
    ) -> bool:
        """Publish an edition behind the store's normal lifetime and privacy fences."""
        from quotemem.api.finished import load_records
        from quotemem.store.finished import SAMPLE_USER

        if not self._demo:
            raise QuoteMemError("scope_denied", "Sample data requires the demo service")

        def load(captured: _Captured) -> bool:
            return load_records(
                captured.ready.writer, captured.publisher, captured.auth, self._clock_ms,
                self._scope(captured, SAMPLE_USER), SAMPLE_USER, data,
                selected=selected)

        return self._admitted(load, SAMPLE_USER)

    def list_memories(self, request: MemoryListRequestV1) -> bytes:
        """One page of a user's memories as ``/memory/list`` answers it (``api.memory_list``).

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the listing's refusals.
        """
        def read(captured: _Captured) -> bytes:
            return MemoryListing(captured.ready.writer, captured.publisher, captured.auth,
                                 clock=self._clock_ms).encoded(request)

        return self._admitted(read)

    def source_sessions(self, request: MemorySessionsRequestV1,
                        mask: Callable[[str], str] | None = None,
                        tools: ToolsOf | None = None, *, hidden: bool = False,
                        ) -> SourceAnswer:
        """One page of a user's conversations as ``/memory/sessions`` answers it
        (``api.memory_source``), made with ``mask`` and ``tools`` inside the pinned read;
        its mark names ``hidden``, the privacy-data setting off.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the reading's refusals.
        """
        def read(captured: _Captured) -> SourceAnswer:
            return SourceReading(captured.ready.writer, captured.publisher, captured.auth,
                                 clock=self._clock_ms, cache=self._conversations,
                                 ).sessions(request, mask, tools, hidden=hidden)

        return self._admitted(read)

    def source_messages(self, request: MemoryMessagesRequestV1,
                        mask: Callable[[str], str] | None = None, *,
                        words: Callable[[str], str] | None = None, hidden: bool = False,
                        ) -> SourceAnswer:
        """One page of one of a user's conversations as ``/memory/messages`` answers it
        (``api.memory_source``), made with ``mask`` and, for a speaker's label, ``words``
        inside the pinned read; its mark names ``hidden``, as `source_sessions`.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the reading's refusals.
        """
        def read(captured: _Captured) -> SourceAnswer:
            return SourceReading(captured.ready.writer, captured.publisher, captured.auth,
                                 clock=self._clock_ms).messages(
                request, mask, words=words, hidden=hidden, capped=self.capped())

        return self._admitted(read)

    def source_neighbourhood(self, request: MemoryNeighbourhoodRequestV1,
                             mask: Callable[[str], str] | None = None, *,
                             words: Callable[[str], str] | None = None, hidden: bool = False,
                             ) -> SourceAnswer:
        """One memory's neighbourhood as ``/memory/neighbourhood`` answers it
        (``api.memory_neighbourhood``), made with ``mask`` and, for a subject's name,
        ``words`` inside the original-text view's pinned read; its mark names ``hidden``, as
        `source_sessions`.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                ``memory_not_found`` and the reading's refusals.
        """
        def read(captured: _Captured) -> SourceAnswer:
            return SourceReading(captured.ready.writer, captured.publisher, captured.auth,
                                 clock=self._clock_ms).neighbourhood(
                request, mask, words=words, hidden=hidden)

        return self._admitted(read)

    def projected_review(self, user: str, session: str, request: str) -> bool:
        """Whether this Add sealed a decision before extraction.

        Check just its own parts before requesting a pinned conversation page.
        This hint grants no access to a position or its text.
        """
        def read(captured: _Captured) -> bool:
            scope = self._scope(captured, user)
            with captured.ready.writer.mutex:
                return any(span["reason"] == "forgotten_value" and span.get("review")
                           for row in self._message_parts(captured, scope, session, request)
                           for span in row["withheld_spans"])
        return self._admitted(read)

    def held_items(self, request: HeldRequest, mask: Callable[[str], str] | None,
                   origin: tuple[str, str] | None = None,
                   refs: frozenset[str] | None = None, *,
                   names: NameCheck = unchecked) -> SourceAnswer:
        """The user's pending Add decisions, under the conversation read pin; the tool of each
        is shown under ``names``."""
        return self._admitted(lambda captured: SourceReading(
            captured.ready.writer, captured.publisher, captured.auth,
            clock=self._clock_ms).held(request, mask, origin, refs, names=names))

    def source_current(self, user_id: str, answer: SourceAnswer) -> bool:
        """Whether ``answer`` may still be delivered: the user's view mark is the one it was
        read under, no part it read has expired since and no review of the user's messages
        has ended since (`quotemem.api.bench_search.review_version`): it may have withheld
        what the answer shows.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        def read(captured: _Captured) -> bool:
            writer, scope = captured.ready.writer, self._scope(captured, user_id)
            return view_mark(writer, scope.scope_id, now=self._clock_ms()) == answer.mark and (
                answer.mark is None or review_version(writer, scope) == answer.review) and (
                answer.until is None or self._clock_ms() < answer.until)

        return self._admitted(read)

    @contextmanager
    def replaying(self, entry: JournalAddV1) -> Iterator[None]:
        """The Add of ``entry`` is received with what the old store recorded beside its words:
        when it received it, and its opened reviews. For a rebuild's private store."""
        from quotemem.store.writer import ReplayedReceipt

        def stage(captured: _Captured) -> None:
            captured.ready.writer.replayed = ReplayedReceipt(
                (self._scope(captured, entry.user_id).scope_id, entry.session_id,
                 entry.request_id), entry.ingested_at_ms,
                {i: [review.model_dump_json() for review in message.reviews]
                 for i, message in enumerate(entry.messages) if message.reviews})

        def clear(captured: _Captured) -> None:
            captured.ready.writer.replayed = None

        self._admitted(stage)
        try:
            yield
        finally:
            self._admitted(clear)

    def drop_held(self, user_id: str, references: list[object]) -> int:
        """Validate the whole selection before dropping. Skip already settled references."""
        from quotemem.publication.add_items import item_key

        if not 1 <= len(references) <= 100 or not all(isinstance(r, str) for r in references):
            raise QuoteMemError("invalid_request", "Expected 1 to 100 item references")
        refs = cast(list[str], references)
        if len({item_key(ref) for ref in refs}) != len(refs):
            raise QuoteMemError("invalid_request", "Expected distinct item references")
        return len(self._decide_held(user_id, refs, confirm=False))

    def review_tool(self, user_id: str, reference: str, client: str) -> str:
        """Remember the tool of an Add which left a review; the tool remembered first."""
        from quotemem.publication.add_items import item_key
        from quotemem.store.add_review import decide

        evidence, unit, number = item_key(reference)
        return self._admitted(lambda captured: decide(
            captured.ready.writer, self._scope(captured, user_id).scope_id,
            evidence, unit*512 + number, self._clock_ms(), client=client))

    def held_add(self, user_id: str, reference: str, *, drop: bool) -> tuple[str, int] | None:
        """Spend a still-visible reference once, before any fresh teaching is submitted.
        Returns its words and when they were offered (`offered_at`), None for a drop."""
        from quotemem.publication.add_items import item_key
        from quotemem.store.add_review import offered_at

        chosen = self._decide_held(user_id, [reference], confirm=not drop)
        if not chosen:
            raise QuoteMemError("scope_denied", "Held Add unavailable")
        if drop:
            return None
        evidence, unit, number = item_key(reference)
        return chosen[0], self._admitted(lambda captured: offered_at(
            captured.ready.writer, evidence, unit*512 + number))

    def _decide_held(self, user_id: str, refs: list[str], *, confirm: bool) -> list[str]:
        """Read the selection once and recheck the pin before spending any references."""
        from quotemem.api.memory_source import HeldPage, HeldRequest
        from quotemem.publication.add_items import item_key
        from quotemem.store.add_review import decide

        if confirm and len(refs) != 1:
            raise QuoteMemError("invalid_request", "Expected one item reference")
        request = HeldRequest(user_id=user_id, limit=len(refs))

        def review(captured: _Captured) -> list[str]:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            check_add_grant(self._grant(captured, scope), scope, self._clock_ms())
            answer = SourceReading(writer, captured.publisher, captured.auth,
                                   clock=self._clock_ms).held(
                request, None, refs=frozenset(refs))
            available = HeldPage.model_validate_json(answer.body).items
            taken: list[str] = []
            with writer.mutex:
                now = self._clock_ms()
                if (not available or view_mark(writer, scope.scope_id, now=now) != answer.mark
                        or review_version(writer, scope) != answer.review):
                    return []
                for item in available:
                    evidence, unit, number = item_key(item.item_ref)
                    try:
                        taken.append(decide(writer, scope.scope_id, evidence, unit*512 + number,
                                            now, confirm=confirm))
                    except QuoteMemError as error:
                        if error.code != "scope_denied":
                            raise
            return taken

        return self._admitted(review)

    def replay_decision(self, entry: JournalAddV1, index: int) -> MissedPersonV1 | None:
        """Restore one decision after the last Add that preceded it."""
        def run(captured: _Captured) -> MissedPersonV1 | None:
            writer = captured.ready.writer
            scope = self._scope(captured, entry.user_id)
            reads = MemoryReads(writer, captured.auth, captured.publisher, clock=self._clock_ms)
            entities = EntityService(reads)
            principal = self._grant(captured, scope).principal_id
            txn = TxnRows(writer, scope.scope_kind, scope.scope_id, 0, self._clock_ms(), "")
            return replay_person(txn, entry, index, principal,
                                 lambda body: entities.decide(scope, body))

        return self._admitted(run)

    def replayed_merges(
        self, entries: Iterable[JournalAddV1],
    ) -> dict[tuple[str, str], tuple[str, str]]:
        """Resolve media receipts to the cards of successful merges and parts."""
        def read(captured: _Captured) -> dict[tuple[str, str], tuple[str, str]]:
            merges: dict[tuple[str, str], tuple[str, str]] = {}
            for entry in entries:
                for index, decision in enumerate(entry.people):
                    scope = self._scope(captured, entry.user_id)
                    principal = self._grant(captured, scope).principal_id
                    request = person_request(entry, index)
                    result = replayed_decision(
                        captured.ready.writer, scope, principal, request, decision)
                    if not result or not result.succeeded:
                        continue
                    owner = result.request["entity_id"]
                    if decision.action == "merge":
                        merges[entry.user_id, request] = result.request["other_id"], owner
                    else:
                        other = captured.ready.writer.indexed_reader().created_entity(
                            scope, result.run_id)
                        if other is not None:
                            merges[entry.user_id, request] = owner, other
            return merges

        return self._admitted(read)

    def change_person(self, user_id: str, body: dict[str, Any]) -> str:
        """Apply one decision to the selected dataset's person card."""
        def run(captured: _Captured) -> str:
            reads = MemoryReads(captured.ready.writer, captured.auth, captured.publisher,
                                clock=self._clock_ms)
            return EntityService(reads).decide(self._scope(captured, user_id), body)

        return self._admitted(run, user_id)

    def memory_graph(self, request: MemoryGraphRequestV1, mark: str | None) -> bytes:
        """A user's memory graph as ``/memory/graph`` answers it (``api.memory_graph``).

        Args:
            request: The graph request.
            mark: The digest of the user's forget mark, read before the build.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the graph's refusals.
        """
        def read(captured: _Captured) -> bytes:
            return MemoryGraph(captured.ready.writer, captured.publisher, captured.auth,
                               clock=self._clock_ms, cache=self._graphs).encoded(request, mark)

        return self._admitted(read)

    def match(self, user_id: str, texts: Sequence[str]) -> MemoryMatch | None:
        """A page's own ``texts`` against a user's current memories (``api.memory_match``);
        None for a user without memories. Read only, and no memory leaves the store.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the read's and the embedding provider's refusals.
        """
        def read(captured: _Captured) -> MemoryMatch | None:
            ready = captured.ready
            lifetime = self._lifetime
            return MemoryMatcher(
                ready.writer, captured.publisher, captured.auth, ready.providers.embedding,
                self._texts, clock=self._clock_ms, cache=self._matches,
                stop=None if lifetime is None else lifetime.stopping,
            ).match(self._scope(captured, user_id), texts)

        return self._admitted(read, user_id)

    def system_tables(self, request: SystemTablesRequestV1, mark: str | None) -> bytes:
        """A user's system data stores as ``/memory/system/tables`` answers them
        (``api.memory_system``).

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the read's refusals.
        """
        return self._admitted(lambda captured: SystemData(
            captured.ready.writer, captured.publisher, captured.auth,
            clock=self._clock_ms, cache=self._system).tables(request, mark))

    def system_rows(self, request: SystemRowsRequestV1, mark: str | None,
                    mask: Callable[[str], str] | None = None,
                    words: Callable[[str], str] | None = None) -> bytes:
        """One page of a user's system data store as ``/memory/system/rows`` answers it;
        ``mask`` hides what the read hides before rows are selected, ``words`` in the words
        a store derives (``api.memory_system.masked``).

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the read's refusals.
        """
        return self._admitted(lambda captured: SystemData(
            captured.ready.writer, captured.publisher, captured.auth,
            clock=self._clock_ms, cache=self._system).rows(request, mark, mask, words))

    def system_stats(self, request: SystemStatsRequestV1,
                     mask: Callable[[str], str] | None = None,
                     words: Callable[[str], str] | None = None) -> bytes:
        """One column's statistics as ``/memory/system/stats`` answers them; ``mask`` and
        ``words`` as for `system_rows`.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the read's refusals.
        """
        return self._admitted(lambda captured: SystemData(
            captured.ready.writer, captured.publisher, captured.auth,
            clock=self._clock_ms, cache=self._system).stats(request, mask, words))

    def live_subjects(self, user_id: str) -> dict[str, LiveSubject]:
        """The user's live subjects by id, ids and digests only (``api.subject_reads``):
        ``user``, and every active entity of the scope that a memory no forget took names.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the read's refusals (``index_rebuilding`` while a forget is unfinished).
        """
        return self.live_moments(user_id).subjects

    def planned_cuts(self, user_id: str, confirmation: Mapping[str, object],
                     ) -> list[QuoteSpanV1]:
        """The source bytes a confirmation of memories by their IDs withholds
        (``ForgetService.planned_cuts``); none for any other confirmation."""
        from quotemem.service.forget import ForgetService

        return self._admitted(lambda captured: list(ForgetService(
            captured.ready, captured.publisher, captured.auth, controller=captured.controller,
            clock=self._clock_ms).planned_cuts(user_id, confirmation)))

    def live_moments(self, user_id: str, *, plan: MomentPlan | None = None) -> LiveMoments:
        """Read the user's live subjects and readable quote locators together."""
        def read(captured: _Captured) -> LiveMoments:
            return SubjectReads(captured.ready.writer, captured.publisher, captured.auth,
                                clock=self._clock_ms).moments(
                                    self._scope(captured, user_id), plan=plan)

        return self._admitted(read)

    def note_order(self, computer_ms: int) -> tuple[int, int, str] | None:
        """A write a local client has seen before its next message."""
        def read(captured: _Captured) -> tuple[int, int, str] | None:
            writer = captured.ready.writer
            row = writer.get_control("commit_seq")
            if row is None:
                return None
            at = int(row["updated_at"])
            return at, computer_ms, writer.bind_content("console-write", [at, computer_ms])

        return self._admitted(read)

    def witnessed_write(self, proof: object, said_at: int) -> int | None:
        """Verify that this store signed the write and the date by submission."""
        if not isinstance(proof, list) or len(cast(list[object], proof)) != 3:
            return None
        at, shown, digest = cast(list[object], proof)
        if (type(at) is not int or type(shown) is not int
                or not shown <= said_at < at <= self._clock_ms()
                or not isinstance(digest, str) or not digest.isascii()):
            return None
        expected = self._admitted(
            lambda captured: captured.ready.writer.bind_content("console-write", [at, shown]))
        return at if hmac.compare_digest(expected, digest) else None

    def change_seq(self) -> int:
        """The store's ``commit_seq``: every commit advances it, so the subject photos read
        the live subjects again after any change that may have taken one
        (``agent.photos``).

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        return self.cloud_fingerprint_seq()

    def withholding(self, user_id: str) -> bool:
        """Whether an accepted forget is still committing in this user's scope.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        def read(captured: _Captured) -> bool:
            scope = self._scope(captured, user_id)
            return bool(withheld_in(captured.ready.writer, scope.scope_id))

        return self._admitted(read)

    def forget_open(self, user_id: str, plan: str = "") -> bool:
        """Whether a forget of the user began and has not ended: its erasure holds the scope, or
        the accepted selection of ``plan`` still has something to take.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        from quotemem.store.forget_run import ForgetOwner

        def read(captured: _Captured) -> bool:
            scope, writer = self._scope(captured, user_id), captured.ready.writer
            owner = ForgetOwner(writer, captured.publisher, clock=self._clock_ms)
            return bool(owner.fenced(scope)) or bool(plan) and (
                gate_for(writer).unfinished(scope.scope_id, plan))

        return self._admitted(read)

    def forget_graphs(self) -> None:
        """Drop the kept graph and conversation list: a forget, its confirmation or a user
        deletion may have removed memories or words whose text they hold (a later read misses
        them anyway, since every such change commits). The system data view's kept rows and
        the label projections go with them."""
        self._graphs.clear()
        self._matches.clear()
        self._texts.clear()
        self._system.clear()
        self._conversations.clear()
        self._clear_projections()

    def _clear_projections(self) -> None:
        """Detach both caches so a pending read can only fill its old copy."""
        with self._lock:
            self._history_checks = {}
            self._labels = {}

    # Repair ----------------------------------------------------------------------
    def repair(self, user_id: str, action: RepairAction) -> dict[str, object]:
        """Inspect or resume one user's stopped Add owner.

        ``resume`` resumes the owner the observed budget names: it lifts a quarantine once the
        fault's cause is cleared, and also renews an exhausted or refused allowance. The
        service does this by itself, or sets the owner aside (``store.set_aside``); this is for
        one whose recovery proofs refuse both. A forget never needs it: one that is refused
        ends and releases the user itself (``store.forget_run.end_refused``).

        Raises:
            QuoteMemError: ``operation_conflict`` when there is nothing to resume,
                or the owner moved since it was observed; the core's refusals.
        """
        captured = self._captured
        lifetime = self._lifetime
        if captured is None or lifetime is None:
            raise StoreClosed("The store is not open")
        service = BenchRecoveryService(captured.controller, lifetime)
        observed = cast(CompletionRecoveryResponseV3, service.inspect_completion_budget(
            CompletionRecoveryRequestV3(schema_version=3, user_id=user_id),
        ))
        scope = self._scope(captured, user_id)
        inspecting = action == "inspect"
        quarantined = captured.ready.writer.is_scope_quarantined(scope.scope_id)
        budget = observed.budget
        report: dict[str, object] = {
            "user_id": user_id, "quarantined": quarantined, "action": action,
            "failure_cause": observed.failure_cause,
            "budget_state": None if budget is None else budget.state,
            "recovery_count": None if budget is None else budget.recovery_count,
        }
        if inspecting:
            return report
        if budget is None or observed.budget_version is None:
            raise QuoteMemError("operation_conflict", "The user has no stopped Add owner to repair")
        if not quarantined and (
            budget.state == "active" and observed.failure_cause != "provider"
        ):
            raise QuoteMemError("operation_conflict", "The user's Add owner is not stopped")
        service.resume_completion_budget(CompletionResumeRequestV3(
            schema_version=3, user_id=user_id, owner_run_id=budget.owner_run_id,
            budget_version=observed.budget_version, recovery_count=budget.recovery_count,
        ))
        report["quarantined_after"] = captured.ready.writer.is_scope_quarantined(scope.scope_id)
        with self._lock:
            self._details = None
        return report

    # Forget intents ----------------------------------------------------------------
    def expire_forget_intents(self) -> int:
        """Expire unanswered requests and unconfirmed intents, even without another turn."""
        captured = self._captured
        if captured is None or not self.open:
            return 0
        from quotemem.store.forget_run import ForgetOwner

        writer = captured.ready.writer
        owner = ForgetOwner(writer, captured.publisher, clock=self._clock_ms)
        return owner.expire_intents() + expire_all(writer, now=self._clock_ms())

    def finish_left_erases(self) -> int:
        """Finish or end the privacy erases that nobody runs any more
        (``PrivacyCleanup.finish_left``); how many."""
        captured = self._captured
        if captured is None or not self.open:
            return 0
        return PrivacyCleanup(captured.ready.writer, captured.publisher,
                              clock=self._clock_ms).finish_left()

    # Adds and retirement -----------------------------------------------------------
    def completed_adds(
        self, requests: Iterable[tuple[str, str, str]],
    ) -> frozenset[tuple[str, str, str]]:
        """The ``(user_id, session_id, request_id)`` of ``requests`` whose result is stored.

        A read of each request's completed result (``add_outcome`` Control), which waits
        for no running write: a result the owner completed or an
        operator skipped, under the request's own id or, for an Add a forget
        overtook, a re-admission's (``core/readmission.py``). A user that cannot be
        read (unknown, quarantined, being erased) has none.
        """
        def read(captured: _Captured) -> frozenset[tuple[str, str, str]]:
            done: set[tuple[str, str, str]] = set()
            for user_id, asked in groupby(sorted(set(requests)), key=itemgetter(0)):
                if not user_id or self.deleting(user_id):
                    continue
                scope = self._scope(captured, user_id)
                try:
                    check_add_grant(self._grant(captured, scope), scope, self._clock_ms())
                    done.update((user_id, *stored) for stored in stored_adds(
                        captured.ready.writer, scope, [each[1:] for each in asked]))
                except QuoteMemError:
                    continue
            return frozenset(done)

        return self._admitted(read)

    def add_disposition(
        self, user_id: str, session_id: str, request_id: str,
    ) -> tuple[bool, dict[str, object] | None]:
        """Whether the user was erased after the exact admitted Add, and what waits of it to
        be read again (`waiting.told`); nothing waits of an erased one."""
        if self._captured is None:
            # A gateway around a standalone bench has no agent store attached.
            return False, None

        def read(captured: _Captured) -> tuple[bool, dict[str, object] | None]:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return False, None
            grant = self._grant(captured, scope)
            with writer.mutex:
                check_add_grant(grant, scope, self._clock_ms())
                received = writer.indexed_reader().latest_run(
                    "session_ingestion", session_request_family(scope, session_id, request_id))
                if received is not None and withdrawn_since(writer, received):
                    return True, None
                record = read_waiting_add(writer, scope, session_id, request_id)
                return False, None if record is None else told(writer, scope, record)

        return self._admitted(read)

    def arrived(self, user_id: str, session_id: str, request_id: str) -> KnownAdd | None:
        """The Add the store holds under these ids, also while it waits or under a
        re-admission's id (``core/readmission.py``): the position of the privacy switch kept
        with it, None for one that says none, its original words and the names they are said
        under (``privacy.Rules.again``). None for an Add the store does not hold."""
        from quotemem.core.run_inputs import SessionDurableRunInputV1
        from quotemem.store.owed_adds import prepared_add

        if self._captured is None:
            # A gateway around a standalone bench has no agent store attached.
            return None

        def read(captured: _Captured) -> KnownAdd | None:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return None
            grant = self._grant(captured, scope)
            with writer.mutex:
                check_add_grant(grant, scope, self._clock_ms())
                for stored_id in admitted_request_ids(request_id):
                    run = writer.indexed_reader().latest_run(
                        "session_ingestion", session_request_family(scope, session_id, stored_id))
                    if run is None:
                        continue
                    if run["input_ref"] is None:
                        saved = prepared_add(writer, scope, session_id, stored_id, run["object_id"])
                        if saved is None:
                            continue
                        position, sent = saved
                        return KnownAdd(position, [one.content for one in sent],
                                        [one.speaker for one in sent if one.speaker])
                    stored = writer.read_logical(run["input_ref"], "run_input")
                    if not isinstance(stored, SessionDurableRunInputV1):
                        raise QuoteMemError("binding_mismatch", "A stored Add has another input")
                    parts = self._message_parts(captured, scope, session_id, stored_id)
                    said = sorted(messages(original_rows(writer, parts)).items())
                    return KnownAdd(
                        stored.privacy_data, [Message(message).text for _, message in said],
                        [row["speaker_entity"] for row in parts if row["speaker_entity"]])
            return None

        return self._admitted(read)

    def holds(self, request: AddRequestV1, *, prepared: bool = False) -> bool:
        """Whether the store took exactly this Add, word for word, under its id or under a
        re-admission's. The digest it keeps of an Add tells, whatever became of its words.
        With ``prepared``, count a saved reception still waiting to be ordered too."""
        from quotemem.ingestion.boundary import build_add_admission
        from quotemem.store.owed_adds import prepared_add

        if self._captured is None:
            # A gateway around a standalone bench has no agent store attached.
            return False

        def read(captured: _Captured) -> bool:
            writer = captured.ready.writer
            scope = self._scope(captured, request.user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return False
            grant = self._grant(captured, scope)
            for stored_id in admitted_request_ids(request.request_id):
                # The agent's store serves under the bench profile (``agent.settings``).
                binding = build_add_admission(
                    request.model_copy(update={"request_id": stored_id}),
                    principal_id=grant.principal_id, profile="bench",
                    bind_content=writer.bind_content)
                with writer.mutex:
                    check_add_grant(grant, scope, self._clock_ms())
                    run = writer.indexed_reader().latest_run(
                        "session_ingestion", binding.idempotency_key)
                    if run is None or run["admission_digest"] != binding.admission_digest:
                        continue
                    if run["input_ref"] is not None or prepared and prepared_add(
                        writer, scope, request.session_id, stored_id, run["object_id"],
                    ) is not None:
                        return True
            return False

        return self._admitted(read)

    def erase_epoch(self, user_id: str) -> int | None:
        """The user's erase epoch, which each committed forget advances; None while the
        store is closed or the user has no scope (``service/add_followup.py``)."""
        def read(captured: _Captured) -> int | None:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return None
            return writer.get_counter(f"erase_epoch:{scope.scope_id}")

        try:
            return self._admitted(read)
        except QuoteMemError:
            return None

    def forget_mark(self, user_id: str) -> tuple[int, int, int] | None:
        """The user's erase epoch, tombstone sequence and consent epoch: every committed
        forget or erasure of the user advances one of them (``agent.sources`` reads it).

        Returns:
            The three counters; None when the store holds no scope for the user.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        return self._admitted(lambda captured: self._forget_counters(captured, user_id))

    def _forget_counters(self, captured: _Captured, user_id: str,
                         ) -> tuple[int, int, int] | None:
        writer = captured.ready.writer
        scope = self._scope(captured, user_id)
        if writer.get_control(f"scope:{scope.scope_id}") is None:
            return None
        erase, tombstones, consent = (
            writer.get_counter(f"{name}:{scope.scope_id}")
            for name in ("erase_epoch", "tombstone_seq", "consent_epoch"))
        return erase, tombstones, consent

    def view_mark(self, user_id: str) -> ViewMark | None:
        """The user's view mark (``api.memory_graph.view_mark``): `forget_mark` with the
        scope's hold epoch, which a forget changes when it is accepted, released or expired,
        so a view holding what it withholds, or withheld, reads again at once: a graph or an
        original-text answer is delivered only under the mark it was read under
        (``/memory/graph``, ``/memory/graph/mark``, ``api.memory_source``).

        Returns:
            The four counters; None when the store holds no scope for the user.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        def read(captured: _Captured) -> ViewMark | None:
            return view_mark(captured.ready.writer, self._scope(captured, user_id).scope_id,
                             now=self._clock_ms())

        return self._admitted(read)

    # Cloud copy ------------------------------------------------------------------------
    def privacy_marks(self) -> PrivacyMarks:
        """Every user scope's `forget_mark` counters, the store's compaction time and its
        `scrub_seq`, in one read; the cloud copy compares them with those of its copy
        (``cloud.service``).

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        from quotemem.cloud.snapshot import read_marks
        from quotemem.store.records_scrub import compacted_at, scrub_seq

        def read(captured: _Captured) -> PrivacyMarks:
            writer = captured.ready.writer
            return PrivacyMarks(read_marks(writer), compacted_at(writer.runtime.root),
                                scrub_seq(writer))

        return self._admitted(read)

    def cloud_fingerprint_seq(self) -> int:
        """The store's ``commit_seq`` (the cloud copy's change fingerprint starts from it)."""
        return self._admitted(lambda captured: captured.ready.writer.get_counter("commit_seq"))

    def cloud_snapshot[T](self, take: Callable[[CloudCapture], T]) -> T:
        """Run ``take`` over the store's Writer inside the request admission, so a shutdown
        waits for the copy and no snapshot connection outlives the store
        (``cloud.snapshot.take``)."""
        from quotemem.cloud.snapshot import CloudCapture

        def run(captured: _Captured) -> T:
            writer = captured.ready.writer
            return take(CloudCapture(writer, writer.runtime.root, lambda: (
                self.deleting_any() or self.taking_out()), self._clock_ms))

        return self._admitted(run)

    def user_of(self, scope_id: str) -> str | None:
        """The name for a cloud receipt. A deletion hides it from the start."""
        from quotemem.cloud.snapshot import user_of

        user = self._admitted(lambda captured: user_of(captured.ready.writer, scope_id))
        return None if user is not None and self.deleting(user) else user

    def existing_memories(self, user_id: str, memory_ids: Sequence[str]) -> frozenset[str]:
        """Which of ``memory_ids`` are memories of the user that no forget took: the memory
        exists and no accepted forget withholds it (``publication.history.MemoryRows``), read
        in one pinned memory read as add-items reads its memories. Ids only; a user the store
        holds no scope for has none.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping;
                the read's refusals (``index_rebuilding`` while a forget is unfinished).
        """
        def read(captured: _Captured) -> frozenset[str]:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return frozenset()

            def kept(rows: MemoryRows) -> frozenset[str]:
                rows.authorize()
                if len(memory_ids) > 1:
                    rows.prefetch_memories(memory_ids)
                found = frozenset(memory for memory in memory_ids if (
                    item := rows.memory(memory)) is not None and not rows.withheld(item))
                rows.finish()
                return found

            delivered: list[frozenset[str]] = []
            MemoryReads(writer, captured.auth, captured.publisher, clock=self._clock_ms).consume(
                scope, kept, delivered.append, completions=True)
            return delivered[0]

        return self._admitted(read)

    def session_labels(self, user_id: str | None) -> Callable[[str], str | None]:
        """The projection of a label for one user's Add receipt, import preview or tools; with
        None, for a page of every user's tools: what one user forgot is withheld there too."""
        def read(captured: _Captured) -> Callable[[str], str | None]:
            from quotemem.cloud.snapshot import read_marks

            writer = captured.ready.writer
            if user_id is None:
                return self._labels_of(writer, read_marks(writer))
            return self._labels_of(writer, {
                self._scope(captured, user_id).scope_id:
                    self._forget_counters(captured, user_id) or (0, 0, 0)})

        return self._admitted(read)

    def _labels_of(self, writer: Writer, marks: Mapping[str, tuple[int, int, int]],
                   ) -> Callable[[str], str | None]:
        """`stored_labels` of every user scope of ``marks`` at once. Lists and pages ask again
        every few seconds, so a user's projection is kept while the user's forgets stand,
        `_LABELS_SECONDS` at most; none is made for a user who never forgot anything."""
        now = time.monotonic()
        shown: list[Callable[[str], str | None]] = []
        for scope, mark in marks.items():
            if withheld_in(writer, scope):
                return lambda _: None
            if not mark[1]:
                continue
            with self._lock:
                labels = self._labels
                label = labels.get(scope)
            if label is None or label.mark != mark or label.until <= now:
                label = _ScopeLabels(mark, now + _LABELS_SECONDS, stored_labels(
                    writer, ScopeV1(scope_kind="user", scope_id=scope), pending=False))
                with self._lock:
                    for name in [name for name, kept in labels.items() if kept.until <= now]:
                        del labels[name]
                    labels[scope] = label
            shown.append(label.shown)
        return lambda label: None if any(read(label) is None for read in shown) else label

    def history_ranges(self, user_id: str, texts: list[str]) -> HistoryAnswer:
        """Locate forgotten values in the caller's request copy, without storing it.

        Args:
            user_id: The exact user whose forgets apply.
            texts: The text of each historical message.

        Returns:
            Character ranges per message, never the values or their sources, and the user's
            history generation (`history_generation`), read before the ranges: the ranges
            are never older than the generation they carry.
        """
        from quotemem.store.forget_values import opened_forms
        from quotemem.store.withheld_bytes import opened_tombstones

        def opened(writer: Writer, scope: ScopeV1, commit: int,
                   deadline: float) -> tuple[_HistoryCheck, bool]:
            read = _history_rows(writer, scope)
            stones = list(opened_tombstones(writer, read.tombstones))
            # The host supplies text alone. Batch the sealed indexes and open
            # only the forms to keep earlier messages away from encoders.
            translations: list[tuple[FormIndexV1, str]] = []
            complete = True
            for stone, control in zip(stones, read.controls, strict=True):
                if time.monotonic() >= deadline:
                    complete = False
                    break
                if control is None or not control["value"].get("forms"):
                    continue
                forms = opened_forms(writer.withheld_seal(), scope.scope_id,
                                     stone["object_id"], control["value"])
                if forms is not None and (forms.gate is not None or forms.has_translations):
                    translations.append((forms, stone["statement"]))
            return _HistoryCheck(commit, time.monotonic() + _HISTORY_CHECK_SECONDS, read.stored,
                                 history_forms(stones, read.wordings), translations), complete

        def read(captured: _Captured) -> HistoryAnswer:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            # Reserve half the plugin's 200 ms for the socket, host scheduling
            # and the ordinary check, which always runs to completion.
            started = time.monotonic()
            deadline = started + 0.100
            # Opening the sealed statements depends on the store alone, never on
            # the request. A plugin's prepare step asks with no text while the host
            # is still starting its model, so the request that follows only matches.
            # Any commit retires what was opened: a forget, an erase or an Add.
            commit = writer.get_counter("commit_seq")
            with self._lock:
                checks = self._history_checks
                for key in [key for key, kept in checks.items()
                            if kept.expires <= started or kept.commit != commit]:
                    del checks[key]
                check = checks.get(scope.scope_id)
            # Only a check opened whole is kept, so one kept was opened whole.
            complete = True
            if check is None:
                check, complete = opened(writer, scope, commit,
                                         deadline if texts else math.inf)
                if complete:
                    with self._lock:
                        while len(checks) >= _HISTORY_CHECK_USERS:
                            del checks[next(iter(checks))]
                        checks[scope.scope_id] = check
            generation = _history_generation(writer, scope.scope_id, check.stored)
            ranges = locate_history_values(scope.scope_id, texts, (), (), check.translations,
                                           deadline=deadline, forms=check.forms)
            return HistoryAnswer(ranges, generation, complete and history_check_complete(
                texts, check.translations, deadline))

        return self._admitted(read)

    def history_generation(self, user_id: str) -> str:
        """The user's history generation, as a history check would answer it now.

        Two answers for one user carry the same generation exactly when the stored rows and
        armed plans the check reads are the same: what it masks in any text is then the same.
        It is a base64url HMAC under the store's key, so it survives a restart, differs
        between users and stores, and tells nothing of what was forgotten. Forgets, erases
        and deletions advance counters it covers, so it is never given again after a change.
        A rebuild writes every row anew, so the rebuilt store answers a new one. No sealed
        statement or forms index is opened: a forget's answer pays for the rows' read alone.

        Args:
            user_id: The exact user.

        Returns:
            The generation, 43 characters of ``[A-Za-z0-9_-]``.
        """
        def read(captured: _Captured) -> str:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            commit = writer.get_counter("commit_seq")
            with self._lock:
                kept = self._history_checks.get(scope.scope_id)
            stored = (kept.stored if kept is not None and kept.commit == commit
                      else _history_rows(writer, scope).stored)
            return _history_generation(writer, scope.scope_id, stored)

        return self._admitted(read)

    def forgets_on_record(self, user_id: str) -> bool | None:
        """Whether the user has any forget on record, of any age and from any route; None
        while the store is closed or cannot be read.

        One is on record once the user's scope holds what a forget leaves: an advanced
        erase, tombstone or consent counter (a forget that erased, a deleted user), a
        forget Control (`FORGET_CONTROLS`: an in-chat forget's marks, withdrawals and
        outcomes, a forget's shadow, what a forget kept or planned, a request any route
        handled), or a forget that the store's erasure gate runs, queues or withholds for
        now. A user being deleted has one; a user the store never saw has none.
        """
        def read(captured: _Captured) -> bool:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if self.deleting(user_id):
                return True
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return False
            if any(writer.get_counter(f"{name}:{scope.scope_id}") > 0
                   for name in ("erase_epoch", "tombstone_seq", "consent_epoch")):
                return True
            if any(writer.get_control(f"{name}:{scope.scope_id}") is not None
                   for name in FORGET_CONTROLS):
                return True
            gate = known_gate(writer)
            return gate is not None and (
                gate.busy(scope.scope_id) or bool(gate.withheld(scope.scope_id)))

        try:
            return self._admitted(read)
        except QuoteMemError:
            return None

    def retire(self, user_id: str, ranges: Sequence[QuotedRange],
               relation: SupersedeRelation, end_at: EndedV1 | None = None) -> int:
        """End, as ``relation`` and at ``end_at``, the user's active memories that quote only
        ``ranges``.

        Each memory is ended by its own idempotent ``entity_update`` run (request id
        ``retire:<memory id>``), so a repeat finds nothing left to end.

        Returns:
            How many memories this call ended.

        Raises:
            QuoteMemError: The core's refusals (``api.memory_retire``).
        """
        def run(captured: _Captured) -> int:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            retire = MemoryRetire(writer, captured.auth, captured.publisher,
                                  clock=self._clock_ms)
            grant = retire.grant(scope)
            with writer.mutex:
                check_add_grant(grant, scope, self._clock_ms())
                found = memories_quoting(writer, scope, ranges)
            return sum(retire.retire(
                scope=scope, request_id=f"retire:{memory.memory_id}",
                proof=memory,
                relation=relation, end_at=end_at,
            ) for memory in found)

        return self._admitted(run)

    def removing[T](self, user_id: str, step: Callable[[KeptRemoval, ScopeV1], T]) -> T:
        """Run one piece of a removal of kept privacy data in the user's scope
        (``api.remove_kept``).

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        return self.proving(lambda removal: step(
            removal, ScopeV1(scope_kind="user", scope_id=scope_id("user", user_id))))

    def proving[T](self, step: Callable[[KeptRemoval], T]) -> T:
        """Run one piece of a removal that reads the rows of every scope."""
        return self._admitted(lambda captured: step(KeptRemoval(
            captured.ready.writer, captured.auth, captured.publisher, clock=self._clock_ms,
            finish=self.finish_add)))

    def flush_log(self) -> None:
        """Keep the runtime open until the writes behind a public answer are on disk."""
        def flush(captured: _Captured) -> None:
            log = captured.ready.writer.runtime.log
            if log is None:
                raise StoreClosed("The store is not open")
            log.flush()

        self._admitted(flush)

    def emptied_log(self) -> bool:
        """Empty the write-ahead log, so the store's file holds each page as it is now; False
        when readers kept it busy."""
        return self._admitted(self._truncate_log)

    def rewritten(self) -> bool:
        """Rewrite the live rows, then copy pages alongside new writes. False without room."""
        from quotemem.agent.compact import rewrite_open

        def rewrite(captured: _Captured) -> bool:
            with captured.ready.writer.write_scope():
                if not rewrite_open(captured.ready.writer.runtime.root / "memory.db"):
                    return False
            # Readers may pin old pages. The caller still has to empty the log and check bytes.
            workspace: Any = captured.ready.writer.runtime.workspace
            with workspace.backends.get("main").db.engine.connect() as connection:
                connection.exec_driver_sql("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            return True

        return self._admitted(rewrite)

    def outdate_copies(self) -> None:
        """Have the cloud copy made anew (``records_scrub.outdate_copies``)."""
        from quotemem.store.records_scrub import outdate_copies

        self._admitted(lambda captured: outdate_copies(captured.ready.writer, self._clock_ms()))

    def _admin_owner(self, captured: _Captured, replay_at: int | None = None) -> ForgetOwner:
        """Verify the stored act at admission. Embed only the readable remainders."""
        from quotemem.store.forget_run import ForgetOwner, workspace_embedding

        writer = captured.ready.writer
        owner = ForgetOwner(writer, captured.publisher, clock=self._clock_ms, replay_at=replay_at)
        owner.embed_remainders_with(
            lambda texts: workspace_embedding(writer, captured.ready.providers.embedding, texts))
        return owner

    def _admin_done(
        self, writer: Writer, scope: ScopeV1, consent: ConsentV1, receipt: str,
    ) -> None:
        """Each page has one record. Release its proposed rows once its receipt exists."""
        record_id = consent.request.removeprefix(request_key(scope.scope_id, ""))
        end(writer, scope, record_id, "done", (1,) if consent.items else (), receipt,
            now=self._clock_ms())

    def _withhold_page(
        self, captured: _Captured, owner: ForgetOwner, scope: ScopeV1, session: str,
        kind: Literal["replay", "value"], facts: AdminFacts, seed: ForgetSeedV1,
        enforces: int | None = None,
    ) -> int:
        """Apply store-proven spans. A journal page must replay in full."""
        writer = captured.ready.writer
        grant = self._grant(captured, scope)
        with administering(writer, scope, clock=self._clock_ms) as listed:
            consent = listed(kind, facts)
            if consent.items or kind == "replay" and set(consent.sources) != set(facts.spans):
                raise QuoteMemError("consent_exceeded", "The store did not confirm every range")
            result = owner.carry_out(scope, grant, session_id=session, consent=consent, seed=seed,
                                     enforces=enforces)
            # A marker can already be withheld by a previous journal entry. Complete
            # checks every nominated byte again. Only newly hidden bytes count here.
            if kind == "replay" and (not result.complete or not result.receipts
                                     or subtract_spans(result.withheld, consent.sources)):
                raise QuoteMemError("operation_conflict", "The page was not fully withheld")
            if result.receipts:
                self._admin_done(writer, scope, consent, result.receipts[-1])
        return len(result.withheld)

    def restore_whole_cuts(self, user_id: str, session: str, request: str, *,
                           alone: Set[int], conversation: bool) -> None:
        """Withhold again, with the marks the old store had, the messages of one replayed Add
        that the person deleted: those at the ordinals ``alone`` on their own, then with
        ``conversation`` all the others, which went with their whole conversation. Later live
        messages are never touched."""
        from quotemem.core.forget_state import CONVERSATION_PURPOSE

        def run(captured: _Captured) -> None:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            grant = self._grant(captured, scope)
            owner = self._admin_owner(captured)
            with (owner.erasure_turn(scope),
                  administering(writer, scope, clock=self._clock_ms) as listed):
                with writer.write_scope():
                    handle = writer.bind_content(CONVERSATION_PURPOSE, [scope.scope_id, session])
                left = [row for row in self._message_parts(captured, scope, session, request)
                        if row["state"] == "active" and not taken_whole(row["withheld_spans"])]
                cuts = [(single, page) for single in (True, False) for page in _span_pages([
                    QuoteSpanV1(evidence_id=row["object_id"], byte_start=row["byte_start"],
                                byte_end=row["byte_end"]) for row in left
                    if (row["ordinal"] in alone) is single and (single or conversation)])]
                for single, page in cuts:
                    consent = listed("conversation", AdminFacts(
                        conversation=handle, adds=((session, request),), spans=page))
                    intent = owner.prepare_spans(
                        scope, grant, session_id=session, spans=page, seed=None,
                        conversation=handle, single_messages=single, consent=consent)
                    result = owner.forget_spans(scope, grant, session_id=session,
                                                intent=intent.intent_key)
                    self._admin_done(writer, scope, consent, result.receipt_ref)

        self._admitted(run, user_id)

    def forget_withheld(self, user_id: str, statement: str, *,
                        markers: Set[QuotedRange],
                        enforces: int | None = None, replay_at: int | None = None,
                        vectors: ForgottenVectors | None = None) -> int:
        """Tombstone ``statement`` over the user's withheld markers; how many were withheld.

        A rebuild's replay of a forget whose words its journal replaced by the withheld
        marker (``quotemem.agent.rebuild``): only the markers export inserted at the
        supplied message offsets are withheld by a forget of sentences seeded with ``statement``
        (``ForgetOwner.carry_out``), so the new store holds the old one's
        tombstone and forget shadow, and Search reads a part holding a marker as the old
        store read the part whose words it withheld: as no hit. Neither the statement nor
        its values are embedded (`_carried`): the tombstone takes the old store's vector and
        value vectors (``vectors``) when they are in this store's space, else a vector near
        no text and no values, so what reads it reads by words. ``enforces`` is the old
        store's admission time of the forget a repeat stands for (the safety pass, a late
        marker): the forget shadow keeps its stamps (``ForgetOwner.prepare``). Markers
        already withheld are withheld again, which changes nothing, so every forgotten
        statement gets its tombstone and a resumed rebuild repeats it harmlessly. Nothing
        is done, and 0 returned, when the user's Evidence holds no marker.

        Raises:
            QuoteMemError: ``operation_conflict`` when a forget of sentences did not complete;
                the core's refusals (``store.forget_run``).
        """
        def run(captured: _Captured) -> int:
            scope = self._scope(captured, user_id)
            spans, adds = self._markers(captured, scope, markers)
            if not spans:
                return 0
            writer = captured.ready.writer
            owner = self._admin_owner(captured, replay_at)
            vector, values = _carried(writer, statement, vectors)
            seed = ForgetSeedV1(statement=canonical_statement(statement),
                                embedding=list(vector[0]), embedding_space=vector[1],
                                stated=vectors is not None and vectors.stated,
                                with_message=vectors is not None and vectors.with_message,
                                bearer=None if vectors is None else vectors.bearer)
            owner.carry_seed_values(values, None if vectors is None else vectors.forms)
            for part in _span_pages(spans):
                facts = AdminFacts(spans=part, seeded=True,
                                   adds=tuple(sorted({adds[span.evidence_id] for span in part})))
                self._withhold_page(captured, owner, scope, "quotemem-rebuild", "replay",
                                    facts, seed, enforces)
            return len(spans)

        return self._admitted(run, user_id)

    def held_memories(self, user_id: str,
                      held: Set[tuple[QuotedRange, str]]) -> frozenset[str]:
        """The ids of the user's memories an old store held when it was exported: each
        quotes only ranges of ``held`` named with its statement's digest
        (``journal.held_digest``, ``api.memory_retire.memories_held``)."""
        def run(captured: _Captured) -> frozenset[str]:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            with writer.mutex:
                return memories_held(writer, scope, held, held_digest)

        return self._admitted(run) if held else frozenset()

    def forget_earlier(self, user_id: str, statement: str,
                       sources: Set[tuple[str, str]], *, enforces: int | None = None,
                       replay_at: int | None = None,
                       keep: Set[str] = frozenset(), partly: Set[tuple[str, str]] = frozenset(),
                       held: Set[tuple[str, str, int, int, int]] = frozenset()) -> int:
        """Forget ``statement`` again over the Evidence of ``sources`` alone; how many
        memories went.

        A rebuild's safety pass (``quotemem.agent.rebuild``): ``sources`` are the (session id,
        request id) of the user's Adds the old store took at or before the forget, and only
        a memory, current or past, drawn from their Evidence alone is forgotten
        (``StatementForget.forget_earlier``). A shared name or topic can nominate a memory.
        The store checks that the proposed memories belong to the earlier Adds before
        admitting the replay. A later restatement is untouched.
        ``enforces`` is the old store's admission time of that forget: the forget shadow
        keeps the stamps the replay gave it. The memories of ``keep`` (`held_memories`: the
        old store held them after every forget) are never forgotten. ``partly`` (the Adds
        whose words the old store's forgets partly withheld) and ``held`` (the ranges its
        memories quoted) identify what the old store never held.
        Nothing forgotten is embedded: the tombstones of the memories it forgets keep no value
        vectors.

        Raises:
            QuoteMemError: ``provider_unavailable`` when a pick decision got fewer than two
                answered votes; the core's refusals (``store.forget_run``).
        """
        from quotemem.service.forget_statement import StatementForget
        from quotemem.store.forget_run import ForgetOwner

        def run(captured: _Captured) -> int:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            owner = ForgetOwner(writer, captured.publisher, clock=self._clock_ms,
                                replay_at=replay_at)
            forget = StatementForget(
                writer, owner, search=None, provider=captured.ready.providers.inference,
                clock=self._clock_ms,
                embedder=captured.ready.providers.embedding,
            )
            # A memory it forgets states the forgotten fact: its values are not embedded.
            owner.embed_values_with(None)
            owner.carry_seed_values(None)
            return forget.forget_earlier(
                scope, lambda: self._grant(captured, scope), session_id="quotemem-rebuild",
                statement=statement, sources=sources, enforces=enforces, keep=keep,
                partly=partly, held=held)

        return self._admitted(run, user_id)

    # Kept secrets ------------------------------------------------------------------
    def _message(self, captured: _Captured, scope: ScopeV1, evidence_id: str,
                 read: _Read) -> MessageKey | None:
        """The message an active Evidence part belongs to, read whole once into ``read``:
        every active part of its Add's message, with its original bytes
        (``store.withheld_bytes``), as one text (``value_port.Message``), so a value the
        parts' boundary cuts is read whole. None for a part not active."""
        writer = captured.ready.writer
        row = writer.get_row("evidence", evidence_id)
        if (row is None or row["state"] != "active" or row["scope_id"] != scope.scope_id
                or row["scope_kind"] != scope.scope_kind):
            return None
        key = (cast(str, row["session_id"]), cast(str, row["request_id"]),
               cast(int, row["ordinal"]))
        if key not in read.messages:
            if key[:2] not in read.adds:
                read.adds[key[:2]] = self._message_parts(captured, scope, key[0], key[1])
            parts = [part for part in read.adds[key[:2]] if part["ordinal"] == key[2]]
            read.messages[key] = Message(list(original_rows(writer, parts or [row])))
        return key

    def cut_messages(self, user_id: str) -> Iterator[tuple[str, Sequence[int]]]:
        """Each stored message of the user that has several parts, read whole with its
        original bytes, and the characters its second and later parts begin at
        (``secret_registry.KeptSecrets.read_parts``). Read only, also while the store opens."""
        writer = self._writer
        if writer is None or not user_id:
            return
        parts: list[dict[str, Any]] = []
        reader, after = writer.indexed_reader(), None
        query = EvidenceRows(scope_kind="user", scope_id=scope_id("user", user_id))
        while True:
            page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
            parts.extend(row for row in page if row["byte_start"] or (
                row["byte_end"] > MAX_EVIDENCE_PART_BYTES - 4))
            if len(page) < MAX_PAGE_SIZE:
                break
            after = cast(str, page[-1]["object_id"])
        for message in messages(original_rows(writer, parts)).values():
            whole = Message(message)
            if whole.starts:
                yield whole.text, whole.starts

    def _ranges(self, captured: _Captured, scope: ScopeV1,
                spans: Iterable[tuple[str, int, int]], read: _Read,
                ) -> dict[MessageKey, list[tuple[int, int]]]:
        """The character ranges of byte ``spans`` (an Evidence part, message bytes) in their
        messages, each read whole (`_message`)."""
        found: dict[MessageKey, list[tuple[int, int]]] = {}
        for evidence_id, byte_start, byte_end in spans:
            key = self._message(captured, scope, evidence_id, read)
            if key is not None:
                found.setdefault(key, []).append(
                    read.messages[key].chars_of(byte_start, byte_end))
        return found

    def _located(self, ranges: Mapping[MessageKey, list[tuple[int, int]]], read: _Read,
                 kept: KeptValues, *, withheld: bool) -> set[_ValuePlace]:
        """Where a value stands in ``ranges`` of the messages ``read`` holds
        (``KeptValues.located``)."""
        found: set[_ValuePlace] = set()
        for key, chars in ranges.items():
            message = read.messages[key]
            if key not in read.hits:
                read.hits[key] = kept.hits(key, message)
            found.update(_ValuePlace(key, *hit) for hit in kept.located(
                key, message, chars, withheld=withheld, hits=read.hits[key],
                require_coverage=withheld))
        return found

    def _memory_values(self, captured: _Captured, scope: ScopeV1, revision_id: str,
                       kept: KeptValues, read: _Read) -> tuple[set[str], set[_ValuePlace]]:
        """The kept values one memory version says itself, in its statement, keywords and
        naming (``KeptValues.written``), and where one stands in its quotes, each read in its
        whole message, but where it is withheld already. A quote can tell of more than its
        memory does, so what stands there is lost only where a forget withholds it or was
        asked for it (`sentence_values`)."""
        head = captured.ready.writer.get_row("revision", revision_id)
        if head is None:
            return set(), set()
        snapshot = cast(dict[str, Any], head["snapshot"])
        texts: list[str] = [cast(str, snapshot.get("statement", ""))]
        texts.extend(cast(list[str], snapshot.get("keywords", [])))
        for naming in cast(list[dict[str, Any]], snapshot.get("naming", [])):
            texts.extend(value for key, value in naming.items()
                         if isinstance(value, str) and not key.endswith("_id"))
        quotes = [QuoteSpanV1.model_validate(span)
                  for span in cast(list[dict[str, Any]], snapshot.get("quote_spans", []))]
        ranges = self._ranges(captured, scope, ((span.evidence_id, span.byte_start,
                                                 span.byte_end) for span in quotes), read)
        return kept.written(texts, set(ranges)), self._located(ranges, read, kept,
                                                               withheld=False)

    def secret_values(self, user_id: str, revisions: Sequence[str],
                      spans: Sequence[QuoteSpanV1], kept: KeptValues, *,
                      staying: Sequence[str] = ()) -> set[str]:
        """The kept values a forget may remove: those each named memory revision says or
        quotes (`_memory_values`) and those that stand in each span, read in its whole
        message. The words by which a memory of ``staying`` says a value itself stay for it
        (``forget.footprint``), so a named one that only quotes them takes none there. Read
        only, never logged."""
        def read(captured: _Captured) -> set[str]:
            scope = self._scope(captured, user_id)
            done = _Read()
            needed: set[_ValuePlace] = set()
            for revision in staying:
                says, quotes = self._memory_values(captured, scope, revision, kept, done)
                needed.update(place for place in quotes if place.value in says)
            found: set[str] = set()
            for revision in revisions:
                says, quotes = self._memory_values(captured, scope, revision, kept, done)
                found.update(says, (place.value for place in quotes - needed))
            ranges = self._ranges(captured, scope, ((span.evidence_id, span.byte_start,
                                                     span.byte_end) for span in spans), done)
            return found.union(place.value for place in self._located(
                ranges, done, kept, withheld=False))

        return self._admitted(read)

    def _message_parts(self, captured: _Captured, scope: ScopeV1, session_id: str,
                       request_id: str) -> list[dict[str, Any]]:
        """Every Evidence part of one Add, as stored."""
        return list(self._pages(captured, EvidenceRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id, session_id=session_id,
            request_id=request_id)))

    def _memory_check(self, captured: _Captured, scope: ScopeV1, revision_id: str,
                      marks: ScopeMarks, key: ValueKey | None,
                      parts: dict[tuple[str, str], list[dict[str, Any]]]) -> FactCheck | None:
        """What one memory version holds of the marked values (``value_port.check_fact``),
        each message its quotes cite read as one text with its original bytes, as
        `_value_places` reads it."""
        writer = captured.ready.writer
        head = writer.get_row("revision", revision_id)
        if head is None:
            return None
        snapshot = cast(dict[str, Any], head["snapshot"])
        texts: list[str] = [cast(str, snapshot.get("statement", ""))]
        texts.extend(cast(list[str], snapshot.get("keywords", [])))
        texts.extend(cast(str, naming["name"])
                     for naming in cast(list[dict[str, Any]], snapshot.get("naming", []))
                     if isinstance(naming.get("name"), str))
        quotes: list[tuple[dict[str, Any], int, int]] = []
        # Repeated citations must not duplicate parts and shift value offsets.
        cited: dict[str, dict[str, Any]] = {}
        for raw in cast(list[dict[str, Any]], snapshot.get("quote_spans", [])):
            span = QuoteSpanV1.model_validate(raw)
            row = writer.get_row("evidence", span.evidence_id)
            if row is None or row["state"] != "active":
                continue
            quotes.append((row, span.byte_start, span.byte_end))
            request = (cast(str, row["session_id"]), cast(str, row["request_id"]))
            if request not in parts:
                parts[request] = list(original_rows(
                    writer, self._message_parts(captured, scope, *request)))
            cited.update((part["object_id"], part) for part in parts[request]
                         if part["ordinal"] == row["ordinal"])
        return check_fact(marks, key, texts, quotes, list(cited.values()))

    def _history_holds(self, captured: _Captured, memory_id: str, current: str,
                       marks: ScopeMarks, key: ValueKey | None) -> bool:
        """Whether an earlier version of a memory, still stored unsealed, holds a marked
        value (its forget then stores it sealed)."""
        writer = captured.ready.writer
        earlier = [row["object_id"] for row in self._pages(
            captured, RevisionRows(memory_id=memory_id)) if row["object_id"] != current]
        for revision in writer.unsealed("revision", earlier) if earlier else []:
            row = writer.get_row("revision", revision)
            if row is None:
                continue
            snapshot = cast(dict[str, Any], row["snapshot"])
            texts = [cast(str, snapshot.get("statement", "")),
                     *cast(list[str], snapshot.get("keywords", []))]
            if any(written(marks, key, text) for text in texts):
                return True
        return False

    def _holders(self, captured: _Captured, scope: ScopeV1, marks: ScopeMarks,
                 key: ValueKey | None, *, removing: bool = False) -> list[tuple[str, str, str]]:
        """Each current memory of ``scope`` that holds a marked value said before its mark
        (``value_port.check_fact``), or whose earlier version still stored unsealed holds
        one: (memory id, revision id, statement)."""
        writer = captured.ready.writer
        parts: dict[tuple[str, str], list[dict[str, Any]]] = {}
        holders: list[tuple[str, str, str]] = []
        for item in list(self._pages(
                captured, MemoryTableRows(scope_kind="user", scope_id=scope.scope_id))):
            if item.get("lifecycle_state") != "active":
                continue
            memory_id = cast(str, item["object_id"])
            current = writer.get_row("item", memory_id)
            if current is None:
                continue
            revision = cast(str, current["current_revision_id"])
            checked = self._memory_check(captured, scope, revision, marks, key, parts)
            if checked is None:
                continue
            if checked.holds or not removing and self._history_holds(
                    captured, memory_id, revision, marks, key):
                head = writer.get_row("revision", revision)
                statement = "" if head is None else cast(
                    str, cast(dict[str, Any], head["snapshot"]).get("statement", ""))
                holders.append((memory_id, revision, statement))
        return holders

    def _scope_messages(self, captured: _Captured, scope: ScopeV1,
                        ) -> dict[MessageKey, Message]:
        """Every message of the scope's active Evidence, each read as one text with its
        original bytes (``value_port.Message``, ``store.withheld_bytes``): the whole listing
        is collected before any message is read, so no message is read from some of its
        parts, whatever their sizes or the order they are listed in."""
        writer = captured.ready.writer
        rows = [row for row in self._pages(captured, EvidenceRows(
            scope_kind=scope.scope_kind, scope_id=scope.scope_id)) if row["state"] == "active"]
        return {message_key: Message(list(original_rows(writer, cast(
            list[dict[str, Any]], parts)))) for message_key, parts in messages(rows).items()}

    def _value_places(self, captured: _Captured, scope: ScopeV1, marks: ScopeMarks,
                      key: ValueKey | None, *, removing: bool = False,
                      ) -> tuple[list[QuoteSpanV1], int, int]:
        """The places of the scope's active Evidence that hold a marked value, each message
        read as one text (`_scope_messages`): each said before its mark (to withhold), how
        many said after it (kept), and how many places hold a marked short value's
        characters outside its labeled places (``value_port.value_places``). The removal and
        the look again both read it."""
        found = self._scope_messages(captured, scope)
        places = value_places(marks, key, found)
        admitted = places.before
        if removing and admitted:
            # A sweep can cover a subset of the published marks. Check every proposed
            # range against the Writer's port, including values crossing a part boundary.
            port = captured.ready.writer.forgotten_values
            if port is None or not port.active(scope.scope_id):
                raise QuoteMemError("consent_refused", "No values are marked for this user")
            wanted = {identity for identity, _, _ in places.before}
            parts = [part for message in found.values()
                     if any(row["object_id"] in wanted for row in message.parts)
                     for part in message.parts]
            rows = {row["object_id"]: row for row in parts}
            quotes = [(rows[identity], low, high) for identity, low, high in places.before]
            _, proved = port.fact(scope.scope_id, (), quotes, parts)
            # The port can have changed between nomination and this sweep.
            # The final read still counts every proposed place outside it.
            admitted = tuple((identity, low, high) for identity, low, high in admitted
                             if (low, high) in proved.get(identity, ()))
        return ([QuoteSpanV1(evidence_id=evidence_id, byte_start=start, byte_end=end)
                 for evidence_id, start, end in admitted],
                places.after, places.unlabeled)

    def _unlabeled_memories(self, captured: _Captured, scope: ScopeV1,
                            marks: ScopeMarks) -> int:
        """How many current memories of ``scope`` hold a marked short value's characters in
        their statement, keywords or naming (in any decoded view, inside other words too),
        but those whose every quote was said after the value's mark."""
        if not marks.short:
            return 0
        shorts = ExactValues.of(marks.short)
        writer = captured.ready.writer
        found = 0
        for item in list(self._pages(
                captured, MemoryTableRows(scope_kind="user", scope_id=scope.scope_id))):
            if item.get("lifecycle_state") != "active":
                continue
            current = writer.get_row("item", cast(str, item["object_id"]))
            head = None if current is None else writer.get_row(
                "revision", cast(str, current["current_revision_id"]))
            if head is None:
                continue
            snapshot = cast(dict[str, Any], head["snapshot"])
            texts = [cast(str, snapshot.get("statement", "")),
                     *cast(list[str], snapshot.get("keywords", [])),
                     *(cast(str, naming["name"])
                       for naming in cast(list[dict[str, Any]], snapshot.get("naming", []))
                       if isinstance(naming.get("name"), str))]
            values = {value for text in texts for _, _, value in shorts.hits(text)}
            if not values:
                continue
            quoted = [row for raw in cast(list[dict[str, Any]], snapshot.get("quote_spans", []))
                      if (row := writer.get_row("evidence", cast(str, raw["evidence_id"])))
                      is not None]
            if any(not quoted or any(said_before(part)(marks.short[value][0])
                                     for part in quoted) for value in values):
                found += 1
        return found

    def _records_left(self, captured: _Captured, scope: ScopeV1, marks: ScopeMarks,
                      said_after: bool) -> tuple[int, bool]:
        """How many model records (extraction replies and proposals) of the user's Adds
        still hold a marked long value said before its mark, and whether the records scrub
        of the scope is still queued (``store.records_scrub``).

        A record of an Add owner created before the mark counts. One of an owner created
        after it (an Add received before the mark and extracted after it, or sent again)
        counts too unless the user's Evidence holds the value said after the mark
        (``said_after``): then its record may hold what was said after."""
        writer = captured.ready.writer
        scrubbing = writer.get_control(f"scrub:pending:{scope.scope_id}") is not None
        if not marks.long:
            return 0, scrubbing
        found = 0
        for run in list(self._pages(captured, ScopedRunRows(
                scope_kind=scope.scope_kind, scope_id=scope.scope_id, run_kind="finalize"))):
            created = cast(int, run["created_at"])
            for kind in ("llm_output", "proposal_snapshot"):
                for _, body in writer.find_logical_candidates(cast(str, run["object_id"]),
                                                              kind):
                    text = body.model_dump_json()
                    if any(created < marks.long[value] or not said_after
                           for value in marks.exact.found(text)):
                        found += 1
        return found, scrubbing

    def forgotten_session(self, user_id: str, evidence_id: str) -> str | None:
        """Resolve a confirmed source only when the store records a whole conversation cut."""
        def read(captured: _Captured) -> str | None:
            scope = self._scope(captured, user_id)
            row = captured.ready.writer.get_row("evidence", evidence_id)
            if row is None or (row["scope_kind"], row["scope_id"]) != (
                    scope.scope_kind, scope.scope_id):
                return None
            if _conversation_cut(row):
                return str(row["session_id"])
            return None

        return self._admitted(read)

    def session_start(self, user_id: str, session_id: str,
                      skip: Callable[[str], bool],
                      ) -> int | Literal["forgotten_conversation"] | None:
        """When the first stored message of one session of a user was said (its own time,
        else when it was received), among the Adds whose request id ``skip`` does not mark;
        None when there is none, and an erased message is none. The past-history import leaves
        a session's turns from then on to the plugin that saved them. A whole conversation cut
        takes precedence over both this cutoff and the import ledger."""
        def read(captured: _Captured) -> int | Literal["forgotten_conversation"] | None:
            scope = self._scope(captured, user_id)
            first: int | None = None
            for row in self._pages(captured, EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    session_id=session_id)):
                if _conversation_cut(row):
                    return "forgotten_conversation"
                if row["state"] == "erased" or skip(str(row.get("request_id") or "")):
                    continue
                observed = row.get("source_observed_at")
                at = int(observed if observed is not None else row["ingested_at"])
                first = at if first is None else min(first, at)
            return first

        return self._admitted(read)

    def held_adds(self, user_id: str, take: Callable[[str], bool],
                  ) -> dict[tuple[str, str], tuple[set[int], bool, int, AddPeople]]:
        """The Adds the store holds in the sessions ``take`` marks, by session and request id:
        when each of their messages was said, whether words of it are withheld, when the store
        received it, and the participants its messages name. A rebuilt store holds such an Add
        without the withheld words, so its request id no longer answers for the original ones.
        An Add whose source was erased is not held."""
        def read(captured: _Captured,
                 ) -> dict[tuple[str, str], tuple[set[int], bool, int, AddPeople]]:
            scope = self._scope(captured, user_id)
            held: dict[tuple[str, str], tuple[set[int], bool, int, AddPeople]] = {}
            for row in self._pages(captured, EvidenceRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id)):
                add = str(row["session_id"]), str(row["request_id"])
                if row["state"] == "erased" or not take(add[0]):
                    continue
                received = int(row["ingested_at"])
                times, withheld, first, people = held.get(
                    add, (set[int](), False, received, {}))
                if (observed := row.get("source_observed_at")) is not None:
                    times.add(int(observed))
                if (participant := row.get("source_participant")) is not None:
                    people[int(row["ordinal"])] = (
                        str(participant["participant_id"]), str(participant["conversation_id"]),
                        row["speaker_entity"])
                held[add] = (times, withheld or bool(row["withheld_spans"]),
                             min(first, received), people)
            return held

        return self._admitted(read)

    def records_pending(self, user_id: str) -> bool:
        """Whether the records scrub of the user's scope is still queued. Read only."""
        def read(captured: _Captured) -> bool:
            scope = self._scope(captured, user_id)
            return captured.ready.writer.get_control(
                f"scrub:pending:{scope.scope_id}") is not None

        return self._admitted(read)

    def sentences_read(self, user_id: str) -> dict[str, Any]:
        """Where the user's forgets of sentences stand, for `sentence_values` after a later
        forget: the scope's tombstone sequence (``tombstone_seq:{s}``) and the sentences
        its in-chat forgets marked (``forget_marks:{s}``). Read only."""
        def read(captured: _Captured) -> dict[str, Any]:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            return {"tombstone_seq": writer.get_counter(f"tombstone_seq:{scope.scope_id}"),
                    "marked": sorted([span.evidence_id, span.byte_start, span.byte_end]
                                     for span in scope_marks(writer, scope))}

        return self._admitted(read)

    def sentence_values(self, user_id: str, before: Mapping[str, Any],
                        kept: KeptValues) -> set[str]:
        """The kept values that stand in the sentences a forget took since ``before``
        (`sentences_read`): each range a forget withheld under a tombstone written after
        that reading (in every part of a message one of its parts lists), the words such a
        forget was asked for and left because a memory that stays needs them (a value among
        them was asked for all the same, and no memory keeps it), and each sentence an
        in-chat forget marked since, each read in its whole message with its original bytes
        (``store.withheld_bytes``), so a value the parts' boundary cuts is read whole
        (``KeptValues.located``). Read only, never logged."""
        def read(captured: _Captured) -> set[str]:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            runs: set[str] = set()
            parts: set[str] = set()
            for stone in self._pages(captured, TombstoneRows(
                    scope_kind=scope.scope_kind, scope_id=scope.scope_id,
                    after_tombstone_seq=int(before.get("tombstone_seq", 0)))):
                runs.add(cast(str, stone["forget_run_id"]))
                parts.update(cast(list[str], stone["source_evidence_ids"]))
            done = _Read()
            listed = {key for part in sorted(parts)
                      if (key := self._message(captured, scope, part, done)) is not None}
            spans = [(str(part["object_id"]), int(span["byte_start"]), int(span["byte_end"]))
                     for key in sorted(listed) for part in done.messages[key].parts
                     for span in cast(list[dict[str, Any]], part.get("withheld_spans") or ())
                     if span.get("run_id") in runs]
            spans.extend((stay.span.evidence_id, stay.span.byte_start, stay.span.byte_end)
                         for record in requests_of(writer, scope)
                         if record.changed is not None and not runs.isdisjoint(record.runs)
                         for stay in record.changed.stays if not stay.about)
            earlier = {(str(key[0]), int(key[1]), int(key[2]))
                       for key in cast(list[list[Any]], before.get("marked", []))}
            spans.extend((span.evidence_id, span.byte_start, span.byte_end)
                         for span in scope_marks(writer, scope)
                         if (span.evidence_id, span.byte_start, span.byte_end) not in earlier)
            ranges = self._ranges(captured, scope, spans, done)
            found = {place.value for place in self._located(ranges, done, kept, withheld=True)}
            for key, chars in ranges.items():
                found |= kept.split_values(key, done.messages[key], chars)
            return found

        return self._admitted(read)

    def forgetting(self, watch: ChatWatch) -> ForgetFactory:
        """The runtime's forget operations (``ForgetService``), each in-chat forget run that
        asks to forget something run inside ``watch`` (``agent.value_sweeps``)."""
        from quotemem.service.forget import ForgetService

        def build(ready: InitializedWorkspace, publisher: StoreReadModel,
                  auth: BenchExactUserAuth, /, *, controller: BenchController,
                  ) -> ForgetService:
            return ForgetService(ready, publisher, auth, controller=controller,
                                 chat_watch=watch)

        return build

    def held_values(self, user_id: str, kept: KeptValues,
                    ) -> dict[str, tuple[str, list[str]]]:
        """Each current memory of the user that says or quotes a kept value: memory id, (its
        current revision, the values it says itself, `_memory_values`). Read only, never
        logged."""
        def read(captured: _Captured) -> dict[str, tuple[str, list[str]]]:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return {}
            done = _Read()
            held: dict[str, tuple[str, list[str]]] = {}
            for item in list(self._pages(
                    captured, MemoryTableRows(scope_kind="user", scope_id=scope.scope_id))):
                if item.get("lifecycle_state") != "active":
                    continue
                memory_id = cast(str, item["object_id"])
                current = writer.get_row("item", memory_id)
                if current is None:
                    continue
                revision = cast(str, current["current_revision_id"])
                says, quotes = self._memory_values(captured, scope, revision, kept, done)
                if says or quotes:
                    held[memory_id] = (revision, sorted(says))
            return held

        return self._admitted(read)

    def contacts_said(self, user_id: str, asked: Collection[str]) -> dict[str, str]:
        """A spelling in which a message or a current memory of the user still says each of the
        contacts ``asked`` (``pii.contact_key``), by its key (``privacy.Rules.stated``). Only the
        texts that may say one are read, and the memories only for a contact that no message
        says. Never logged."""
        def read(captured: _Captured) -> dict[str, str]:
            writer, scope = captured.ready.writer, self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return {}
            return contacts_said(chain(
                writer.indexed_reader().evidence_saying(scope, asked),
                captured.publisher.active_statements(scope, partial(may_say, keys=asked))), asked)

        return self._admitted(read) if self._captured is not None else {}

    def withdrawn_memories(self, user_id: str) -> frozenset[str]:
        """The user's summary-only memories an in-chat forget withdrew
        (``forget_withdrawn:{s}``). Read only."""
        def read(captured: _Captured) -> frozenset[str]:
            scope = self._scope(captured, user_id)
            stored = captured.ready.writer.get_control(f"forget_withdrawn:{scope.scope_id}")
            if stored is None:
                return frozenset()
            return frozenset(cast(list[str], cast(dict[str, Any], stored["value"]).get(
                "memory_ids", [])))

        return self._admitted(read)

    def memory_heads(self, user_id: str, memory_ids: Sequence[str],
                     ) -> dict[str, str | None]:
        """Each memory's current revision while it is active; None when it is ended,
        erased or gone. Omit memories outside this user. Read only."""
        def read(captured: _Captured) -> dict[str, str | None]:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            heads: dict[str, str | None] = {}
            for memory_id in memory_ids:
                item = writer.get_row("item", memory_id)
                if item is not None and (item["scope_id"] != scope.scope_id
                                         or item["scope_kind"] != scope.scope_kind):
                    continue
                heads[memory_id] = (cast(str, item["current_revision_id"]) if item is not None
                                    and item.get("lifecycle_state") == "active" else None)
            return heads

        return self._admitted(read)

    def memory_values(self, user_id: str, revision_id: str, kept: KeptValues) -> set[str]:
        """The kept values one memory version of the user says itself (`_memory_values`).
        Read only, never logged."""
        return self._admitted(lambda captured: self._memory_values(
            captured, self._scope(captured, user_id), revision_id, kept, _Read())[0])

    def writer_turn(self, publish: Callable[[], None]) -> None:
        """Run ``publish`` under the Writer mutex: every commit that began before it has
        ended, and every later one reads what it published (``core.forgotten_values``)."""
        def run(captured: _Captured) -> None:
            with captured.ready.writer.mutex:
                publish()

        self._admitted(run)

    def value_holders(self, user_id: str, marks: ScopeMarks, key: ValueKey | None,
                      ) -> list[tuple[str, str]]:
        """The current memories of the user a sweep of ``marks`` would forget, as
        (memory id, statement). Read only, never logged."""
        def read(captured: _Captured) -> list[tuple[str, str]]:
            scope = self._scope(captured, user_id)
            if captured.ready.writer.get_control(f"scope:{scope.scope_id}") is None:
                return []
            return [(memory, statement) for memory, _, statement
                    in self._holders(captured, scope, marks, key, removing=True)]

        return self._admitted(read)

    def sweep_values(self, user_id: str, marks: ScopeMarks, key: ValueKey | None,
                     statement: str, *, remove: bool = True) -> ValueSweepResult:
        """Remove what the user said of ``marks`` before each mark, then look again.

        A marked value in the current assertion or its own quotes may remove it. Other
        mentions, including earlier versions, still count in the review. Each place
        of the user's active Evidence that holds one is withheld by a forget of sentences
        under one tombstone of ``statement`` (which holds no value: the caller hides them).
        The look again walks the same memories and Evidence with the same rules
        (``value_port``) and counts what is left, then the memories that spell a marked
        short value and the model records of the user's Adds that still hold a long value
        said before its mark, and says whether their records scrub is still queued.
        Without ``remove`` it only looks.

        Raises:
            QuoteMemError: The core's refusals of a forget.
        """
        from quotemem.store.forget_run import workspace_embedding

        if marks.user_id != user_id:
            raise QuoteMemError("scope_denied", "Value marks belong to a different user")

        def run(captured: _Captured) -> ValueSweepResult:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return ValueSweepResult()
            self._wait_idle(captured, scope)
            owner = self._admin_owner(captured)
            session = "quotemem-secrets"
            forgotten: list[tuple[str, str]] = []
            candidates = self._holders(captured, scope, marks, key, removing=True) if remove else []
            for memory_id, revision, said in candidates:
                current = writer.get_row("item", memory_id)
                if current is None or current.get("lifecycle_state", "active") != "active" \
                        or current["current_revision_id"] != revision:
                    continue
                try:
                    grant = self._grant(captured, scope)
                    with administering(writer, scope, clock=self._clock_ms) as listed:
                        consent = listed("value", AdminFacts(memory_ids=(memory_id,)))
                        prepared = owner.prepare(
                            scope, grant, session_id=session, memory_id=memory_id,
                            expected_revision_id=revision, support_only=True, consent=consent)
                        result = owner.forget(
                            scope, grant, session_id=session, memory_id=memory_id,
                            expected_revision_id=revision,
                            expected_content_hash=prepared.expected_content_hash,
                            intent=prepared.intent_key)
                        self._admin_done(writer, scope, consent, result.receipt_ref)
                    forgotten.append((memory_id, said))
                except QuoteMemError as error:
                    port = writer.forgotten_values
                    if (error.code == "consent_refused" and port is not None
                            and port.active(scope.scope_id)):
                        continue
                    if error.code != "scope_denied" or writer.get_row("item", memory_id):
                        raise
                self._wait_idle(captured, scope)
            spans = self._value_places(
                captured, scope, marks, key, removing=True)[0] if remove else []
            withheld = 0
            if spans:
                space, vectors = workspace_embedding(
                    writer, captured.ready.providers.embedding, [statement])
                seed = ForgetSeedV1(statement=canonical_statement(statement),
                                    embedding=list(vectors[0]), embedding_space=space)
                spans.sort(key=lambda span: (span.evidence_id, span.byte_start))
                for part in _span_pages(spans):
                    try:
                        withheld += self._withhold_page(
                            captured, owner, scope, session, "value", AdminFacts(spans=part), seed)
                    except QuoteMemError as error:
                        if error.code != "consent_refused":
                            raise
                    self._wait_idle(captured, scope)
            if remove:
                # The records that showed what was withheld leave in the background.
                from quotemem.store.records_scrub import nudge

                nudge(writer)
            left = self._holders(captured, scope, marks, key)
            places, after, unlabeled = self._value_places(captured, scope, marks, key)
            unlabeled += self._unlabeled_memories(captured, scope, marks)
            records, scrubbing = self._records_left(captured, scope, marks, after > 0)
            return ValueSweepResult(tuple(forgotten), withheld, len(left) + len(places),
                                    after, unlabeled, scrubbing, records)

        return self._admitted(run, user_id)

    def statement_outcome(self, user_id: str, binding: str) -> Status | None:
        """How the confirmed plan of a statement or a conversation ended, from its stored
        record; None while it has none."""
        from quotemem.core.forget_outcome import stored_status
        from quotemem.service import forget_conversation
        from quotemem.store.forget_ledger import ledger_of

        def read(captured: _Captured) -> Status | None:
            scope = self._scope(captured, user_id)
            ledger = ledger_of(captured.ready.writer, self._clock_ms)
            receipt = ledger.statement_receipt(scope.scope_id, binding)
            statement = None if receipt is None else receipt.statement
            if statement is None:
                return forget_conversation.outcome(captured.ready.writer, scope, binding)
            saved = ledger.plan(scope.scope_id, binding)
            return stored_status(None if saved is None else saved.state,
                                 statement.recheck_verified)

        return self._admitted(read)

    def confirmed_again(self, fields: dict[str, object]) -> dict[str, Any]:
        """A forget's confirmation after a kept-value sweep (``agent.value_sweeps``), which can
        take a value where the original confirmation found it still readable.

        A statement's result is checked once, and that verdict is kept with the original
        receipt. One by ID checks the store each time it is sent, and the answer of a selection
        names what can still be read of its places.

        Raises:
            QuoteMemError: The core's refusals of a confirmation.
        """
        from quotemem.api.memory_forget import (
            MemoryForgetRequestV1,
            MemoryForgetStatementRequestV1,
            parse_memory_forget_request,
        )
        from quotemem.api.memory_many import MemoryManyConfirmV1
        from quotemem.service.forget import ForgetService

        request = parse_memory_forget_request(
            fields, MemoryForgetStatementRequestV1 if "plan_binding" in fields
            else MemoryManyConfirmV1 if "memory_ids" in fields else MemoryForgetRequestV1)

        def run(captured: _Captured) -> dict[str, Any]:
            service = ForgetService(captured.ready, captured.publisher, captured.auth,
                                    controller=captured.controller, clock=self._clock_ms)
            if isinstance(request, MemoryForgetStatementRequestV1):
                answer = service.forget_statement(request, recheck=True)
            elif isinstance(request, MemoryManyConfirmV1):
                answer = service.grouped.again(request)
            else:
                answer = service.forget_memory(request)
            return cast(dict[str, Any], json.loads(answer.model_dump_json()))

        return self._admitted(run, request.user_id)

    def _markers(
        self, captured: _Captured, scope: ScopeV1, markers: Set[QuotedRange],
    ) -> tuple[list[QuoteSpanV1], dict[str, tuple[str, str]]]:
        """Each withheld marker in the active Evidence of ``scope``, in message bytes, read
        with the bytes an earlier forget filled put back (``store.withheld_bytes``)."""
        marker = WITHHELD_MARKER.encode("utf-8")
        found: list[QuoteSpanV1] = []
        adds: dict[str, tuple[str, str]] = {}
        if not markers:
            return found, adds
        for row in original_rows(captured.ready.writer, self._pages(
                captured, EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id))):
            if row["state"] != "active" or WITHHELD_MARKER not in row["text"]:
                continue
            data = cast(str, row["text"]).encode("utf-8")
            at = data.find(marker)
            while at >= 0:
                start = cast(int, row["byte_start"]) + at
                if QuotedRange(row["session_id"], row["request_id"], row["ordinal"],
                               start, start + len(marker)) in markers:
                    adds[row["object_id"]] = (row["session_id"], row["request_id"])
                    found.append(QuoteSpanV1(evidence_id=row["object_id"], byte_start=start,
                                             byte_end=start + len(marker)))
                at = data.find(marker, at + len(marker))
        return sorted(found, key=lambda span: (span.evidence_id, span.byte_start)), adds

    # Deletion --------------------------------------------------------------------
    def delete_user(self, user_id: str, *, then: Callable[[], object] | None = None,
                    left: bool = False) -> dict[str, object]:
        """Erase every memory and source of one user (see the module docstring).

        Args:
            user_id: The user.
            then: Deletes the user's rows in the service's own files (secret values,
                memory sources) after the store's part, while the user still counts as
                being deleted, so no cloud copy is taken between the two.
            left: Only go on with a deletion that broke off. When none is left, because somebody
                runs it or has ended it since, nothing is done and the answer is empty: what the
                user told after it is no part of it.

        A deletion that a stop or a failing disk breaks off has not ended (`left_deletions`).
        One the store refuses has, with what it took by then gone, unless it goes on with one
        that broke off: that one stands until it is done.

        Raises:
            QuoteMemError: ``operation_conflict`` while the user is quarantined (repair
                or skip first), already being deleted, or still busy after the
                drain timeout; the core's refusals of a forget or erase.
        """
        with self._lock:
            goes_on = user_id in self._deleting
            if left and (not goes_on or user_id in self._running):
                return {}
            if user_id in self._running:
                raise QuoteMemError("operation_conflict", "The user is already being deleted")
            self._running.add(user_id)
            self._deleting.add(user_id)
            pending = self._checkpoints.get(user_id)
        ended = False
        try:
            if pending is None:
                try:
                    result = self._admitted(lambda c: self._delete(c, user_id), user_id)
                    if then is not None:
                        then()
                except QuoteMemError as error:
                    if not goes_on and not is_passing(error):
                        self._admitted(lambda c: self._end_deletion(c, user_id))
                        ended = True
                    raise
                self._admitted(lambda c: self._end_deletion(c, user_id, result))
            else:
                result = pending
            if result["found"]:
                with self._lock:
                    self._checkpoints[user_id] = result
                if not self.emptied_log():
                    raise QuoteMemError("service_unhealthy", "The store's log is still busy")
                result["log_truncated"] = True
            ended = True
            return result
        finally:
            with self._lock:
                self._running.discard(user_id)
                if ended:
                    self._deleting.discard(user_id)
                    self._checkpoints.pop(user_id, None)
                self._details = None

    def left_deletions(self) -> list[str]:
        """The users whose deletion broke off and is run by nobody."""
        with self._lock:
            return sorted(self._deleting - self._running)

    def _end_deletion(
        self, captured: _Captured, user_id: str, report: dict[str, object] | None = None,
    ) -> None:
        complete = (report is not None and report.get("forget_refusals") == 0
                    and not any(cast(dict[str, int], report["remaining"]).values()))
        captured.ready.writer.end_user_deletion(
            self._scope(captured, user_id).scope_id, erased_user=user_id if complete else None)

    def _go_on(self) -> None:
        """Break a deletion off between two of its steps once the service stops."""
        if self._lifetime is not None and self._lifetime.stopping():
            raise StoreClosed("The store is stopping")

    def _pages(self, captured: _Captured, query: IndexedQuery) -> Iterator[dict[str, Any]]:
        reader = captured.ready.writer.indexed_reader()
        after: str | None = None
        while True:
            page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
            yield from page
            if len(page) < MAX_PAGE_SIZE:
                return
            after = cast(str, page[-1]["object_id"])

    def _wait_unfenced(self, captured: _Captured, scope: ScopeV1) -> None:
        """Wait until no forget, erase or maintenance holds the scope."""
        writer = captured.ready.writer
        self._wait_until(lambda: not is_held(writer, scope))

    def _wait_idle(self, captured: _Captured, scope: ScopeV1) -> None:
        """Wait until nothing holds the scope and none of its Add cycles is live."""
        writer = captured.ready.writer
        self._wait_until(lambda: live_cycle(writer, scope) is None and not is_held(writer, scope))

    def _wait_until(self, ended: Callable[[], bool]) -> None:
        deadline = time.monotonic() + DRAIN_TIMEOUT_SECONDS
        while not ended():
            self._go_on()
            if time.monotonic() >= deadline:
                raise QuoteMemError("operation_conflict",
                                    "The user's Add or forget work did not finish; try again later")
            self._sleep(0.2)

    def _delete(self, captured: _Captured, user_id: str) -> dict[str, object]:
        writer = captured.ready.writer
        scope = self._scope(captured, user_id)
        report: dict[str, object] = {
            "user_id": user_id, "scope_id": scope.scope_id, "found": False,
            "forgotten_memories": 0, "erased_sources": 0, "remaining": {},
        }
        registration = writer.get_control(f"scope:{scope.scope_id}")
        if registration is None:
            return report
        if not writer.matches_registration(registration["value"], scope, user_id):
            raise QuoteMemError("binding_mismatch", "Deletion has another registered user")
        if writer.is_scope_quarantined(scope.scope_id):
            raise QuoteMemError("operation_conflict",
                           "The user is quarantined; run quotemem repair first")
        early = known_early(writer)
        # What the user said and is not stored yet is never shown while they are deleted, and
        # what the ordinary Add cycles would still make of it is never started.
        with (nullcontext() if early is None else early.paused(scope.scope_id),
              writer.add_admission.closed(scope.scope_id)):
            # An erase that a failed disk stopped, of an earlier try of this deletion, ends first.
            self._deletion_cleanup(captured).finish_left(scope.scope_id)
            self._wait_unfenced(captured, scope)
            # Consent goes first, before any forget advances the erase epoch: an Add received
            # before the deletion is then refused ``consent_fenced`` for good, never re-admitted
            # as one a forget overtook (``service/add_followup.py``), even when the user has no
            # source left to erase. It ends the cycle that runs or waits for its provider.
            withdraw_consent(writer, scope, now=self._clock_ms(), deleting=True)
            if writer.get_control(f"user_deletion:{scope.scope_id}") is None:
                return report
            # The user's open forget plans close first: a confirmation sent during the
            # deletion finds no plan, and no plan keeps what it read of the user.
            ledger_of(writer, self._clock_ms).drop_scope(scope.scope_id)
            forgotten, refused = self._forget_all(captured, user_id, scope)
            self._wait_unfenced(captured, scope)
            erased = self._erase_all(captured, scope)
            self._drop_forget_state(captured, scope)
            self._restart_forgotten(captured, scope)
            report.update(found=True, forgotten_memories=forgotten, forget_refusals=refused,
                          erased_sources=erased, remaining=self._remaining(captured, scope))
        return report

    def _drop_forget_state(self, captured: _Captured, scope: ScopeV1) -> None:
        """Start the user fresh: their forgets' state goes with their memories and sources.

        What the deleted history's forgets hide from reads (the shadow terms and marked
        sentences), withhold from later commits (the armed values)
        and keep for their plans' checks (`Writer.drop_forget_state`) would otherwise hide or
        withhold what the user tells again: an Add answering ``added`` whose memory no read
        shows (AML#12). Every source those forgets protected is erased, which is where a
        forget's internal retention ends (``retention_end``), so nothing they kept is needed.
        """
        from quotemem.store.forgotten_needles import port

        captured.ready.writer.drop_forget_state(scope.scope_id)
        needles = port()
        for plan in needles.armed(scope.scope_id):
            needles.disarm(scope.scope_id, plan.plan_ref)

    def _restart_forgotten(self, captured: _Captured, scope: ScopeV1) -> None:
        """Start the user's forgotten count (`memory_graph.forgotten_memories`) at 0 again.

        The forget Runs of the deleted history, this deletion's own included, outlive it;
        ``forgotten_base:{s}`` records how many memories they removed, read and written in
        one Writer scope, so no forget completes between the two, and only later forgets
        count. While the deletion runs, a graph may still count its forgets, as it still
        shows the memories not yet forgotten.
        """
        from quotemem.store.writer import RowWrite

        writer = captured.ready.writer
        key = f"forgotten_base:{scope.scope_id}"
        with writer.write_scope():
            counted = writer.indexed_reader().forgotten_memory_count(scope)
            stored = writer.get_control(key)
            if stored is not None and ForgottenBaseV1.model_validate(
                    stored["value"]).memories == counted:
                return
            control = writer.materialize_control(
                key, ForgottenBaseV1(memories=counted).model_dump(mode="json"),
                0 if stored is None else stored["version"] + 1, self._clock_ms())
            _, plan = writer.plan_rows([RowWrite("control", control)], None)
            writer.write_plan(plan)

    def _truncate_log(self, captured: _Captured) -> bool:
        """Checkpoint and truncate the write-ahead log; False when readers kept it busy."""
        log = captured.ready.writer.runtime.log
        if log is None:
            raise StoreClosed("The store is not open")
        before = log.state().truncations
        deadline = time.monotonic() + CHECKPOINT_TIMEOUT_SECONDS
        if log.request():
            return True
        while (state := log.state()).truncations == before:
            if not state.pending or time.monotonic() >= deadline:
                return False
            self._sleep(0.2)
        return True

    def _forget_all(self, captured: _Captured, user_id: str, scope: ScopeV1) -> tuple[int, int]:
        from quotemem.service.forget import ForgetService

        service = ForgetService(captured.ready, captured.publisher, captured.auth,
                                controller=captured.controller, clock=self._clock_ms)
        writer = captured.ready.writer
        memory_ids = [cast(str, row["object_id"]) for row in self._pages(
            captured, MemoryTableRows(scope_kind="user", scope_id=scope.scope_id))]
        forgotten = refused = 0
        # The memories go a page at a time, each page one forget that takes them all as its
        # chain: every forget reads the scope (its dependents, its final scan), so one per
        # memory made the deletion quadratic. A page the forget refuses (its unit does not fit
        # one transaction, or its bounds) is halved, down to one memory.
        pages = [memory_ids[start:start + DELETE_PAGE]
                 for start in range(0, len(memory_ids), DELETE_PAGE)]
        deferred: list[list[str]] = []
        while pages or deferred:
            self._go_on()
            retrying = not pages
            page = [memory_id for memory_id in (deferred if retrying else pages).pop()
                    if writer.get_row("item", memory_id) is not None]
            if not page:
                continue  # Deleted with an earlier unit (a correcting memory).
            item = writer.get_row("item", page[0])
            assert item is not None
            try:
                service.forget_deleted(user_id, page[0], cast(str, item["current_revision_id"]),
                                       "agent-delete-user", page=page[1:])
                forgotten += sum(writer.get_row("item", memory_id) is None
                                 for memory_id in page)
            except QuoteMemError as error:
                if is_passing(error):
                    raise
                if len(page) > 1:
                    half = len(page) // 2
                    pages += [page[half:], page[:half]]
                elif not retrying:
                    # Another page can remove a dependency. Retry before erasing the sources.
                    deferred.append(page)
                elif writer.get_row("item", page[0]) is not None:
                    refused += 1
            self._wait_unfenced(captured, scope)
        return forgotten, refused

    def _deletion_cleanup(self, captured: _Captured) -> PrivacyCleanup:
        return PrivacyCleanup(captured.ready.writer, captured.publisher,
                              clock=self._clock_ms, check=self._go_on)

    def _erase_all(self, captured: _Captured, scope: ScopeV1) -> int:
        writer = captured.ready.writer
        sources = [cast(str, row["object_id"]) for row in self._pages(
            captured, EvidenceRows(scope_kind="user", scope_id=scope.scope_id))]
        active = sorted(identity for identity in sources if (
            (row := writer.get_row("evidence", identity)) is not None and row["state"] == "active"
        ))
        if not active:
            return 0
        cleanup = self._deletion_cleanup(captured)
        erased = 0
        for start in range(0, len(active), MAX_ERASE_SOURCES):
            self._go_on()
            rows = [writer.get_row("evidence", identity)
                    for identity in active[start:start + MAX_ERASE_SOURCES]]
            selected = _active_evidence(rows)
            if not selected:
                continue
            selection = ConsentWithdrawalInputV1.model_validate({
                "schema_version": 1,
                "affected": [{"evidence_id": row["object_id"],
                              "expected_row_digest": writer.bind_content("row-state", row)}
                             for row in selected],
                "expected_scope_seq": writer.get_counter(f"scope_seq:{scope.scope_id}"),
                "erase_epoch": writer.get_counter(f"erase_epoch:{scope.scope_id}"),
                "consent_epoch": writer.get_counter(f"consent_epoch:{scope.scope_id}"),
                "retention_role": "consent_withdrawal", "reason_code": "consent_withdrawn",
                "trigger": "consent_epoch",
            })
            cleanup.execute(scope, selection, self._grant(captured, scope))
            erased += len(selected)
            self._wait_unfenced(captured, scope)
        return erased

    def _remaining(self, captured: _Captured, scope: ScopeV1) -> dict[str, int]:
        from quotemem.store.writer import FORGET_PLAN_FAMILIES, FORGET_STATE_FAMILIES

        writer = captured.ready.writer
        items = list(self._pages(
            captured, MemoryTableRows(scope_kind="user", scope_id=scope.scope_id)))
        sources = [row for row in self._pages(
            captured, EvidenceRows(scope_kind="user", scope_id=scope.scope_id))
            if (stored := writer.get_row("evidence", cast(str, row["object_id"]))) is not None
            and stored["state"] == "active"]
        tombstones = list(self._pages(captured, TombstoneRows(
            scope_kind="user", scope_id=scope.scope_id, after_tombstone_seq=0)))
        candidates = list(self._pages(captured, CandidateRows(
            scope_kind="user", scope_id=scope.scope_id, status="pending")))
        reader = writer.indexed_reader()
        forget_state = sum(writer.get_control(f"{family}:{scope.scope_id}") is not None
                           for family in FORGET_STATE_FAMILIES) + sum(
            len(reader.scope_family_controls(family, scope.scope_id, limit=1))
            for family in FORGET_PLAN_FAMILIES)
        return {
            "memories": len(items),
            "readable_memories": sum(row.get("lifecycle_state") != "erased" for row in items),
            "active_sources": len(sources), "tombstones": len(tombstones),
            "pending_candidates": len(candidates), "forget_state": forget_state,
        }
