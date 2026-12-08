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
- ``user_ids``: the user ids of the registered user scopes, for the console's user
  picker; read fresh each time, from the same control pages.
- ``list_memories`` and ``memory_graph``: one page of a user's memories
  (``api.memory_list``) and the graph of all of them (``api.memory_graph``), each
  read at one pinned Search root. The last graph is kept (``GraphCache``) while the
  store is unchanged; ``forget_graphs`` drops it after every forget and deletion.
- ``repair``: the existing explicit recovery of a quarantined user:
  ``resume`` re-runs the owner its receipt names (``CompletionResumeRequestV3``),
  which helps once the fault's cause is cleared; ``skip`` skips the quarantined
  cycle (``store.quarantine_skip``) when the fault recurs with the same input.
  ``auto_repair`` applies an opt-in policy to every quarantined user.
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
- ``delete_user``: erases one user's memories and sources. Their Adds are held
  off and their Add owner drains; consent is withdrawn (``store.consent_withdrawal``),
  so an Add received before the deletion is never stored; every memory is
  forgotten (the memory, its revisions, links, names and candidates are
  deleted) and every source is erased (privacy erase:
  the Evidence text, the judge records, extraction replies, proposals,
  embeddings and reception payloads citing it, and the forget tombstones whose
  sources are all erased). The report counts what remains, which should be
  nothing readable.
- ``privacy_marks``, ``cloud_fingerprint_seq``, ``cloud_snapshot``, ``cloud_binding`` and
  ``user_of``: the cloud copy's reads (``quotemem.cloud``); the snapshot runs inside the
  request admission and writes nothing to the store.

Every connection of the store's database runs with ``secure_delete`` on (deleted
content is zeroed; ``store.hb_runtime``), each forget ends with a checkpoint that
empties the write-ahead log (``store.log_checkpoint``), and ``delete_user`` ends
with a truncating checkpoint that waits for readers, so the log no longer holds
pages from before the erase. ``details`` reports whether a checkpoint is pending.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

from quotemem.api.bench_recovery import BenchRecoveryService
from quotemem.api.completion_recovery import (
    CompletionRecoveryRequestV3,
    CompletionRecoveryResponseV3,
    CompletionResumeRequestV3,
    QuarantineSkipRequestV1,
)
from quotemem.api.memory_forget import MemoryForgetPrepareRequestV1
from quotemem.api.memory_graph import GraphCache, MemoryGraph, MemoryGraphRequestV1
from quotemem.api.memory_list import MemoryListing, MemoryListRequestV1
from quotemem.api.memory_retire import MemoryRetire, QuotedRange, memories_quoting
from quotemem.core.bootstrap import InitializedWorkspace
from quotemem.core.controls import ForgottenBaseV1
from quotemem.core.entities import QuoteSpanV1, SupersedeRelation
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_state import MAX_RESTATING_SPANS
from quotemem.core.identity import scope_id
from quotemem.core.privacy_persistence import ConsentWithdrawalInputV1
from quotemem.core.query import ScopeV1
from quotemem.core.readability import WITHHELD_MARKER
from quotemem.core.statement import MAX_TOMBSTONE_SOURCES
from quotemem.ingestion.authorization import check_add_grant
from quotemem.ingestion.early_parts import known_early
from quotemem.ingestion.privacy_cleanup import PrivacyCleanup
from quotemem.providers.auth import AuthRequest
from quotemem.publication.history import MemoryReads, MemoryRows
from quotemem.service.auth import BenchExactUserAuth
from quotemem.service.lifecycle import ServiceLifetime, ServiceUnavailable
from quotemem.service.runtime import BenchController, ControllerFactory
from quotemem.store.add_outcome import read_admitted_add
from quotemem.store.consent_withdrawal import withdraw_consent
from quotemem.store.erasure_gate import known_gate
from quotemem.store.indexed import (
    MAX_PAGE_SIZE,
    CandidateRows,
    EvidenceRows,
    IndexedQuery,
    MemoryTableRows,
    TombstoneRows,
)
from quotemem.store.read_model import StoreReadModel
from quotemem.store.withheld_bytes import original_rows

if TYPE_CHECKING:
    from quotemem.cloud.snapshot import CloudCapture

type RepairAction = Literal["inspect", "resume", "skip"]
type RepairPolicy = Literal["off", "resume", "skip"]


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
DRAIN_TIMEOUT_SECONDS = 120.0
"""How long ``delete_user`` waits for the user's Add owner and fences to finish."""
CHECKPOINT_TIMEOUT_SECONDS = 30.0


def _engine(ready: InitializedWorkspace) -> Any:
    """The SQLAlchemy engine of the store's ``memory.db``."""
    workspace: Any = ready.writer.runtime.workspace
    return workspace.backends.get("main").db.engine


@dataclass
class _Captured:
    ready: InitializedWorkspace
    publisher: StoreReadModel
    auth: BenchExactUserAuth
    controller: BenchController


