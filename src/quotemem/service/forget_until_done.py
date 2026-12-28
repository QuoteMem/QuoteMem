"""Freeze a large explicit statement selection and apply it one Writer turn at a time."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Final

from pydantic import BaseModel, Field

from quotemem.api.memory_forget import (
    MAX_FORGET_TARGETS,
    ForgetProgressV1,
    ForgetStatementAffectedV1,
    ForgetStatementCandidateV1,
    ForgetStatementTargetV1,
    MemoryForgetStatementPreparedV1,
    MemoryForgetStatementRequestV1,
    MemoryForgetStatementResponseV1,
)
from quotemem.core import service_log
from quotemem.core.controls import ForgetSeriesV1
from quotemem.core.entities import QuoteSpanV1
from quotemem.core.errors import QuoteMemError
from quotemem.core.forget_consent import PART_WHOLE
from quotemem.core.forget_match import exclusion
from quotemem.core.forget_pick import MAX_FORGET_CANDIDATES, pick_targets
from quotemem.core.forget_reword import shows
from quotemem.core.forget_state import MAX_FORGET_CHAIN
from quotemem.core.identity import (
    ContentBindingDigest,
    IntegrityDigest,
    integrity_digest,
)
from quotemem.core.query import ScopeV1
from quotemem.core.request_budget import (
    DEFAULT_REQUEST_TIMEOUT_SECONDS,
    RequestBudget,
    request_budget,
)
from quotemem.core.storage_faults import is_passing
from quotemem.forget.request_record import UNFINISHED, LeftOpen
from quotemem.providers.auth import PrincipalGrant
from quotemem.providers.egress_guard import texts_of
from quotemem.service import forget_hooks
from quotemem.service.forget_outcome import verdict_places
from quotemem.service.forget_preview import (
    PAGE_ROWS,
    Previews,
    ShownRow,
    row_sources,
    within_sources,
)
from quotemem.service.forget_sequence import WriterStore, armed_run
from quotemem.service.lifecycle import ServiceLifetime, ServiceUnavailable
from quotemem.store.consent import REFUSALS
from quotemem.store.erasure_gate import Withheld, background, gate_for
from quotemem.store.forget_ledger import WriterControls
from quotemem.store.metadata import StrictModel

if TYPE_CHECKING:
    from quotemem.service.forget import ForgetService
    from quotemem.service.forget_statement import StatementForget, _Candidate


_PAGE = 2
_MOST = MAX_FORGET_CHAIN // 4
"""The memories one page takes, at least and at most: a page and what its memories replaced
are one plan, which holds ``MAX_FORGET_CHAIN``."""

PAGE_SECONDS: Final = 3.0
"""The time a page is sized for. A save that arrives meanwhile waits for its end."""

MOST_CALLS: Final = 128
"""The calls of `ForgetSeries.resume_left` from one try of a selection to the next, at most."""


class _Review(StrictModel):
    """The original unread ranges and the tombstones of the confirmed memory."""

    user: str
    session: str
    stones: list[str]
    spans: list[QuoteSpanV1]


class _Work(StrictModel):
    """The cursor advances only after the corresponding intent has a verified receipt."""

    plan: MemoryForgetStatementRequestV1
    targets: list[ForgetStatementTargetV1]
    spans: list[QuoteSpanV1]
    requests: list[str] = []
    """The records of the rows as they were shown, ``PAGE_ROWS`` targets each, in order."""
    intent: str | None = None
    size: Annotated[int, Field(ge=1, le=_MOST)] = _PAGE
    """How many targets the next page takes, or the one that has an intent."""
    kept: Annotated[int, Field(ge=0)] = 0
    """The targets passed so far that changed after they were shown. They stay."""


_SERIES: ContextVar[ForgetSeries | None] = ContextVar("statement_series", default=None)
_ATTEMPT: ContextVar[tuple[ForgetSeries, str] | None] = ContextVar("forget_attempt", default=None)
_FAMILY = "forget_series"
_REVIEW = "review."
_SAME = "same_fact"


@contextmanager
def preparing(series: ForgetSeries) -> Iterator[None]:
    """Only explicit statement prepares may authorize a background job."""
    token = _SERIES.set(series)
    try:
        yield
    finally:
        _SERIES.reset(token)


def open_series() -> ForgetSeries | None:
    """The series an explicit prepare may go on with (`preparing`); None on any other route."""
    series = _SERIES.get()
    return None if series is None or series.lifetime is None else series


@dataclass(frozen=True)
class Selection:
    series: ForgetSeries
    rows: list[_Candidate]
    calls: int
    record: str | None = None

    def _sources(self, scope: ScopeV1) -> dict[str, tuple[QuoteSpanV1, ...]]:
        """Carry each shown whole item's exact bounds into its page of the series."""
        if self.record is None:
            return {row.memory_id: row_sources(self.series.writer, row.statement, row.quotes)
                    for row in self.rows}
        found = self.series.previews.voted(scope, self.record)
        if found is None or found.question is None:
            raise QuoteMemError("operation_conflict", "Prepare the statement again")
        chosen = set(found.answer.numbers) if found.answer is not None else {
            number for line in found.question.shown for number in line}
        bounds = {(unit.row, unit.item.revision_id): unit.sources for unit in found.units
                  if unit.n in chosen and unit.change == PART_WHOLE and unit.item is not None
                  and not unit.protected}
        if any((row.memory_id, row.revision_id) not in bounds for row in self.rows):
            raise QuoteMemError("operation_conflict", "The selected statement changed")
        return {row.memory_id: bounds[row.memory_id, row.revision_id] for row in self.rows}

    def offer(self, scope: ScopeV1, grant: PrincipalGrant,
              prepared: MemoryForgetStatementPreparedV1) -> MemoryForgetStatementPreparedV1:
        plan = prepared.confirmation
        assert plan is not None
        direct = {t.memory_id for t in plan.targets}
        selected = {row.memory_id for row in self.rows}
        affected = [a for a in prepared.affected if a.memory_id not in selected]
        affected.extend(ForgetStatementAffectedV1(memory_id=row.memory_id, effect="forgotten",
                                                  statement=row.statement)
                        for row in self.rows if row.memory_id not in direct)
        targets = [ForgetStatementTargetV1(
            memory_id=r.memory_id, expected_revision_id=r.revision_id,
            expected_content_hash=IntegrityDigest(r.content_hash)) for r in self.rows]
        # Project the entire selection before splitting it into records or arming a hold.
        # Each page gets only its own proven subset, with the same protected gaps.
        sources = self._sources(scope)
        bounded = self.series.service._owner.surviving_sources(
            scope, [q for quotes in sources.values() for q in quotes], selected, set()).withheld
        places: dict[str, list[QuoteSpanV1]] = {}
        for span in bounded:
            places.setdefault(span.evidence_id, []).append(span)
        shown = [ShownRow(row.memory_id, row.revision_id, row.statement, sources=within_sources(
            sources[row.memory_id],
            (part for q in sources[row.memory_id] for part in places.get(q.evidence_id, ()))))
            for row in self.rows]
        work = _Work(plan=plan, targets=targets, spans=list(bounded))
        self.series.register(scope, grant, work, shown)
        return prepared.model_copy(update={"continuing": len(targets),
                                           "affected": affected})


