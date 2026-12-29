"""The job that removes for good the privacy data a folder kept.

Privacy data at Off hides what was kept earlier; the values stay in the files. This job takes
them out. The person looks at what is there, confirms, and one thread does it while the service
goes on answering (`Remover`). A mark takes the place of each value. A pending forget
can delete memories. The job ends with a proof.

`PrivacyRemoval` holds the one state of it (`PrivacyRemoval.status`):

- ``idle``: nothing asked;
- ``looking``, then ``looked``: what is stored that Off hides. A look changes nothing. It holds
  for `LOOK_MS`, and only it can be confirmed;
- ``removing``: the job goes on, or waits for what is open (``waiting`` names it);
- ``stopped`` by the person, until he lets it go on or ends it: what is gone stays gone;
- ``failed``: tried again after a pause, and at the next start;
- ``incomplete``: the proof found a value it cannot reach, or a user is closed for repair;
- ``done``, with what it did.

The job is one sealed file in the data folder (`REMOVAL_FILE`), written before the first change
and gone after the proof. It keeps each user's values, digests of the old words and the
positions ruled out by a nearer answer to the same label. A retry needs those decisions
after the answers are gone. The file bars switching to Keep and rebuilding the folder
(``privacy.refuse_unfinished``).

For each user, one after another: his sweeps of forgotten values end, his photos are settled,
his rows change (``KeptRemoval.remove``), his photos and the names of his 3D models follow. A
user whose Add or forget does not end lets the others go first. Then once for the folder: every
record is read again, the write-ahead log is emptied, every byte of every file is searched, the
register gives up its values, the folder no longer counts as one that kept something, and the
cloud copy is made anew.

The search of the bytes cannot tell a value from the same characters where they are none: in a
longer word or in another user's words (``agent.kept_values``). So whatever it finds in the
store's file is looked up in the rows, and the file is written anew without what no row uses
(``AgentStore.rewritten``): SQLite may leave old bytes in the unused end of a page. The values
whose characters stay are counted for the person (``inside``).
"""

from __future__ import annotations

import json
import mmap
import sqlite3
import threading
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple

from quotemem.agent import kept_bytes
from quotemem.agent.chat_folder import Seal
from quotemem.agent.console.clients import CLIENTS_FILE
from quotemem.agent.history_import import IMPORTS_FILE
from quotemem.agent.kept_values import ValueFinder
from quotemem.agent.photos import PhotoError, SubjectPhotos
from quotemem.agent.place_models.vault import MODELS_FILE, ModelVault
from quotemem.agent.privacy import REMOVAL_FILE, Privacy
from quotemem.agent.secret_registry import OPEN_STATES, REGISTRY_FILE, SecretRegistry, store_key
from quotemem.agent.secrets import is_distinct
from quotemem.agent.settings import AgentBindingV1
from quotemem.agent.sources import SOURCES_FILE
from quotemem.agent.utterances import UTTERANCES_FILE
from quotemem.api.remove_kept import DOOR_SECONDS, KeptRemoval, Look, Stopped, Wait
from quotemem.cloud.sqlite_pages import outside_rows
from quotemem.core import service_log
from quotemem.core.bootstrap import WorkspaceConfiguration
from quotemem.core.clock import now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json, new_ulid, scope_id
from quotemem.core.platform_files import NotFlushed, read_private, replace_private
from quotemem.core.privacy_words import Group
from quotemem.core.service_turns import BACKGROUND_SECONDS, Turn
from quotemem.core.storage_faults import refused_for_now
from quotemem.store.hb_runtime import DECLARATIONS, shipped_module_files
from quotemem.store.registry import extract_text_leaves
from quotemem.store.value_removal import Leaving, UnitKind
from quotemem.store.value_rows import whole_mark

if TYPE_CHECKING:
    from quotemem.agent.admin import AgentStore

State = Literal["idle", "looking", "looked", "removing", "stopped", "failed", "incomplete",
                "done"]
Blocked = Literal["import", "rebuild"]
"""What must be finished first: chat files that wait for their import, or a rebuild."""

LOOK_MS: Final = 10 * 60_000
"""How long what a look counted can be confirmed."""
PAGE: Final = 50
"""How many memories `PrivacyRemoval.listed` shows at once."""
RETRY_SECONDS: Final = 30.0
"""The pause after an error; it doubles each time, up to `RETRY_MAX_SECONDS`."""
RETRY_MAX_SECONDS: Final = 3_600.0
FIRST_PATIENCE: Final = 5.0
"""How long one user's open work holds up the others on the first pass."""
PATIENCE: Final = BACKGROUND_SECONDS + DOOR_SECONDS + FIRST_PATIENCE
"""A later pass allows both the wait for a turn and the drain of admitted Adds."""
LOG_WAIT_SECONDS: Final = 90.0
"""How long to retry a checkpoint while a reader keeps the log open."""
AGAIN: Final = 3
"""How often a user's rows are done again when the proof finds a value in them."""
_LABEL: Final = b"quotemem kept removal v1"
_SHORT_DIGEST: Final = 16
"""The start of a digest that names a message in the ids a plugin makes."""


