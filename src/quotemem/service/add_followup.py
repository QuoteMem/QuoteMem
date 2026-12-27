"""Complete acknowledged (``Prefer: respond-async``) Adds in the background.

A plugin sends an Add with ``Prefer: respond-async``, gets 202 once its source is saved,
and reads the result by resending the exact same request. Its owner completes in the
scheduler without the client, but what follows completion before an Add may answer 200
ran only inside a request: the in-chat forget of the Add's requests and, in the ``agent``
mode, the check of every Add against the scope's forgotten facts
(``service/chat_forget.py``). Each resend that found the Add complete ran that work again,
model calls included, inside its own request. A resend therefore took as long as a forget
(tens of seconds to minutes), and a plugin whose resend times out sooner never got its
200: every resend started the work over (a hang an end-to-end test found).

`AddFollowups` runs that completion once per Add, in a background thread that acts as a
waiting client: the first acknowledgement starts it (`FollowedDispatch.completed`), and
it calls the ordinary synchronous Add (``BenchService.add``), which waits for the owner,
reads the stored result and carries out the forget work, all under the Add's own budget
and the service lifetime. Until it ends an exact resend answers 202 at once. Afterwards a
resend reads the stored result (the follow-up is recorded as done, so the forget work is
not repeated) and answers 200, or answers the failure the background run ended with,
once and as raised; the resend after that starts a new background run. A refusal the
background run waits out (a forget or a deletion of the user erasing, a pending finalize or a
reception that changed meanwhile, `TRANSIENT`) is waited out, a little longer each time, and
never told: a resend that finds a run that ended so starts it again and answers 202. A run
started again keeps its place in its session's order. Nothing is extracted or stored twice:
the background run is the same request identity, which the core completes once.

A run's budget is one request timeout, but an owner queued behind long work can take
longer. When only that budget ran out, the run waits again under a fresh one, up to
``WAIT_ROUNDS`` budgets, so a slow owner is never told as a failure: the resends keep
answering 202 (``RequestBudget``'s expiry is ``delivery_busy``).
While the provider does not answer (``RecoveryInProgress``: the Add's owner is paused, its
messages have no vectors yet, or its forget work gets no answer), the run waits as long as
that takes and spends none of those budgets, so the Add's forget work follows its memories
even when nobody resends it.
An exact resend without ``Prefer: respond-async`` while a run is under way waits for that
run (`AddFollowups.wait`) instead of completing the Add a second time beside it, and answers
such a pause at once. A resend with it is told of the provider (``provider_unavailable``) only
while the Add has no place in the order yet.

While ``hold`` says so (the agent service's daily spend cap is reached) a run still
starts: reading a stored result spends nothing, and a model call its forget work would
make is refused locally by the provider route. A run that fails meanwhile is not told
(the Add keeps answering 202); the first resend after the reset starts it again. So an
Add whose forget work needs no model call (one finished before a restart, or a run
forgotten past ``MAX_REMEMBERED``) still answers its stored result under the cap.

What a background run has done lives in this process only. The next start of the service
completes every Add that was saved and not ordered, and every one whose forget work was not done
(``store.owed_adds``), read before anybody can forget (`AddFollowups.start_all`), so that no Add
needs a resend, also when a forget overtakes it. A removal of kept privacy data has the forget
work done that nobody is doing (`AddFollowups.goes_on`). An exact resend of an Add that was complete
finds it without a record, starts a new background run and answers 202; that run reads the
settled forget work.

A forget that overtakes a saved Add before ordering retires its raw input and leaves
the service a sealed request. The Writer refuses the Add's original Run for good
(``erase_fenced``). In the agent service the forget is often the service's own: the
in-chat forget work of the user's previous Add, which runs in the background while the
plugin sends the next batch. The core's answer, 422
``operation_conflict``, tells a client to send the content again
under a new request id, but a plugin never re-sends a batch the service acknowledged, so
the batch was dropped. The background run therefore does that itself: it completes the
same messages under a derived request id (``core/readmission.py``), admitted after the
forget, at most ``MAX_READMISSIONS`` times, and the original request answers that result;
every read of the original id (its result, add-items, Why, its in-chat forget report)
finds the result under the derived one. The re-admitted messages are an Add after the
forget like any other: the ``agent`` mode checks them against the scope's forgotten facts.
A resend whose own attempt meets the refusal (no run known) starts the same run
(`FollowedDispatch.step`).

Three rules keep a re-admission from doing more than the dropped Add would have:

- A deletion of the user is never undone. ``delete_user`` withdraws consent before it
  forgets, and the core then refuses an Add received before it ``consent_fenced``, which
  is not re-admitted; while a deletion runs, nothing is re-admitted
  (`FollowupStore.deleting`). An Add belongs to the life of the user it was sent in
  (`FollowupStore.erasures`): once they are erased, no run of it asks the core again, so what
  waited for its turn to be re-admitted never reaches the life after.
- The session keeps its order. While the background run of an earlier Add is overtaken, or
  the user's erase epoch moved since it started (a forget committed; the run may yet be
  refused), an Add of the same session first acknowledged after it is not received: it
  answers 429 ``delivery_busy`` and its resend tries again (`AddFollowups.held_back`). The
  same holds while such a run ended with a failure that is not final and its Add is not
  stored. Two overtaken Adds of one session are re-admitted in the order of their first
  acknowledgement: a re-admission also waits for an earlier Add of its session whose run
  ended so, until that Add is stored. An Add of an earlier life of the user is never stored,
  so nothing waits for it.
- An Add whose re-admissions ran out, or that a deletion or consent change refused, is
  refused for good: every resend answers that refusal without a new run, and
  ``/agent/status`` stops counting it in flight (`AddFollowups.refused`).

``readmissions`` counts, for ``/agent/status``, the Adds a re-admission stored (a replay of
a result stored before is not counted again) and those refused once re-admissions ran out.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import itertools
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from typing import Final, Literal, Protocol

import anyio

from quotemem.api.bench import AcceptingAddDispatch
from quotemem.core import service_log
from quotemem.core.add_outcome import AddOutcomeV1
from quotemem.core.errors import ProviderAway, QuoteMemError, RecoveryInProgress
from quotemem.core.identity import canonical_json, scope_id
from quotemem.core.readmission import MAX_READMISSIONS, readmitted_request_id
from quotemem.core.request_budget import RequestBudget, current_budget, request_budget
from quotemem.ingestion.boundary import SAVED_ADD, AddRequestV1
from quotemem.ingestion.service import admitted_consent
from quotemem.providers.egress_guard import texts_of

MAX_RUNNING: Final = 64
"""Background runs that work at once, each in a thread of its own; the others wait for one of
these, the Add acknowledged first before the rest (`AddFollowups._launch`)."""
MAX_REMEMBERED: Final = 4096
"""Finished runs remembered, oldest forgotten first; a forgotten one is simply run again."""
WAIT_ROUNDS: Final = 12
"""Budgets one run spends waiting before its expiry is told (two hours at the default)."""
WAIT_POLL_SECONDS: Final = 0.25
"""How often a synchronous resend waiting for a run checks its own budget."""
OVERTAKEN: Final = "erase_fenced"
"""The Writer's refusal of an Add Run admitted before a forget of its user committed."""
FINAL_REFUSALS: Final = frozenset({OVERTAKEN, "consent_fenced"})
"""Refusals of an Add's request id that no later run of it can change."""
TRANSIENT: Final = frozenset({
    "erasure_in_progress", "finalize_pending", "index_rebuilding", "reception_stale"})
