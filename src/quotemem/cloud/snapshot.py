"""A copy of the store at a quiet point, taken while the service keeps serving.

``AgentStore.cloud_snapshot`` runs `take` inside the runtime's request admission, so a
shutdown waits for it and no snapshot connection outlives the store. Under the Writer's
mutex (its lock only; no write scope) `take` checks, in order, that the store is quiet:

1. ``forget_open``: no forget or erasure turn is held or waited for and no accepted
   forget's withheld set is held (`ErasureGate.idle`), no scope has an erasure or
   maintenance fence, and no user is being deleted;
2. ``scrub_pending``: no forget's records scrub is queued;
3. ``add_open``: no Add owner holds a finalize lease, unless the wait for a quiet point
   began `QUIET_FORCE_SECONDS` ago; the copy then proceeds and is marked not quiet.

Still under the mutex it reads the privacy marks, ``commit_seq``, the compaction time and
the fingerprint, and opens one read-only connection per main database with a read
transaction. After the mutex is released, SQLite's backup copies each transaction's
snapshot in one step while the Writer commits (a page copy: page numbers are kept, so
unchanged page groups deduplicate between copies). Each staged copy then has its unused
database bytes cleared. Privacy conditions are never forced. Nothing here writes to the
store, checkpoints its log or vacuums it.

Right after the mutex is released the photos are checked against the store and copied. A
check at a state after the copied one is good enough for a copy (``prune_copy``), so a commit
between the two leaves no photo out. They come before the store's own pages, because every
later check moves their links on with the store. A newer quiet generation at the end
of the check is held until the staged photos say which generation they cover.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from quotemem.agent.media_vault import settled_through
from quotemem.agent.photos import prune_copy, shred_seq
from quotemem.cloud.formats import COPIED_FILES, IDENTITY_FILES, REQUIRED_IDENTITY, CloudError
from quotemem.cloud.sqlite_pages import ScrubResult, scrub_database
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file, sqlite_uri
from quotemem.store.erasure_gate import known_gate
from quotemem.store.records_scrub import compacted_at, queued_scopes, scrub_seq

QUIET_FORCE_SECONDS: Final = 1800
"""How long a copy waits for Adds in flight before it proceeds without a quiet point."""
STAGING_MARGIN: Final = 16 * 1_048_576
MAIN_DATABASES: Final = ("workspace/memory.db", "workspace/hb-system.db")
PHOTOS: Final = "console/photos.sqlite3"
SIDE_DATABASES: Final = ("secret-values.sqlite", "console/sources.sqlite3", PHOTOS)
FINGERPRINT_FILES: Final = (*MAIN_DATABASES, "workspace/memory.db-wal",
                            "workspace/hb-system.db-wal", *SIDE_DATABASES, *IDENTITY_FILES)
_PAGE: Final = 128
_PIECE: Final = 1_048_576


@dataclass(frozen=True)
class CloudCapture:
    """What a snapshot reads: the Writer, the workspace folder, whether a user is being
    deleted, and the trusted clock."""

    writer: Any
    root: Path
    deleting: Callable[[], bool]
    clock_ms: Callable[[], int]


@dataclass(frozen=True)
class StagedFile:
    """One database copied into staging."""

    path: str
    staged: Path
    size: int
    sha256: str


@dataclass(frozen=True)
class Snapshot:
    """A finished snapshot: the staged databases, the identity files' bytes and what was
    read under the mutex."""

    files: tuple[StagedFile, ...]
    identity: dict[str, bytes]
    marks: dict[str, tuple[int, int, int]]
    commit_seq: int
    compacted_at_ms: int | None
    scrubbed: int
    fingerprint: str
    quiet: bool
    binding: dict[str, object]
    taken_at_ms: int
    repair_files: tuple[str, ...] = ()

    @property
    def bytes(self) -> int:
        return sum(item.size for item in self.files) + sum(map(len, self.identity.values()))


@dataclass(frozen=True)
class Waiting:
    """The store is not quiet; ``reason`` is the first condition that failed."""

    reason: str


def _scope_rows(writer: Any) -> Iterator[dict[str, Any]]:
    reader = writer.indexed_reader()
    after: str | None = None
    while True:
        page = cast(list[dict[str, Any]], reader.scope_controls("scope", after=after,
                                                                limit=_PAGE))
        yield from page
        if len(page) < _PAGE:
            return
        after = cast(str, page[-1]["key"]).split(":", 1)[1]


def read_marks(writer: Any) -> dict[str, tuple[int, int, int]]:
    """Every user scope's erase epoch, tombstone sequence and consent epoch."""
    marks: dict[str, tuple[int, int, int]] = {}
    for row in _scope_rows(writer):
        if cast(dict[str, Any], row["value"]).get("scope_kind") != "user":
            continue
        scope = cast(str, row["key"]).split(":", 1)[1]
        erase, tombstones, consent = (writer.get_counter(f"{name}:{scope}")
                                      for name in ("erase_epoch", "tombstone_seq",
                                                   "consent_epoch"))
        marks[scope] = (erase, tombstones, consent)
    return marks