_RECEIPTS: Final = (CLIENTS_FILE, SOURCES_FILE, UTTERANCES_FILE, IMPORTS_FILE)
_KINDS: Final[tuple[UnitKind, ...]] = ("memory", "message", "fact", "forgotten")


def _units(look: Look) -> dict[str, int]:
    return {kind: look.count(kind) for kind in _KINDS}


class _Later(Exception):
    """The user's work is put off: he has something open, and other users can go on."""


class _Closed(Exception):
    """The user's memory is closed for repair."""


class _Left(Exception):
    """The proof found values it cannot take out, at these places."""

    def __init__(self, places: list[dict[str, str]]) -> None:
        super().__init__()
        self.places = places


@dataclass(slots=True)
class _Kept:
    """One user's part of the job: his values with their group, and the digests of his words
    that held one."""

    forms: dict[str, Group] = field(default_factory=dict[str, Group], repr=False)
    prints: set[str] = field(default_factory=set[str], repr=False)
    counts: dict[str, int] = field(default_factory=dict[str, int])
    """How many units of each kind held one when the person agreed."""
    unlabelled: set[tuple[str, int, int]] = field(
        default_factory=set[tuple[str, int, int]], repr=False)
    finder: ValueFinder | None = field(default=None, repr=False)
    """The last look's source positions, rebuilt on each run."""


@dataclass(slots=True)
class _Job:
    """The job as its file holds it."""

    id: str
    began_ms: int
    users: dict[str, _Kept]
    stopped: bool = False
    """The person stopped it: no start goes on with it."""

    def counts(self) -> dict[str, int]:
        """What the person agreed to: how many units of each kind."""
        found: Counter[str] = Counter()
        for kept in self.users.values():
            found.update(kept.counts)
        return dict(found)

    def written(self) -> bytes:
        return json.dumps({
            "v": 1, "id": self.id, "began_ms": self.began_ms, "stopped": self.stopped,
            "users": {user: {"forms": kept.forms, "prints": sorted(kept.prints),
                             "counts": kept.counts,
                             **({"unlabelled": sorted(kept.unlabelled)} if kept.unlabelled else {})}
                      for user, kept in self.users.items()}}).encode("utf-8")

    @classmethod
    def read(cls, data: bytes) -> _Job:
        found: dict[str, Any] = json.loads(data)
        return cls(found["id"], found["began_ms"], {
            user: _Kept(kept["forms"], set(kept["prints"]), kept["counts"],
                        {(part, low, high) for part, low, high in kept.get("unlabelled", ())})
            for user, kept in found["users"].items()}, found["stopped"])


@dataclass(slots=True)
class _Looked:
    """What a look found, with what it takes to begin the job from it."""

    id: str
    at_ms: int
    seq: int
    users: dict[str, tuple[ValueFinder, Look]] = field(repr=False)
    waits: dict[str, Wait]
    names: int
    """How many names of 3D models hold a value."""
    registered: int
    """How many values the register keeps."""
    named: frozenset[str]
    """The users and chats named by a value, also those of a user who has nothing to remove."""
    changed: bool = False
    """The counts are others than those the person had seen when he confirmed."""

    def counts(self) -> dict[str, int]:
        """How many units of each kind the job will change."""
        found: Counter[str] = Counter(dict.fromkeys(_KINDS, 0))
        for _, look in self.users.values():
            found.update(_units(look))
        return dict(found)

    def values(self) -> dict[str, int]:
        """How many different values, by group."""
        found: Counter[str] = Counter()
        for _, look in self.users.values():
            found.update(look.values)
        return dict(found)

    def same(self, other: _Looked) -> bool:
        """Whether the person has seen what ``other`` counted."""
        return (self.counts(), self.values(), self.names) == (
            other.counts(), other.values(), other.names) and (
            {user: look.count("memory") for user, (_, look) in self.users.items()}
            == {user: look.count("memory") for user, (_, look) in other.users.items()})

    def document(self) -> dict[str, object]:
        return {
            "id": self.id, "at_ms": self.at_ms, "until_ms": self.at_ms + LOOK_MS,
            "counts": self.counts(), "values": self.values(), "names": self.names,
            "registered": self.registered,
            "users": [{"user": user, "memories": look.count("memory"),
                       "messages": look.count("message")}
                      for user, (_, look) in self.users.items() if look],
            "named": sorted(self.named),
            "waits": [{"user": user, "why": why} for user, why in self.waits.items()],
            "changed": self.changed,
        }