"""Failures a background run waits out instead of ending with them: refusals made before any
model call, which the same request passes once a forget or a deletion of the user, a pending
finalize or a reception that changed meanwhile is over."""
TRANSIENT_WAIT_SECONDS: Final = 0.25
"""The first wait after a `TRANSIENT` failure; it doubles per failure in a row."""
TRANSIENT_WAIT_MAX_SECONDS: Final = 2.0
"""The longest wait after a `TRANSIENT` failure."""
RECOVERY_WAIT_MAX_SECONDS: Final = 5.0
"""The longest wait before a run looks again whether its paused owner went on."""
AWAY_WAIT_MAX_SECONDS: Final = 60.0
"""The longest wait before a run asks a provider again that did not answer it."""

__all__ = ["MAX_READMISSIONS", "AddFollowups", "FollowedDispatch", "FollowupStore"]

type FollowupKey = tuple[str, str, str, str]
"""``(scope_id, session_id, request_id, body digest)``: one exact request. Another body
under the same identity is no resend of it; the core answers that conflict itself."""


_IN_RUN: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "quotemem_add_followup_run", default=False)
"""True inside a background run's own thread (`AddFollowups._run`)."""


def followup_key(request: AddRequestV1) -> FollowupKey:
    """The identity of one Add's background completion."""
    digest = hashlib.sha256(canonical_json(request.model_dump(mode="json")).encode()).hexdigest()
    return scope_id("user", request.user_id), request.session_id, request.request_id, digest


def readmitted_request(request: AddRequestV1, admission: int) -> AddRequestV1:
    """The same Add under the request id of its ``admission``-th re-admission.

    The id is a function of the original id alone, so a restart re-admits under the same
    id and the core replays a result it already stored instead of extracting it again.
    """
    return AddRequestV1.model_validate({
        **request.model_dump(mode="json"), "privacy_data": request.privacy_data,
        "request_id": readmitted_request_id(request.request_id, admission),
    }, context=SAVED_ADD)


def _readmissions(request_id: str) -> tuple[str, ...]:
    """The request ids of every re-admission of an Add."""
    return tuple(readmitted_request_id(request_id, admission)
                 for admission in range(1, MAX_READMISSIONS + 1))


type AddCoordinate = tuple[str, str, str]
"""``(user_id, session_id, request_id)``: an Add as ``/agent/status`` counts it."""


