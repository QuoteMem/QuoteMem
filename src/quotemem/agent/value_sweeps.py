"""Forgets of kept values, carried out as persisted sweeps (``QUOTEMEM_PRIVACY_DATA``).

A forget that takes a memory holding a kept value (a confirmed forget, or a forget the user
asks for in chat) removes that value wherever the user said it before the forget. Each such
forget is one row of the registry's ``sweep`` table (``agent.secret_registry``), a state
machine every step of which is persisted, so a restart changes no outcome:

1. ``planned``: written before the forget runs, with what it may take: for a confirmed
   forget the values its targets hold; for a forget asked in chat the values each current
   memory of the user holds (``preread``, digests only), and where the user's forgets of
   sentences stood (the tombstone sequence and the marked sentences).
2. ``marked``: once the forget has run, the values it took (``V``: those that stand in
   the sentences it withheld or marked, or was asked for and left to a memory that stays,
   each sentence read in its whole message, those of the memories it ended or withdrew, and
   those a memory it reworded no longer holds; a memory it only hides from reads gives
   none, whether the words of a forget request hide it or a word the forget withholds in a
   sentence it quotes; a short value counts only where it stands with its label,
   ``value_port.KeptValues``)
   are closed over their registered aliases and marked in the registry. The marks are
   published to the store's commits (``value_port.MarkedValues``) under the Writer mutex, at
   the mark's time. From then on every commit of user text checks them
   (``core.forgotten_values``).
3. The sweeper thread (`ValueSweeper`) removes every memory and place of the user's Evidence
   that holds a value of ``V`` said before the mark (``AgentStore.sweep_values``), then looks
   again with the same rules. ``done`` with ``swept`` when nothing is left but what was said
   after the mark (``kept_said_after``) and the records scrub of the user's Adds has run and
   left no model record holding a long value of ``V`` said before the mark (until then the
   sweep waits, as long as it takes; a record the scrub keeps ends it ``incomplete``, not
   swept, at once); a short value counts as swept only
   when none of its characters remains, in any decoded view and inside other words too, in
   what was said before the mark outside its labeled places or in a current memory
   (``unlabeled_copies_possible``). A value of ``V`` the registry holds by its digest alone
   is found only as a whole token, so looking again cannot tell that none of it is left:
   its sweep ends ``incomplete``, not swept (``unresolved_values``), once the removal ran.
   A failure is tried again after a pause (2 seconds, doubling up to 60) at most
   `MAX_ATTEMPTS` times, then ``incomplete``.
4. A planned forget that did not take anything is ``abandoned`` (`abandon`: only a row
   still ``planned``; a row marked meanwhile stays marked). A confirmation answered without
   its sweep (a hook may answer it ``incomplete`` after it took its targets, or an error may
   stand in the place of its answer) is resolved as at a start (`settle`): marked when a
   target it read has ended, else abandoned.

A forget that was broken off may stand open, for its next request, the service or the next
start to finish (``AgentStore.forget_open``). Its row stays ``planned`` until then: one resolved
earlier would miss what the forget still takes (`_resolve`).

Every ``planned`` row whose forget is not running (an earlier run's, or one whose reading
failed; an in-chat forget's watch resolves its own row however long the forget runs) is
resolved from the store (which sentences did its forget withhold or mark, and
did it end, withdraw or reword what it read?) and every ``marked`` one runs again; each
step changes nothing when repeated.
Answers only read the rows: an Add's answer, or a confirmation's, waits at most
`SWEEP_WAIT_SECONDS` for its sweep and otherwise reports it ``pending``. Nothing here logs a
value; the rows hold digests and counts, and the statements of the memories a sweep took,
with every kept value hidden, sealed as the values are.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, cast

from quotemem.agent.cut_values import SHOWN_RUN, CutPiece, CutValues
from quotemem.agent.exact_values import ExactValues, closure
from quotemem.agent.secret_registry import (
    OPEN_STATES,
    SecretRegistry,
    SweepRow,
)
from quotemem.agent.secrets import (
    REDACTION,
    SecretMatcher,
    is_short,
    value_digest,
)
from quotemem.agent.value_port import KeptValues, MarkedValues, Place, ScopeMarks
from quotemem.core import identity, service_log
from quotemem.core.clock import now_ms as _now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.service.forget_hooks import HOOKS, VerdictInput, verdict

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore
    from quotemem.agent.secret_registry import KeptSecrets

SWEEP_WAIT_SECONDS: Final = 60.0
"""How long an answer waits for its sweep before it reports it pending."""
FIRST_PAUSE_SECONDS: Final = 2.0
MAX_PAUSE_SECONDS: Final = 60.0
MAX_ATTEMPTS: Final = 6
SCRUB_PAUSE_SECONDS: Final = 1.0
"""How often a sweep looks whether the records scrub of its user's Adds has run."""
STALE_WATCH_SECONDS: Final = 1800.0
"""A confirmed forget's sweep planned this long ago and never resolved is resolved by the
sweeper. An in-chat forget's sweep is resolved by its own watch, however long the forget
runs (`ValueSweeps.chat_watch`)."""
FALLBACK_STATEMENT: Final = "A kept secret."
"""The statement of a sweep's tombstone: it names no value and no fact."""
WINDOW_BASE: Final = 131
WINDOW_MODULUS: Final = 65521
"""The rolling hash of a forgotten value's window (`window_fingerprint`), as the plugins
compute it: a 16-bit prefilter before the keyed digest."""