class _Wanted(NamedTuple):
    """What no file may hold."""

    texts: dict[bytes, str]
    """Each form of a value or of a digest, with the value or digest it stands for."""
    starts: frozenset[str]
    """The starts of digests among them. A plugin's id of a message begins with one, and it
    stays (module docstring of ``api.remove_kept``)."""
    values: frozenset[str]
    """The values among them."""
    words: frozenset[bytes]
    """Forms that can also occur inside longer words or numbers."""
    identities: frozenset[str]
    """Values in client ids. Only the service's own receipts can account for these."""

    def in_entry(self, data: mmap.mmap, raw: bytes, at: int) -> bool:
        """Only live entries can explain fragments of longer words and numbers."""
        return raw not in self.words or kept_bytes.word_at(data, raw, at)


@dataclass(slots=True)
class _Search:
    """What the search of every byte found that is no value left behind."""

    read: int
    """How many files were read."""
    deleted: list[str] = field(default_factory=list[str])
    """The old log files that went."""
    inside: set[str] = field(default_factory=set[str], repr=False)
    """The values whose characters stay where Off shows them."""
    checked: set[str] = field(default_factory=set[str], repr=False)
    """Matches checked without a rewrite."""


class Parts(NamedTuple):
    """The files beside the store that the job changes, each None where the service has none."""

    photos: SubjectPhotos | None = None
    models: ModelVault | None = None


@dataclass
class _Going:
    """What one user's work tells the job, and hears from it (``remove_kept.Progress``)."""

    job: PrivacyRemoval
    user: str
    patience: float
    alone: bool
    why: Wait | None = None
    turn: Turn | None = None

    def stopping(self) -> bool:
        if self.turn is not None and self.turn.due(time.monotonic()):
            raise _Later
        return self.job.halted()

    def waiting(self, why: Wait | None) -> None:
        self.job.waits_for(self.user, why)
        self.why = None if why == "records" else why
        if self.why is None:
            self.turn = None
        elif not self.alone and self.turn is None:
            self.turn = Turn(self.patience)
            self.turn.defer(True, time.monotonic())
        if why == "quarantined":
            raise _Closed
        if why in ("attention", "answer") and not self.alone:
            raise _Later

    def done(self, kind: UnitKind, count: int) -> None:
        self.job.changed(self.user, kind, count)