class FollowupStore(Protocol):
    """What the background runs read of the store (``agent/admin.AgentStore``)."""

    def deleting(self, user_id: str) -> bool:
        """Whether the user is being deleted."""
        ...

    def on_erasure_end(
        self, user_id: str, wake: Callable[[], None],
    ) -> AbstractContextManager[bool]:
        """Subscribe to the end of this user's erasure turns and report whether any remain."""
        ...

    def completed_adds(self, requests: Iterable[AddCoordinate]) -> frozenset[AddCoordinate]:
        """Which of ``requests`` have a stored result."""
        ...

    def erase_epoch(self, user_id: str) -> int | None:
        """The user's erase epoch (each committed forget advances it); None when unread."""
        ...

    def erasures(self, user_id: str) -> int:
        """How often the user was erased; ``QuoteMemError`` when unread."""
        ...


def _follow(asked: service_log.Request) -> None:
    """The request served now reads the background work that ``asked`` started."""
    if (asking := service_log.served()) is not None:
        asking.follows(asked)


@dataclass
class _Refusal:
    """An Add refused for good: every resend answers ``error`` without a new run."""

    coordinate: AddCoordinate
    error: QuoteMemError
    asked: service_log.Request


@dataclass
class _Run:
    state: Literal["running", "done", "failed"]
    budget: RequestBudget
    asked: service_log.Request
    """The request that started it: its lines in the log name it (``first`` is the one that
    first began the Add's background work)."""
    began: float = field(default_factory=time.monotonic)
    request: AddRequestV1 | None = None
    """The Add to complete, until a thread takes it."""
    user_id: str = ""
    seq: int = 0
    epoch: int | None = None
    """The user's erase epoch when the run started; None when unread."""
    life: int | None = None
    """How often the user had been erased when the run started; None when unread."""
    overtaken: bool = False
    """Whether a forget overtook the Add: from its first refusal until the run ends."""
    final: bool = False
    """Whether ``error`` refuses the Add for good (`_Refusal`)."""
    started: float = field(default_factory=time.monotonic)
    """When its thread took it (``time.monotonic``): it waits at most ``WAIT_ROUNDS`` budgets."""
    expired: bool = False
    """Whether it ended because its ``WAIT_ROUNDS`` budgets passed: that failure is told."""
    recovering: QuoteMemError | None = None
    """What its paused owner answers, while the run waits for that owner to go on."""
    outcome: AddOutcomeV1 | None = None
    error: QuoteMemError | None = None
    ended: threading.Event = field(default_factory=threading.Event)

    def of_life(self, life: int | None) -> bool:
        """Whether its Add may be of this life of its user; an unread life rules none out."""
        return life is None or self.life in (None, life)