def repair_policy(value: str) -> RepairPolicy:
    """Parse ``QUOTEMEM_AUTO_REPAIR``: ``off`` (default), ``resume`` or ``skip``.

    Raises:
        QuoteMemError: ``schema_invalid`` for any other value.
    """
    value = value.strip().lower() or "off"
    if value not in {"off", "resume", "skip"}:
        raise QuoteMemError("schema_invalid", "QUOTEMEM_AUTO_REPAIR is off, resume or skip")
    return cast(RepairPolicy, value)


class AgentStore:
    """The open store's operations for the agent gateway.

    Args:
        clock_ms: The trusted wall clock in epoch milliseconds.
        sleep: Waits between polls (tests replace it).
    """

    def __init__(
        self, *, clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._clock_ms = clock_ms
        self._sleep = sleep
        self._captured: _Captured | None = None
        self._lifetime: ServiceLifetime | None = None
        self._details: tuple[int, dict[str, object]] | None = None
        self._lock = threading.Lock()
        self._deleting: set[str] = set()
        self._repaired: dict[str, str] = {}
        self._graphs = GraphCache(clock_ms)

    # Composition -----------------------------------------------------------------
    def capturing(self, factory: ControllerFactory) -> ControllerFactory:
        """Wrap the runtime's controller factory to keep its objects; nothing else changes."""
        def build(
            ready: InitializedWorkspace, publisher: StoreReadModel, auth: BenchExactUserAuth,
            /, **kwargs: Any,
        ) -> BenchController:
            controller = factory(ready, publisher, auth, **kwargs)
            self._captured = _Captured(ready, publisher, auth, controller)
            return controller

        return cast(ControllerFactory, build)

    def attach(self, lifetime: ServiceLifetime) -> None:
        """Bind the runtime's request lifetime once it has started."""
        self._lifetime = lifetime

    @property
    def open(self) -> bool:
        """Whether the runtime has started and is bound."""
        return self._captured is not None and self._lifetime is not None

    def _admitted[T](self, operation: Callable[[_Captured], T]) -> T:
        captured, lifetime = self._captured, self._lifetime
        if captured is None or lifetime is None:
            raise QuoteMemError("service_unhealthy", "The store is not open")
        try:
            with lifetime.admission():
                return operation(captured)
        except ServiceUnavailable:
            raise QuoteMemError("service_unhealthy", "The store is stopping") from None

    def _scope(self, captured: _Captured, user_id: str) -> ScopeV1:
        if not user_id:
            raise QuoteMemError("invalid_request", "A user id is required")
        return ScopeV1(scope_kind="user", scope_id=scope_id("user", user_id))

    def _grant(self, captured: _Captured, scope: ScopeV1) -> Any:
        return captured.auth.resolve(AuthRequest(requested_scope=scope, now_ms=self._clock_ms()))

    # Details ---------------------------------------------------------------------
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

    def _controls(self, captured: _Captured, namespace: Literal["scope", "scope_quarantine"],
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
            if value.get("scope_kind") == "user":
                users[cast(str, row["key"]).split(":", 1)[1]] = cast(str, value["raw_external_id"])
        quarantined: list[dict[str, object]] = []
        for row in self._controls(captured, "scope_quarantine"):
            scope = cast(str, row["key"]).split(":", 1)[1]
            value = cast(dict[str, Any], row["value"])
            quarantined.append({
                "user_id": users.get(scope), "scope_id": scope, "stage": value.get("stage"),
                "error_code": value.get("error_code"), "since_ms": row.get("updated_at"),
            })
        from quotemem.store.forget_run import attended_forgets
        from quotemem.store.records_scrub import scrub_status

        attention: list[dict[str, object]] = []
        for scope, user_id in sorted(users.items()):
            stuck = attended_forgets(writer, ScopeV1(scope_kind="user", scope_id=scope))
            if stuck:
                attention.append({"user_id": user_id, "scope_id": scope, "controllers": stuck})
        reader = writer.indexed_reader()
        owners = 0
        after: str | None = None
        while True:
            page = reader.active_finalize_leases(after=after, limit=MAX_PAGE_SIZE)
            owners += len(page)
            if len(page) < MAX_PAGE_SIZE:
                break
            after = cast(str, page[-1]["key"]).removeprefix("lease:finalize:")
        ready = captured.ready
        log = writer.runtime.log
        checkpoint = None if log is None else log.state()
        return {
            "registered_scopes": scopes, "users": len(users),
            "active_add_owners": owners, "quarantined_users": quarantined,
            "forget_attention_users": attention,
            "embedding": {
                "canary_state": ready.drift_state,
                "mean_cosine_deviation": round(ready.mean_cosine_deviation, 6),
            },
            "log_checkpoint": None if checkpoint is None else {
                "pending": checkpoint.pending, "truncations": checkpoint.truncations},
            "records_scrub": scrub_status(writer),
            "measured_at_ms": self._clock_ms(),
        }

    def user_ids(self) -> list[str]:
        """The user ids of the store's registered user scopes, sorted; never content.

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
        """
        def read(captured: _Captured) -> list[str]:
            return sorted({
                cast(str, value["raw_external_id"])
                for row in self._controls(captured, "scope")
                if (value := cast(dict[str, Any], row["value"])).get("scope_kind") == "user"
                and isinstance(value.get("raw_external_id"), str)})

        return self._admitted(read)

    # Listing ---------------------------------------------------------------------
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

    def forget_graphs(self) -> None:
        """Drop the kept graph: a forget, its confirmation or a user deletion may have
        removed memories whose text it holds (a later read misses it anyway, since every
        such change commits)."""
        self._graphs.clear()

    # Repair ----------------------------------------------------------------------
    def repair(self, user_id: str, action: RepairAction) -> dict[str, object]:
        """Inspect, resume or skip one user's stopped Add owner, or resume a stopped forget.

        ``resume`` resumes the owner the observed budget names: it lifts a
        quarantine once the fault's cause is cleared, and also renews an exhausted
        or refused allowance. ``skip`` skips a quarantined cycle; its requests
        complete as skipped and nothing committed is lost. A forget refused for good
        holds the user until it completes (``forget_attention``, its controllers): it comes
        first, since nothing of the user can be repaired around it, and both ``resume`` and
        ``skip`` run it again (`resume_attended`); it is never skipped.

        Raises:
            QuoteMemError: ``operation_conflict`` when there is nothing to resume or skip,
                or the owner moved since it was observed; the core's refusals.
        """
        captured = self._captured
        lifetime = self._lifetime
        if captured is None or lifetime is None:
            raise QuoteMemError("service_unhealthy", "The store is not open")
        service = BenchRecoveryService(captured.controller, lifetime)
        observed = cast(CompletionRecoveryResponseV3, service.inspect_completion_budget(
            CompletionRecoveryRequestV3(schema_version=3, user_id=user_id),
        ))
        scope = self._scope(captured, user_id)
        from quotemem.store.forget_run import ForgetOwner, attended_forgets, resume_attended

        stuck = attended_forgets(captured.ready.writer, scope)
        if stuck and action != "inspect":
            done = self._admitted(lambda ready: resume_attended(ForgetOwner(
                ready.ready.writer, ready.publisher, clock=self._clock_ms), scope))
            with self._lock:
                self._details = None
            return {"user_id": user_id, "action": action, "forget_attention": stuck,
                    "forgets_resumed": done,
                    "forget_attention_after": attended_forgets(captured.ready.writer, scope)}
        quarantined = captured.ready.writer.is_scope_quarantined(scope.scope_id)
        budget = observed.budget
        report: dict[str, object] = {
            "user_id": user_id, "quarantined": quarantined, "action": action,
            "forget_attention": stuck,
            "failure_cause": observed.failure_cause,
            "budget_state": None if budget is None else budget.state,
            "recovery_count": None if budget is None else budget.recovery_count,
        }
        if action == "inspect":
            return report
        if budget is None or observed.budget_version is None:
            raise QuoteMemError("operation_conflict", "The user has no stopped Add owner to repair")
        if action == "skip":
            if not quarantined:
                raise QuoteMemError("operation_conflict", "Only a quarantined user can be skipped")
            skipped = service.skip_quarantined_cycle(QuarantineSkipRequestV1(
                schema_version=1, user_id=user_id, owner_run_id=budget.owner_run_id,
                budget_version=observed.budget_version, recovery_count=budget.recovery_count,
            ))
            report.update(skipped_requests=skipped.skipped_requests,
                          dropped_records=skipped.dropped_records)
        else:
            if not quarantined and budget.state == "active":
                raise QuoteMemError("operation_conflict", "The user's Add owner is not stopped")
            service.resume_completion_budget(CompletionResumeRequestV3(
                schema_version=3, user_id=user_id, owner_run_id=budget.owner_run_id,
                budget_version=observed.budget_version, recovery_count=budget.recovery_count,
            ))
        report["quarantined_after"] = captured.ready.writer.is_scope_quarantined(scope.scope_id)
        with self._lock:
            self._details = None
        return report

    def auto_repair(self, policy: RepairPolicy) -> list[dict[str, object]]:
        """Apply ``policy`` to every quarantined user once per quarantine receipt.

        ``resume`` resumes each newly quarantined owner once. ``skip`` also
        resumes first, and skips a quarantine that came back for the same owner
        after its resume. Each action is returned for the caller's log line.
        """
        if policy == "off" or not self.open:
            return []
        with self._lock:
            self._details = None
        details = self.details()
        actions: list[dict[str, object]] = []
        for entry in cast(list[dict[str, object]], details["quarantined_users"]):
            user_id = entry.get("user_id")
            if not isinstance(user_id, str):
                continue
            receipt = f"{entry['scope_id']}:{entry.get('since_ms')}"
            previous = self._repaired.get(user_id)
            if previous == receipt:
                continue
            action: RepairAction = "skip" if (
                policy == "skip" and previous is not None
            ) else "resume"
            try:
                result = self.repair(user_id, action)
                outcome: dict[str, object] = {"ok": True, **result}
            except QuoteMemError as error:
                outcome = {"ok": False, "user_id": user_id, "action": action,
                           "code": error.code}
            self._repaired[user_id] = receipt
            actions.append(outcome)
        return actions

    # Forget intents ----------------------------------------------------------------
    def expire_forget_intents(self) -> int:
        """Drop the words and vector of every forget intent that expired unconfirmed, keeping
        only its binding (``ForgetOwner.expire_intents``); how many. Nothing while closed."""
        captured = self._captured
        if captured is None or not self.open:
            return 0
        from quotemem.store.forget_run import ForgetOwner

        return ForgetOwner(captured.ready.writer, captured.publisher,
                           clock=self._clock_ms).expire_intents()

    # Adds and retirement -----------------------------------------------------------
    def completed_adds(
        self, requests: Iterable[tuple[str, str, str]],
    ) -> frozenset[tuple[str, str, str]]:
        """The ``(user_id, session_id, request_id)`` of ``requests`` whose result is stored.

        A point read of each request's completed result (``add_outcome`` Control), as
        an exact resend of the Add reads it: a result the owner completed or an
        operator skipped, under the request's own id or, for an Add a forget
        overtook, a re-admission's (``core/readmission.py``). A user that cannot be
        read (unknown, quarantined, being erased) has none.
        """
        def read(captured: _Captured) -> frozenset[tuple[str, str, str]]:
            writer = captured.ready.writer
            done: set[tuple[str, str, str]] = set()
            for user_id, session_id, request_id in sorted(set(requests)):
                if not user_id or self.deleting(user_id):
                    continue
                scope = self._scope(captured, user_id)
                try:
                    grant = self._grant(captured, scope)
                    with writer.mutex:
                        check_add_grant(grant, scope, self._clock_ms())
                        if read_admitted_add(writer, scope, session_id, request_id):
                            done.add((user_id, session_id, request_id))
                except QuoteMemError:
                    continue
            return frozenset(done)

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
        def read(captured: _Captured) -> tuple[int, int, int] | None:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return None
            erase, tombstones, consent = (
                writer.get_counter(f"{name}:{scope.scope_id}")
                for name in ("erase_epoch", "tombstone_seq", "consent_epoch"))
            return erase, tombstones, consent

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
            return take(CloudCapture(writer, writer.runtime.root, self.deleting_any,
                                     self._clock_ms))

        return self._admitted(run)

    def cloud_binding(self) -> dict[str, object]:
        """The store's ``binding:workspace`` fields the cloud copy names."""
        def read(captured: _Captured) -> dict[str, object]:
            row = captured.ready.writer.get_control("binding:workspace")
            value = {} if row is None else cast(dict[str, Any], row["value"])
            return {"workspace_id": value.get("workspace_id"),
                    "tenant_digest": value.get("tenant_digest")}

        return self._admitted(read)

    def user_of(self, scope_id: str) -> str | None:
        """The user id of a user scope (the cloud copy's receipts name users by it); None for
        an unknown scope."""
        from quotemem.cloud.snapshot import user_of

        return self._admitted(lambda captured: user_of(captured.ready.writer, scope_id))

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
                found = frozenset(memory for memory in memory_ids if (
                    item := rows.memory(memory)) is not None and not rows.withheld(item))
                rows.finish()
                return found

            delivered: list[frozenset[str]] = []
            MemoryReads(writer, captured.auth, captured.publisher, clock=self._clock_ms).consume(
                scope, kept, delivered.append, completions=True)
            return delivered[0]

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
               relation: SupersedeRelation) -> int:
        """End, as ``relation``, the user's active memories that quote mostly ``ranges``.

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
                memory_id=memory.memory_id, expected_revision_id=memory.revision_id,
                relation=relation,
            ) for memory in found)

        return self._admitted(run)

    def forget_withheld(self, user_id: str, statement: str, *,
                        enforces: int | None = None) -> int:
        """Tombstone ``statement`` over the user's withheld markers; how many were withheld.

        A rebuild's replay of a forget whose words its journal replaced by the withheld
        marker (``quotemem.agent.rebuild``): every marker an active Evidence part of the user
        holds is withheld by a forget of sentences seeded with ``statement``
        (``StatementForget.forget_sentences``), so the new store holds the old one's
        tombstone and forget shadow, and Search reads a part holding a marker as the old
        store read the part whose words it withheld: as no hit. ``enforces`` is the old
        store's admission time of the forget a repeat stands for (the safety pass, a late
        marker): the forget shadow keeps its stamps (``ForgetOwner.prepare``). Markers
        already withheld are withheld again, which changes nothing, so every forgotten
        statement gets its tombstone and a resumed rebuild repeats it harmlessly. Nothing
        is done, and 0 returned, when the user's Evidence holds no marker.

        Raises:
            QuoteMemError: ``operation_conflict`` when a forget of sentences did not complete;
                the core's refusals (``store.forget_run``).
        """
        from quotemem.service.forget_statement import StatementForget
        from quotemem.store.forget_run import ForgetOwner

        def run(captured: _Captured) -> int:
            scope = self._scope(captured, user_id)
            spans = self._markers(captured, scope)
            if not spans:
                return 0
            writer = captured.ready.writer
            forget = StatementForget(
                writer, ForgetOwner(writer, captured.publisher, clock=self._clock_ms),
                search=None, provider=None, clock=self._clock_ms, complete=True,
                embedder=captured.ready.providers.embedding,
            )
            chunk: list[QuoteSpanV1] = []
            chunks: list[list[QuoteSpanV1]] = [chunk]
            for span in spans:
                if len(chunk) == MAX_RESTATING_SPANS or (
                        span.evidence_id not in {held.evidence_id for held in chunk}
                        and len({held.evidence_id for held in chunk}) == MAX_TOMBSTONE_SOURCES):
                    chunk = []
                    chunks.append(chunk)
                chunk.append(span)
            for part in chunks:
                outcome = forget.forget_sentences(
                    scope, self._grant(captured, scope), session_id="quotemem-rebuild",
                    statement=statement, spans=part, enforces=enforces)
                if outcome.outcome != "verified":
                    raise QuoteMemError("operation_conflict",
                                        "A replayed forget did not complete; run again")
            return len(spans)

        return self._admitted(run)

    def forget_earlier(self, user_id: str, statement: str,
                       sources: Set[tuple[str, str]], *, enforces: int | None = None) -> int:
        """Forget ``statement`` again over the Evidence of ``sources`` alone; how many
        memories went.

        A rebuild's safety pass (``quotemem.agent.rebuild``): ``sources`` are the (session id,
        request id) of the user's Adds the old store took at or before the forget, and only
        a current memory drawn from their Evidence alone is forgotten
        (``StatementForget.forget_earlier``): such a memory is forgotten again without a vote
        when its words or the forget shadow match it, else when the judge finds it states the
        fact; a later restatement is untouched.
        ``enforces`` is the old store's admission time of that forget: the forget shadow
        keeps the stamps the replay gave it.

        Raises:
            QuoteMemError: ``provider_unavailable`` when a pick decision got fewer than two
                answered votes; the core's refusals (``store.forget_run``).
        """
        from quotemem.service.forget_statement import StatementForget
        from quotemem.store.forget_run import ForgetOwner

        def run(captured: _Captured) -> int:
            scope = self._scope(captured, user_id)
            writer = captured.ready.writer
            forget = StatementForget(
                writer, ForgetOwner(writer, captured.publisher, clock=self._clock_ms),
                search=None, provider=captured.ready.providers.inference,
                clock=self._clock_ms, complete=True,
                embedder=captured.ready.providers.embedding,
            )
            return forget.forget_earlier(
                scope, lambda: self._grant(captured, scope), session_id="quotemem-rebuild",
                statement=statement, sources=sources, enforces=enforces)

        return self._admitted(run)

    def restamp_names(self, user_id: str, *, since: int, at: int) -> int:
        """Stamp the user's forget shadow names stamped since ``since`` with ``at``, the old
        store's admission time of the forget a rebuild just replayed
        (``ForgetOwner.restamp_names``); how many were."""
        from quotemem.store.forget_run import ForgetOwner

        def run(captured: _Captured) -> int:
            writer = captured.ready.writer
            return ForgetOwner(writer, captured.publisher, clock=self._clock_ms).restamp_names(
                self._scope(captured, user_id), since=since, at=at)

        return self._admitted(run)



    # Kept secrets ------------------------------------------------------------------
    def _memory_texts(self, captured: _Captured, revision_id: str) -> list[str]:
        """The statement, keywords, naming and quoted text of one memory revision."""
        writer = captured.ready.writer
        head = writer.get_row("revision", revision_id)
        if head is None:
            return []
        snapshot = cast(dict[str, Any], head["snapshot"])
        texts: list[str] = [cast(str, snapshot.get("statement", ""))]
        texts.extend(cast(list[str], snapshot.get("keywords", [])))
        for naming in cast(list[dict[str, Any]], snapshot.get("naming", [])):
            texts.extend(value for key, value in naming.items()
                         if isinstance(value, str) and not key.endswith("_id"))
        for span in cast(list[dict[str, Any]], snapshot.get("quote_spans", [])):
            texts.extend(self._span_texts(captured, [QuoteSpanV1.model_validate(span)]))
        return texts

    def _span_texts(self, captured: _Captured, spans: Sequence[QuoteSpanV1]) -> list[str]:
        """The current text of each span (withheld bytes read as their filler)."""
        writer = captured.ready.writer
        texts: list[str] = []
        for span in spans:
            row = writer.get_row("evidence", span.evidence_id)
            if row is None or row["state"] != "active":
                continue
            data = cast(str, row["text"]).encode("utf-8", errors="surrogatepass")
            start = span.byte_start - cast(int, row["byte_start"])
            end = span.byte_end - cast(int, row["byte_start"])
            texts.append(data[max(0, start):max(0, end)].decode("utf-8", errors="replace"))
        return texts

    def secret_texts(self, user_id: str, revisions: Sequence[str],
                     spans: Sequence[QuoteSpanV1]) -> list[str]:
        """The texts a forget is about to remove: each named memory revision's statement,
        keywords, naming and quotes, and the text of each span. Read only, never logged."""
        def read(captured: _Captured) -> list[str]:
            texts: list[str] = []
            for revision in revisions:
                texts.extend(self._memory_texts(captured, revision))
            texts.extend(self._span_texts(captured, spans))
            return texts

        return self._admitted(read)

    def _value_holders(self, captured: _Captured, scope: ScopeV1,
                       find: Callable[[str], list[tuple[int, int]]],
                       skip: Set[str] = frozenset()) -> list[tuple[str, str, str]]:
        """Each current memory of ``scope`` whose statement, keywords, naming or quotes hold
        a value ``find`` finds, as (memory id, revision id, statement); revisions in
        ``skip`` are left out."""
        writer = captured.ready.writer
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
            if revision in skip:
                continue
            texts = self._memory_texts(captured, revision)
            if any(find(text) for text in texts):
                holders.append((memory_id, revision, texts[0] if texts else ""))
        return holders

    def secret_holders(self, user_id: str, find: Callable[[str], list[tuple[int, int]]],
                       skip: Set[str]) -> list[tuple[str, str]]:
        """The current memories of the user, other than the revisions in ``skip``, that
        hold a value ``find`` finds, as (memory id, statement): what `secret_sweep` would
        forget. Read only, never logged."""
        def read(captured: _Captured) -> list[tuple[str, str]]:
            scope = self._scope(captured, user_id)
            if captured.ready.writer.get_control(f"scope:{scope.scope_id}") is None:
                return []
            return [(memory, statement) for memory, _, statement
                    in self._value_holders(captured, scope, find, skip)]

        return self._admitted(read)

    def _evidence_holding(self, captured: _Captured, scope: ScopeV1,
                          find: Callable[[str], list[tuple[int, int]]]) -> list[QuoteSpanV1]:
        """Each place of the scope's active Evidence that holds a value ``find`` finds."""
        spans: list[QuoteSpanV1] = []
        for row in self._pages(captured, EvidenceRows(scope_kind=scope.scope_kind,
                                                      scope_id=scope.scope_id)):
            if row["state"] != "active":
                continue
            text = cast(str, row["text"])
            for start, end in find(text):
                low = len(text[:start].encode("utf-8", errors="surrogatepass"))
                high = low + len(text[start:end].encode("utf-8", errors="surrogatepass"))
                base = cast(int, row["byte_start"])
                spans.append(QuoteSpanV1(evidence_id=row["object_id"],
                                         byte_start=base + low, byte_end=base + high))
        return spans

    def secret_sweep(self, user_id: str, find: Callable[[str], list[tuple[int, int]]],
                     statement: str) -> tuple[int, int, bool]:
        """Forget every current memory of the user that holds a value ``find`` finds in its
        statement, keywords, naming or quotes, then withhold every other place of the user's
        Evidence that still holds one, under one tombstone of ``statement`` (which holds no
        value: the caller hides them).

        A forget of a kept secret runs this after its confirmation
        (``quotemem.agent.gateway``), so the value is removed wherever the user said it.

        Returns:
            How many memories were forgotten, how many spans withheld, and whether a current
            memory or an active Evidence part still holds a value afterwards.

        Raises:
            QuoteMemError: The core's refusals of a forget.
        """
        from quotemem.service.forget import ForgetService
        from quotemem.service.forget_statement import StatementForget
        from quotemem.store.forget_run import ForgetOwner

        def run(captured: _Captured) -> tuple[int, int, bool]:
            writer = captured.ready.writer
            scope = self._scope(captured, user_id)
            if writer.get_control(f"scope:{scope.scope_id}") is None:
                return 0, 0, False
            self._wait_idle(captured, scope)
            service = ForgetService(captured.ready, captured.publisher, captured.auth,
                                    controller=captured.controller, clock=self._clock_ms)
            forgotten = 0
            for memory_id, _, _ in self._value_holders(captured, scope, find):
                # Read again: an earlier forget of this sweep may have changed it.
                current = writer.get_row("item", memory_id)
                if current is None or current.get("lifecycle_state", "active") != "active":
                    continue
                revision = cast(str, current["current_revision_id"])
                if not any(find(text) for text in self._memory_texts(captured, revision)):
                    continue
                try:
                    prepared = service.prepare_memory_forget(MemoryForgetPrepareRequestV1(
                        schema_version=1, user_id=user_id,
                        client_session_id="quotemem-secrets",
                        request_id=f"secret-value-{revision}", memory_id=memory_id,
                        expected_revision_id=revision,
                    ))
                    service.forget_memory(prepared.confirmation)
                    forgotten += 1
                except QuoteMemError as error:
                    if error.code != "scope_denied" or writer.get_row("item", memory_id):
                        raise
                self._wait_idle(captured, scope)
            spans = self._evidence_holding(captured, scope, find)
            if spans:
                forget = StatementForget(
                    writer, ForgetOwner(writer, captured.publisher, clock=self._clock_ms),
                    search=None, provider=None, clock=self._clock_ms, complete=True,
                    embedder=captured.ready.providers.embedding,
                )
                spans.sort(key=lambda span: (span.evidence_id, span.byte_start))
                chunk: list[QuoteSpanV1] = []
                chunks: list[list[QuoteSpanV1]] = [chunk]
                for span in spans:
                    if len(chunk) == MAX_RESTATING_SPANS or (
                            span.evidence_id not in {held.evidence_id for held in chunk}
                            and len({held.evidence_id for held in chunk})
                            == MAX_TOMBSTONE_SOURCES):
                        chunk = []
                        chunks.append(chunk)
                    chunk.append(span)
                for part in chunks:
                    outcome = forget.forget_sentences(
                        scope, self._grant(captured, scope), session_id="quotemem-secrets",
                        statement=statement, spans=part)
                    if outcome.outcome not in {"verified", "forgotten_earlier"}:
                        raise QuoteMemError("operation_conflict",
                                            "A forget of a kept secret did not complete")
                    self._wait_idle(captured, scope)
            left = bool(self._value_holders(captured, scope, find)) or bool(
                self._evidence_holding(captured, scope, find))
            return forgotten, len(spans), left

        return self._admitted(run)

    def statement_confirmed(self, fields: dict[str, object]) -> dict[str, Any]:
        """A statement forget's confirmation run again (it resumes: what it forgot is
        ``forgotten_earlier``), as the forget routes answer it; its own check then reads
        what is left readable afresh. A forget of a kept secret that left the value only
        where `secret_sweep` then took it runs this to report the result.

        Raises:
            QuoteMemError: The core's refusals of a confirmation.
        """
        from quotemem.api.memory_forget import (
            MemoryForgetStatementRequestV1,
            parse_memory_forget_request,
        )
        from quotemem.service.forget import ForgetService

        request = parse_memory_forget_request(fields, MemoryForgetStatementRequestV1)

        def run(captured: _Captured) -> dict[str, Any]:
            service = ForgetService(captured.ready, captured.publisher, captured.auth,
                                    controller=captured.controller, clock=self._clock_ms)
            answer: object = json.loads(service.forget_statement(request).model_dump_json())
            return cast(dict[str, Any], answer)

        return self._admitted(run)

    def _markers(self, captured: _Captured, scope: ScopeV1) -> list[QuoteSpanV1]:
        """Each withheld marker in the active Evidence of ``scope``, in message bytes, read
        with the bytes an earlier forget filled put back (``store.withheld_bytes``)."""
        marker = WITHHELD_MARKER.encode("utf-8")
        found: list[QuoteSpanV1] = []
        for row in original_rows(captured.ready.writer, self._pages(
                captured, EvidenceRows(scope_kind=scope.scope_kind, scope_id=scope.scope_id))):
            if row["state"] != "active" or WITHHELD_MARKER not in row["text"]:
                continue
            data = cast(str, row["text"]).encode("utf-8")
            at = data.find(marker)
            while at >= 0:
                start = cast(int, row["byte_start"]) + at
                found.append(QuoteSpanV1(evidence_id=row["object_id"], byte_start=start,
                                         byte_end=start + len(marker)))
                at = data.find(marker, at + len(marker))
        return sorted(found, key=lambda span: (span.evidence_id, span.byte_start))

    # Deletion --------------------------------------------------------------------
    def delete_user(self, user_id: str, *,
                    then: Callable[[], object] | None = None) -> dict[str, object]:
        """Erase every memory and source of one user (see the module docstring).

        Args:
            user_id: The user.
            then: Deletes the user's rows in the service's own files (secret values,
                memory sources) after the store's part, while the user still counts as
                being deleted, so no cloud copy is taken between the two.

        Raises:
            QuoteMemError: ``operation_conflict`` while the user is quarantined (repair
                or skip first), already being deleted, or still busy after the
                drain timeout; the core's refusals of a forget or erase.
        """
        with self._lock:
            if user_id in self._deleting:
                raise QuoteMemError("operation_conflict", "The user is already being deleted")
            self._deleting.add(user_id)
        try:
            result = self._admitted(lambda captured: self._delete(captured, user_id))
            if then is not None:
                then()
            return result
        finally:
            with self._lock:
                self._deleting.discard(user_id)
                self._details = None

    def _pages(self, captured: _Captured, query: IndexedQuery) -> Iterator[dict[str, Any]]:
        reader = captured.ready.writer.indexed_reader()
        after: str | None = None
        while True:
            page = reader.page(query, after=after, limit=MAX_PAGE_SIZE)
            yield from page
            if len(page) < MAX_PAGE_SIZE:
                return
            after = cast(str, page[-1]["object_id"])

    def _idle(self, captured: _Captured, scope: ScopeV1) -> bool:
        writer = captured.ready.writer
        lease = writer.get_control(f"lease:finalize:{scope.scope_id}")
        state = None if lease is None else cast(dict[str, Any], lease["value"]).get("state")
        if state in {"preparing", "held"}:
            return False
        return not writer.indexed_reader().scope_fences(scope.scope_id)

    def _wait_idle(self, captured: _Captured, scope: ScopeV1) -> None:
        deadline = time.monotonic() + DRAIN_TIMEOUT_SECONDS
        while not self._idle(captured, scope):
            if time.monotonic() >= deadline:
                raise QuoteMemError("operation_conflict",
                                    "The user's Add or forget work did not finish; try again later")
            self._sleep(0.2)

    def _delete(self, captured: _Captured, user_id: str) -> dict[str, object]:
        writer = captured.ready.writer
        scope = self._scope(captured, user_id)
        report: dict[str, object] = {"user_id": user_id, "scope_id": scope.scope_id}
        if writer.get_control(f"scope:{scope.scope_id}") is None:
            report.update(found=False, forgotten_memories=0, erased_sources=0, remaining={})
            return report
        if writer.is_scope_quarantined(scope.scope_id):
            raise QuoteMemError("operation_conflict",
                           "The user is quarantined; run quotemem repair first")
        early = known_early(writer)
        # What the user said and is not stored yet is never shown while they are deleted.
        with nullcontext() if early is None else early.paused(scope.scope_id):
            self._wait_idle(captured, scope)
            # Consent goes first, before any forget advances the erase epoch: an Add received
            # before the deletion is then refused ``consent_fenced`` for good, never re-admitted
            # as one a forget overtook (``service/add_followup.py``), even when the user has no
            # source left to erase.
            withdraw_consent(writer, scope, now=self._clock_ms())
            forgotten, refused = self._forget_all(captured, user_id, scope)
            self._wait_idle(captured, scope)
            erased = self._erase_all(captured, scope)
            self._restart_forgotten(captured, scope)
            report.update(found=True, forgotten_memories=forgotten, forget_refusals=refused,
                          erased_sources=erased, remaining=self._remaining(captured, scope),
                          log_truncated=self._truncate_log(captured))
        return report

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
        engine = _engine(captured.ready)
        deadline = time.monotonic() + CHECKPOINT_TIMEOUT_SECONDS
        while True:
            with engine.connect() as connection:
                row = connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if row is not None and row[0] == 0:
                return True
            if time.monotonic() >= deadline:
                return False
            self._sleep(0.2)

    def _forget_all(self, captured: _Captured, user_id: str, scope: ScopeV1) -> tuple[int, int]:
        from quotemem.service.forget import ForgetService

        service = ForgetService(captured.ready, captured.publisher, captured.auth,
                                controller=captured.controller, clock=self._clock_ms)
        writer = captured.ready.writer
        memory_ids = [cast(str, row["object_id"]) for row in self._pages(
            captured, MemoryTableRows(scope_kind="user", scope_id=scope.scope_id))]
        forgotten = refused = 0
        for memory_id in memory_ids:
            item = writer.get_row("item", memory_id)
            if item is None:
                continue  # Deleted with an earlier unit (a correcting memory).
            try:
                prepared = service.prepare_memory_forget(MemoryForgetPrepareRequestV1(
                    schema_version=1, user_id=user_id, client_session_id="agent-delete-user",
                    request_id=f"delete-user-{memory_id}", memory_id=memory_id,
                    expected_revision_id=cast(str, item["current_revision_id"]),
                ))
                service.forget_memory(prepared.confirmation)
                forgotten += 1
            except QuoteMemError as error:
                if error.code == "scope_denied" and writer.get_row("item", memory_id) is None:
                    continue
                refused += 1
            self._wait_idle(captured, scope)
        return forgotten, refused

    def _erase_all(self, captured: _Captured, scope: ScopeV1) -> int:
        writer = captured.ready.writer
        sources = [cast(str, row["object_id"]) for row in self._pages(
            captured, EvidenceRows(scope_kind="user", scope_id=scope.scope_id))]
        active = sorted(identity for identity in sources if (
            (row := writer.get_row("evidence", identity)) is not None and row["state"] == "active"
        ))
        if not active:
            return 0
        cleanup = PrivacyCleanup(writer, captured.publisher, clock=self._clock_ms)
        erased = 0
        for start in range(0, len(active), MAX_ERASE_SOURCES):
            rows = [writer.get_row("evidence", identity)
                    for identity in active[start:start + MAX_ERASE_SOURCES]]
            selected = [row for row in rows if row is not None and row["state"] == "active"]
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
            self._wait_idle(captured, scope)
        return erased

    def _remaining(self, captured: _Captured, scope: ScopeV1) -> dict[str, int]:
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
        return {
            "memories": len(items),
            "readable_memories": sum(row.get("lifecycle_state") != "erased" for row in items),
            "active_sources": len(sources), "tombstones": len(tombstones),
            "pending_candidates": len(candidates),
        }