class PrivacyRemoval:
    """The removal of one service's folder (module docstring). The methods a request calls only
    ask; `turn`, which one thread calls, does the work.

    Args:
        folder: The data folder.
        workspace: The store's directory, whose key seals the job.
        store: The open store.
        privacy: The rules of the switch, with the register.
        parts: The files beside the store.
        blocked: What must be finished before a removal begins.
        clock_ms: The time.
    """

    def __init__(self, folder: Path, workspace: Path, store: AgentStore, privacy: Privacy,
                 parts: Parts, *,
                 blocked: Callable[[], Blocked | None] = lambda: None,
                 clock_ms: Callable[[], int] = now_ms) -> None:
        self.folder, self.workspace, self.store = folder, workspace, store
        self.privacy, self.parts = privacy, parts
        self.blocked, self.clock_ms = blocked, clock_ms
        self.path = folder / REMOVAL_FILE
        self.wake = threading.Event()
        self.stopping: Callable[[], bool] = lambda: False
        """Whether the service stops: the work then ends after the step under way."""
        self._lock = threading.RLock()
        self._state: State = "removing" if self.path.exists() else "idle"
        self._wish: Literal["look", "again"] | None = None
        self._looked: _Looked | None = None
        self._job: _Job | None = None
        self._halt = False
        self._works = False
        self._waiting: dict[str, Wait] = {}
        self._rest: dict[str, Counter[str]] = {}
        """What each user's rows still hold, once they were looked at in this run."""
        self._looks: dict[str, tuple[ValueFinder, Look]] = {}
        """What the person agreed to, for each user whose part has not begun in this run."""
        self._closed: list[str] = []
        self._places: list[dict[str, str]] = []
        self._error: dict[str, str] | None = None
        self._tries, self._next = 0, 0.0
        self._result: dict[str, object] | None = None

    # What a request asks ----------------------------------------------------------------
    def status(self) -> dict[str, object]:
        """The state, with the look, the job or the result; never a value."""
        now = self.privacy.now()
        with self._lock:
            looked = self._valid()
            job = None if self._state not in ("removing", "stopped", "failed", "incomplete") \
                else {
                    "counts": {} if self._job is None else self._job.counts(),
                    "done": self._done(),
                    "waiting": [{"user": user, "why": why}
                                for user, why in self._waiting.items()],
                    "tries": self._tries, "places": list(self._places),
                    "not_done_for": list(self._closed)}
            return {"state": self._state, "off": now.removes_kept, "held": now.held,
                    "look": None if looked is None else looked.document(),
                    "job": job, "error": self._error, "result": self._result,
                    "blocked": self.blocked()}

    def look(self) -> dict[str, object]:
        """Count what is stored that Off hides. Nothing changes.

        Raises:
            QuoteMemError: ``removal_state`` while a removal is not finished.
        """
        with self._lock:
            self._no_job()
            if self._state != "looking":
                self._state, self._wish, self._halt = "looking", "look", False
                self._looked, self._error = None, None
                self.wake.set()
        return self.status()

    def listed(self, look: object, start: object) -> dict[str, object]:
        """The memories that will change, `PAGE` from ``start``, each as it will read.

        Raises:
            QuoteMemError: ``look_expired``.
        """
        if type(start) is not int or start < 0:
            raise QuoteMemError("invalid_request", "start is a whole number")
        with self._lock:
            looked = self._seen(look)
        every = [(user, unit.ids[0]) for user, (_, found) in looked.users.items()
                 for unit in found.units.get("memory", ())]
        page = every[start:start + PAGE]
        said: dict[str, str] = {}
        for user in dict.fromkeys(user for user, _ in page):
            finder = looked.users[user][0]
            wanted = [memory for owner, memory in page if owner == user]
            said |= self.store.proving(
                lambda removal, finder=finder, wanted=wanted: removal.shown(finder, wanted))
        return {"total": len(every), "start": start, "memories": [
            {"user": user, "memory_id": memory, "text": said[memory]}
            for user, memory in page if memory in said]}

    def confirm(self, look: object) -> dict[str, object]:
        """Begin the removal of what this look counted. When the store changed since, it is
        looked at again first; when the counts are others then, nothing begins and the person
        is asked again (``changed``).

        Raises:
            QuoteMemError: ``look_expired``, ``removal_blocked`` and ``removal_state``.
        """
        blocked = self.blocked()
        if blocked is not None:
            raise QuoteMemError("removal_blocked", _BLOCKED[blocked])
        seq = self.store.change_seq()
        with self._lock:
            self._no_job()
            looked = self._seen(look)
            if not self.privacy.now().removes_kept:
                raise QuoteMemError("removal_state", _ON)
            if looked.seq == seq:
                self._begin(looked)
            else:
                self._state, self._wish, self._halt = "looking", "again", False
            self.wake.set()
        return self.status()

    def stop(self) -> dict[str, object]:
        """Stop after the step under way: a look is given up, and a removal waits for the
        person, also over a restart."""
        with self._lock:
            self._halt = True
            if self.path.exists():
                job = self._opened()
                job.stopped = True
                self._save(job)
                if not self._works:
                    self._state = "stopped"
            self.wake.set()
        return self.status()

    def resume(self) -> dict[str, object]:
        """Go on with a removal that was stopped, failed or could not prove itself.

        Raises:
            QuoteMemError: ``removal_state`` without one, or while it still stops.
        """
        with self._lock:
            self._idle_job()
            job = self._opened()
            job.stopped = False
            self._save(job)
            self._state, self._halt = "removing", False
            self._tries, self._next, self._error = 0, 0.0, None
            self.wake.set()
        return self.status()

    def end(self) -> dict[str, object]:
        """End a removal that does not run. What is gone stays gone and the rest stays hidden;
        the switch is free again.

        Raises:
            QuoteMemError: ``removal_state`` without one, or while it still runs.
        """
        with self._lock:
            self._idle_job()
            self.path.unlink(missing_ok=True)
            self._forget_job()
            self._state = "idle"
        return self.status()

    def busy(self) -> bool:
        """Whether rows change now, or are about to: no cloud copy is begun meanwhile. A
        removal that waits for a person, or for something that does not end, holds none up;
        the cleaner's reading of the records is its own work."""
        with self._lock:
            return self._works and all(why == "records" for why in self._waiting.values())

    # The one state ----------------------------------------------------------------------
    def _no_job(self) -> None:
        if self._job is not None or self.path.exists():
            raise QuoteMemError("removal_state", "A removal is not finished")

    def _idle_job(self) -> None:
        if self._works:
            raise QuoteMemError("removal_state", _WORKS)
        if not self.path.exists():
            raise QuoteMemError("removal_state", _NONE)

    def _valid(self) -> _Looked | None:
        """The look while it holds; an old one goes, with the values it knows."""
        if self._looked is not None and self._state != "looking" and (
                self.clock_ms() > self._looked.at_ms + LOOK_MS):
            self._looked = None
            if self._state == "looked":
                self._state = "idle"
        return self._looked

    def _seen(self, look: object) -> _Looked:
        looked = self._valid()
        if looked is None or looked.id != look or self._state != "looked":
            raise QuoteMemError("look_expired", "Look again: these counts are no longer valid")
        return looked

    def _begin(self, looked: _Looked) -> None:
        """Write the job; from here on it goes on after a stop."""
        job = _Job(new_ulid(), self.clock_ms(), {
            user: _Kept(dict(finder.forms), set(look.prints), _units(look), set(finder.unlabelled))
            for user, (finder, look) in looked.users.items()})
        self._save(job)
        # The switch refuses Keep from here on; it was turned before if it says so now.
        if not self.privacy.now().removes_kept:
            self.path.unlink(missing_ok=True)
            raise QuoteMemError("removal_state", _ON)
        self._job, self._looked, self._result = job, None, None
        self._state, self._halt = "removing", False
        self._rest, self._looks = {}, dict(looked.users)
        self._tries, self._next, self._error = 0, 0.0, None

    def _forget_job(self) -> None:
        self._job, self._error, self._tries, self._next = None, None, 0, 0.0
        self._waiting, self._closed, self._places, self._rest, self._looks = {}, [], [], {}, {}

    def _seal(self) -> Seal:
        return Seal.under(store_key(self.workspace), _LABEL)

    def _save(self, job: _Job) -> None:
        try:
            replace_private(self.path, self._seal().close(job.written(), REMOVAL_FILE))
        except NotFlushed as error:
            service_log.fault(service_log.Place.PRIVACY_REMOVAL, error)

    def _opened(self) -> _Job:
        """The job, read from its file after a start."""
        if self._job is None:
            data = self._seal().open(read_private(self.path), REMOVAL_FILE)
            if data is None:
                raise QuoteMemError("schema_invalid", f"{REMOVAL_FILE} is damaged")
            self._job = _Job.read(data)
        return self._job

    def halted(self) -> bool:
        """Whether the work ends after the step under way."""
        return self._halt or self.stopping() or not self.store.open

    def waits_for(self, user: str, why: Wait | None) -> None:
        with self._lock:
            if why is None:
                self._waiting.pop(user, None)
            else:
                self._waiting[user] = why

    def changed(self, user: str, kind: UnitKind, count: int) -> None:
        with self._lock:
            self._rest[user][kind] = max(0, self._rest[user][kind] - count)

    def _done(self) -> dict[str, int]:
        """How many units of what the person agreed to are changed."""
        found: Counter[str] = Counter()
        for user, kept in ({} if self._job is None else self._job.users).items():
            rest = self._rest.get(user, kept.counts)
            found.update({kind: max(0, count - rest.get(kind, 0))
                          for kind, count in kept.counts.items()})
        return dict(found)

    # The work ---------------------------------------------------------------------------
    def turn(self) -> None:
        """Do what was asked for; else go on with a job that a stop or an error left."""
        if not self.store.open or self.stopping():
            return
        with self._lock:
            wish, self._wish = self._wish, None
            self._valid()
        if wish is not None:
            self._look(wish)
        with self._lock:
            goes = self._state in ("removing", "failed") and time.monotonic() >= self._next
            self._works = goes
        if goes:
            self._go()

    def _look(self, wish: Literal["look", "again"]) -> None:
        """Count, and after a confirmation go on when the counts are those it was given for."""
        try:
            found = self._read()
            if self._halt:
                raise Stopped
        except Stopped:
            with self._lock:
                self._state = "idle"
            return
        except Exception as error:  # noqa: BLE001 - said to the person, who looks again
            service_log.not_done(service_log.Place.PRIVACY_REMOVAL, error)
            with self._lock:
                self._state, self._error = "idle", _told(error)
            return
        with self._lock:
            before, self._looked = self._looked, found
            self._state = "looked"
            if wish == "again" and before is not None:
                if before.same(found):
                    try:
                        self._begin(found)
                    except (OSError, QuoteMemError) as error:
                        self._error = _told(error)
                else:
                    found.changed = True

    def _finder(self, user: str, forms: Mapping[str, Group] | None = None) -> ValueFinder:
        assert self.privacy.kept is not None
        return ValueFinder.of(self.privacy.kept, user, forms)

    def _read(self) -> _Looked:
        registry = None if self.privacy.kept is None else self.privacy.kept.registry()
        registered = Counter[str]() if registry is None else registry.kept_counts()
        names = {} if self.parts.models is None else self.parts.models.names()
        seq = self.store.change_seq()
        users: dict[str, tuple[ValueFinder, Look]] = {}
        waits: dict[str, Wait] = {}
        stay = set[str]()
        found = 0
        for user in sorted({*self.store.users(), *registered, *names}):
            finder = self._finder(user)

            def step(removal: KeptRemoval, scope: Any, finder: ValueFinder = finder,
                     ) -> tuple[Look, Wait | None]:
                return removal.look(scope, finder, self.halted), removal.waits(scope)

            look, why = self.store.removing(user, step)
            named = sum(bool(finder.find(name)) for name in names.get(user, ()))
            found += named
            look = _named_too(look, finder, user)
            stay.update(look.named)
            if look or named or registered[user]:
                users[user] = finder, look
                if why is not None:
                    waits[user] = why
        return _Looked(new_ulid(), self.clock_ms(), seq, users, waits, found,
                       registered.total(), frozenset(stay))

    def _go(self) -> None:
        """Do the job to its proof, or to where it stops."""
        state: State = "removing"
        try:
            with self._lock:
                self._closed, self._places = [], []
                job = self._opened()
            if job.stopped:
                state = "stopped"
                return
            if not self.privacy.now().removes_kept:
                raise QuoteMemError("removal_state", _ON)
            self._closed = self._everybody(job)
            if self._closed:
                state = "incomplete"
                return
            self._folder(job)
            state = "done"
        except Stopped:
            with self._lock:
                state = "stopped" if self._job is not None and self._job.stopped else "removing"
        except _Left as left:
            state, self._places = "incomplete", left.places
        except Exception as error:  # noqa: BLE001 - it ends the job for now, never the service
            if refused_for_now(error):
                return
            state = "failed"
            service_log.fault(service_log.Place.PRIVACY_REMOVAL, error)
            with self._lock:
                self._error = _told(error)
                self._tries += 1
                self._next = time.monotonic() + min(
                    RETRY_MAX_SECONDS, RETRY_SECONDS * 2 ** (self._tries - 1))
        finally:
            with self._lock:
                self._works = False
                if state != "removing":
                    self._waiting = {}
                if self._job is not None and self._job.stopped and state in (
                        "removing", "failed", "incomplete"):
                    state = "stopped"
                self._state = state

    def _everybody(self, job: _Job) -> list[str]:
        """Every user's part, the ones with open work last; who is closed for repair."""
        closed: list[str] = []
        todo, first = list(job.users), True
        while todo:
            left: list[str] = []
            for user in todo:
                going = _Going(self, user, FIRST_PATIENCE if first else PATIENCE,
                               alone=len(todo) == 1)
                try:
                    self._user(job, user, going)
                    self.waits_for(user, None)
                except _Later:
                    left.append(user)
                except _Closed:
                    closed.append(user)
                    self.waits_for(user, None)
            if len(left) == len(todo) and not first:
                self.wake.wait(1.0)
                self.wake.clear()
            todo, first = left, False
        return closed

    def _user(self, job: _Job, user: str, going: _Going) -> None:
        """One user's part: his rows, and what the files beside the store say of him."""
        while (why := self._open(user)) is not None:
            if why != going.why:
                going.waiting(why)
            if going.stopping():
                raise Stopped
            time.sleep(0.25)
        if going.why is not None:
            going.waiting(None)
        kept = job.users[user]
        # What the person agreed to is where the work begins. What was said since is found by
        # the look that ends it.
        finder, seen = self._looks.pop(user, None) or (self._finder(user, kept.forms), None)

        finder.unlabelled.update(kept.unlabelled)

        def run(removal: KeptRemoval, scope: Any) -> Look:
            look = _named_too(removal.look(scope, finder, going.stopping), finder, user) \
                if seen is None else seen
            self._learned(job, kept, finder, look)
            with self._lock:
                self._rest[user] = Counter(_units(look))
            # The erase counter that the first step moves looks like a forget to the photos: one
            # that is not settled would go instead of being asked about.
            return removal.remove(scope, job.id, finder, replace(
                look, prints=frozenset(kept.prints)), going, lambda: self._settle(user))

        if self.store.removing(user, run):
            raise QuoteMemError("removal_unfinished", "Values came back while they were removed")
        kept.finder = finder
        self._settle(user)
        if self.parts.models is not None:
            self.parts.models.rename(user, lambda name: whole_mark(name, finder))

    def _open(self, user: str) -> Wait | None:
        """Wait for unfinished work. A sweep of a forgotten value still needs that value."""
        registry = None if self.privacy.kept is None else self.privacy.kept.registry()
        if registry is not None and registry.sweeps(states=OPEN_STATES, user_id=user):
            return "forget"
        return self.store.removing(user, lambda removal, scope: removal.before_steps(scope))

    def _settle(self, user: str) -> None:
        photos = self.parts.photos
        if photos is None:
            return
        for last in (False, False, True):
            try:
                photos.settle(user, self.store)
                return
            except PhotoError as error:
                if error.code != "photos_settling" or last:
                    raise
                time.sleep(0.5)

    def _learned(self, job: _Job, kept: _Kept, finder: ValueFinder, look: Look) -> None:
        """Keep what a new look adds to the user's list, before any of it changes."""
        if (finder.forms.keys() <= kept.forms.keys() and look.prints <= kept.prints
                and finder.unlabelled <= kept.unlabelled):
            return
        with self._lock:
            kept.forms = dict(finder.forms)
            kept.prints |= look.prints
            kept.unlabelled |= finder.unlabelled
            self._save(job)

    # The folder and its proof -----------------------------------------------------------
    def _folder(self, job: _Job) -> None:
        """Prove that no value is left, then let the register and the switch go of what they
        kept, and say what was done."""
        for left in reversed(range(AGAIN)):
            owners = self._owners(job)
            again = self.store.proving(
                lambda removal, owners=owners: removal.records_left(owners, self.halted))
            if not again:
                break
            if not left:
                raise _Left([{"kind": "entry"}])
            for user in job.users:
                if scope_id("user", user) in again:
                    self._user(job, user, _Going(self, user, PATIENCE, alone=True))
        wanted = self._wanted(job)
        search = self._bytes(job, wanted)
        registry = None if self.privacy.kept is None else self.privacy.kept.registry()
        if registry is not None:
            registry.let_go()
        self._registered(registry, wanted)
        self.privacy.let_go()
        self.store.outdate_copies()
        with self._lock:
            result: dict[str, object] = {
                "at_ms": self.clock_ms(), "counts": job.counts(), "files": search.read,
                "short": len(search.checked), "inside": len(search.inside), "logs": search.deleted}
            self.path.unlink(missing_ok=True)
            self._forget_job()
            self._result = result

    def _wanted(self, job: _Job) -> _Wanted:
        """Every known form in text and JSON, and the digests removed from the rows."""
        wanted: dict[bytes, str] = {}
        starts, values = set[str](), set[str]()
        words = set[bytes]()
        for kept in job.users.values():
            for value, group in kept.forms.items():
                if not value:
                    continue
                values.add(value)
                for form in (value, json.dumps(value)[1:-1],
                             json.dumps(value, ensure_ascii=False)[1:-1]):
                    raw = form.encode("utf-8")
                    wanted[raw] = value
                    if group == "secret" and not is_distinct(value):
                        words.add(raw)
            for digest in kept.prints:
                start = digest[:_SHORT_DIGEST]
                wanted |= {digest.encode("ascii"): digest, start.encode("ascii"): start}
                starts.add(start)
        ids = {*self.store.users(), *(name for left in self._owners(job).values()
                                     for name in left.ids)}
        identities = frozenset(value for value in values if any(value in name for name in ids))
        return _Wanted(wanted, frozenset(starts), frozenset(values), frozenset(words), identities)

    def _ids(self, user: str, finder: ValueFinder) -> frozenset[str]:
        """The user's ids that hold a value: his own, or a chat named by a phone number. They
        stay as they were sent."""
        return frozenset({user} if finder.in_name(user) else ()) | frozenset(
            self.store.removing(user, lambda removal, scope: removal.named(scope, finder)))

    def _bytes(self, job: _Job, wanted: _Wanted) -> _Search:
        """Search every file and explain what it holds.

        Raises:
            _Left: With the places that hold a value.
        """
        self._empty_log()
        register = self.folder / REGISTRY_FILE
        later = {self.path, register, register.with_name(register.name + "-journal")}
        read, found = self._holding(wanted, later=later)
        search = _Search(read)
        in_store: set[str] = set()
        places: list[dict[str, str]] = []
        for path, held in sorted(found.items()):
            name = path.relative_to(self.folder)
            if name.parts[0] == service_log.LOG_FOLDER:
                path.unlink(missing_ok=True)
                search.deleted.append(name.name)
            elif path in self._store_files():
                in_store |= held - wanted.starts
            elif self._binding(path, held):
                continue
            elif name == MODELS_FILE and held <= (names := self._in_names(held)):
                search.inside |= names
            else:
                if name in _RECEIPTS:
                    # These receipts hold client ids, never the messages.
                    held -= wanted.identities
                if name == IMPORTS_FILE:
                    held -= wanted.starts
                if held:
                    places.append({"kind": "file", "file": name.as_posix()})
        if in_store:
            places = self._explained(job, wanted, in_store, search) + places
        if places:
            raise _Left(places)
        return search

    def _empty_log(self) -> None:
        until = time.monotonic() + LOG_WAIT_SECONDS
        while not self.store.emptied_log():
            if time.monotonic() > until:
                raise QuoteMemError("reader_busy", "The store's log could not be emptied")
            if self.halted():
                raise Stopped

    def _store_files(self) -> tuple[Path, ...]:
        """Only these files can hold copies of the store's entries."""
        return tuple(self.workspace / name for name in ("memory.db", "memory.db-wal",
                                                        "memory.db-shm"))

    def _holding(self, wanted: _Wanted, *, later: Collection[Path] = (), rewritten: bool = False,
                 ) -> tuple[int, dict[Path, set[str]]]:
        """The whole folder on the first pass, only the rewritten store on the second."""
        def between() -> None:
            if self.halted():
                raise Stopped
            time.sleep(0.001)

        logs = self.folder / service_log.LOG_FOLDER

        def records(path: Path) -> bool:
            return path.is_relative_to(logs) or path == self.folder / CLIENTS_FILE

        database = self.workspace / "memory.db"

        def words(path: Path) -> Collection[bytes]:
            if ((rewritten and path != database) or path.is_relative_to(logs)
                    or path.relative_to(self.folder) in _RECEIPTS):
                return wanted.words
            return ()

        paths = self._store_files() if rewritten else (
            path for path in kept_bytes.files_of(self.folder) if path not in later)
        read, found = kept_bytes.holding(paths, wanted.texts, between=between, words=words,
                                         records=records)
        for path in shipped_module_files(self.workspace, set(found)):
            del found[path]
        for path, tables in ((database, DECLARATIONS),
                             (self.workspace / "hb-system.db", {"sys_registry_state"})):
            if hits := found.get(path):
                found[path] = outside_rows(path, hits, declarations=tables,
                                           matches=wanted.in_entry if rewritten else None)
        return read, {path: {wanted.texts[hit] for hit in hits}
                      for path, hits in found.items() if hits}

    def _binding(self, path: Path, held: set[str]) -> bool:
        """A number in the service's own binding can be a dimension or a time."""
        if path == self.folder / "agent.json":
            raw = read_private(path)
            binding = AgentBindingV1.model_validate_json(raw)
            expected = binding.model_dump_json(indent=2)
        elif path == self.workspace / "workspace.json":
            raw = read_private(path)
            binding = WorkspaceConfiguration.model_validate_json(raw)
            expected = canonical_json(binding)
        else:
            return False
        return raw == (expected + "\n").encode() and not any(
            value in field.value for field in extract_text_leaves(binding) for value in held)

    def _in_names(self, held: set[str]) -> set[str]:
        """Those of ``held`` that a name of a 3D model still says after it was renamed."""
        names = {} if self.parts.models is None else self.parts.models.names()
        return {text for text in held if any(
            text in name for owned in names.values() for name in owned)}

    def _explained(self, job: _Job, wanted: _Wanted, held: set[str],
                   search: _Search) -> list[dict[str, str]]:
        """Where the store's files still hold any of ``held`` once they are written anew: in an
        entry that had to change, or in an old part of the file that no entry uses. What an
        entry may go on saying is ``inside``."""
        if rewritten := self.store.rewritten():
            self._empty_log()
            _, found = self._holding(wanted, rewritten=True)
            held = {text for texts in found.values() for text in texts} - wanted.starts
        if not held:
            return []
        owners = self._owners(job)
        said, wrong = self.store.proving(lambda removal: removal.said(held, owners, self.halted))
        if wrong:
            return [{"kind": "entry"}]
        search.inside |= held & said & wanted.values
        if held - said:
            return [{"kind": "old_part"}]
        # Writes can move an entry again during checkpointing.
        raw = {form for form, value in wanted.texts.items() if value in held}
        if outside_rows(self.workspace / "memory.db", raw):
            return [{"kind": "old_part"}]
        if not rewritten:
            search.checked |= held & wanted.values
        return []

    def _owners(self, job: _Job) -> dict[str, Leaving]:
        """What had to go from each user's rows, by scope."""
        owners: dict[str, Leaving] = {}
        for user, kept in job.users.items():
            assert kept.finder is not None
            owners[scope_id("user", user)] = Leaving(
                kept.finder, frozenset(kept.prints), self._ids(user, kept.finder), ready=True)
        return owners

    def _registered(self, registry: SecretRegistry | None, wanted: _Wanted) -> None:
        """Read the register once more, now that it gave its values up: it holds none that its
        key opens, and its file says none."""
        register = self.folder / REGISTRY_FILE
        if registry is not None and registry.kept_counts():
            raise _Left([{"kind": "file", "file": REGISTRY_FILE}])
        scan = kept_bytes.Wanted(wanted.texts)
        for path in (register, register.with_name(register.name + "-journal")):
            try:
                with path.open("rb") as stream:
                    hits = scan.of(stream)
                    if not hits:
                        continue
                    if path == register and not outside_rows(
                            path, hits, declarations=(), matches=wanted.in_entry):
                        continue
                raise _Left([{"kind": "file", "file": path.name}])
            except FileNotFoundError:
                continue