class AddFollowups:
    """The background completions of acknowledged Adds in one service process.

    Args:
        complete: The synchronous Add (``BenchService.add``): it waits for the owner and
            carries out what follows completion, under the caller's request budget.
        seconds: The budget of one wait of a background run (``WAIT_ROUNDS`` at most).
    """

    on_end: Callable[[], None] | None = None
    """Wake a reader of the running count after a completion, outside the lock."""
    hold: Callable[[], bool] | None = None
    """True while a failed run is not told (the agent service's spend cap;
    ``agent/serve.py``)."""
    store: FollowupStore | None = None
    """The store's deletion state, stored results and erase epochs (``agent/serve.py``);
    without it a run re-admits while its user is deleted and only an overtaken run holds
    its session's later Adds."""

    def __init__(self, complete: Callable[[AddRequestV1], AddOutcomeV1], seconds: float) -> None:
        self._complete = complete
        self._seconds = seconds
        self._runs: OrderedDict[FollowupKey, _Run] = OrderedDict()
        self._order: OrderedDict[FollowupKey, int] = OrderedDict()
        """Each Add's place in its session, given when its first run started."""
        self._owed: OrderedDict[FollowupKey, _Run] = OrderedDict()
        """Runs that ended with a failure that is not final, told or not told (under the
        spend cap), until a resend starts the Add again: their Adds keep their place."""
        self._refused: OrderedDict[FollowupKey, _Refusal] = OrderedDict()
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._seq = itertools.count(1)
        self._stopped = False
        self._threads: set[threading.Thread] = set()
        self._readmitted = 0
        self._unstored = 0

    def running(self) -> int:
        """Background runs not yet ended, those that wait for a thread too: the Adds this
        process is still completing."""
        with self._lock:
            return sum(run.state == "running" for run in self._runs.values())

    def readmissions(self) -> dict[str, int]:
        """Adds a forget overtook since this process started: ``readmitted`` (stored by a
        re-admission; a replay of a stored result is not counted) and ``unstored``
        (re-admissions ran out; the Add is refused for good)."""
        with self._lock:
            return {"readmitted": self._readmitted, "unstored": self._unstored}

    def refused(self) -> list[AddCoordinate]:
        """The Adds refused for good (the most recent ``MAX_REMEMBERED``): none of them is
        still in flight."""
        with self._lock:
            return [refusal.coordinate for refusal in self._refused.values()]

    def held_back(self, request: AddRequestV1) -> bool:
        """Whether this Add must wait before it is received: an earlier Add of its session
        runs in the background and is overtaken, or a forget committed since it started
        (it may yet be refused). Receiving this Add first would order it before that
        Add's re-admission. Earlier is what was first acknowledged before this Add, in this
        life of the user: two Adds never wait for each other."""
        key = followup_key(request)
        with self._lock:
            place = self._order.get(key)

            def before(other: FollowupKey, run: _Run) -> bool:
                return other[:2] == key[:2] and other[2] != key[2] and (
                    place is None or run.seq < place)

            now = time.monotonic()
            found = [(other, run) for other, run in self._runs.items()
                     if run.state == "running" and before(other, run)]
            found += [(other, run) for other, run in self._ended() if before(other, run)
                      and now < run.started + self._seconds * WAIT_ROUNDS]
        # A run that ended with a failure that is not final still comes first until its Add
        # is stored (a resend starts it again in its place), within its own waiting time.
        life = self.life(request.user_id) if found else None
        earlier = [run for other, run in found if run.of_life(life) and (
            run.state == "running" or not self._stored_key(other, run))]
        if not earlier:
            return False
        if any(run.overtaken for run in earlier):
            return True
        started = {run.epoch for run in earlier if run.epoch is not None}
        store = self.store
        if not started or store is None:
            return False
        current = store.erase_epoch(request.user_id)
        return current is not None and any(epoch != current for epoch in started)

    def outcome(self, request: AddRequestV1) -> AddOutcomeV1 | None:
        """The result a finished background run of this Add stored; None otherwise."""
        with self._lock:
            run = self._runs.get(followup_key(request))
            return None if run is None or run.state != "done" else run.outcome

    def reads(self, request: AddRequestV1) -> bool:
        """Whether an Add received now only reads this Add's background run: a resend of
        it while the run runs or after it ended, never the run itself (`ReadingDispatch`)."""
        return not self.working() and self.known(request)

    @staticmethod
    def working() -> bool:
        """Whether this thread is a background run: its Add was received before."""
        return _IN_RUN.get()

    def runs(self, request: AddRequestV1) -> bool:
        """Whether a background run of this Add works on it now: a run that waits for its paused
        owner has that pause to answer (`wait`)."""
        with self._lock:
            run = self._runs.get(followup_key(request))
            return run is not None and not run.ended.is_set() and run.recovering is None

    def known(self, request: AddRequestV1) -> bool:
        """Whether a background run of this Add runs or finished (a failure not yet told),
        or the Add is refused for good."""
        key = followup_key(request)
        with self._lock:
            return key in self._runs or key in self._refused

    def refusal(self, request: AddRequestV1) -> QuoteMemError | None:
        """The refusal of an Add refused for good; None otherwise."""
        with self._lock:
            refusal = self._refused.get(followup_key(request))
        if refusal is None:
            return None
        _follow(refusal.asked)
        return refusal.error

    def wait(self, request: AddRequestV1, budget: RequestBudget) -> AddOutcomeV1 | None:
        """The result of this Add's background run, once it ends; None when none is known.

        A synchronous resend (no ``Prefer: respond-async``) reads it here rather than
        completing the Add, and its forget work, a second time beside the run.

        Raises:
            QuoteMemError: The failure the run ended with, once; the pause of its owner, each
                time while the run waits for it; ``delivery_busy`` when the
                caller's own budget runs out first.
        """
        key = followup_key(request)
        with self._lock:
            run = self._runs.get(key)
            refusal = self._refused.get(key)
        if refusal is not None:
            _follow(refusal.asked)
            raise refusal.error
        if run is None:
            return None
        _follow(run.asked)
        while True:
            while not run.ended.wait(min(WAIT_POLL_SECONDS, max(budget.remaining(), 0.001))):
                if (paused := run.recovering) is not None:
                    raise paused
                budget.check()
            with self._lock:
                if run.state == "done":
                    return run.outcome
                if self._runs.get(key) is run and not run.final:
                    self._retire(key, run)
            assert run.error is not None
            if run.final or run.expired or run.error.code not in TRANSIENT or not self.start(
                    request):
                raise run.error
            # A failure the run waits out is never told: the resend waits for a new run.
            with self._lock:
                replaced = self._runs.get(key)
            if replaced is None:
                raise run.error
            run = replaced

    def finished(self, request: AddRequestV1) -> bool:
        """Whether this Add may answer its result now; starts a background run when none.

        Returns:
            True when a background run finished it; False while one runs or was just
            started (or none could start).

        Raises:
            QuoteMemError: The failure the last background run ended with, once; the next
                call starts a new run. The refusal of an Add refused for good, and the provider
                that gives a waiting Add no vectors, each time.
        """
        key = followup_key(request)
        with self._lock:
            refusal = self._refused.get(key)
            if refusal is not None:
                _follow(refusal.asked)
                raise refusal.error
            run = self._runs.get(key)
            if run is not None:
                if run.state == "done":
                    _follow(run.asked)
                    self._runs.move_to_end(key)
                    return True
                if run.state == "running":
                    _follow(run.asked)
                    if (paused := run.recovering) is not None and (
                            paused.code == "provider_unavailable"):
                        raise paused
                    return False
                self._retire(key, run)
                assert run.error is not None
                if run.final or run.expired or self._stopped or run.error.code not in TRANSIENT:
                    _follow(run.asked)
                    raise run.error
                # A failure the run waits out is never told: it starts again (202).
        self.start(request)
        return False

    def start(self, request: AddRequestV1, *, life: int | None = None) -> bool:
        """Start a background run of this Add unless one is known.

        A paused synchronous forget supplies the consent epoch of its saved Add.
        A run beyond ``MAX_RUNNING`` waits for a thread, and its resends read it meanwhile as
        any other. An Add without a run is received again by every resend: with 120 Adds of
        one user waiting, those receptions took more time than storing the Adds.

        Returns:
            Whether a run of it is known now: False only once the service stops.
        """
        key = followup_key(request)
        with self._lock:
            if key in self._runs or key in self._refused:
                return True
        store = self.store
        epoch = None if store is None else store.erase_epoch(request.user_id)
        if life is None:
            life = self.life(request.user_id)
        with self._lock:
            if key in self._runs or key in self._refused:
                return True
            if self._stopped:
                return False
            seq = self._order.get(key)
            if seq is None:
                seq = self._order[key] = next(self._seq)
                while len(self._order) > MAX_REMEMBERED:
                    self._order.popitem(last=False)
            asking = service_log.served()
            asked = service_log.Request(background=True) if asking is None else (
                service_log.Request(asking.id, background=True))
            if (earlier := self._owed.pop(key, None)) is not None:
                asked.follows(earlier.asked)
            self._runs[key] = _Run(
                "running", RequestBudget(self._seconds), asked, request=request,
                user_id=request.user_id, seq=seq, epoch=epoch, life=life)
            self._forget_oldest()
        self._launch()
        return True

    def goes_on(self, request: AddRequestV1) -> bool:
        """Have the forget work of a saved Add done (``store.owed_adds``) that a client left or a
        failed run gave up: an Add without a run gets one, as at a start of the service, and one
        whose run failed a new one, `AWAY_WAIT_MAX_SECONDS` after that run began.

        Returns:
            Whether anybody does it. Nobody does once a run of the Add is done, or the Add is
            refused for good.
        """
        key = followup_key(request)
        with self._lock:
            if any(run.state == "running" and run.overtaken and other[:2] == key[:2]
                   and key[2] in _readmissions(other[2]) for other, run in self._runs.items()):
                return True  # At work under the id of its re-admission.
            last = self._runs.get(key) or self._owed.get(key)
            if key in self._refused or last is not None and last.state == "done":
                return False
            if last is not None and last.state == "failed":
                if time.monotonic() < last.started + AWAY_WAIT_MAX_SECONDS:
                    return True
                if key in self._runs:
                    self._retire(key, last)
        self.start(request)
        return True

    def start_all(self, requests: Iterable[AddRequestV1]) -> None:
        """Start the background runs of the Adds that an earlier process did not finish
        (`start`)."""
        for request in requests:
            self.start(request)

    def _launch(self) -> None:
        """Give each run that waits for a thread its own, while ``MAX_RUNNING`` allows."""
        started: list[threading.Thread] = []
        with self._lock:
            waiting = sorted(((run.seq, key, run) for key, run in self._runs.items()
                              if run.request is not None), key=lambda each: each[0])
            for _, key, run in waiting[:max(0, MAX_RUNNING - len(self._threads))]:
                request, run.request = run.request, None
                assert request is not None
                run.budget, run.started = RequestBudget(self._seconds), time.monotonic()
                thread = threading.Thread(
                    target=contextvars.Context().run, args=(self._run, key, request, run),
                    name="quotemem-add-followup", daemon=True,
                )
                self._threads.add(thread)
                started.append(thread)
        for thread in started:
            thread.start()

    def _held(self) -> bool:
        hold = self.hold
        return hold is not None and hold()

    def _renewed(self, run: _Run, budget: RequestBudget, round_no: int) -> bool:
        """Whether the run waits again: only its own budget ran out, the service still
        runs and rounds are left; the fresh budget replaces it (``stop`` cancels that)."""
        with self._lock:
            if self._stopped or not budget.cancelled or round_no + 1 >= WAIT_ROUNDS:
                return False
            run.budget = RequestBudget(self._seconds)
            return True

    def _completed(self, key: FollowupKey, request: AddRequestV1, run: _Run) -> AddOutcomeV1:
        """Complete the Add, again under its re-admission when a forget overtook it.

        Raises:
            QuoteMemError: The completion's failure; a refusal for good marks the run final.
        """
        admitted = request
        for admission in range(MAX_READMISSIONS + 1):
            try:
                if admission == 0:
                    return self._waited(admitted, run)
                stored = self._stored(admitted)
                outcome = self._waited(admitted, run)
                if not stored:
                    with self._lock:
                        self._readmitted += 1
                return outcome
            except QuoteMemError as error:
                if error.code not in FINAL_REFUSALS:
                    raise
                exhausted = error.code == OVERTAKEN and admission == MAX_READMISSIONS
                if error.code == OVERTAKEN and not exhausted:
                    with self._lock:
                        run.overtaken = True
                    self._wait_turn(key, run)
                # A deletion of the user drops what it found, this Add's input included.
                if error.code != OVERTAKEN or exhausted or self._deleting(request):
                    with self._lock:
                        run.final = True
                        self._unstored += exhausted
                    raise
                service_log.fault(service_log.Place.ADD_OVERTAKEN, error,
                                  restarts=admission + 1)
                admitted = readmitted_request(request, admission + 1)
        raise AssertionError("unreachable: the last admission returns or raises")

    def _deleting(self, request: AddRequestV1) -> bool:
        store = self.store
        return store is not None and store.deleting(request.user_id)

    def life(self, user_id: str) -> int | None:
        """How often the user was erased; None when unread. Read outside the lock."""
        store = self.store
        try:
            return None if store is None else store.erasures(user_id)
        except QuoteMemError:
            return None

    def _stored(self, request: AddRequestV1) -> bool:
        """Whether a result of this exact request id is stored already (a replay)."""
        store = self.store
        coordinate = (request.user_id, request.session_id, request.request_id)
        try:
            return store is not None and coordinate in store.completed_adds((coordinate,))
        except QuoteMemError:
            return False

    def _stored_key(self, key: FollowupKey, run: _Run) -> bool:
        """Whether a result of the Add ``key`` names is stored, under its own request id or a
        re-admission's; read outside the lock."""
        store = self.store
        if store is None:
            return False
        coordinates = [(run.user_id, key[1], request_id)
                       for request_id in (key[2], *_readmissions(key[2]))]
        try:
            return bool(store.completed_adds(coordinates))
        except QuoteMemError:
            return False

    def _wait_turn(self, key: FollowupKey, run: _Run) -> None:
        """Wait until the Adds of the same session acknowledged earlier are no longer before
        this one: their runs ended, and each that ended with a failure that is not final has
        its Add stored. So their re-admissions, and their runs started again by a resend,
        keep the session's order. Never longer than ``WAIT_ROUNDS`` budgets, nor once the
        service stops; the store is read outside the lock."""
        deadline = time.monotonic() + self._seconds * WAIT_ROUNDS
        while True:
            with self._changed:
                if self._stopped:
                    return
                earlier = [(other_key, other) for other_key, other in (
                    *((other_key, other) for other_key, other in self._runs.items()
                      if other.state == "running"), *self._ended())
                    if other.seq < run.seq and other_key[:2] == key[:2]]
            life = self.life(run.user_id) if earlier else None
            earlier = [(other_key, other) for other_key, other in earlier if other.of_life(life)]
            running = any(other.state == "running" for _, other in earlier)
            if not running and all(self._stored_key(other_key, other)
                                   for other_key, other in earlier):
                return
            with self._changed:
                left = deadline - time.monotonic()
                if self._stopped or left <= 0:
                    return
                self._changed.wait(min(left, WAIT_POLL_SECONDS))

    def _waited(self, request: AddRequestV1, run: _Run) -> AddOutcomeV1:
        """The synchronous Add, waited for as long as the run may wait.

        Raises:
            QuoteMemError: The Add's failure; ``consent_fenced`` once the user was erased since
                the run started, whatever id the Add has by then.
        """
        round_no = failures = pauses = 0
        while True:
            if not run.of_life(self.life(run.user_id)):
                raise QuoteMemError("consent_fenced", "The user was erased after this Add")
            budget = run.budget
            try:
                with (request_budget(budget),
                      admitted_consent(scope_id("user", run.user_id), run.life)):
                    if run.overtaken and self.store is not None:
                        # One turn can advance the erase epoch once per selected memory.
                        ready = threading.Event()
                        with self.store.on_erasure_end(run.user_id, ready.set) as busy:
                            if busy:
                                with budget.on_cancel(ready.set):
                                    ready.wait(budget.remaining())
                                budget.check()
                                continue
                    return self._complete(request)
            except RecoveryInProgress as paused:
                if not self._recovered(run, paused, pauses):
                    raise
                pauses += 1
            except QuoteMemError as error:
                if self._renewed(run, budget, round_no):
                    round_no += 1
                    service_log.work(service_log.Place.ADD_PAUSED, done=round_no,
                                     code=error.code, waits=True)
                    continue
                if error.code not in TRANSIENT:
                    raise
                if budget.cancelled or not self._waited_out(run, failures):
                    # Its budgets ran out (or the service stops): told once, as raised.
                    with self._lock:
                        run.expired = not self._stopped
                    raise
                failures += 1

    def _recovered(self, run: _Run, paused: RecoveryInProgress, pauses: int) -> bool:
        """Wait before looking again whether the run's paused owner went on, its provider
        answers or its forget passes; False once the service stops. The wait spends none of the
        run's budgets: what cannot go on by itself answers another failure."""
        away = isinstance(paused, ProviderAway)
        if away and not pauses:
            service_log.work(service_log.Place.ADD_PAUSED, code=paused.code, waits=True)
        began = time.monotonic()
        until = began + max(paused.pause, min(
            TRANSIENT_WAIT_SECONDS * 2 ** min(pauses, 16),
            AWAY_WAIT_MAX_SECONDS if away else RECOVERY_WAIT_MAX_SECONDS))
        with self._changed:
            run.recovering = paused
            while not self._stopped and (left := until - time.monotonic()) > 0:
                self._changed.wait(left)
            run.recovering = None
            if self._stopped:
                return False
            run.started += time.monotonic() - began
            run.budget = RequestBudget(self._seconds)
            return True

    def _waited_out(self, run: _Run, failures: int) -> bool:
        """Wait after a `TRANSIENT` failure (``TRANSIENT_WAIT_SECONDS``, doubled per failure
        in a row); False once the service stops or the run's ``WAIT_ROUNDS`` budgets passed."""
        pause = min(TRANSIENT_WAIT_SECONDS * 2 ** min(failures, 16), TRANSIENT_WAIT_MAX_SECONDS)
        with self._changed:
            left = run.started + self._seconds * WAIT_ROUNDS - time.monotonic()
            if self._stopped or left <= 0:
                return False
            self._changed.wait(min(pause, left))
            return not self._stopped

    def _run(self, key: FollowupKey, request: AddRequestV1, run: _Run) -> None:
        _IN_RUN.set(True)
        with service_log.serving(run.asked), texts_of(scope_id("user", request.user_id)):
            try:
                outcome = self._completed(key, request, run)
            except QuoteMemError as error:
                self._end(key, run, error=error)
            except Exception as error:  # every failure must end the run
                failed = QuoteMemError("service_unhealthy",
                                       "The background Add completion failed")
                failed.__cause__ = error
                self._end(key, run, error=failed)
            else:
                self._end(key, run, outcome=outcome)
            finally:
                with self._lock:
                    self._threads.discard(threading.current_thread())
                self._launch()

    def _end(self, key: FollowupKey, run: _Run, *, outcome: AddOutcomeV1 | None = None,
             error: QuoteMemError | None = None) -> None:
        held = error is not None and not run.final and self._held()
        with self._changed:
            run.state, run.outcome, run.error = (
                ("done", outcome, None) if error is None else ("failed", None, error))
            if self._runs.get(key) is run and error is not None and run.final:
                del self._runs[key]
                self._refused[key] = _Refusal((run.user_id, key[1], key[2]), error,
                                              run.asked)
                while len(self._refused) > MAX_REMEMBERED:
                    self._refused.popitem(last=False)
            elif self._runs.get(key) is run:
                if held:
                    # Under the spend cap the failure is the refused model calls: not told,
                    # the first resend after the reset runs it again.
                    self._retire(key, run)
                else:
                    self._runs.move_to_end(key)
                    self._forget_oldest()
            stopped = self._stopped
            self._changed.notify_all()
        service_log.add_done(
            error=error, outcome={} if outcome is None else outcome.model_dump(),
            ms=round((time.monotonic() - run.began) * 1000), waits=held or stopped)
        run.ended.set()
        if self.on_end is not None:
            self.on_end()

    def _ended(self) -> list[tuple[FollowupKey, _Run]]:
        """Under the lock: the runs that ended with a failure that is not final, kept or told,
        whose Add no resend started again."""
        return [*((key, run) for key, run in self._runs.items()
                  if run.state == "failed" and not run.final), *self._owed.items()]

    def _retire(self, key: FollowupKey, run: _Run) -> None:
        """Under the lock: forget a failed run that is not final; its Add keeps its place
        (`_owed`) until a resend starts it again."""
        del self._runs[key]
        self._owed[key] = run
        while len(self._owed) > MAX_REMEMBERED:
            self._owed.popitem(last=False)

    def _forget_oldest(self) -> None:
        excess = len(self._runs) - MAX_REMEMBERED
        if excess > 0:
            for key in [key for key, run in self._runs.items() if run.state != "running"][
                    :excess]:
                del self._runs[key]

    def stop(self) -> None:
        """Start no further run and cancel the budgets of those running (service drain).

        A cancelled run ends at its next budget check, one that waits for a thread at once;
        its Add stays saved, and a resend after the restart completes it.
        """
        with self._changed:
            self._stopped = True
            running = [(key, run) for key, run in self._runs.items() if run.state == "running"]
            waiting = [(key, run) for key, run in running if run.request is not None]
            for _, run in waiting:
                run.request = None
            self._changed.notify_all()
        for _, run in running:
            run.budget.cancel()
        for key, run in waiting:
            self._end(key, run, error=QuoteMemError("delivery_busy", "The service is stopping"))

    def join(self, timeout: float) -> bool:
        """Wait for the running threads (tests); True when none is left."""
        with self._lock:
            threads = list(self._threads)
        for thread in threads:
            thread.join(timeout)
        with self._lock:
            return not any(thread.is_alive() for thread in self._threads)


