"""The cloud copy inside ``quotemem serve``: its scheduler and the actions of its routes.

`CloudService` runs one daemon thread, ``quotemem-cloud``, that ticks every
`TICK_SECONDS` or at once when an action wakes it. Only that thread reads or writes the
copy's folder for a run; the actions change local settings and flags under the service's
lock and wake it, and the status reads only cached facts, so a hung network drive never
blocks a route or the process exit. Each tick, while the copy is on:

1. once per start, leftover temporary and staging files are removed;
2. a pending turn-off runs first; a replaced device does nothing more;
3. the folder's availability is checked by ``stat`` only; while it is missing the copy
   waits (attention when a privacy rotation waits, or a timed copy is overdue by a day or
   three intervals);
4. the privacy marks (every user scope's `forget_mark` counters) and the compaction time
   are read; once they differ from the copy's, a rotation is due, in every frequency;
5. a pending purge or rotation runs (paused: the purge only); then a takeover, a first or
   new copy, a queued "Sync now" or a new copy the user asked for;
6. in a timed frequency, a sync runs when the interval passed since the last copy, the
   store changed (its fingerprint), and no backoff holds it.

A failed run backs off (one minute doubling to an hour; to five minutes for a rotation, a
purge or a turn-off), and every run but a "Sync now" waits it out; its attention comes after
three failures in a row, or at once for a privacy run, a folder that refuses this computer
and a turn-off. A "Sync now" that meets a wait stays queued until the wait ends. At the
stop signal `halt` cancels a run at its next piece and starts none: the service's stop time
belongs to its drain (the records scrub, emptying the write-ahead log, the clean close), so
a pending turn-off, purge or rotation, and a sync of what changed, run after the next start.

Setup and a new recovery key show the 24 words once and keep the 32 random bytes in
memory only, for 15 minutes, until two words are typed back; the words are never stored,
logged or repeated in an error.
"""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, Protocol, cast

from quotemem.agent.photos import PHOTOS_FILE, shred_seq
from quotemem.cloud import words
from quotemem.cloud.approval import CloudApprovals, CopyIdentity
from quotemem.cloud.crypto import DeviceKey, EpochKeys, SealBroken, recovery_key
from quotemem.cloud.folder import FolderTarget, copy_root
from quotemem.cloud.formats import (
    MAX_CERTIFICATES,
    UNCERTIFIED,
    CloudError,
    Head,
    b64u,
    certificate,
    check_manifest,
    damaged,
    marker_store,
    open_manifest,
    pack_key,
    read_head,
    recovery_epoch_key,
    repair_commands,
    repair_instructions,
)
from quotemem.cloud.packs import copy_pieces, open_packs
from quotemem.cloud.places import check_folder, places
from quotemem.cloud.remote import RemoteTarget, Removed, Server
from quotemem.cloud.runner import (
    PRIVACY_WAIT_MS,
    Cancelled,
    EpochsExhausted,
    PrivacyChanged,
    Runner,
    Seen,
    Waited,
    moved,
    new_receipt,
    receipt_kind,
)
from quotemem.cloud.snapshot import Snapshot, Waiting, file_changes, fingerprint, take
from quotemem.cloud.state import (
    INTERVALS,
    MODES,
    CloudFiles,
    Keys,
    Mode,
    Rotation,
    Settings,
    State,
)
from quotemem.cloud.target import (
    BlobMissing,
    StorageTarget,
    TargetBusy,
    TargetDenied,
    TargetFull,
    TargetUnavailable,
)
from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import in_shell

TICK_SECONDS: Final = 10.0
SETUP_SECONDS: Final = 900
SETUP_ATTEMPTS: Final = 5
MAX_BACKOFF_MS: Final = 3_600_000
PRIVACY_BACKOFF_MS: Final = 300_000
"""The longest a failed rotation or purge waits before it is tried again."""
FAILURES_BEFORE_ATTENTION: Final = 3
OVERDUE_MS: Final = 86_400_000
ROOT_MISSING_MS: Final = 86_400_000
TEMPORARY_AGE_SECONDS: Final = 3600.0
STATUS_RECEIPTS: Final = 20
_BLOCKING: Final = frozenset({"cloud_folder_foreign", "cloud_copy_damaged",
                              "cloud_takeover_conflict", "cloud_copy_missing"})
_ACTIONS: Final = {"cloud_folder_unavailable": "none", "cloud_folder_full": "retry",
                   "storage_full": "retry", "cloud_copy_missing": "reupload",
                   "cloud_copy_damaged": "reupload", "cloud_copy_incomplete": "none",
                   "cloud_folder_foreign": "turn_off", "cloud_takeover_conflict": "none",
                   "cloud_run_failed": "retry", "cloud_waiting_long": "none",
                   "cloud_folder_not_writable": "retry"}
PRIVACY_LINE: Final = "The copy there still holds what you forgot"


class CloudStore(Protocol):
    """What the cloud copy reads of the open store (``agent.admin.AgentStore``)."""

    @property
    def open(self) -> bool: ...

    def privacy_marks(self) -> Any: ...

    def cloud_fingerprint_seq(self) -> int: ...

    def cloud_snapshot[T](self, take: Callable[[Any], T]) -> T: ...

    def user_of(self, scope_id: str) -> str | None: ...

    def details(self) -> dict[str, object]: ...


def restore_command(folder: str) -> str:
    """The restore command for ``folder``, quoted for this computer's shell."""
    source = "--server" if folder.startswith("https://") else "--folder"
    return f"quotemem cloud restore {source} {in_shell(folder)}"