def window_fingerprint(value: str) -> int:
    """The rolling-hash fingerprint of a value's code points (composed)."""
    found = 0
    for character in unicodedata.normalize("NFC", value):
        found = (found * WINDOW_BASE + ord(character)) % WINDOW_MODULUS
    return found


def client_digests(salt: bytes, values: Iterable[str]) -> list[str]:
    """``forgotten_value_digests``: each value's digest under a client's salt."""
    return sorted({value_digest(salt, value) for value in values})


def client_windows(salt: bytes, values: Iterable[str]) -> dict[str, object]:
    """``forgotten_value_windows`` (version 1): for each long value, its length in code
    points, its rolling-hash fingerprint and its keyed digest (composed); none for a short
    value, which the plugins mask only where its label stands."""
    windows: list[dict[str, object]] = []
    for value in sorted({unicodedata.normalize("NFC", value) for value in values}):
        if is_short(value):
            continue
        windows.append({"length": len(value), "fp": window_fingerprint(value),
                        "digest": hmac.new(salt, value.encode("utf-8", errors="surrogatepass"),
                                           hashlib.sha256).hexdigest()})
    return {"v": 1, "windows": windows}


@dataclass(frozen=True)
class SweepReport:
    """What an answer says of its sweeps (`ValueSweeps.report`)."""

    swept: bool
    pending: bool
    memories: int
    sentences: int
    kept_said_after: int
    also_forgotten: tuple[Mapping[str, str], ...]
    unlabeled: bool
    values: tuple[str, ...] = field(default=(), repr=False)
    """The values swept, in clear, for the client digests only (never logged)."""
    unresolved: int = 0
    """How many values the sweeps marked that the registry holds by their digest alone."""

    def document(self) -> dict[str, object]:
        found: dict[str, object] = {
            "swept": self.swept, "memories": self.memories, "sentences": self.sentences,
            "kept_said_after": self.kept_said_after}
        if self.pending:
            found["pending"] = True
        if self.unlabeled:
            found["unlabeled_copies_possible"] = True
        if self.unresolved:
            found["unresolved_values"] = self.unresolved
        if self.also_forgotten:
            found["also_forgotten"] = [dict(item) for item in self.also_forgotten]
        return found


def _failed(error: Exception) -> None:
    """A step of a sweep that is tried again: until then a forgotten value may still stand
    somewhere."""
    service_log.fault(service_log.Place.VALUE_SWEEP, error)


