"""Published store forms and the read-only decision shared by every way in."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, cast

from quotemem.core.errors import OtherRelease, QuoteMemError
from quotemem.core.platform_files import (
    OWNER_LOCK_NAME,
    exclusive_owner,
    open_regular_file,
    sqlite_uri,
    storage_path,
    validate_private_path,
)
from quotemem.core.storage_faults import damage_in, damaged, is_damage

STORE_BINDING: Final = "binding:workspace"
type State = Literal["empty", "older", "current", "newer", "unknown"]


@dataclass(frozen=True)
class Step:
    """A transition on an unpublished copy, with both endpoints checked."""

    source: int
    target: int
    apply: Callable[[sqlite3.Connection, int], None]


@dataclass(frozen=True)
class Form:
    """The physical fingerprints are in dimension order, 1024 then 2048."""

    number: int
    releases: tuple[str, ...]
    fingerprints: tuple[str, str]
    judge: int
    step: Step | None

    def fingerprint(self, dimension: int) -> str:
        """Return the published physical declaration of this dimension."""
        return self.fingerprints[(1024, 2048).index(dimension)]


def _expand(connection: sqlite3.Connection, dimension: int) -> None:
    from quotemem.store.upgrade import expand_revision

    expand_revision(connection, dimension)


def _number(connection: sqlite3.Connection, dimension: int) -> None:
    from quotemem.store.upgrade import number_binding

    number_binding(connection, dimension)


_PERSON: Final = (
    "b2aab4937982a88a660c197a79b8e55527230e286e3c491a4d117c9cb90468e8",
    "4cadd862b36ca651993fdbf4b67b7bf8a273be7c96a36797d54078646d09a9e7",
)
FORMS: Final = (
    Form(1, ("0.6.1", "0.6.2", "0.6.4", "0.6.5", "0.6.6", "0.6.7"), (
        "45a7a71f696aa7f77192f8b73bd1dc197c803d0491da7eed3b72e238eb5e9673",
        "e4e0d953aacbabb6f1e62ff6a9198c59c3d50f94f124e2a16daeb14f5ebcc84d",
    ), 14, Step(1, 2, _expand)),
    Form(2, ("0.6.9",), _PERSON, 15, Step(2, 3, _number)),
    Form(3, ("0.7.0",), _PERSON, 15, None),
)
NEWEST: Final = FORMS[-1].number


def stored_object(raw: object) -> dict[str, Any]:
    """HB stores a JSON column directly or as a JSON string."""
    try:
        for _ in range(2):
            if isinstance(raw, str):
                raw = json.loads(raw)
    except ValueError:
        return {}
    return cast(dict[str, Any], raw) if isinstance(raw, dict) else {}


def identify(connection: sqlite3.Connection) -> tuple[int, State]:
    """Read only the workspace and job pins, including an interrupted first start."""
    from quotemem.providers.config import AGENT_JOB_ID

    job = f"job:{AGENT_JOB_ID}"
    try:
        pairs = connection.execute(
            'SELECT "key", "value" FROM agent_memory_control NOT INDEXED '
            'WHERE "key" IN (?, ?) LIMIT 3', (STORE_BINDING, job),
        ).fetchall()
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode != sqlite3.SQLITE_ERROR:
            raise
        return 0, "unknown"
    pins = dict(pairs)
    if len(pins) != len(pairs) or STORE_BINDING not in pins:
        return 0, "unknown"
    fields = stored_object(pins[STORE_BINDING])
    number = fields.get("store_form", 0)
    if type(number) is not int or ("store_form" in fields and number < 3):
        return 0, "unknown"
    if number > NEWEST:
        return number, "newer"
    dimension = fields.get("embedding_dimension")
    if type(dimension) is not int or dimension not in (1024, 2048):
        return 0, "unknown"
    revision = None
    if job in pins:
        match stored_object(pins[job]):
            case {"provider_bindings": {"judge": {"schema_revision": int(value)}}}:
                revision = value
            case _:
                return 0, "unknown"
        if revision > FORMS[-1].judge:
            return number, "newer"
    for form in FORMS:
        if (number == (form.number if form.number >= 3 else 0)
                and fields.get("schema_fingerprint") == form.fingerprint(dimension)
                and revision in (None, form.judge)):
            return form.number, "current" if form.number == NEWEST else "older"
    return 0, "unknown"


def _unbound(connection: sqlite3.Connection) -> bool:
    """Only bootstrap may decide whether to discard an incomplete first start."""
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_memory_control'"
    ).fetchone():
        return True
    return not connection.execute(
        "SELECT 1 FROM agent_memory_control NOT INDEXED LIMIT 1").fetchone()


def require_form(connection: sqlite3.Connection, *, starting: bool = False) -> None:
    """Admit a current store, or a known predecessor at service start."""
    _, state = identify(connection)
    if state == "current" or (starting and state == "older"):
        return
    if state == "newer":
        raise OtherRelease(OtherRelease.newer)
    if state == "older":
        raise OtherRelease(OtherRelease.older)
    if not starting or not _unbound(connection):
        raise OtherRelease()


@contextmanager
def snapshot(database: Path) -> Iterator[sqlite3.Connection]:
    """Read a committed SQLite snapshot without creating or changing a WAL index."""
    wal = database.with_name(database.name + "-wal")
    logged = wal.is_file() and wal.stat().st_size > 0
    uri = sqlite_uri(database, "mode=ro" if logged else "immutable=1", private_wal=logged)
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        try:
            if logged:
                connection.execute("PRAGMA locking_mode = EXCLUSIVE")
            connection.execute("PRAGMA query_only = ON")
            yield connection
        except sqlite3.DatabaseError as error:
            if is_damage(error) and (found := damage_in(connection)) is not None:
                raise damaged(database.name, found) from error
            raise


@contextmanager
def reading(workspace: Path, *, starting: bool = False) -> Iterator[sqlite3.Connection]:
    """Hold the stopped store through a command's last read."""
    validate_private_path(workspace.parent, directory=True)
    database = workspace / "memory.db"
    has_lock = os.path.lexists(workspace / OWNER_LOCK_NAME)
    if not has_lock:
        validate_private_path(workspace, directory=True)
    with exclusive_owner(workspace) if has_lock else nullcontext():
        validate_private_path(database)
        wal = workspace / "memory.db-wal"
        if os.path.lexists(wal):
            validate_private_path(wal)
        with snapshot(database) as connection:
            if not has_lock:
                require_form(connection, starting=starting)
                if not starting or (wal.is_file() and wal.stat().st_size):
                    raise QuoteMemError("reference_missing", "The store has no owner lock")
            yield connection