class CloudService:
    """The cloud copy of one data folder.

    Args:
        data_dir: The data folder.
        store: The open store's reads; None in a test without one.
        release: This release (``quotemem.__version__``); a copy names it.
        main_user: The one user of the service, which a copy names; None with several users.
        settle_photos: Checks the photos against the memories (``SubjectPhotos.sweep``).
        clock_ms: The wall clock in epoch milliseconds.
        target_factory: Builds the target of a chosen folder (tests replace it).
        tick_seconds: The scheduler's period.
    """

    def __init__(
        self, data_dir: Path, store: CloudStore | None, *, release: str,
        main_user: str | None = None, settle_photos: Callable[[], object] | None = None,
        clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
        target_factory: Callable[[Path], StorageTarget] = FolderTarget,
        tick_seconds: float = TICK_SECONDS,
    ) -> None:
        self.data_dir = data_dir.expanduser().resolve()
        self.store = store
        self.release = release
        self.main_user = main_user
        self._settle_photos = settle_photos
        self.clock_ms = clock_ms
        self.files = CloudFiles(self.data_dir)
        self.lock = threading.RLock()
        self.ticking = True
        self._target_factory = target_factory
        self._tick_seconds = tick_seconds
        self._wake = threading.Event()
        self._cancel = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._target: tuple[str, StorageTarget] | None = None
        self._pending: dict[str, Any] | None = None
        self.approvals = CloudApprovals()
        self.approval_action_lock = threading.Lock()
        self._running: dict[str, Any] | None = None
        self._receipt_generation = 0
        self._waiting: dict[str, Any] | None = None
        self._unreached = False
        """Whether the log says that the folder or the server cannot be reached (`_unreachable`)."""
        self._available: bool | None = None
        self._chosen_present: bool | None = None
        self._root: str | None = None
        self._free: int | None = None
        self._same_disk: bool | None = None
        self._changes = False
        self._compact_advised = False
        self._queued = False
        self._reupload = False
        self._prepared = False
        self._add_wait_since: int | None = None
        self._queued_after = False
        self._last_check_ms = 0
        self.keys: Keys | None = None
        self.settings: Settings | None = None
        self.state: State | None = None
        self._load()

    # Files --------------------------------------------------------------------------------
    def _load(self) -> None:
        try:
            self.keys = self.files.read_keys()
            self.settings = self.files.read_settings()
            self.state = self.files.read_state()
        except (OSError, ValueError, KeyError, TypeError, QuoteMemError) as error:
            self.keys = self.settings = None
            self.state = State(attention=self._attention_document(
                "cloud_run_failed", f"The cloud copy's settings cannot be read: "
                f"{type(error).__name__}", detail=type(error).__name__))

    def save_state(self) -> None:
        with self.lock:
            if self.state is not None:
                self.files.write_state(self.state)

    def save_keys(self) -> None:
        with self.lock:
            if self.keys is not None:
                self.files.write_keys(self.keys)

    def _save_settings(self) -> None:
        with self.lock:
            if self.settings is not None:
                self.files.write_settings(self.settings)

    @property
    def enabled(self) -> bool:
        state = self.state
        return state is not None and state.enabled and self.keys is not None \
            and self.settings is not None

    def target(self) -> StorageTarget:
        settings = self.settings
        assert settings is not None
        if self._target is None or self._target[0] != settings.folder:
            if settings.folder.startswith("https://"):
                assert self.keys is not None
                remote = RemoteTarget(Server.parse(settings.folder), self.keys)
                self._target = (settings.folder, remote)
            else:
                self._target = (settings.folder, self._target_factory(Path(settings.folder)))
        return self._target[1]

    def unmounted(self) -> bool:
        """Whether the folder was a mount point when chosen and is no longer one: its disk is
        not mounted, and the folder is only the empty mount point on another disk."""
        settings = self.settings
        return settings is not None and settings.mount_point \
            and not os.path.ismount(settings.folder)

    # Store reads ---------------------------------------------------------------------------
    def _store_open(self) -> bool:
        return self.store is not None and self.store.open

    def read_marks(self) -> tuple[dict[str, tuple[int, int, int]], int | None, int] | None:
        """Every user scope's marks, the compaction time and the count of deleting
        transactions: the scrub's, and the subject photos' shreds (``agent.photos.shred_seq``),
        so a removed photo replaces the copy as a forget does; None while the store is closed
        or the photos file cannot be read now."""
        store = self.store
        if store is None or not store.open:
            return None
        try:
            marks = store.privacy_marks()
            shredded = shred_seq(self.data_dir / PHOTOS_FILE)
        except (QuoteMemError, sqlite3.Error):
            return None
        return cast(dict[str, tuple[int, int, int]], marks.scopes), \
            cast(int | None, marks.compacted_at_ms), cast(int, marks.scrubbed) + shredded

    def current_fingerprint(self) -> str | None:
        store = self.store
        if store is None or not store.open:
            return None
        try:
            return fingerprint(store.cloud_fingerprint_seq(), file_changes(self.data_dir))
        except QuoteMemError:
            return None

    def take_snapshot(self) -> Snapshot | Waiting:
        """Snapshot the store into staging (``snapshot.take``); records the wait's start."""
        store = self.store
        if store is None or not store.open:
            return Waiting("store_starting")
        self.files.prepare()
        now = self.clock_ms()
        try:
            taken = store.cloud_snapshot(lambda capture: take(
                capture, data_dir=self.data_dir, staging=self.files.staging,
                add_wait_since_ms=self._add_wait_since, main_user=self.main_user,
                settle_photos=self._settle_photos))
        except QuoteMemError:
            return Waiting("store_starting")
        with self.lock:
            if isinstance(taken, Waiting):
                if taken.reason == "add_open" and self._add_wait_since is None:
                    self._add_wait_since = now
                state = self.state
                if state is not None and taken.reason in ("forget_open", "scrub_pending") \
                        and state.privacy_wait_since_ms is None:
                    state.privacy_wait_since_ms = now
                    self.save_state()
            else:
                self._add_wait_since = None
        return taken

    # Progress -----------------------------------------------------------------------------
    def set_phase(self, phase: str, done: int = 0, total: int = 0) -> None:
        with self.lock:
            if self._running is not None:
                self._running.update(phase=phase, done_bytes=done, total_bytes=total)

    def check_cancel(self, *, privacy: bool = False) -> None:
        """Raise `Cancelled` at a piece boundary when the run must stop: a pause or a
        turn-off (not during a purge), or a stop."""
        if self._stop.is_set() or (not privacy and self._cancel.is_set()):
            raise Cancelled()

    def rotation_due(self, reason: str, users: list[str]) -> None:
        """Record a rotation as due (merging users into one already due)."""
        with self.lock:
            state = self.state
            assert state is not None
            if state.rotation is None:
                state.rotation = Rotation(reason, users[:20], self.clock_ms())
            else:
                state.rotation.users = list(dict.fromkeys([*state.rotation.users, *users]))[:20]
                if reason == "delete_user" or state.rotation.reason == "compact":
                    state.rotation.reason = reason
            self.save_state()

    def drop_user(self, user: str) -> None:
        """Remove the name from past and pending receipts even while copying is paused."""
        with self.lock:
            self._receipt_generation += 1
            state = self.state
            if state is None or (not state.receipts and state.rotation is None):
                return
            labels = [cast(list[str], receipt["users"]) for receipt in state.receipts
                      if receipt.get("users")]
            if state.rotation is not None:
                labels.append(state.rotation.users)
            for users in labels:
                users[:] = [name for name in users if name != user]
            # A failed save can leave the name on disk alone.
            self.save_state()

    # Thread ---------------------------------------------------------------------------------
    def start(self) -> None:
        """Start the scheduler thread (once the store is attached)."""
        if not self.ticking or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="quotemem-cloud", daemon=True)
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def halt_if_idle(self, pause: Callable[[], bool]) -> bool:
        """Reserve a stop between copies if the store can pause at the same time."""
        if not self.lock.acquire(blocking=False):
            return False
        try:
            if self._running is not None or self._queued or self._queued_after or not pause():
                return False
            self.halt()
            return True
        finally:
            self.lock.release()

    def halt(self) -> None:
        """Cancel any run at its next piece and start none, without waiting: the stop
        signal's step, so the drain never waits for the folder (`stop` joins the thread)."""
        self._stop.set()
        self._cancel.set()
        self._wake.set()

    def stop(self) -> None:
        """`halt`, then join the thread for up to five seconds."""
        self.halt()
        thread = self._thread
        if thread is not None:
            thread.join(5.0)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as error:  # noqa: BLE001 - the scheduler never dies of a run
                service_log.fault(service_log.Place.CLOUD, error)
                # On a full disk the state cannot be written either: the next write holds it.
                with contextlib.suppress(OSError):
                    self._failed(None, "cloud_run_failed", type(error).__name__, privacy=False)
            self._wake.wait(self._tick_seconds)
            self._wake.clear()

    # Tick --------------------------------------------------------------------------------
    def tick(self) -> None:
        """One scheduler step (the thread calls it; tests call it directly)."""
        with self.lock:
            state, settings = self.state, self.settings
            if state is None or settings is None:
                return
            if not self._prepared:
                self.files.prepare()
                self._prepared = True
            if state.turning_off is not None:
                turning = True
            elif not self.enabled or state.replaced is not None:
                return
            else:
                turning = False
        now = self.clock_ms()
        if turning:
            if state.retry_at_ms is None or now >= state.retry_at_ms:
                self._turn_off()
            return
        self._check_marks(now)
        target = self.target()
        first = state.first_copy or self._reupload
        try:
            info = target.info()
            available = target.available()
        except OSError:
            available, info = False, None
        chosen_present = isinstance(target, RemoteTarget) or Path(settings.folder).is_dir()
        if not available and chosen_present and (self._reupload or (
                first and state.root_at_ms is None)) and not self.unmounted():
            # Only a root never made yet (or one the user asked to make again) is created;
            # a root that was there and is gone is an unplugged disk.
            available = True
        same_disk = self._same_disk
        with contextlib.suppress(OSError):
            same_disk = Path(settings.folder).stat().st_dev == self.data_dir.stat().st_dev
        with self.lock:
            # Status, the summary and the actions read only these (never the folder).
            self._available = available
            self._chosen_present = chosen_present
            self._root = None if info is None else info.root
            self._free = None if info is None else info.free_bytes
            self._same_disk = same_disk
        if not available:
            self._unavailable(now, chosen_present)
            return
        with self.lock:
            if state.root_missing_since_ms is not None:
                state.root_missing_since_ms = None
                self.save_state()
            if self._waiting is not None and self._waiting["reason"] == "folder_unavailable":
                self._waiting = None
            attention = state.attention
            if attention is not None and attention["code"] == "cloud_folder_unavailable":
                state.attention = None
                self.save_state()
        kind = self._due(now)
        if kind is not None:
            self._run(kind)

    def _check_marks(self, now: int) -> None:
        state = self.state
        assert state is not None
        found = self.read_marks()
        details = None
        store = self.store
        if store is not None and store.open:
            with contextlib.suppress(QuoteMemError):
                details = store.details()
        if details is not None:
            scrub = details.get("records_scrub")
            self._compact_advised = isinstance(scrub, dict) and cast(
                dict[str, object], scrub).get("compact_advised") is True
        if found is None or state.head is None or state.copy is None:
            return
        self.privacy_moved(*found)
        fingerprint_now = self.current_fingerprint()
        with self.lock:
            self._changes = fingerprint_now is not None and fingerprint_now != (
                state.copy.fingerprint)

    def privacy_moved(self, scopes: dict[str, tuple[int, int, int]],
                      compacted: int | None, scrubbed: int) -> bool:
        """Record a rotation as due when ``scopes``' marks, the compaction time or the
        scrub's count differ from the copy's; whether they did.

        The scrub deletes, after a forget's own copy, records that copy still held (a
        proposal a pending candidate needed until a later Add settled it). Packs keep a
        superseded page group until folded, so such a deletion replaces the copy, as the
        forget did (receipt ``forget``)."""
        state, store = self.state, self.store
        assert state is not None
        changed = moved(scopes, state.marks)
        copy = state.copy
        if not changed:
            if copy is None or (compacted == copy.compacted_at_ms
                                and scrubbed == copy.scrubbed):
                return False
            if compacted == copy.compacted_at_ms:
                self.rotation_due("forget", [])
                return True
        # Look up names outside the cloud lock. A concurrent deletion invalidates the list.
        while True:
            generation = self._receipt_generation
            users: list[str] = []
            for scope in changed[:20]:
                # A scope ID can itself be another user's literal name.
                if store is None or receipt_kind(scopes, state.marks, [scope]) == "delete_user":
                    continue
                with contextlib.suppress(QuoteMemError):
                    if user := store.user_of(scope):
                        users.append(user)
            with self.lock:
                if generation == self._receipt_generation:
                    self.rotation_due(receipt_kind(scopes, state.marks, changed), users)
                    return True

    def _due(self, now: int) -> str | None:
        state, settings, keys = self.state, self.settings, self.keys
        assert state is not None and settings is not None and keys is not None
        store_open = self._store_open()
        # A failed run waits out its backoff, whatever runs next; "Sync now" does not.
        held = not self._queued and state.retry_at_ms is not None and now < state.retry_at_ms
        if state.head is not None and (state.rotation is not None or state.pending_delete):
            return None if held else "purge" if settings.paused else "rotation"
        if state.pending_delete:
            return None if held else "purge"
        attention = None if state.attention is None else state.attention.get("code")
        if self._reupload:
            return None if held else "reupload"
        if attention in _BLOCKING:
            # Only a look at the head (once a minute), which clears the attention once the
            # folder is fixed; nothing is written while it holds.
            if not self._queued and now - self._last_check_ms < 60_000:
                return None
            self._last_check_ms = now
            return "check"
        if settings.paused:
            return None
        if not store_open:
            with self.lock:
                self._waiting = {"reason": "store_starting", "since_ms": now}
            return None
        if keys.takeover is not None:
            return None if held else "takeover"
        if state.head is None:
            return None if held else "sync"
        if self._queued:
            return "sync"
        interval = INTERVALS[settings.mode]
        if interval is None or held:
            return None
        last = state.last_success_ms or 0
        if now >= last + interval and self._changes:
            return "sync"
        return None

    def _unreachable(self) -> None:
        """Say in the log that the copy waits for its folder or server, once until a run
        reaches it."""
        if not self._unreached:
            self._unreached = True
            service_log.work(service_log.Place.CLOUD, code=TargetUnavailable.code, waits=True)

    def _unavailable(self, now: int, chosen_present: bool) -> None:
        self._unreachable()
        with self.lock:
            state, settings = self.state, self.settings
            assert state is not None and settings is not None
            if self._waiting is None or self._waiting["reason"] != "folder_unavailable":
                self._waiting = {"reason": "folder_unavailable", "since_ms": now}
            if chosen_present and (not state.first_copy or state.root_at_ms is not None):
                if state.root_missing_since_ms is None:
                    state.root_missing_since_ms = now
            else:
                state.root_missing_since_ms = None
            pending = state.head is not None and (state.rotation is not None
                                                  or bool(state.pending_delete))
            interval = INTERVALS[settings.mode]
            overdue = interval is not None and state.last_success_ms is not None and \
                now - state.last_success_ms > max(OVERDUE_MS, 3 * interval)
            missing_root = state.root_missing_since_ms is not None and \
                now - state.root_missing_since_ms >= ROOT_MISSING_MS
            keys = self.keys
            if chosen_present and keys is not None and keys.takeover is not None:
                # The copy this computer restored from is gone (turned off elsewhere).
                self._attend("cloud_copy_missing")
            elif pending or overdue or missing_root:
                message = PRIVACY_LINE if pending else None
                self._attend("cloud_folder_unavailable", message,
                             action="reupload" if missing_root else "none")
            self.save_state()

    # Runs ---------------------------------------------------------------------------------
    def _attention_document(self, code: str, message: str | None, *,
                            action: str | None = None, detail: str | None = None,
                            ) -> dict[str, Any]:
        return {"code": code, "message": message or str(CloudError(code)),
                "since_ms": self.clock_ms(), "action": action or _ACTIONS.get(code, "none"),
                "detail": detail}

    def _attend(self, code: str, message: str | None = None, *, action: str | None = None,
                detail: str | None = None) -> None:
        with self.lock:
            state = self.state
            assert state is not None
            current = state.attention
            if current is not None and current["code"] == code and current.get(
                    "action") == (action or _ACTIONS.get(code, "none")):
                return
            state.attention = self._attention_document(code, message, action=action,
                                                       detail=detail)
            self.save_state()

    def _failed(self, started: int | None, code: str, detail: str | None, *,
                privacy: bool) -> None:
        with self.lock:
            state = self.state
            if state is None:
                return
            self._back_off(state, privacy=privacy)
            if started is not None:
                state.last_run = self._last_run(started, "failed", code)
            if privacy or state.failures >= FAILURES_BEFORE_ATTENTION \
                    or code != "cloud_run_failed":
                # A privacy run says what the folder still holds meanwhile.
                self._attend(code, f"{CloudError(code)}. {PRIVACY_LINE}" if privacy
                             and state.head is not None else None, detail=detail)
            self.save_state()

    def _back_off(self, state: State, *, privacy: bool) -> None:
        """Count a failure and set when the next try may run (the caller holds the lock)."""
        state.failures += 1
        cap = PRIVACY_BACKOFF_MS if privacy else MAX_BACKOFF_MS
        state.retry_at_ms = self.clock_ms() + min(60_000 * 2 ** (state.failures - 1), cap)

    def _last_run(self, started: int, result: str, code: str | None,
                  runner: Runner | None = None) -> dict[str, Any]:
        kind = None if self._running is None else self._running.get("kind")
        return {"kind": kind, "started_at_ms": started, "ended_at_ms": self.clock_ms(),
                "result": result, "code": code,
                "uploaded_bytes": 0 if runner is None else runner.uploaded_bytes,
                "uploaded_chunks": 0 if runner is None else runner.uploaded_chunks}

    def _run(self, kind: str) -> None:
        target = self.target()
        state = self.state
        assert state is not None
        runner = Runner(self, target, kind)
        with self.lock:
            if self._stop.is_set():
                return
            # Read together with the request this run answers, so it began after it
            # (`cloud.cli` compares the two).
            started = self.clock_ms()
            self._cancel.clear()
            asked, self._queued = self._queued, False
            self._running = {"kind": kind, "phase": "snapshot", "done_bytes": 0,
                             "total_bytes": 0, "started_at_ms": started, "queued": False}
            attention = None if state.attention is None else state.attention["code"]
        privacy = kind in ("rotation", "purge")
        result, code = "ok", None
        failure: Exception | None = None
        try:
            self._steps(runner)
        except Waited as waited:
            result = "waiting"
            self._waited(waited.reason)
        except Cancelled:
            result = "cancelled"
            self._abandon()
        except PrivacyChanged:
            result, code = "aborted", "cloud_privacy_changed"
            self._abandon()
            self._check_marks(self.clock_ms())
        except Removed as error:
            # Another computer keeps the copy: the head showed its device, or the server said so.
            result, code, failure = "failed", error.code, error
            with self.lock:
                state.replaced = state.replaced or {"at_ms": self.clock_ms(), "device": None}
                state.attention = None
                state.last_run = self._last_run(started, result, code, runner)
                self.save_state()
        except TargetDenied as error:
            # The folder is there but refuses this computer: not a disk to connect.
            result, code, failure = "failed", error.code, error
            self._abandon()
            self._failed(started, code, str(error), privacy=privacy)
        except TargetUnavailable:
            result = "waiting"
            self._unreachable()
            with self.lock:
                if isinstance(self.target(), RemoteTarget):
                    self._back_off(state, privacy=privacy)
                self._waiting = {"reason": "folder_unavailable", "since_ms": self.clock_ms()}
            self._abandon()
        except EpochsExhausted as error:
            result, code, failure = "failed", "cloud_run_failed", error
            self._abandon()
            self._failed(started, code, "EpochsExhausted", privacy=privacy)
        except TargetFull as error:
            result, code, failure = "failed", error.code, error
            self._abandon()
            self._failed(started, code, str(error), privacy=privacy)
        except TargetBusy as error:
            result, code, failure = "failed", error.code, error
            self._failed(started, "cloud_run_failed", error.code, privacy=privacy)
        except CloudError as error:
            result, code, failure = "failed", error.code, error
            self._abandon()
            if error.code in _BLOCKING:
                self._attend(error.code, str(error))
                with self.lock:
                    if self.state is not None:
                        self.state.last_run = self._last_run(started, result, code, runner)
                        self.save_state()
            else:
                self._failed(started, error.code, None, privacy=privacy)
        except QuoteMemError:
            result = "waiting"
            with self.lock:
                self._waiting = {"reason": "store_starting", "since_ms": self.clock_ms()}
        except (OSError, sqlite3.Error, BlobMissing, SealBroken, ValueError) as error:
            result, code, failure = "failed", "cloud_run_failed", error
            self._abandon()
            name = type(error).__name__
            if isinstance(error, OSError) and error.errno is not None:
                name = errno.errorcode.get(error.errno, name)
            self._failed(started, code, name, privacy=privacy)
        else:
            self._succeeded()
        finally:
            self.files.clear_staging()
            with self.lock:
                if result in ("ok", "cancelled", "aborted") and self.state is not None \
                        and kind != "check":
                    self.state.last_run = self._last_run(started, result, code, runner)
                    self.save_state()
                if result != "waiting":
                    self._waiting = None
                if asked and result == "waiting":
                    self._queued = True  # "Sync now" runs as soon as the wait ends.
                elif asked and kind == "check" and result == "ok":
                    self._queued = True  # The folder is fixed: the copy asked for follows.
                    self._wake.set()
                self._running = None
                if self._queued_after:
                    self._queued, self._queued_after = True, False
                    self._wake.set()

        if result != "waiting":
            self._unreached = False
        if result == "ok":
            service_log.work(service_log.Place.CLOUD, done=runner.uploaded_chunks)
        elif failure is not None and not (kind == "check" and code == attention):
            # The look at a refused folder, once a minute, repeats no refusal.
            service_log.fault(service_log.Place.CLOUD, failure)

    def _succeeded(self) -> None:
        """After a run that finished: clear the failures in a row, a run's attention and the
        changes flag."""
        fingerprint_now = self.current_fingerprint()
        with self.lock:
            state = self.state
            if state is None:
                return
            if state.failures or state.retry_at_ms is not None:
                state.failures = 0
                state.retry_at_ms = None
                self.save_state()
            attention = state.attention
            if attention is not None and attention["code"] in (
                    "cloud_run_failed", "cloud_folder_full", "storage_full",
                    "cloud_waiting_long", "cloud_folder_not_writable"):
                state.attention = None
                self.save_state()
            repair = "cloud_store_needs_repair"
            repair_files = [] if state.copy is None else state.copy.repair_files
            if repair_files and (state.attention is None or state.attention["code"] == repair):
                detail = ", ".join(repair_files)
                if state.attention is None or state.attention["detail"] != detail:
                    message = f"{CloudError(repair)}. {repair_instructions(repair_files)}"
                    updated = self._attention_document(repair, message, detail=detail)
                    if state.attention is not None:
                        updated["since_ms"] = state.attention["since_ms"]
                    state.attention = updated
                    self.save_state()
            elif not repair_files and state.attention is not None and \
                    state.attention["code"] == repair:
                state.attention = None
                self.save_state()
            self._changes = state.copy is not None and fingerprint_now is not None \
                and fingerprint_now != state.copy.fingerprint

    def _waited(self, reason: str) -> None:
        now = self.clock_ms()
        with self.lock:
            state = self.state
            assert state is not None
            if self._waiting is None or self._waiting["reason"] != reason:
                self._waiting = {"reason": reason, "since_ms": now}
            since = state.privacy_wait_since_ms
            long_wait = reason in ("forget_open", "scrub_pending") and since is not None \
                and now - since >= PRIVACY_WAIT_MS
        if long_wait:
            self._attend("cloud_waiting_long")

    def _abandon(self) -> None:
        """A rotation's epoch that did not commit joins ``pending_delete``."""
        with self.lock:
            state = self.state
            if state is None or state.rotation is None or state.rotation.to is None:
                return
            head = None if state.head is None else state.head.epoch
            if state.rotation.to != head and state.rotation.to not in state.pending_delete:
                state.pending_delete.append(state.rotation.to)
            state.rotation.to = None
            self.save_state()

    def _steps(self, runner: Runner) -> None:
        """What one run does, after the head is classified (``runner``'s docstring)."""
        state, settings, keys = self.state, self.settings, self.keys
        assert state is not None and settings is not None and keys is not None
        target = runner.target
        reupload = self._reupload
        if state.first_copy or reupload:
            runner.ensure_root()
        target.sweep_temporary(TEMPORARY_AGE_SECONDS)
        seen = runner.see()
        if seen.kind in ("damaged", "foreign"):
            rotation = state.rotation
            if rotation is not None or state.pending_delete:
                # The head cannot be trusted, but a forget's purge needs no head: this
                # device's own epochs go; the head stays as it is.
                runner.purge_owned(receipt=None if rotation is None or rotation.purged
                                   else new_receipt(rotation.reason, rotation.users,
                                                    self.clock_ms()))
                with self.lock:
                    state.rotation = None
                    if state.pending_delete:
                        # Epochs it cannot prove its own stay pending: the purge is tried
                        # again after the backoff, not at every tick.
                        self._back_off(state, privacy=True)
                    self.save_state()
            if seen.kind == "foreign":
                raise CloudError("cloud_folder_foreign")
            if not reupload:
                raise CloudError("cloud_copy_damaged")
            # "Make a new copy here": the unreadable head goes; the folder is this store's.
            runner.purge_owned(receipt=None)
            if not target.cas_head(seen.raw, None):
                raise CloudError("cloud_copy_damaged")
            seen = Seen(None, None, "missing")
        if seen.kind == "conflict":
            raise CloudError("cloud_takeover_conflict")
        if seen.kind == "replaced":
            self._replaced(seen)
            raise Removed
        if seen.kind == "missing" and not reupload and keys.takeover is None \
                and state.pending_delete:
            # A purge-only rotation swapped the head to nothing, then stopped (a crash):
            # its purge finishes before anything else.
            intended = state.head is not None and state.head.epoch in state.pending_delete
            if intended:
                runner.recover(None)
                with self.lock:
                    state.head = None
                    state.copy = None
                    self.save_state()
                seen = Seen(None, None, "none")
            else:
                runner.purge_pending(None if state.head is None else state.head.epoch)
        if seen.kind == "missing":
            if not reupload:
                raise CloudError("cloud_copy_missing")
            with self.lock:
                state.head = None
                state.copy = None
                keys.takeover = None
                self.save_keys()
                self.save_state()
            seen = Seen(None, None, "none")
        self._clear_folder_attention()
        if seen.kind == "adopt":
            runner.adopt(seen)
            seen = runner.see()
        elif seen.kind == "unkeyed":
            runner.adopt(seen)
            self.rotation_due("forget", [])
            seen = Seen(seen.raw, seen.head, "current")
        elif seen.kind == "older":
            runner.purge_all(seen.raw, receipt=new_receipt("older_copy", [], self.clock_ms()))
            seen = Seen(None, None, "none")
        if seen.kind == "takeover":
            if settings.paused:
                return
            snapshot = runner.snapshot()
            runner.new_epoch(snapshot, seen.raw,
                             receipt=new_receipt("takeover", [], self.clock_ms()))
            return
        head = seen.head if seen.kind == "current" else None
        runner.recover(head)
        if reupload:
            with self.lock:
                self._reupload = False
        if runner.kind == "check":
            return
        rotation = state.rotation
        if head is not None and rotation is not None:
            self._rotate(runner, seen, rotation, paused=settings.paused)
            return
        if head is None:
            if settings.paused:
                return
            runner.new_epoch(runner.snapshot(), None, receipt=None)
            return
        if runner.kind in ("rotation", "purge"):
            return
        runner.sync(seen)

    def _rotate(self, runner: Runner, seen: Seen, rotation: Rotation, *, paused: bool) -> None:
        def receipt(*, no_room: bool = False) -> dict[str, Any]:
            return new_receipt(rotation.reason, rotation.users, self.clock_ms(),
                               no_room=no_room)

        state = self.state
        assert state is not None
        if paused:
            runner.purge_all(seen.raw, receipt=receipt())
            with self.lock:
                state.rotation = None
                self.save_state()
            return
        try:
            snapshot = runner.snapshot()
        except Waited as waited:
            since = state.privacy_wait_since_ms
            if waited.reason in ("forget_open", "scrub_pending") and since is not None \
                    and self.clock_ms() - since >= PRIVACY_WAIT_MS:
                runner.purge_all(seen.raw, receipt=receipt())
                with self.lock:
                    rotation.purged = True
                    self.save_state()
            raise
        try:
            runner.new_epoch(snapshot, seen.raw,
                             receipt=None if rotation.purged else receipt())
        except TargetFull:
            self._abandon()
            runner.purge_all(seen.raw, receipt=receipt(no_room=True))
            with self.lock:
                rotation.purged = True
                self.save_state()
            runner.new_epoch(snapshot, None, receipt=None)
        except EpochsExhausted:
            # No new copy can be numbered; what was forgotten still leaves the folder.
            runner.purge_all(seen.raw, receipt=receipt())
            with self.lock:
                rotation.purged = True
                self.save_state()
            raise

    def _clear_folder_attention(self) -> None:
        with self.lock:
            state = self.state
            assert state is not None
            attention = state.attention
            if attention is not None and attention["code"] in (
                    *_BLOCKING, "cloud_folder_unavailable"):
                state.attention = None
                self.save_state()

    def _replaced(self, seen: Seen) -> None:
        with self.lock:
            state, keys = self.state, self.keys
            assert state is not None and keys is not None and seen.head is not None
            state.replaced = {"at_ms": self.clock_ms(), "device": b64u(seen.head.device)}
            keys.epochs = {}
            self.save_keys()
            self.save_state()

    def _turn_off(self) -> None:
        state = self.state
        assert state is not None and state.turning_off is not None
        keep = state.turning_off.get("keep_copy") is True
        kept = True
        with self.lock:
            if self._stop.is_set():
                return
            self._running = {"kind": "turn_off", "phase": "purge", "done_bytes": 0,
                             "total_bytes": 0, "started_at_ms": self.clock_ms(),
                             "queued": False}
        try:
            if not keep and state.replaced is None and self.settings is not None \
                    and self.keys is not None:
                # A replaced device never touches the folder: the copy is another's now.
                target = self.target()
                if not target.available():
                    root = copy_root(Path(self.settings.folder))
                    never = state.root_at_ms is None and state.highest_counter == 0
                    if never and Path(self.settings.folder).is_dir() and not root.exists():
                        kept = False  # Nothing was ever written.
                    else:
                        self._off_waits()
                        return
                else:
                    kept = not self._delete_copy(target)
        except Cancelled:
            return  # The shutdown budget ended; the next start finishes it.
        except TargetDenied as error:
            self._off_failed(error, error.code, str(error))
            return
        except TargetUnavailable:
            self._off_waits()
            return
        except OSError as error:
            name = errno.errorcode.get(error.errno, type(error).__name__) \
                if error.errno is not None else type(error).__name__
            self._off_failed(error, "cloud_run_failed", name)
            return
        except (CloudError, TargetBusy, TargetFull) as error:
            self._off_failed(error, "cloud_run_failed", type(error).__name__)
            return
        finally:
            with self.lock:
                self._running = None
        with self.lock:
            self.files.delete_keys()
            self.files.delete_settings()
            receipts = state.receipts
            self.state = State(enabled=False, receipts=receipts)
            self.state.receipt(new_receipt("kept" if kept else "turned_off", [],
                                           self.clock_ms()))
            self.keys = None
            self.settings = None
            self._target = None
            self._available = self._chosen_present = self._root = None
            self.save_state()

    def _off_waits(self) -> None:
        """A turn-off that waits for the folder; the user may keep the copy instead."""
        self._unreachable()
        with self.lock:
            self._available = False
        self._attend("cloud_folder_unavailable", action="turn_off")

    def _off_failed(self, error: Exception, code: str, detail: str) -> None:
        """A turn-off that could not delete the copy: tried again after a backoff, and the
        user may turn off keeping the copy instead."""
        with self.lock:
            state = self.state
            assert state is not None
            self._back_off(state, privacy=True)
            self.save_state()
        service_log.fault(service_log.Place.CLOUD, error)
        self._attend(code, detail=detail, action="turn_off")

    def _delete_copy(self, target: StorageTarget) -> bool:
        """Delete the copy when it is this device's; False when it is not (kept). Under a
        damaged or another device's head, this device's own epochs still go, and the rest
        only when nothing but this store's empty root is left."""
        keys = self.keys
        assert keys is not None
        runner = Runner(self, target, "turn_off")
        raw = target.read_head()
        if raw is not None:
            try:
                head: Head | None = read_head(raw)
            except CloudError:
                head = None
            if head is None or head.store_id != keys.store_id \
                    or head.device != runner.device.public:
                runner.purge_owned(receipt=None)
                if runner.listed_epochs() or marker_store(
                        target.read_marker()) != keys.store_id \
                        or not target.cas_head(raw, None):
                    return False
                target.destroy()
                return True
            if not target.cas_head(raw, None):
                return False
        elif marker_store(target.read_marker()) != keys.store_id:
                return False
        for epoch in sorted(runner.listed_epochs()):
            runner.purge_epoch(epoch)
        target.destroy()
        return True

    # Status ---------------------------------------------------------------------------------
    def _state_name(self) -> str:
        state, settings = self.state, self.settings
        if not self.enabled or state is None or settings is None:
            return "off"
        if state.replaced is not None:
            return "replaced"
        if self._running is not None and self._running.get("phase") == "upload":
            return "syncing"
        if state.attention is not None:
            return "attention"
        if settings.paused:
            return "paused"
        if self._running is not None or self._waiting is not None or state.turning_off:
            return "syncing" if self._running is not None else "waiting"
        if state.head is None:
            # No copy yet: it is being started, or it waits for its next try.
            retrying = state.retry_at_ms is not None and not self._queued
            return "waiting" if self._waiting is not None or retrying else "syncing"
        return "ok"

    def summary(self) -> dict[str, object]:
        """The cloud section of ``/agent/status``, the console overview and the tray: no path."""
        with self.lock:
            document = self.status()
            running = cast(dict[str, Any] | None, document["running"])
            progress = None
            if running is not None and running.get("total_bytes"):
                progress = min(1.0, running["done_bytes"] / running["total_bytes"])
            attention = cast(dict[str, Any] | None, document["attention"])
            return {"enabled": document["enabled"], "state": document["state"],
                    "mode": document["mode"], "last_success_ms": document["last_success_ms"],
                    "progress": progress,
                    "attention": None if attention is None else attention["code"],
                    "rotation_pending": document["rotation_pending"]}

    def status(self) -> dict[str, object]:
        """The status document (cached facts only; never the folder)."""
        with self.lock:
            state, settings, keys = self.state, self.settings, self.keys
            enabled = self.enabled
            receipts = [] if state is None else [
                {name: receipt.get(name) for name in (
                    "id", "kind", "at_ms", "users", "from_epochs", "to_epoch", "purged_at_ms",
                    "no_room")} for receipt in state.receipts[:STATUS_RECEIPTS]]
            if not enabled or state is None or settings is None or keys is None:
                attention = None if state is None else state.attention
                return {"enabled": False, "state": "off", "folder": None, "root": None,
                        "folder_available": None, "folder_free_bytes": None,
                        "same_disk": None, "mode": None, "paused": False,
                        "last_success_ms": None, "next_due_ms": None, "changes_waiting": False,
                        "copy": None, "epoch_since_ms": None, "recovery_set_at_ms": None,
                        "running": None if state is None or state.turning_off is None else {
                            "kind": "turn_off", "phase": "purge", "done_bytes": 0,
                            "total_bytes": 0, "started_at_ms": state.turning_off["at_ms"],
                            "queued": False},
                        "waiting": None, "rotation_pending": False, "recovery_pending": False,
                        "attention": attention, "last_run": None if state is None
                        else state.last_run, "compact_advised": False, "receipts": receipts,
                        "restore_command": None}
            interval = INTERVALS[settings.mode]
            next_due = None
            if interval is not None and not settings.paused and state.replaced is None \
                    and state.last_success_ms is not None:
                next_due = state.last_success_ms + interval
            running = None if self._running is None else {
                **self._running, "queued": self._queued or self._queued_after}
            # A turn-off that failed waits for its next try (or the user's keep_copy).
            off_failed = state.turning_off is not None and self._running is None \
                and state.attention is not None
            if state.turning_off is not None and not off_failed:
                running = {"kind": "turn_off", "phase": "purge", "done_bytes": 0,
                           "total_bytes": 0, "started_at_ms": state.turning_off["at_ms"],
                           "queued": False}
            head = state.head
            copy = None if head is None or state.copy is None else {
                "epoch": head.epoch, "generation": head.generation, "counter": head.counter,
                "bytes": state.copy.bytes, "taken_at_ms": state.copy.taken_at_ms,
                "quiet": state.copy.quiet}
            attention = state.attention
            if attention is not None and attention["code"] == "cloud_store_needs_repair" \
                    and state.copy is not None and state.copy.repair_files:
                attention = {
                    **attention, "repair_commands": repair_commands(state.copy.repair_files),
                }
            pending = head is not None and (state.rotation is not None
                                            or bool(state.pending_delete))
            return {
                "enabled": True, "state": "attention" if off_failed else "syncing"
                if state.turning_off else self._state_name(),
                "folder": settings.folder, "root": self._root,
                **({"server": Server.parse(settings.folder).origin,
                    "account": Server.parse(settings.folder).name}
                   if settings.folder.startswith("https://") else {}),
                "folder_available": self._available, "folder_free_bytes": self._free,
                "same_disk": self._same_disk, "mode": settings.mode,
                "paused": settings.paused, "last_success_ms": state.last_success_ms,
                "next_due_ms": next_due, "changes_waiting": self._changes,
                "copy": copy, "epoch_since_ms": state.epoch_since_ms,
                "recovery_set_at_ms": keys.recovery_set_at_ms, "running": running,
                "waiting": None if self._waiting is None else dict(self._waiting),
                "rotation_pending": pending,
                "recovery_pending": head is not None and head.recovery_key_id is not None
                and head.recovery_key_id != keys.recovery_key_id,
                "attention": attention, "last_run": state.last_run,
                "compact_advised": self._compact_advised, "receipts": receipts,
                "restore_command": restore_command(settings.folder),
            }

    # Actions -----------------------------------------------------------------------------
    def approval_identity(self) -> CopyIdentity:
        """The copy an approval applies to, based on cached service state."""
        with self.lock:
            if not self.enabled or self.settings is None or self.keys is None:
                return None
            return self.keys.store_id, self.settings.folder, self.keys.recovery_key_id

    def places(self) -> dict[str, object]:
        return {"places": [place.document() for place in places()]}

    def check_folder(self, path: object) -> dict[str, object]:
        if not isinstance(path, str):
            raise CloudError("invalid_request", "path is a string")
        keys = self.keys
        return check_folder(path, self.data_dir,
                            store_id=None if keys is None or not self.enabled else keys.store_id)

    def _require_on(self) -> tuple[State, Settings, Keys]:
        state, settings, keys = self.state, self.settings, self.keys
        if not self.enabled or state is None or settings is None or keys is None:
            raise CloudError("cloud_off")
        return state, settings, keys

    def _draw(self, kind: str, path: str | None, mode: str | None,
              session_key: str | None) -> dict[str, object]:
        entropy = os.urandom(32)
        first = secrets.randbelow(24) + 1
        second = first
        while second == first:
            second = secrets.randbelow(24) + 1
        positions = sorted((first, second))
        setup_id = secrets.token_hex(16)
        listed = words.encode(entropy)
        with self.lock:
            self._pending = {"setup_id": setup_id, "kind": kind, "entropy": entropy,
                             "positions": positions, "expires": time.monotonic() + SETUP_SECONDS,
                             "attempts": SETUP_ATTEMPTS, "path": path, "mode": mode,
                             "session_key": session_key, "copy": self.approval_identity()}
        return {"setup_id": setup_id, "words": listed, "confirm_positions": positions,
                "expires_in_s": SETUP_SECONDS}

    def setup(self, path: object, mode: object, *, session_key: str | None = None,
              canonical_path: bool = False, invite: object = None) -> dict[str, object]:
        if self.enabled:
            raise CloudError("cloud_already_on")
        mode = "hourly" if mode is None else mode
        if mode not in MODES:
            raise CloudError("invalid_request", "mode is manual, 15min, hourly or daily")
        if invite is not None:
            server, token = Server.invite(invite)
            with self.lock:
                drawn = self._draw("setup", server.location, cast(str, mode), session_key)
                assert self._pending is not None
                self._pending["token"] = token
            return {**drawn, "path": server.location, "warnings": []}
        checked = self.check_folder(path)
        if not checked["ok"]:
            raise CloudError(cast(str, checked["code"]))
        if canonical_path and checked["path"] != path:
            raise CloudError("cloud_confirm_invalid")
        drawn = self._draw("setup", cast(str, checked["path"]), cast(str, mode), session_key)
        return {**drawn, "path": checked["path"], "warnings": checked["warnings"]}

    def _confirm(self, kind: str, setup_id: object, answers: object,
                 session_key: str | None) -> bytes:
        with self.lock:
            pending = self._pending
            if pending is None or pending["kind"] != kind or pending["setup_id"] != setup_id \
                    or pending["session_key"] != session_key \
                    or pending["copy"] != self.approval_identity() \
                    or time.monotonic() > pending["expires"]:
                self._pending = None if pending is not None and time.monotonic() > pending[
                    "expires"] else pending
                raise CloudError("cloud_setup_expired")
            if not isinstance(answers, dict):
                raise CloudError("invalid_request", "answers holds the two typed words")
            typed = cast(dict[str, object], answers)
            expected = words.encode(pending["entropy"])
            for position in cast(list[int], pending["positions"]):
                answer = typed.get(str(position))
                if not isinstance(answer, str) or not words.same_word(
                        answer, expected[position - 1]):
                    pending["attempts"] -= 1
                    if pending["attempts"] <= 0:
                        self._pending = None
                        raise CloudError("cloud_setup_expired")
                    raise CloudError("cloud_words_mismatch", position=position,
                                     attempts_left=pending["attempts"])
            self._pending = None
            return cast(bytes, pending["entropy"])

    def setup_confirm(self, setup_id: object, answers: object, *,
                      session_key: str | None = None) -> dict[str, object]:
        with self.lock:
            pending = self._pending
            if self.enabled:
                raise CloudError("cloud_already_on")
            path = None if pending is None else pending.get("path")
            mode = None if pending is None else pending.get("mode")
        entropy = self._confirm("setup", setup_id, answers, session_key)
        token = pending.get("token") if pending else None
        server = Server.parse(str(path)) if token else None
        checked = ({"ok": True, "path": path, "root": server.origin}
                   if server else self.check_folder(path))
        if not checked["ok"]:
            raise CloudError(cast(str, checked["code"]))
        if checked["path"] != path:
            raise CloudError("cloud_confirm_invalid")
        recovery = recovery_key(entropy)
        del entropy
        now = self.clock_ms()
        with self.lock:
            receipts = [] if self.state is None else self.state.receipts
            store_id, seed = secrets.token_hex(16), os.urandom(32)
            keys = Keys(store_id=store_id, device_seed=seed,
                        recovery_public=recovery.public, recovery_key_id=recovery.key_id,
                        recovery_set_at_ms=now, recovery_signing_public=recovery.signing_public,
                        certificates=[certificate(recovery, store_id=store_id,
                                                  device=DeviceKey(seed).public)])
            if server and isinstance(token, str):
                try:
                    RemoteTarget(server, keys).call(
                        "enroll", token.encode(), recovery=b64u(recovery.signing_public))
                except (TargetUnavailable, TargetFull):
                    raise CloudError("invalid_request",
                                     "Check the invitation and server connection") from None
            folder = cast(str, checked["path"])
            settings = Settings(folder=folder, mode=cast(Mode, mode), paused=False,
                                enabled_at_ms=now, mount_point=os.path.ismount(folder))
            state = State(enabled=True, store_id=keys.store_id, first_copy=True,
                          receipts=receipts)
            self.files.prepare()
            self.files.write_keys(keys)
            self.files.write_settings(settings)
            self.files.write_state(state)
            self.keys, self.settings, self.state = keys, settings, state
            self._target = None
            self._prepared = True
            self._reupload = False
            self._root = cast(str | None, checked["root"])
            self._chosen_present = True
        self.wake()
        return self.status()

    def setup_cancel(self, setup_id: object, *,
                     session_key: str | None = None) -> dict[str, object]:
        with self.lock:
            if self._pending is not None and self._pending["setup_id"] == setup_id \
                    and self._pending["session_key"] == session_key:
                self._pending = None
        return {"ok": True}

    def frequency(self, mode: object) -> dict[str, object]:
        if mode not in MODES:
            raise CloudError("invalid_request", "mode is manual, 15min, hourly or daily")
        with self.lock:
            state, settings, _ = self._require_on()
            if state.replaced is not None:
                raise CloudError("cloud_replaced")
            settings.mode = mode
            self._save_settings()
        self.wake()
        return self.status()

    def pause(self) -> dict[str, object]:
        with self.lock:
            _, settings, _ = self._require_on()
            settings.paused = True
            self._save_settings()
            if self._running is not None and self._running.get("kind") not in (
                    "purge", "turn_off"):
                self._cancel.set()
        self.wake()
        return self.status()

    def resume(self) -> dict[str, object]:
        with self.lock:
            _, settings, _ = self._require_on()
            settings.paused = False
            self._save_settings()
        self.wake()
        return self.status()

    def request_sync(self) -> dict[str, object]:
        """Sync now: a run at once, or one more after the current run (at most one queued)."""
        with self.lock:
            state, settings, _ = self._require_on()
            if state.replaced is not None:
                raise CloudError("cloud_replaced")
            if settings.paused:
                raise CloudError("cloud_paused")
            if self._running is not None:
                self._queued_after = True
                return {"accepted": True, "running": True, "queued": True}
            self._queued = True
            state.retry_at_ms = None
            waiting = self._waiting is not None
        self.wake()
        return {"accepted": True, "running": not waiting, "queued": waiting}

    def recovery_new(self, *, session_key: str | None = None) -> dict[str, object]:
        with self.lock:
            state, settings, _ = self._require_on()
            if state.replaced is not None:
                raise CloudError("cloud_replaced")
            if settings.paused:
                raise CloudError("cloud_paused")
        return self._draw("recovery", None, None, session_key)

    def recovery_confirm(self, setup_id: object, answers: object, *,
                         session_key: str | None = None) -> dict[str, object]:
        with self.lock:
            state, settings, _ = self._require_on()
            if state.replaced is not None:
                raise CloudError("cloud_replaced")
            if settings.paused:
                raise CloudError("cloud_paused")
        entropy = self._confirm("recovery", setup_id, answers, session_key)
        recovery = recovery_key(entropy)
        del entropy
        with self.lock:
            keys = self.keys
            assert keys is not None
            keys.recovery_public = recovery.public
            keys.recovery_key_id = recovery.key_id
            keys.recovery_set_at_ms = self.clock_ms()
            keys.recovery_signing_public = recovery.signing_public
            keys.certificates = [certificate(recovery, store_id=keys.store_id,
                                             device=DeviceKey(keys.device_seed).public),
                                 *keys.certificates][:MAX_CERTIFICATES]
            self.save_keys()
        if state.head is not None:
            self.rotation_due("recovery_key", [])
        self.wake()
        return self.status()

    def verify(self, text: object) -> dict[str, object]:
        """Check typed words against the copy in the folder; the words are never kept. A copy
        made by another release still answers: only a restore needs the same release."""
        self._require_on()
        if not isinstance(text, str):
            raise CloudError("invalid_request", "words is the typed text")
        try:
            recovery = recovery_key(words.decode(text))
        except words.RecoveryWordsError as error:
            raise CloudError("cloud_recovery_invalid", position=error.position) from None
        target = self.target()
        try:
            if not target.available():
                raise CloudError("cloud_folder_unavailable")
            raw = target.read_head()
            if raw is None:
                raise CloudError("cloud_copy_missing")
            head = read_head(raw)
            signed = check_manifest(target.get(head.manifest), head)
            epoch_key = recovery_epoch_key(signed, recovery)
            if not signed.certifies(recovery.signing_public):
                raise damaged(UNCERTIFIED)
            manifest = open_manifest(signed, epoch_key, target.get)
            keys = EpochKeys.derive(epoch_key, store_id=head.store_id,
                                    epoch=head.epoch)
            indexes = open_packs(keys, manifest, target.get)
            if not all(target.exists(pack_key(head.epoch, index.pack_id)) for index in indexes):
                raise CloudError("cloud_copy_incomplete")
            for _ in copy_pieces(keys, indexes, target.get):
                pass  # Each piece is checked against its id as it is read.
        except TargetUnavailable:
            raise CloudError("cloud_folder_unavailable") from None
        except BlobMissing:
            raise CloudError("cloud_copy_incomplete") from None
        return {"ok": True, "taken_at_ms": manifest.created_at_ms, "counter": head.counter}

    def disable(self, confirm: object, keep_copy: object) -> dict[str, object]:
        if confirm != "turn off" or not isinstance(keep_copy, bool):
            raise CloudError("invalid_request", 'confirm is "turn off" and keep_copy a boolean')
        with self.lock:
            state, _, _ = self._require_on()
            # The tick's cached facts: a hung network drive never holds this lock.
            unavailable = self._available is False or self._chosen_present is False
            attention = state.attention or {}
            if keep_copy and not (unavailable or state.replaced is not None
                                  or attention.get("code") == "cloud_folder_foreign"
                                  or attention.get("action") == "turn_off"):
                raise CloudError("invalid_request",
                                 "keep_copy is only for a folder that is unavailable, a "
                                 "replaced or foreign copy, or a copy that cannot be deleted")
            if not keep_copy and unavailable and state.replaced is None:
                raise CloudError("cloud_folder_unavailable")
            state.turning_off = {"keep_copy": keep_copy, "at_ms": self.clock_ms()}
            state.attention = None
            state.retry_at_ms = None
            self.save_state()
            self._cancel.set()
        self.wake()
        return self.status()

    def reupload(self) -> dict[str, object]:
        with self.lock:
            state, _, _ = self._require_on()
            attention = state.attention
            code = None if attention is None else attention.get("code")
            action = None if attention is None else attention.get("action")
            if not (code in ("cloud_copy_missing", "cloud_copy_damaged") or (
                    code == "cloud_folder_unavailable" and action == "reupload"
                    and self._chosen_present is True)):
                raise CloudError("cloud_not_needed")
            self._reupload = True
            state.attention = None
            state.retry_at_ms = None
            if code == "cloud_folder_unavailable":
                state.first_copy = True
                state.root_at_ms = None  # The user chose to make the root again.
            self.save_state()
        self.wake()
        return self.status()