def _common_keys(
    statement: str, targets: Mapping[str, _Candidate], rows: Sequence[_Candidate],
) -> set[str]:
    """Literal keys common to the request and an entire page of pinned heads."""
    # A whole page of picks may have a literal key in common even when the
    # messages use different scripts and have no shared quote. Require the key
    # in the request and in every picked statement. Never promote a hit alone.
    shared: set[str] = set()
    # Some plans carry only quote projections. Read the indexed fields from
    # the matching revisions, never from a replacement head or an old version.
    direct = [r for r in rows if r.memory_id in targets
              and targets[r.memory_id].revision_id == r.revision_id]
    if len(direct) == len(targets) >= MAX_FORGET_CANDIDATES:
        picks = iter(direct)
        first = next(picks)
        shared = {k for k in first.keywords if k and shows(statement, k)
                  and shows(first.statement, k)}
        for row in picks:
            shared = {k for k in shared if k in row.keywords and shows(row.statement, k)}
            if not shared:
                break
    return shared


def _whole_rows(candidates: Sequence[ForgetStatementCandidateV1], partial: set[str]) -> bool:
    """Only the ordinary confirmation can name other facts lost with a target."""
    return not partial and not any(row.bundled for row in candidates)


def selection(
    statements: StatementForget, scope: ScopeV1, targets: Mapping[str, _Candidate],
    spans: Sequence[QuoteSpanV1], statement: str, *, whole: bool,
    candidates: Sequence[ForgetStatementCandidateV1], partial: set[str],
) -> Selection | None:
    """Shared evidence, a person or a repeated key nominates a row for the same judge."""
    from quotemem.service.forget_statement import _about, _rounds, _spared

    series = open_series()
    if series is None or not _whole_rows(candidates, partial):
        return None
    excluded = {row.memory_id for row in candidates if not row.target}
    rows = statements._memories(scope, past=True)
    nominees = [r for r in rows if r.memory_id not in targets and r.memory_id not in excluded]
    held = Withheld(spans=tuple(spans))
    named: set[str] = set()
    if whole and nominees:
        people = {entity for head in statements._heads(scope, list(targets)).values()
                  for entity in _about(head) if statements._person(entity)}
        if len(people) == 1 and not people.intersection(statements._ambiguous(scope)):
            named = {mid for mid, head in statements._heads(
                scope, [r.memory_id for r in nominees]).items()
                if people.intersection(_about(head))
                and any(shows(statement, k) for k in head.keywords if k)}
    shared = _common_keys(statement, targets, rows)
    nominees = [r for r in nominees if r.memory_id in named or held.touches(r.memory_id, r.quotes)
                or any(k in r.keywords and shows(r.statement, k) for k in shared)]
    if len(targets) + len(nominees) <= MAX_FORGET_TARGETS:
        return None
    selected = list(targets.values())
    sender = statements._pick_sender()
    calls = 0
    for start in range(0, len(nominees), MAX_FORGET_CANDIDATES):
        page = nominees[start:start + MAX_FORGET_CANDIDATES]
        pick = pick_targets(statement, statements._pick_statements(scope, page), sender,
                            rounds=_rounds, minimal=False)
        calls += pick.calls
        spared = _spared(page, pick.roles)
        selected.extend(page[i] for i in sorted(pick.targets) if i not in spared
                        and pick.roles[i] == _SAME
                        and exclusion(statement, page[i].statement) is None)
    if len(selected) <= MAX_FORGET_TARGETS:
        return None
    return Selection(series, selected, calls)