def _space(workspace: Path) -> int:
    """Allow two complete snapshots and room to checkpoint the old log."""
    wal = workspace / "memory.db-wal"
    log = wal.stat().st_size if wal.is_file() else 0
    from quotemem.store.records_scrub import COMPACT_SUFFIX

    size = (workspace / "memory.db").stat().st_size
    # Startup removes these two scratch files before the second space check. Count only
    # allocated blocks, up to one snapshot per file, after a stop partway through a copy.
    reclaimed = 0
    for name in ("memory.db", "hb-system.db"):
        try:
            held = (workspace / (name + COMPACT_SUFFIX)).lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(held.st_mode) and held.st_nlink == 1:
            allocated = getattr(held, "st_blocks", (held.st_size // 512)) * 512
            reclaimed += min(allocated, size + log)
    return 2 * size + 3 * log + 16 * 1024**2 - reclaimed


def check_space(workspace: Path, connection: sqlite3.Connection) -> None:
    """Check before setup writes and again while holding the startup lock."""
    if identify(connection)[1] == "older" and shutil.disk_usage(workspace).free < _space(workspace):
        raise QuoteMemError("storage_full", "The disk lacks room to upgrade the store")


def report(data_dir: Path) -> dict[str, int | str]:
    """Inspect without changing permissions, taking ownership or reading business rows."""
    folder = storage_path(data_dir.expanduser().absolute())
    root = folder / "workspace"
    database = root / "memory.db"
    number, state, free, needed = 0, "unknown", 0, 0
    undo = False
    try:
        parent = next(path for path in (root, *root.parents) if path.exists())
        free = shutil.disk_usage(parent).free
        if any(path.is_symlink() or path.is_junction() for path in (folder, root)):
            raise ValueError("Store directory is a link")
        if not os.path.lexists(database):
            if not any(os.path.lexists(root / name) for name in (
                    "memory.db-wal", "memory.db-shm", "hb-system.db", "service-place")):
                state = "empty"
        else:
            for path in (database, root / "memory.db-wal"):
                if os.path.lexists(path):
                    os.close(open_regular_file(path, os.O_RDONLY))
            with snapshot(database) as connection:
                number, state = identify(connection)
            if state == "older":
                needed = _space(root)
            elif state == "current":
                from quotemem.store.upgrade import pending_upgrade

                undo = pending_upgrade(root) is not None
    except (OSError, ValueError, QuoteMemError, sqlite3.Error, StopIteration):
        number, state = 0, "unknown"
    return {"form": number, "newest": NEWEST, "state": state,
            "needs_bytes": needed, "free_bytes": free, "undo": undo}