_WORKS: Final = "The removal still works: stop it first"
_NONE: Final = "No removal is under way"
_ON: Final = "Privacy data is not Off"
_BLOCKED: Final[dict[Blocked, str]] = {
    "import": "Chats wait for an import: finish or cancel it first",
    "rebuild": "An unfinished rebuild lies in this folder: finish it or delete it first"}


def _named_too(look: Look, finder: ValueFinder, user: str) -> Look:
    """The look with the user's own id among its names, where that is a value."""
    return replace(look, named=tuple(dict.fromkeys((user, *look.named)))) if finder.in_name(
        user) else look


def _told(error: Exception) -> dict[str, str]:
    """What a person hears of an error: its code, never its words."""
    if isinstance(error, QuoteMemError):
        return {"code": error.code}
    if isinstance(error, OSError | sqlite3.Error):
        return {"code": "storage_failed"}
    return {"code": "internal_error"}


class Remover(threading.Thread):
    """Does the work of one service's `PrivacyRemoval` until ``stopped`` is set: what a request
    asked for at once, and a removal that an earlier run left from the start on."""

    def __init__(self, removal: PrivacyRemoval, stopped: threading.Event) -> None:
        super().__init__(name="quotemem-privacy-removal", daemon=True)
        self.removal = removal
        self.stopped = stopped

    def run(self) -> None:
        stopping = self.removal.stopping
        self.removal.stopping = lambda: self.stopped.is_set() or stopping()
        while not self.stopped.is_set():
            try:
                self.removal.turn()
            except Exception as error:  # noqa: BLE001 - the next turn tries again
                service_log.fault(service_log.Place.PRIVACY_REMOVAL, error)
            self.removal.wake.wait(1.0)
            self.removal.wake.clear()


__all__ = ["LOOK_MS", "PAGE", "Parts", "PrivacyRemoval", "Remover"]