class ReadingDispatch:
    """The dispatch of a resend of an Add whose background run runs or ended.

    It reads that run (``completed``, then the synchronous Add's `AddFollowups.wait`) and
    holds no place in the scope's admission queue. A place reserved for the resend would be
    a placeholder that is never saved, ordered by the Add's original message time: before
    the run's own re-admission of the same messages, so the scope's queue waited behind it
    until the resend's budget ran out (about 600 s), and every Add of the user with it.
    """

    def __init__(self, followups: AddFollowups, request: AddRequestV1) -> None:
        self._followups, self._request = followups, request

    def step(self) -> bool:
        return True

    def completion_ready(self) -> bool:
        """Whether the run ended: the resend waits for it here, without a thread, and the
        synchronous Add then reads its end at once. Waiting in the synchronous Add held one
        of the server's few worker threads for the whole run: forty resends of overtaken
        Adds held them all, and the Add whose first step needed one, the queue's head,
        never took its place (stress adds_during_confirm, three cases at once)."""
        return not self._followups.runs(self._request)

    async def wait_for_change(self) -> None:
        await anyio.sleep(WAIT_POLL_SECONDS)

    def in_background(self) -> bool:
        return True

    @property
    def accepted(self) -> bool:
        return True

    def completed(self) -> bool:
        """Whether the background run finished (`AddFollowups.finished`)."""
        return self._followups.finished(self._request)