def user_of(writer: Any, scope_id: str) -> str | None:
    """The external user id of a user scope; None for another kind or an unknown scope."""
    row = writer.get_control(f"scope:{scope_id}")
    value = None if row is None else cast(dict[str, Any], row["value"])
    if value is None or value.get("scope_kind") != "user":
        return None
    raw = value.get("raw_external_id")
    return raw if isinstance(raw, str) else None


def _file_change(path: Path) -> list[int] | None:
    """A file's size and change time; None without it."""
    try:
        found = path.stat()
    except OSError:
        return None
    return [found.st_size, found.st_mtime_ns]


def file_changes(data_dir: Path) -> dict[str, list[int] | None]:
    """The size and change time of every file a copy reads."""
    return {name: _file_change(data_dir / name) for name in FINGERPRINT_FILES}


def fingerprint(commit_seq: int, changes: Mapping[str, list[int] | None]) -> str:
    """``commit_seq`` with `file_changes`: some writes (leases, scrub Controls) do not advance
    ``commit_seq``."""
    return hashlib.sha256(json.dumps([commit_seq, changes]).encode("utf-8")).hexdigest()[:32]


def quiet_reason(writer: Any, deleting: Callable[[], bool], *, now: int) -> str | None:
    """The first condition that keeps the store from being quiet; the caller holds the
    Writer's mutex."""
    gate = known_gate(writer)
    if (gate is not None and not gate.idle()) or deleting():
        return "forget_open"
    reader = writer.indexed_reader()
    for row in _scope_rows(writer):
        scope = cast(str, row["key"]).split(":", 1)[1]
        if reader.scope_fences(scope):
            return "forget_open"
    if queued_scopes(writer):
        return "scrub_pending"
    if reader.active_finalize_leases(limit=1):
        return "add_open"
    return None


def _json_file(path: Path) -> dict[str, Any]:
    try:
        value: object = json.loads(_read_private(path))
    except (OSError, ValueError):
        return {}
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _read_private(path: Path) -> bytes:
    descriptor = open_private_file(path, os.O_RDONLY)
    with os.fdopen(descriptor, "rb") as stream:
        return stream.read()


def binding(data_dir: Path, writer: Any, main_user: str | None = None) -> dict[str, object]:
    """What the copy's store is bound to (restore messages; checked after a restore)."""
    workspace = _json_file(data_dir / "workspace" / "workspace.json")
    providers = cast(dict[str, Any], workspace.get("providers") or {})
    agent = _json_file(data_dir / "agent.json")
    control = writer.get_control("binding:workspace")
    value = {} if control is None else cast(dict[str, Any], control["value"])
    return {"workspace_id": value.get("workspace_id"),
            "db_uuid": workspace.get("db_uuid"),
            "tenant_digest": value.get("tenant_digest"), "job_id": agent.get("job_id"),
            "embedding_model": agent.get("embedding_model"),
            "embedding_dimensions": agent.get("embedding_dimensions"),
            "add_mode": providers.get("add_mode"), "review": providers.get("review"),
            "main_user": main_user}


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while piece := stream.read(_PIECE):
            digest.update(piece)
    return digest.hexdigest()