def _key(scope: ScopeV1, binding: str) -> str:
    return f"{_FAMILY}:{scope.scope_id}:{binding}"


def _next_size(count: int, seconds: float) -> int:
    """The targets of the page after one that took ``count`` in ``seconds``: as many as fit
    ``PAGE_SECONDS`` at its pace, and at most twice as many. Part of a page's time does not
    grow with it, so after a page with time to spare one more fits at least."""
    fit = int(count * PAGE_SECONDS / max(seconds, 0.001))
    if seconds < PAGE_SECONDS:
        fit = max(fit, count + 1)
    return max(_PAGE, min(_MOST, 2 * count, fit))


class ForgetSeries:
    """Durable page queue owned by the service that already owns this workspace."""

    def __init__(self, service: ForgetService) -> None:
        self.service = service
        self.writer = service._writer
        self.store = WriterControls(self.writer)
        self.previews = Previews(self.writer, service._now)
        self.stop = threading.Event()
        self.known: set[str] = set()
        self.pending: set[str] = set()
        self.left: dict[str, int] = {}
        """The selections that broke off: at which later call of `resume_left` each goes on."""
        self.pauses: dict[str, int] = {}
        """How many calls the last pause of each of them took."""
        self.lifetime: ServiceLifetime | None = None

    def _read(self, key: str) -> tuple[int, ForgetSeriesV1]:
        pair = self.store.read(key)
        if pair is None:
            raise QuoteMemError("reference_missing", "Missing statement selection")
        return pair[0], ForgetSeriesV1.model_validate(pair[1])

    def _open(self, key: str, row: ForgetSeriesV1) -> _Work:
        value = self.writer.withheld_seal().open_words(key.split(":")[1], key, row.sealed)
        return _Work.model_validate_json(value)

    def _save(self, key: str, version: int, row: ForgetSeriesV1, work: BaseModel | None) -> None:
        payload = "" if work is None else self.writer.withheld_seal().seal_words(
            key.split(":")[1], key, work.model_dump_json())
        self.store.write([(key, row.model_copy(update={"sealed": payload}), version)])

    def register(self, scope: ScopeV1, grant: PrincipalGrant, work: _Work,
                 shown: Sequence[ShownRow]) -> None:
        plan = work.plan
        key = _key(scope, plan.plan_binding)
        row = ForgetSeriesV1(expires=plan.expires_at, total=len(work.targets),
                             principal=integrity_digest(grant.principal_id),
                             digest=integrity_digest(plan.model_dump(mode="json")))
        with self.store.locked():
            if self.store.read(key) is None:
                work = work.model_copy(update={"requests": self.previews.pages(
                    scope, grant, key=str(plan.plan_binding), rows=shown,
                    expires=plan.expires_at)})
                self._save(key, 0, row, work)
            elif self._open(key, self._read(key)[1]).model_copy(
                    update={"requests": [], "size": work.size}) != work:
                raise QuoteMemError("operation_conflict", "The statement selection changed")
            self.known.add(str(plan.plan_binding))

    def _hide(self, key: str, work: _Work | None) -> None:
        held = Withheld() if work is None else Withheld(
            frozenset(t.memory_id for t in work.targets), tuple(work.spans))
        gate_for(self.writer).series(key.split(":")[1], key, held)

    def owe_review(
        self, scope: ScopeV1, grant: PrincipalGrant, user: str, session: str, memory: str,
        stones: Sequence[str], spans: Sequence[QuoteSpanV1],
    ) -> None:
        """Keep an unanswered check for the next maintenance pass and for restart."""
        if self.lifetime is None or not stones or not spans:
            return
        key = _key(scope, _REVIEW + memory)
        work = _Review(user=user, session=session, stones=list(stones), spans=list(spans))
        with self.store.locked():
            if self.store.read(key) is None:
                row = ForgetSeriesV1(
                    principal=integrity_digest(grant.principal_id), digest=integrity_digest(
                        work.model_dump(mode="json")), total=len(spans), expires=0,
                    started=self.service._now())
                self._save(key, 0, row, work)
                self.left[key] = 1

    def reviewing(self, scope: ScopeV1, memory: str) -> bool:
        return self.store.read(_key(scope, _REVIEW + memory)) is not None

    def _review(self, key: str) -> None:
        scope_id = key.split(":")[1]
        with gate_for(self.writer).operation(scope_id, [key]):
            with self.store.locked():
                if self.store.read(key) is None:
                    return
                _, row = self._read(key)
                work = _Review.model_validate_json(
                    self.writer.withheld_seal().open_words(scope_id, key, row.sealed))
            scope, grant = self.service._scope(work.user)
            if scope.scope_id != scope_id or row.principal != integrity_digest(grant.principal_id):
                raise QuoteMemError("scope_denied", "The selection grant changed")
            with self.writer.reading_revisions():
                self.service._statement_forget().review_messages(
                    scope, grant, work.session, work.stones, work.spans)
            self.store.delete([key])

    def restore(self, lifetime: ServiceLifetime) -> None:
        """Restore all read barriers before exposing the listener."""
        from quotemem.service import forget_conversation

        self.lifetime = lifetime
        with self.store.locked():
            keys = [str(r["key"]) for r in self.writer.iter_rows("control")
                    if str(r["key"]).startswith(_FAMILY + ":")]
            for key in keys:
                _, row = self._read(key)
                if key.rsplit(":", 1)[1].startswith(_REVIEW):
                    self.pending.add(key)
                    continue
                if self.service.grouped.owns(key):
                    if self.service.grouped.restore(key, row):
                        self.pending.add(key)
                    continue
                if forget_conversation.owns(key):
                    if forget_conversation.restore(self.service, key, row):
                        self.pending.add(key)
                    continue
                self.known.add(key.rsplit(":", 1)[1])
                if row.started is None and row.expires <= self.service._now():
                    self.store.delete([key])
                elif row.unfinished(key):
                    self._hide(key, self._open(key, row))
                    self.pending.add(key)

    def resume(self) -> None:
        for key in tuple(self.pending):
            self._start(key)

    def accept(self, scope: ScopeV1, grant: PrincipalGrant, plan: MemoryForgetStatementRequestV1,
               ) -> MemoryForgetStatementResponseV1:
        key = _key(scope, plan.plan_binding)
        digest = integrity_digest(plan.model_dump(mode="json"))
        with self.store.locked():
            version, row = self._read(key)
            if digest != row.digest or row.principal != integrity_digest(grant.principal_id):
                raise QuoteMemError("operation_conflict", "Confirmation differs from its warning")
            if row.started is None:
                now = self.service._now()
                if now >= row.expires:
                    raise QuoteMemError("intent_expired", "Prepare the statement again")
                work = self._open(key, row)
                records = self._records(scope, work, now)
                if self.service._epoch(scope) != plan.erase_epoch or any(
                        (item := self.writer.get_row("item", t.memory_id)) is None
                        or item["current_revision_id"] != t.expected_revision_id
                        for t in work.targets):
                    raise QuoteMemError("operation_conflict", "Prepare the changed selection again")
                for record in records:
                    self.previews.accept(scope, record, str(plan.plan_binding))
                row = row.model_copy(update={"started": now})
                self.store.write([(key, row, version + 1)])
                self._hide(key, work)
                self._start(key)
        progress = self._progress(plan.plan_binding, row)
        return MemoryForgetStatementResponseV1(
            status=progress.status, request_digest=digest,
            scope_state="ready", outcomes=[], affected=[], forgotten=row.forgotten,
            progress=progress)

    def _records(self, scope: ScopeV1, work: _Work, accepted_at: int | None) -> list[str]:
        """The records a confirmed selection holds until its end: one for each page, and the
        request's own, which knows what the selection did not list."""
        plan = self.service._statement_forget()._planned(
            scope, work.plan.plan_binding, accepted_at=accepted_at)
        return [*work.requests, *([] if plan.request is None else [plan.request])]

    @staticmethod
    def _progress(binding: str, row: ForgetSeriesV1) -> ForgetProgressV1:
        return ForgetProgressV1(plan_binding=ContentBindingDigest(binding),
                                total=row.total, forgotten=row.forgotten,
                                rounds=row.rounds,
                                status="pending" if row.sealed else row.result or "incomplete")

    def progress(self, scope: ScopeV1, grant: PrincipalGrant, binding: str) -> ForgetProgressV1:
        """How far a confirmed selection came.

        Raises:
            QuoteMemError: ``operation_conflict`` if this caller confirmed no such selection.
        """
        key = _key(scope, binding)
        with self.store.locked():
            row = None if self.store.read(key) is None else self._read(key)[1]
            if (row is None or row.started is None
                    or row.principal != integrity_digest(grant.principal_id)):
                raise QuoteMemError("operation_conflict", "No confirmed selection")
            return self._progress(binding, row)

    @contextmanager
    def unfinished(self, key: str) -> Iterator[None]:
        """Keep the name of an accepted selection that a failure stops, for `resume_left`.

        Its record says what is left to do, and what it takes stays hidden meanwhile. A failure
        that may meet every try alike doubles the pause once per attempt. A worker resuming
        a confirmation owns that attempt through the call to the confirmation itself.
        """
        if _ATTEMPT.get() == (self, key):
            yield
            return
        token = _ATTEMPT.set((self, key))
        try:
            yield
        except Exception as error:
            pause = 1 if is_passing(error) else min(2 * self.pauses.get(key, 0) or 1, MOST_CALLS)
            self.left[key] = self.pauses[key] = pause
            raise
        finally:
            _ATTEMPT.reset(token)
        self.pauses.pop(key, None)

    def resume_left(self) -> None:
        """Go on with each accepted selection that broke off and whose pause is over, as the
        next start would. Its request may never come again."""
        for key, calls in tuple(self.left.items()):
            if self.stop.is_set():
                return
            if calls > 1:
                self.left[key] = calls - 1
                continue
            with self.store.locked():
                pair = self.store.read(key)
            self.left.pop(key, None)
            if pair is not None and ForgetSeriesV1.model_validate(pair[1]).unfinished(key):
                self._start(key)
            else:
                self.pauses.pop(key, None)

    def _start(self, key: str) -> None:
        threading.Thread(target=self._run_for, args=(service_log.asking(), key), daemon=True,
                         name="quotemem-forget").start()

    def _run_for(self, asked: service_log.LogId | None, key: str) -> None:
        """Run for the scope the key names, under the id of the request that began the forget."""
        with service_log.working(asked), texts_of(key.split(":")[1]):
            self._run(key)

    def _restore_read_index(self, work: _Work) -> None:
        """Build the scope's Add read state after a restart, outside the Writer's lock.

        It is the scope's one build of this lifetime (``ingestion/add_read_index.py``):
        when the service's builder ran it or runs it now, nothing is read here. The next
        Add revalidates its own cutoff, permissions and current rows as usual. This
        supplies neither authorization nor an input to a later operation.
        """
        from quotemem.ingestion.add_read_index import add_read_index, build_scope

        scope, _ = self.service._scope(work.plan.user_id)

        def check() -> None:
            if self.stop.is_set():
                raise QuoteMemError("reader_busy", "Interrupted receipt scan")

        try:
            add_read_index(self.writer).build(scope.scope_id, lambda: build_scope(
                self.writer, scope, clock=self.service._now, check=check))
        except QuoteMemError:
            # A build that a read refuses is disposable. Never delay this or later
            # pages to retry it. The Add must do any remaining reads itself.
            return

    def _run(self, key: str) -> None:
        from quotemem.service import forget_conversation

        lifetime = self.lifetime
        assert lifetime is not None
        try:
            with self.unfinished(key), lifetime.admission(background=True), background():
                if key.rsplit(":", 1)[1].startswith(_REVIEW):
                    with request_budget(RequestBudget(DEFAULT_REQUEST_TIMEOUT_SECONDS)):
                        self._review(key)
                    return
                if self.service.grouped.owns(key):
                    self.service.grouped.resume(key)
                    return
                if forget_conversation.owns(key):
                    forget_conversation.resume(self.service, key)
                    return
                recovering = key in self.pending
                gate, scope_id = gate_for(self.writer), key.split(":")[1]
                while not self.stop.is_set():
                    # Give queued Adds the Writer first. Otherwise take the page's one
                    # handoff after opening its checkpoint, so arrivals there go first too.
                    waiting = gate.adds(scope_id)
                    if waiting:
                        gate.yield_to_adds(scope_id, self.stop)
                        if self.stop.is_set():
                            return
                    with self.store.locked():
                        version, row = self._read(key)
                        work = self._open(key, row)
                    if not waiting:
                        gate.yield_to_adds(scope_id, self.stop)
                        if self.stop.is_set():
                            return
                    try:
                        with request_budget(RequestBudget(DEFAULT_REQUEST_TIMEOUT_SECONDS)):
                            if row.forgotten + work.kept == row.total:
                                with self.writer.reading_revisions():
                                    self._finish(key, version, row, work)
                                return
                            if recovering and work.intent is None:
                                recovering = False
                                self._restore_read_index(work)
                                continue
                            self._advance(key, version, row, work)
                    except (QuoteMemError, forget_hooks.Refusal) as exc:
                        if self.stop.is_set():
                            return
                        if (isinstance(exc, QuoteMemError) and exc.code == "budget_exceeded"
                                and work.size > _PAGE):
                            # A plan over its bounds wrote nothing. Its rows go in smaller pages.
                            with self.store.locked():
                                version, row = self._read(key)
                                self._save(key, version + 1, row, work.model_copy(
                                    update={"intent": None, "size": _PAGE}))
                            continue
                        if (isinstance(exc, QuoteMemError)
                                and exc.code in ("operation_conflict", *REFUSALS)
                                and not all(self._stand(self._page(row, work)))):
                            # Another request took or changed a memory of the page first.
                            with self.store.locked():
                                version, row = self._read(key)
                                self._save(key, version + 1, row, work.model_copy(
                                    update={"intent": None}))
                            continue
                        if isinstance(exc, QuoteMemError) and exc.code not in (
                                "operation_conflict", "intent_expired", "scope_denied",
                                *REFUSALS):
                            raise
                        with self.store.locked():
                            version, row = self._read(key)
                            self._save(key, version + 1, row, None)
                            self._hide(key, None)
                            scope = self.service._scope(work.plan.user_id)[0]
                            self.previews.close(
                                scope, self._records(scope, work, row.started), done=False)
                        return
        except ServiceUnavailable:
            return
        except Exception as error:  # noqa: BLE001 - `resume_left` tries it again
            service_log.fault(service_log.Place.FORGET, error)

    @staticmethod
    def _page(row: ForgetSeriesV1, work: _Work) -> list[ForgetStatementTargetV1]:
        """The targets of the next page. It takes its rows from one record of what was shown."""
        at = row.forgotten + work.kept
        return work.targets[at:min(at + work.size, (at // PAGE_ROWS + 1) * PAGE_ROWS)]

    def _stand(self, page: Sequence[ForgetStatementTargetV1]) -> list[bool]:
        """Which targets are still as they were shown."""
        return [item is not None and item["current_revision_id"] == target.expected_revision_id
                for target, item in zip(page, self.writer.get_rows(
                    "item", [target.memory_id for target in page]), strict=True)]

    def _pass(self, key: str, version: int, row: ForgetSeriesV1, work: _Work,
              page: Sequence[ForgetStatementTargetV1]) -> None:
        """Move past targets another request has forgotten or changed since they were shown."""
        changed = sum(item is not None for item in self.writer.get_rows(
            "item", [target.memory_id for target in page]))
        with self.store.locked():
            self._save(key, version + 1, row.model_copy(update={
                "forgotten": row.forgotten + len(page) - changed}),
                work.model_copy(update={"kept": work.kept + changed}))

    def _advance(self, key: str, version: int, row: ForgetSeriesV1, work: _Work) -> None:
        service = self.service
        plan = work.plan
        scope, grant = service._scope(plan.user_id)
        if _key(scope, plan.plan_binding) != key or row.principal != integrity_digest(
                grant.principal_id):
            raise QuoteMemError("scope_denied", "The statement grant changed")
        assert row.started is not None
        page = self._page(row, work)
        if work.intent is None and not all(stand := self._stand(page)):
            page = page[:next((at for at, still in enumerate(stand) if still != stand[0]), None)]
            if not stand[0]:
                self._pass(key, version, row, work, page)
                return
            work.size = len(page)
        first, *rest = page
        owner = service._owner
        service._purge_early(scope)
        began = time.monotonic()
        with (self.writer.reading_revisions(), service._hiding_queries(scope),
              forget_hooks.applying(), owner.refusing(work.intent),
              armed_run(self.writer, owner, scope, route="statement",
                        plan_ref=plan.plan_binding, clock=service._now)):
            if work.intent is None:
                # Every page has its own list: the rows it takes, out of those that were shown.
                prepared = owner.prepare(
                    scope, grant, session_id=plan.client_session_id, memory_id=first.memory_id,
                    expected_revision_id=first.expected_revision_id, enforces=row.started,
                    allowed=[], listed=[t.memory_id for t in page],
                    companions=[t.expected_revision_id for t in rest],
                    consent=self.previews.consent(
                        scope, work.requests[(row.forgotten + work.kept) // PAGE_ROWS],
                        [t.memory_id for t in page]))
                work.intent = prepared.intent_key
                version += 1
                with self.store.locked():
                    self._save(key, version, row, work)
            owner.forget(
                scope, grant, session_id=plan.client_session_id, memory_id=first.memory_id,
                expected_revision_id=first.expected_revision_id,
                expected_content_hash=first.expected_content_hash, intent=work.intent)
            left = bool(forget_hooks.applied_remains())
        work.intent = None
        work.size = _next_size(len(page), time.monotonic() - began)
        count = row.forgotten + len(page)
        updated = row.model_copy(update={
            "remains": row.remains or left,
            "forgotten": count, "rounds": row.rounds + 1})
        with self.store.locked():
            self._save(key, version + 1, updated, work)

    def _finish(self, key: str, version: int, row: ForgetSeriesV1, work: _Work) -> None:
        """Read after releasing our own barrier. A crash here repeats only the checks."""
        from quotemem.forget_kernel.engine import needle_key

        service = self.service
        plan = work.plan
        scope, grant = service._scope(plan.user_id)
        if _key(scope, plan.plan_binding) != key or row.principal != integrity_digest(
                grant.principal_id):
            raise QuoteMemError("scope_denied", "The statement grant changed")
        ids = tuple(t.memory_id for t in work.targets)
        self._hide(key, None)
        with self.store.locked():
            gone = not row.remains and all(
                item is None
                for item in self.writer.get_rows("item", ids))
            stored = self.store.read(needle_key(scope.scope_id, plan.plan_binding))
        statements = service._statement_forget()
        checked = gone and stored is not None and bool(forget_hooks.HOOKS.verdict_authority)
        leads = LeftOpen(tuple(statements._left_told(scope, [*work.spans, *plan.spans], ())),
                         None if checked else UNFINISHED).joined(
            statements._left_beside(scope, statements._planned(
                scope, plan.plan_binding, accepted_at=row.started)))
        if checked:
            verdict = forget_hooks.verdict(forget_hooks.VerdictInput(
                "statement_confirm", "statement", scope.scope_id, plan.plan_binding, ids,
                forget_hooks.facts_of(plan.plan_binding), store=WriterStore(
                    self.writer, service._now)), True)
            leads = leads.joined(verdict_places(self.writer, verdict))
        with self.store.locked():
            account = self.previews.settle_all(
                scope, self._records(scope, work, row.started), statements._candidate_rows,
                leads=leads)
            result = row.model_copy(update={"result": "verified"}) if account.complete else row
            self._save(key, version + 1, result, None)