class ValueSweeps:
    """The sweeps of one service (see the module docstring).

    Args:
        secrets: The service's secrets setting and registry.
        store: The open store's operations.
        port: The marks the store's commits read.
    """

    def __init__(self, secrets: KeptSecrets, store: AgentStore, port: MarkedValues, *,
                 clock_ms: Callable[[], int] = _now_ms,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.secrets = secrets
        self.store = store
        self.port = port
        self.clock_ms = clock_ms
        self.sleep = sleep
        self.wake = threading.Event()
        self.started_ms = clock_ms()
        """Rows planned before this time were left by an earlier run (`resume`)."""
        self.resumed = False
        self._lock = threading.Lock()
        """Guards `_unplanned` and `_running` only. No call is made while it is held, so a
        thread that takes it (the event loop included) never waits for a sweep."""
        self._running: set[str] = set()
        """The users whose sweep step runs now (`run_due`)."""
        self._hidden: dict[str | None, tuple[int, int, SecretMatcher | None, int | None]] = {}
        self._watching: dict[str, float] = {}
        """The planned sweeps whose forget runs now, and since when (monotonic)."""
        self._unplanned: dict[tuple[str, str, str], float] = {}
        """The Adds whose in-chat forget did not run, its sweep unplanned (`chat_watch`)."""
        self._askers = service_log.Askers()
        """The request whose forget each sweep belongs to (`plan`)."""

    # Values ---------------------------------------------------------------------------
    def _registry(self) -> SecretRegistry | None:
        return self.secrets.registry()

    def finder(self, user_id: str) -> KeptValues | None:
        """The kept values of the user, as a forget's reading finds what it takes
        (`value_port.KeptValues`): every registered value, a short one with its labeled
        places, and every value a detector recognizes. None without a registry."""
        registry = self._registry()
        if registry is None:
            return None
        values = registry.user_values(user_id)
        shorts = {kept.digest: value for value, kept in values.values.items() if kept.short}
        places: dict[str, list[Place]] = {}
        for digest, session_id, request_id, ordinal, start, end in registry.occurrences(
                user_id, shorts):
            places.setdefault(shorts[digest], []).append(
                (session_id, request_id, ordinal, start, end))
        return KeptValues(ScopeMarks.build(
            user_id, dict.fromkeys(values.long_values(), 0),
            {value: (0, tuple(places.get(value, ()))) for value in shorts.values()}, {}))

    def _digests(self, registry: SecretRegistry, values: Iterable[str]) -> list[str]:
        return sorted({registry.key.digest(value) for value in values})

    def _closed(self, registry: SecretRegistry, user_id: str, values: Iterable[str],
                ) -> set[str]:
        known = registry.user_values(user_id)
        # An explicit alias identifies the same value. Substring overlap with another
        # registered value cannot extend the scope of the forget.
        return closure(values, (), known.groups, is_short)

    def scope_marks(self, user_id: str, *, digests: Iterable[str] | None = None,
                    mark_ms: int | None = None) -> ScopeMarks:
        """The user's marks (every mark of the last days, ``agent.secret_registry``), or
        those of ``digests`` alone, each at ``mark_ms`` when given."""
        registry = self._registry()
        if registry is None:
            return ScopeMarks(user_id)
        marked = registry.marks(user_id).get(user_id, {})
        wanted = None if digests is None else set(digests)
        values = registry.user_values(user_id)
        by_digest = {kept.digest: value for value, kept in values.values.items()}
        long: dict[str, int] = {}
        short: dict[str, int] = {}
        legacy: dict[str, int] = {}
        for digest in (marked if wanted is None else wanted):
            mark = mark_ms if mark_ms is not None else marked.get(digest)
            if mark is None:
                continue
            value = by_digest.get(digest)
            if value is None:
                legacy[digest] = mark
            elif values.values[value].short:
                short[value] = mark
            else:
                long[value] = mark
        places: dict[str, list[Place]] = {}
        names = {values.values[value].digest: value for value in short}
        for digest, session_id, request_id, ordinal, start, end in registry.occurrences(
                user_id, names):
            places.setdefault(names[digest], []).append(
                (session_id, request_id, ordinal, start, end))
        return ScopeMarks.build(user_id, long, {
            value: (mark, tuple(places.get(value, ()))) for value, mark in short.items()},
            legacy)

    def load(self) -> None:
        """Publish every user's marks to the store's commits (before the store serves)."""
        registry = self._registry()
        if registry is None:
            return
        self.port.key = registry.key
        self.port.load(self.scope_marks(user) for user in registry.marks())

    def listing(self, user_id: str, values: Iterable[str]) -> ScopeMarks:
        """The marks a forget of ``values`` would make, closed, as of now: what a prepare
        lists of the memories its confirmation would forget."""
        registry = self._registry()
        if registry is None:
            return ScopeMarks(user_id)
        closed = self._closed(registry, user_id, values)
        return self.scope_marks(user_id, digests=self._digests(registry, closed),
                                mark_ms=self.clock_ms() + 1)

    def forget_user(self, user_id: str) -> None:
        """Drop a deleted user's marks from the store's commits."""
        self.port.publish(ScopeMarks(user_id))
        self._hidden.clear()

    # Planning -------------------------------------------------------------------------
    def plan(self, user_id: str, source: str, add_ids: Mapping[str, str],
             values: Iterable[str], preread: Mapping[str, Any] | None = None) -> str | None:
        """Write a ``planned`` sweep before a forget runs; its id (None without values)."""
        registry = self._registry()
        wanted = set(values)
        if registry is None or not (wanted or preread):
            return None
        if source == "route":
            preread = {"memories": dict(preread or {}),
                       "sentences": self.store.sentences_read(user_id)}
        sweep_id = uuid.uuid4().hex
        self._askers.of(sweep_id, service_log.asking())
        self._watching[sweep_id] = time.monotonic()
        registry.sweep_put(SweepRow(
            sweep_id=sweep_id, user_id=user_id, source="chat" if source == "chat" else "route",
            add_ids=dict(add_ids), digests=tuple(self._digests(registry, wanted)), mark_ms=None,
            state="planned", attempts=0, next_ms=0, counts=None,
            preread=None if preread is None else dict(preread), created_ms=self.clock_ms()))
        return sweep_id

    def _row(self, sweep_id: str) -> SweepRow | None:
        registry = self._registry()
        if registry is None:
            return None
        found = [row for row in registry.sweeps() if row.sweep_id == sweep_id]
        return found[0] if found else None

    def abandon(self, sweep_id: str) -> None:
        """Abandon a planned sweep whose forget took nothing; a sweep marked meanwhile stays
        marked (`SecretRegistry.sweep_abandon`)."""
        self._watching.pop(sweep_id, None)
        registry = self._registry()
        if registry is not None:
            registry.sweep_abandon(sweep_id)

    def settle(self, sweep_id: str) -> None:
        """A confirmed forget's planned sweep once its request ended, whatever it answered: a
        hook may answer the forget ``incomplete`` after it took its targets, and an error may
        stand between its work and its answer. Resolved as at a start (`_resolve`)."""
        self._watching.pop(sweep_id, None)
        try:
            row = self._row(sweep_id)
            if row is not None:
                self._resolve(row)
        except Exception as error:  # noqa: BLE001 - the sweeper resolves it again
            # The row stays planned; the forget is answered as it was.
            _failed(error)

    def _resolve(self, row: SweepRow, find: KeptValues | None = None) -> bool:
        """Mark a planned sweep with what its forget took, or abandon it when it took nothing.
        A forget that stands open may still take more: its sweep stays planned, which hides
        what went so far, and the sweeper comes back to it (`resume`). Whether it is resolved."""
        if row.state != "planned":
            return True
        if self.store.forget_open(row.user_id, row.add_ids.get("plan", "")):
            return False
        if row.source == "chat":
            self._resolve_chat(row.sweep_id, find)
        else:
            self.mark_committed(row.sweep_id)
        return True

    def mark_committed(self, sweep_id: str) -> bool:
        """Publish only the committed subset of a proposed route sweep, including on replay."""
        registry, row = self._registry(), self._row(sweep_id)
        if registry is None or row is None or row.state != "planned":
            return row is not None and row.state not in {"planned", "abandoned"}
        return self.mark(sweep_id, self._lost_values(registry, row))

    def mark(self, sweep_id: str, taken: Iterable[str] | None = None) -> bool:
        """Publish an explicit set of values under the Writer mutex. None confirms every
        named digest directly. A forget route must first project its actual losses through
        `mark_committed`; a chat supplies its own measured losses."""
        self._watching.pop(sweep_id, None)
        registry, row = self._registry(), self._row(sweep_id)
        if registry is None or row is None or row.state != "planned":
            return row is not None and row.state not in {"planned", "abandoned"}
        values = registry.user_values(row.user_id)
        by_digest = {kept.digest: value for value, kept in values.values.items()}
        start = set(taken) if taken is not None else {
            by_digest[digest] for digest in row.digests if digest in by_digest}
        legacy = [] if taken is not None else [
            digest for digest in row.digests if digest not in by_digest]
        if not start and not legacy:
            registry.sweep_abandon(row.sweep_id)
            return False
        closed = self._closed(registry, row.user_id, start)
        digests = sorted({*self._digests(registry, closed), *legacy})
        stamped: list[int] = []

        def publish() -> None:
            # Under the Writer mutex: every commit that began before has ended, and every
            # later one reads this mark (``core.forgotten_values``).
            # Delayed settlement or restart cannot move the cutoff past a later Add.
            mark_ms = row.created_ms
            stamped.append(mark_ms)
            registry.mark(row.user_id, digests, mark_ms=mark_ms)
            registry.sweep_put(_with(row, state="marked", digests=tuple(digests),
                                     mark_ms=mark_ms, next_ms=mark_ms, attempts=0))
            self.port.key = registry.key
            self.port.publish(self.scope_marks(row.user_id))

        self.store.writer_turn(publish)
        self.wake.set()
        return True

    # Chat ------------------------------------------------------------------------------
    @contextmanager
    def chat_watch(self, user_id: str, session_id: str, request_id: str) -> Iterator[bool]:
        """Around one in-chat forget run of a user with kept values: before it, the kept
        values each current memory of the user says itself and where the user's forgets of
        sentences stand (a ``planned`` sweep, which hides those values from every answer);
        after it, ended or not, what it took is marked (`_resolve`). Yields whether the
        forget may run: False when that reading or plan fails, so no answer can see the
        forget commit before its values are hidden; the forget does not run then, and its
        Add answers the request ``not_done`` (`unplanned`). Never logs a value."""
        sweep_id: str | None = None
        find = None
        try:
            find = self.finder(user_id)
            registry = self._registry()
            if find is not None and registry is not None:
                held = self.store.held_values(user_id, find)
                if held or registry.user_values(user_id).values:
                    preread = {"memories": {
                        memory: [revision, self._digests(registry, values)]
                        for memory, (revision, values) in held.items()},
                        "withdrawn": sorted(self.store.withdrawn_memories(user_id)),
                        "sentences": self.store.sentences_read(user_id)}
                    sweep_id = self.plan(user_id, "chat", {
                        "session_id": session_id, "request_id": request_id}, [], preread)
        except Exception as error:  # noqa: BLE001 - the forget does not run
            service_log.fault(service_log.Place.PRIVATE_VALUES_READ, error)
            with self._lock:
                self._unplanned[(user_id, session_id, request_id)] = time.monotonic()
            yield False
            return
        try:
            yield True
        finally:
            if sweep_id is not None and find is not None:
                try:
                    row = self._row(sweep_id)
                    if row is not None:
                        self._resolve(row, find)
                except Exception as error:  # noqa: BLE001 - the sweeper resolves it again
                    _failed(error)
                finally:
                    self._watching.pop(sweep_id, None)
                    self.wake.set()

    def unplanned(self, user_id: str, session_id: str, request_id: str) -> bool:
        """Whether the in-chat forget of this Add did not run because its sweep could not
        be planned (`chat_watch`); read once. Entries older than `STALE_WATCH_SECONDS` go."""
        now = time.monotonic()
        with self._lock:
            for key, since in list(self._unplanned.items()):
                if now - since > STALE_WATCH_SECONDS:
                    del self._unplanned[key]
            return self._unplanned.pop((user_id, session_id, request_id), None) is not None

    def _resolve_chat(self, sweep_id: str, find: KeptValues | None = None) -> None:
        """Mark what a chat sweep's forget took: the values that stand in the sentences it
        withheld, marked or left to a memory that stays (`AgentStore.sentence_values`, since
        the reading before it), the values that the memories it read say themselves and that
        are ended now or that it withdrew (a summary, which the forget keeps out of every read
        instead of ending it), and those a memory it read, now another version, no longer
        says. What else stands in the quotes of such a memory is no part of what it tells: the
        forget takes it only where it withholds it. A memory it only hides from reads gives no
        value: the words of a forget request, this one's or an earlier one's
        (``forget_shadow:{s}``, the requests' own words), and a word the forget withholds in a
        sentence the memory quotes (a forgotten name), name what the request asked to forget,
        not the values that memory says."""
        registry, row = self._registry(), self._row(sweep_id)
        if registry is None or row is None or row.state != "planned" or row.preread is None:
            return
        self.mark(sweep_id, self._lost_values(registry, row, find))

    def _lost_values(self, registry: SecretRegistry, row: SweepRow,
                     find: KeptValues | None = None) -> set[str]:
        """Only what a forget took, or was asked for and left to a memory that stays, can seed a
        sweep, also after interruption or partial success."""
        if row.preread is None:
            return set()
        find = find or self.finder(row.user_id)
        values = registry.user_values(row.user_id)
        by_digest = {kept.digest: value for value, kept in values.values.items()}
        memories = cast(dict[str, list[Any]], row.preread.get("memories", {}))
        read = {memory: (str(entry[0]), [str(digest) for digest in entry[1]])
                for memory, entry in memories.items()}
        before = {str(memory) for memory in cast(list[object], row.preread.get("withdrawn", []))}
        withdrawn = (self.store.withdrawn_memories(row.user_id) - before
                     if row.source == "chat" else set[str]())
        heads = self.store.memory_heads(row.user_id, sorted(read))
        sentences = row.preread.get("sentences")
        if (find is not None and row.source == "chat" and "session_id" in row.add_ids
                and "request_id" in row.add_ids):
            chat = (row.add_ids["session_id"], row.add_ids["request_id"])
            find = KeptValues(find.every, chat)
        taken: set[str] = (
            self.store.sentence_values(row.user_id, cast(dict[str, Any], sentences), find)
            if isinstance(sentences, dict) and find is not None else set())
        for memory, (revision, digests) in read.items():
            head = heads.get(memory)
            held = {by_digest[digest] for digest in digests if digest in by_digest}
            if memory in withdrawn or memory in heads and head is None:
                taken |= held
            elif head is not None and head != revision and find is not None:
                taken |= held - self.store.memory_values(row.user_id, head, find)
        if row.source == "route":
            return {value for value in taken if registry.key.digest(value) in row.digests}
        return taken

    # Running ---------------------------------------------------------------------------
    def _open(self) -> list[SweepRow]:
        registry = self._registry()
        return [] if registry is None else registry.sweeps(states=OPEN_STATES)

    def busy(self) -> bool:
        """Count planned steps too. The worker can wake between the check and the stop."""
        if self._open():
            return True
        with self._lock:
            return bool(self._running)

    def due(self) -> list[SweepRow]:
        now = self.clock_ms()
        return [row for row in self._open() if row.next_ms <= now]

    def resume(self) -> bool:
        """Resolve every planned sweep whose forget does not run now (an earlier run's, or
        one whose reading failed), from the store (which sentences did its forget withhold
        or mark, and did it end, withdraw or reword what it read?); one it marks wakes the
        sweeper (`mark`). True once none is left; the sweeper calls it on every pass (the
        store may not serve yet)."""
        registry = self._registry()
        if registry is None:
            return True
        left = False
        now = time.monotonic()
        for row in registry.sweeps(states={"planned"}):
            since = self._watching.get(row.sweep_id)
            if since is not None and (row.source == "chat" or now - since < STALE_WATCH_SECONDS):
                continue  # Its forget runs now; it resolves it.
            if row.next_ms > self.clock_ms():
                left = True
                continue
            with service_log.working(self._askers.of(row.sweep_id)):
                try:
                    left = not self._resolve(row) or left
                except Exception as error:  # noqa: BLE001 - tried again after a pause
                    _failed(error)
                    pause = min(FIRST_PAUSE_SECONDS * 2 ** row.attempts, MAX_PAUSE_SECONDS)
                    registry.sweep_put(_with(row, attempts=row.attempts + 1,
                                             next_ms=self.clock_ms() + int(pause * 1000)))
                    left = True
        self.resumed = not left
        return self.resumed

    def run(self, row: SweepRow) -> SweepRow:
        """One step of a marked sweep: remove, look again, and record the result."""
        registry = self._registry()
        if registry is None or row.state != "marked" or row.mark_ms is None:
            return row
        marks = self.scope_marks(row.user_id, digests=row.digests, mark_ms=row.mark_ms)
        scrubbing = bool((row.counts or {}).get("records_pending"))
        try:
            if scrubbing and self.store.records_pending(row.user_id):
                # Removed already: the records scrub of the user's Adds has not run yet.
                waited = _with(row, next_ms=self.clock_ms() + int(SCRUB_PAUSE_SECONDS * 1000))
                registry.sweep_put(waited)
                return waited
            result = self.store.sweep_values(row.user_id, marks, registry.key,
                                             FALLBACK_STATEMENT, remove=not scrubbing)
        except Exception as error:  # noqa: BLE001 - tried again after a pause
            _failed(error)
            attempts = row.attempts + 1
            if attempts >= MAX_ATTEMPTS:
                done = _with(row, state="incomplete", attempts=attempts, counts={
                    **(row.counts or {}), "swept": False, "reason": "failed"})
            else:
                pause = min(FIRST_PAUSE_SECONDS * 2 ** (attempts - 1), MAX_PAUSE_SECONDS)
                done = _with(row, attempts=attempts,
                             next_ms=self.clock_ms() + int(pause * 1000))
            registry.sweep_put(done)
            return done
        hidden = registry.matcher(row.user_id, forgotten=True, pieces=True)
        listed = list((row.counts or {}).get("also_forgotten", []))
        known = {str(item.get("memory_id")) for item in listed}
        for memory_id, statement in result.forgotten:
            if memory_id not in known:
                listed.append({"memory_id": memory_id, "via": "value",
                               "statement": _hidden(statement, marks, hidden)})
        unresolved = len(marks.digests)
        counts: dict[str, Any] = {
            "memories": int((row.counts or {}).get("memories", 0)) + len(result.forgotten),
            "sentences": int((row.counts or {}).get("sentences", 0)) + result.sentences,
            "kept_said_after": result.kept_said_after, "also_forgotten": listed,
            "swept": result.left == 0 and result.unlabeled == 0 and not result.scrubbing
            and result.records == 0 and not unresolved}
        if result.unlabeled:
            counts["unlabeled_copies_possible"] = True
        if unresolved:
            counts["unresolved_values"] = unresolved
        if result.left == 0 and result.scrubbing:
            # Nothing else is left: the sweep waits for the records scrub, however long, and
            # then looks again (`SCRUB_PAUSE_SECONDS`).
            counts["records_pending"] = True
            waited = _with(row, counts=counts,
                           next_ms=self.clock_ms() + int(SCRUB_PAUSE_SECONDS * 1000))
            registry.sweep_put(waited)
            return waited
        if result.left == 0 and result.records:
            # The records scrub has run and kept them (a record a pending candidate still
            # needs): looking again changes nothing, so the sweep ends incomplete at once.
            counts.update(swept=False, records_left=result.records)
            counts.pop("records_pending", None)
            done = _with(row, state="incomplete", counts=counts)
            registry.sweep_put(done)
            return done
        if result.left == 0 and unresolved:
            # A value held by its digest alone is found only as a whole token: looking
            # again cannot tell that none of it is left, so the sweep ends incomplete.
            counts.pop("records_pending", None)
            done = _with(row, state="incomplete", counts=counts)
            registry.sweep_put(done)
            return done
        if result.left:
            attempts = row.attempts + 1
            if attempts < MAX_ATTEMPTS:
                pause = min(FIRST_PAUSE_SECONDS * 2 ** (attempts - 1), MAX_PAUSE_SECONDS)
                done = _with(row, attempts=attempts, counts=counts,
                             next_ms=self.clock_ms() + int(pause * 1000))
                registry.sweep_put(done)
                return done
            done = _with(row, state="incomplete", attempts=attempts, counts=counts)
        else:
            done = _with(row, state="incomplete" if result.unlabeled else "done",
                         counts=counts)
        registry.sweep_put(done)
        return done

    def run_due(self, stopped: threading.Event | None = None) -> int:
        """Run every due sweep once; how many ran.

        A step runs with no lock held: it calls models, takes Writer turns and waits for
        other Adds. Its user is claimed for the step instead, so two steps never run over
        one user's values at once; a pass that finds the user claimed leaves the row due."""
        ran = 0
        if stopped is not None and stopped.is_set():
            return ran
        for row in self.due():
            if stopped is not None and stopped.is_set():
                break
            with self._lock:
                claimed = row.user_id not in self._running
                if claimed:
                    self._running.add(row.user_id)
            if not claimed:
                continue
            try:
                current = self._row(row.sweep_id)
                if current is None or current.state not in OPEN_STATES:
                    continue
                if current.state == "planned":
                    continue
                with service_log.working(self._askers.of(row.sweep_id)):
                    self.run(current)
            finally:
                with self._lock:
                    self._running.discard(row.user_id)
            ran += 1
        return ran

    # Answers ---------------------------------------------------------------------------
    def rows_for(self, user_id: str, add_ids: Mapping[str, str]) -> list[SweepRow]:
        registry = self._registry()
        return [] if registry is None else registry.sweeps(user_id=user_id, add_ids=add_ids)

    async def report(self, user_id: str, add_ids: Mapping[str, str], *,
                     wait_seconds: float | None = None) -> SweepReport | None:
        """What an answer says of the sweeps of one Add or confirmation, after waiting at
        most ``wait_seconds`` (`SWEEP_WAIT_SECONDS`) for them to leave ``planned`` and
        ``marked``; None when it has none that marked anything. Never runs a sweep."""
        deadline = time.monotonic() + (SWEEP_WAIT_SECONDS if wait_seconds is None
                                       else wait_seconds)
        while True:
            rows = await asyncio.to_thread(self.rows_for, user_id, add_ids)
            if not any(row.state in OPEN_STATES for row in rows) or (
                    time.monotonic() >= deadline):
                break
            await asyncio.sleep(0.2)
        # The registry and the verdict hooks read files under their own locks: off the loop.
        return await asyncio.to_thread(self._reported, user_id, rows)

    def _reported(self, user_id: str, rows: Sequence[SweepRow]) -> SweepReport | None:
        marked = [row for row in rows if row.state in {"marked", "done", "incomplete"}]
        if not marked:
            return None
        registry = self._registry()
        values: set[str] = set()
        if registry is not None:
            known = registry.user_values(user_id)
            by_digest = {kept.digest: value for value, kept in known.values.items()}
            values = {by_digest[digest] for row in marked for digest in row.digests
                      if digest in by_digest}
        also: list[Mapping[str, str]] = []
        seen: set[str] = set()
        for row in marked:
            for item in (row.counts or {}).get("also_forgotten", []):
                memory = str(item.get("memory_id"))
                if memory not in seen:
                    seen.add(memory)
                    also.append({key: str(value) for key, value in item.items()})
        counts = [row.counts or {} for row in marked]
        swept = all(row.state == "done" and bool((row.counts or {}).get("swept"))
                    for row in marked)
        if swept and (HOOKS.verdict_veto or HOOKS.verdict_authority):
            # The verdict hooks judge the answer's swept (``service/forget_hooks.py``).
            swept = verdict(VerdictInput(
                "agent_sweeps", "in_chat" if all(row.source == "chat" for row in marked)
                else None, identity.scope_id("user", user_id), None, tuple(sorted(seen))),
                True).clear
        return SweepReport(
            swept=swept,
            pending=any(row.state in OPEN_STATES for row in marked),
            memories=sum(int(count.get("memories", 0)) for count in counts),
            sentences=sum(int(count.get("sentences", 0)) for count in counts),
            kept_said_after=sum(int(count.get("kept_said_after", 0)) for count in counts),
            also_forgotten=tuple(also),
            unlabeled=any(bool(count.get("unlabeled_copies_possible")) for count in counts),
            values=tuple(sorted(values)),
            unresolved=sum(int(count.get("unresolved_values", 0)) for count in counts))

    def hidden_values(self, user_id: str | None) -> SecretMatcher | None:
        """A matcher of every value whose sweep has not finished, and of every long value a
        forget marked in the last days, that reads hide while the switch is on (None
        without any; ``user_id`` None: of every user). Between the forget's commit and its
        mark a read already hides actual losses (`_lost_values`). A
        short value is hidden only while its sweep runs: ordinary words hold it too. Cached
        until the registry changes, or the store opens, commits or stops during a planned
        sweep, at most a minute."""
        registry = self._registry()
        if registry is None:
            return None
        now = self.clock_ms()
        cached = self._hidden.get(user_id)
        if (cached is not None and cached[0] == registry.generation
                and now - cached[1] < 60_000
                and (cached[3] is None or cached[3] == self._commits())):
            return cached[2]
        generation = registry.generation
        # Before the mark, the store may commit a change without advancing the registry.
        planned = registry.sweeps(states={"planned"}, user_id=user_id)
        seq = self._commits() if planned else None
        found = self._hidden_matcher(registry, user_id)
        self._hidden[user_id] = (generation, now, found, seq)
        return found

    def _commits(self) -> int:
        """The store's count of commits; -1 while it serves no read (it opens or stops)."""
        try:
            return self.store.change_seq()
        except QuoteMemError as error:
            if error.code != "service_unhealthy":
                raise
            return -1

    def _maybe_lost(self, registry: SecretRegistry, row: SweepRow) -> set[str]:
        """`_lost_values`; every value of the user while the store serves no read and cannot
        say what the forget took. No answer holds stored text then."""
        try:
            return self._lost_values(registry, row)
        except QuoteMemError as error:
            if error.code != "service_unhealthy":
                raise
            return set(registry.user_values(row.user_id).values)

    def _hidden_matcher(self, registry: SecretRegistry, user_id: str | None,
                        ) -> SecretMatcher | None:
        marks = registry.marks(user_id)
        open_rows = registry.sweeps(states=OPEN_STATES, user_id=user_id)
        planned: dict[str, set[str]] = {}
        for row in open_rows:
            if row.state == "planned":
                lost = self._maybe_lost(registry, row)
                planned.setdefault(row.user_id, set()).update(self._digests(registry, lost))
        if not marks and not planned:
            return None
        running = {(row.user_id, digest) for row in open_rows if row.state != "planned"
                   for digest in row.digests} | {
            (user, digest) for user, found in planned.items() for digest in found}
        exact: list[str] = []
        digests: dict[str, bool] = {}
        pieces: list[CutPiece] = []
        for user in sorted({*marks, *planned}):
            known = registry.user_values(user)
            exact.extend(known.long_pieces({*marks.get(user, {}), *planned.get(user, ())}))
            pieces.extend(known.short_pieces({digest for of, digest in running if of == user}))
            by_digest = {kept.digest: (value, kept) for value, kept in known.values.items()}
            for digest in sorted({*marks.get(user, {}), *planned.get(user, ())}):
                if digest in by_digest:
                    value, kept = by_digest[digest]
                    if not kept.short:
                        exact.append(value)
                    elif (user, digest) in running:
                        digests[digest] = True
                else:
                    digests[digest] = True
        if not exact and not digests:
            return None
        return SecretMatcher(registry.key, digests, ExactValues.of(exact) or None, detect=False,
                             pieces=(*pieces, CutValues(tuple(exact), SHOWN_RUN)))


def _hidden(text: str, marks: ScopeMarks, matcher: SecretMatcher) -> str:
    """``text`` with every kept value hidden: the marked ones and every one ``matcher``
    finds."""
    spans = [(start, end) for start, end, _ in marks.exact.hits(text)]
    spans += [(start, end) for _, start, end in matcher.spans(text)]
    if not spans:
        return text
    pieces: list[str] = []
    cursor = 0
    for start, end in sorted(_merged(spans)):
        pieces.extend((text[cursor:start], REDACTION))
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def _merged(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _with(row: SweepRow, **changes: Any) -> SweepRow:
    fields = {name: getattr(row, name) for name in SweepRow.__dataclass_fields__}
    fields.update(changes)
    return SweepRow(**fields)


class ValueSweeper(threading.Thread):
    """Runs the due sweeps of one service until ``stopped`` is set: at once at its start and
    when a sweep is marked, else every second for those waiting their pause."""

    def __init__(self, sweeps: ValueSweeps, stopped: threading.Event) -> None:
        super().__init__(name="quotemem-value-sweeps", daemon=True)
        self.sweeps = sweeps
        self.stopped = stopped

    def run(self) -> None:
        self.sweeps.wake.set()  # What an earlier run left marked waits for nothing.
        while not self.stopped.is_set():
            try:
                self.sweeps.resume()
            except Exception as error:  # noqa: BLE001 - tried again on the next pass
                _failed(error)
            self.sweeps.wake.wait(1.0)
            self.sweeps.wake.clear()
            if self.stopped.is_set():
                return
            try:
                self.sweeps.run_due(self.stopped)
                if self.stopped.is_set():
                    return
                registry = self.sweeps.secrets.registry()
                if registry is not None:
                    registry.expire()
            except Exception as error:  # noqa: BLE001 - the next pass retries
                _failed(error)