def _backup(source: sqlite3.Connection, staged: Path) -> ScrubResult:
    os.close(open_private_file(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    target = sqlite3.connect(sqlite_uri(staged), uri=True)
    try:
        # Staging is discarded after an interrupted run and rebuilt before the next upload.
        target.execute("PRAGMA synchronous = OFF")
        # A side database has no pinned transaction. Yield its read lock
        # between steps so a forget can commit even while copying a large album.
        source.backup(target, pages=128)
    finally:
        target.close()
    return scrub_database(staged)


def _staged_file(name: str, staged: Path) -> StagedFile:
    return StagedFile(name, staged, staged.stat().st_size, _digest(staged))


def _uri(path: Path) -> str:
    return sqlite_uri(path, "mode=ro")


def staging_bytes(data_dir: Path) -> int:
    """Include side databases and the margin before staging any file."""
    return STAGING_MARGIN + sum(path.stat().st_size for name in (*MAIN_DATABASES, *SIDE_DATABASES)
                                if (path := data_dir / name).is_file())


@dataclass(frozen=True)
class _Generation:
    """The main databases and the metadata read at one commit."""

    seq: int
    time_ms: int
    marks: dict[str, tuple[int, int, int]]
    compacted: int | None
    scrubbed: int
    changes: dict[str, list[int] | None]
    bound: dict[str, object]
    databases: dict[str, sqlite3.Connection]


def take(capture: CloudCapture, *, data_dir: Path, staging: Path,
         add_wait_since_ms: int | None, main_user: str | None = None,
         settle_photos: Callable[[], object] | None = None) -> Snapshot | Waiting:
    """Snapshot the store into ``staging`` (an empty private folder), or say why it waits.

    Args:
        capture: The store's objects (``AgentStore.cloud_snapshot``).
        data_dir: The data folder.
        staging: Where the database copies go.
        add_wait_since_ms: When the current wait for Adds in flight began, if one did.
        main_user: The one user of the service; None with several.
        settle_photos: Checks the photos against the store (``SubjectPhotos.sweep``).

    Raises:
        CloudError: ``storage_full`` when the staging disk lacks the databases' sizes and
            16 MiB.
        sqlite3.OperationalError: When a side database stays busy past its timeout.
    """
    writer = capture.writer
    now = capture.clock_ms()
    repair_files: list[str] = []

    def pin(at: int) -> _Generation:
        """Hold a quiet generation and its metadata together under the Writer mutex."""
        databases: dict[str, sqlite3.Connection] = {}
        marks = read_marks(writer)
        seq = cast(int, writer.get_counter("commit_seq"))
        compacted = compacted_at(capture.root)
        scrubbed = scrub_seq(writer)
        changes = file_changes(data_dir)
        bound = binding(data_dir, writer, main_user)
        for name in MAIN_DATABASES:
            connection = sqlite3.connect(_uri(data_dir / name), uri=True,
                                         isolation_level=None, check_same_thread=False)
            databases[name] = readers.enter_context(closing(connection))
            connection.execute("BEGIN")
            connection.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        return _Generation(seq, at, marks, compacted, scrubbed, changes, bound, databases)

    def newer(expected: int | None = None) -> _Generation | None:
        with writer.mutex:
            seq = writer.get_counter("commit_seq")
            if seq <= first.seq or (expected is not None and seq != expected):
                return None
            later = capture.clock_ms()
            return pin(later) if quiet_reason(writer, capture.deleting, now=later) is None else None

    with ExitStack() as readers:
        with writer.mutex:
            reason = quiet_reason(writer, capture.deleting, now=now)
            forced = reason == "add_open" and add_wait_since_ms is not None \
                and now - add_wait_since_ms >= QUIET_FORCE_SECONDS * 1000
            if reason is not None and not forced:
                return Waiting(reason)
            first = pin(now)
        needed = staging_bytes(data_dir)
        ensure_private_directory(staging)
        if shutil.disk_usage(staging).free < needed:
            raise CloudError("storage_full", needed_bytes=needed,
                             free_bytes=shutil.disk_usage(staging).free)
        files: list[StagedFile] = []

        def stage(name: str, connection: sqlite3.Connection) -> Path:
            staged = staging / str(COPIED_FILES.index(name))
            if _backup(connection, staged).needs_repair:
                repair_files.append(name)
            return staged

        def stage_side(name: str) -> Path | None:
            path = data_dir / name
            if not path.is_file():
                return None
            with closing(sqlite3.connect(_uri(path), uri=True, timeout=5.0)) as connection:
                return stage(name, connection)

        if settle_photos is not None:
            with contextlib.suppress(OSError, RuntimeError, sqlite3.Error, QuoteMemError):
                settle_photos()
            first.changes[PHOTOS] = _file_change(data_dir / PHOTOS)
        # Saves can advance the store again during the album copy. Hold no album lock.
        checked = newer() if first.changes[PHOTOS] is not None else None
        photos = stage_side(PHOTOS)
        through = None if photos is None else settled_through(photos)
        selected = first
        if through is not None and through > first.seq:
            if checked is None or checked.seq != through:
                checked = newer(through)
            if checked is not None:
                selected = checked
                selected.changes[PHOTOS] = first.changes[PHOTOS]
                reason = None
        for name, connection in selected.databases.items():
            files.append(_staged_file(name, stage(name, connection)))
            connection.execute("COMMIT")
    scrubbed = selected.scrubbed
    for name in SIDE_DATABASES:
        staged = photos if name == PHOTOS else stage_side(name)
        if staged is None:
            continue
        if name == PHOTOS:
            # The copy's own count of shreds joins the store's (``agent.photos.shred_seq``),
            # then only photos settled at the marks and at or after the change count read with
            # the store stay in it.
            scrubbed += shred_seq(staged)
            prune_copy(staged, selected.marks, selected.seq, source=data_dir / name)
        files.append(_staged_file(name, staged))
    identity: dict[str, bytes] = {}
    for name in IDENTITY_FILES:
        path = data_dir / name
        if name in REQUIRED_IDENTITY or path.exists():
            identity[name] = _read_private(path)
    assert {item.path for item in files} <= set(COPIED_FILES)
    return Snapshot(tuple(files), identity, selected.marks, selected.seq, selected.compacted,
                    scrubbed, fingerprint(selected.seq, selected.changes), reason is None,
                    selected.bound, selected.time_ms,
                    tuple(repair_files))