class FollowedDispatch:
    """An accepting Add dispatch whose result waits for its background completion.

    ``completed`` is True only once the Add's background run finished, so an exact resend
    answers 202 while it runs and the stored result afterwards; the HTTP Add then reads
    that result through the synchronous Add, which no longer repeats the forget work.
    """

    def __init__(self, inner: AcceptingAddDispatch, followups: AddFollowups,
                 request: AddRequestV1, *, leave: Callable[[], None] | None = None) -> None:
        self._inner, self._followups, self._request = inner, followups, request
        self._leave = leave
        """Gives up the attempt's place in the admission queue once a background run
        re-admits the Add."""
        self._waiting = False
        self._retried = False
        self._life: int | None = None

    def step(self) -> bool:
        """The inner step; an Add a forget overtook is completed by its background run.

        Raises:
            QuoteMemError: The inner step's failure; ``delivery_busy`` while an earlier Add of
                the session may yet be re-admitted (`AddFollowups.held_back`), or when an
                overtaken Add's background run cannot start because the service stops (the
                resend after the start starts it); the refusal of an Add refused for good.
        """
        followups = self._followups
        if not self._inner.accepted:
            # A deletion can finish before even the first step reaches the store.
            if self._life is None:
                self._life = followups.life(self._request.user_id)
            if followups.held_back(self._request):
                raise QuoteMemError("delivery_busy",
                                    "An earlier Add of this session awaits its re-admission; retry")
        try:
            with (nullcontext() if self._life is None else admitted_consent(
                    scope_id("user", self._request.user_id), self._life)):
                return self._inner.step()
        except QuoteMemError as error:
            if (error.code == "erasure_in_progress" and not self._retried and self._life is not None
                    and not self._inner.accepted and followups.store is not None
                    and not followups.store.deleting(self._request.user_id)):
                self._retried = True
                self._waiting = True
                return False
            if error.code != OVERTAKEN:
                raise
            refusal = followups.refusal(self._request)
            if refusal is not None:
                raise refusal from None
            if not followups.start(self._request):
                raise QuoteMemError("delivery_busy",
                                    "The Add awaits its re-admission; retry") from None
            self._left()
            return True

    def _left(self) -> None:
        """Give up the attempt's place: the run re-admits the Add, and this attempt only
        reads its result. The place of an attempt that shares its Add's reception with
        the overtaken one (a resend received meanwhile) is unsaved as well, and held the
        scope's queue in front of the run's own re-admission until its budget ran out."""
        leave, self._leave = self._leave, None
        if leave is not None:
            leave()

    def _reads(self) -> bool:
        if not self._followups.known(self._request):
            return False
        self._left()
        return True

    def completion_ready(self) -> bool:
        # A background run waits for the owner; the Add reads its result once it ended
        # (`ReadingDispatch.completion_ready`).
        if self._reads():
            return not self._followups.runs(self._request)
        return self._inner.completion_ready()

    def in_background(self) -> bool:
        """Whether a background run of this Add runs or ended, so a resend reads it,
        with or without ``Prefer: respond-async``, instead of ordering it again."""
        return self._reads()

    async def wait_for_change(self) -> None:
        """Give a refused first reception one bounded wait outside the HTTP worker."""
        store = self._followups.store
        if not self._waiting or store is None:
            await self._inner.wait_for_change()
            return
        self._waiting = False
        ready = asyncio.Event()
        loop = asyncio.get_running_loop()

        def wake() -> None:
            loop.call_soon_threadsafe(ready.set)

        with store.on_erasure_end(self._request.user_id, wake) as busy:
            if busy:
                budget = current_budget()
                with budget.on_cancel(wake) if budget else nullcontext():
                    left = TRANSIENT_WAIT_MAX_SECONDS
                    if budget is not None:
                        left = min(left, budget.remaining())
                    try:
                        await asyncio.wait_for(ready.wait(), left)
                    except TimeoutError:
                        raise QuoteMemError(
                            "erasure_in_progress", "A forget is still running") from None
                    if budget is not None:
                        budget.check()

    @property
    def accepted(self) -> bool:
        return self._inner.accepted

    def completed(self) -> bool:
        """Whether the Add's background run finished; starts one when none runs.

        Raises:
            QuoteMemError: The failure the Add's last background run ended with.
        """
        return self._followups.finished(self._request)

