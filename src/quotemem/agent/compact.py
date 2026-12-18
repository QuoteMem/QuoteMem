"""``quotemem compact``: rewrite a stopped store's database files without their free pages.

SQLite keeps a deleted row's bytes in the page it lay on until it reuses that page. A store
an earlier version wrote, before it zeroed deleted content, may therefore keep the words of
its forgets in pages it freed. Compaction rewrites each database file of the store
(``memory.db`` and ``hb-system.db``) with only its live rows, as ``VACUUM INTO`` writes it,
then puts the new file in the old one's place.

It runs only while no service owns the store (the owner lock), never by itself, and at every
step a stop leaves a usable store. It first removes what a stopped compaction left
(``records_scrub.remove_compaction_leftovers``) and keeps a marker while it runs
(``records_scrub.COMPACTING_NAME``, which ``quotemem doctor`` reads); then, for each file:

1. the log is checkpointed into the database file and emptied (``wal_checkpoint(TRUNCATE)``);
   a log that cannot be emptied stops it before anything is written;
2. the free space of the data folder and of SQLite's temporary folder is checked against the
   file's size;
3. the new file is created empty and private to this user (``open_private_file``: mode 0600,
   or the user's own owner and ACL on Windows), as the store opens only such files;
   ``VACUUM INTO`` writes into it, and it is checked (``integrity_check``, its privacy
   again) and flushed to disk;
4. the new file replaces the old one in one rename (``os.replace``), and the folder is
   flushed.

A stop before step 4 leaves the old file as it was. The new file beside it holds every live
row the store had, and no later forget or erase reaches it, so the service's next start
removes it with the marker before any database opens, as the next compaction does; a failure
that is not a stop removes them at once. A stop after step 4 leaves the new file. No log is
left beside a replaced file. Once both files are rewritten, ``records_scrub.COMPACTED_NAME``
records when, so that the service's status stops advising a compaction
(``records_scrub.scrub_status``), and the marker is removed.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json
from quotemem.core.platform_files import (
    exclusive_owner,
    open_private_file,
    own_new_files,
    sqlite_uri,
    validate_private_path,
)
from quotemem.store.records_scrub import (
    COMPACT_SUFFIX,
    COMPACTED_NAME,
    COMPACTING_NAME,
    remove_compaction_leftovers,
)

DATABASES: Final = ("memory.db", "hb-system.db")
"""The store's database files, in the order they are rewritten."""
MARGIN_BYTES: Final = 16 * 1024 * 1024
"""Free space kept beyond a file's size in each folder the rewrite writes to."""


@dataclass(frozen=True)
class CompactedFile:
    """One rewritten database file: its name and its size before and after, in bytes."""

    name: str
    before: int
    after: int


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def temp_directory(environment: Mapping[str, str]) -> Path:
    """The folder SQLite writes temporary files to: ``SQLITE_TMPDIR``, else the system's."""
    chosen = environment.get("SQLITE_TMPDIR")
    return Path(chosen) if chosen else Path(tempfile.gettempdir())


def _check_space(folder: Path, needed: int, what: str) -> None:
    free = shutil.disk_usage(folder).free
    if free < needed + MARGIN_BYTES:
        raise QuoteMemError(
            "storage_full",
            f"Compaction needs {needed + MARGIN_BYTES} free bytes in {what}; {free} are free")


def _flush_folder(folder: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _open_database(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(sqlite_uri(path), uri=True, isolation_level=None)


def _rewrite(workspace: Path, name: str, temp: Path) -> CompactedFile | None:
    database = workspace / name
    if not database.is_file():
        return None
    new = workspace / (name + COMPACT_SUFFIX)
    with closing(_open_database(database)) as connection:
        busy, frames, moved = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy or frames > 0 and moved != frames:
            raise QuoteMemError("workspace_locked", "The store's log could not be emptied")
        journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
    before = _size(database)
    _check_space(workspace, before, "the data folder")
    _check_space(temp, before, "the temporary folder")
    try:
        # A file SQLite creates gets the process's default permissions; VACUUM INTO keeps
        # those of an existing empty file.
        os.close(open_private_file(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        with closing(_open_database(database)) as connection:
            connection.execute("VACUUM INTO ?", (str(new),))
        with closing(_open_database(new)) as connection:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise QuoteMemError("parity_mismatch", "The rewritten store failed its check")
            if journal == "wal":
                connection.execute("PRAGMA journal_mode = WAL")
        descriptor = open_private_file(new, os.O_RDWR)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        for suffix in ("-wal", "-shm"):
            log = workspace / (name + suffix)
            if _size(log) > 0 and suffix == "-wal":
                raise QuoteMemError("workspace_locked", "The store's log filled again")
            log.unlink(missing_ok=True)
            (workspace / (name + COMPACT_SUFFIX + suffix)).unlink(missing_ok=True)
        validate_private_path(new)
        os.replace(new, database)
    except BaseException:
        new.unlink(missing_ok=True)
        raise
    _flush_folder(workspace)
    return CompactedFile(name, before, _size(database))


def _record(workspace: Path, when: int) -> None:
    """Record when the store was compacted: written private, flushed and renamed into place,
    so a reader finds the whole record or none."""
    pending = workspace / (COMPACTED_NAME + ".pending")
    pending.unlink(missing_ok=True)
    descriptor = open_private_file(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(canonical_json({"compacted_at": when}).encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, workspace / COMPACTED_NAME)
    _flush_folder(workspace)


def _mark(workspace: Path, when: int) -> None:
    """Keep the marker that a compaction runs, private and flushed, before any new file."""
    descriptor = open_private_file(workspace / COMPACTING_NAME,
                                   os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(canonical_json({"pid": os.getpid(), "started_at": when}).encode())
        stream.flush()
        os.fsync(stream.fileno())
    _flush_folder(workspace)


def compact_store(data_dir: Path, environment: Mapping[str, str]) -> list[CompactedFile]:
    """Rewrite the stopped store in ``data_dir`` without its free pages.

    Raises:
        QuoteMemError: ``reference_missing`` when no store is there, ``workspace_locked``
            while a service owns it or its log cannot be emptied, ``storage_full`` when a
            folder lacks room, ``parity_mismatch`` when a rewritten file fails its check,
            ``workspace_unsafe`` when a new file would not be private to this user or a
            file a stopped compaction left cannot be removed.
    """
    workspace = data_dir.expanduser() / "workspace"
    if not (workspace / "memory.db").is_file():
        raise QuoteMemError("reference_missing", "No QuoteMem store is in this data directory")
    temp = temp_directory(environment)
    done: list[CompactedFile] = []
    # On Windows the files SQLite creates beside the store are then owned by this user, as
    # the service's are, also under an elevated token.
    own_new_files()
    with exclusive_owner(workspace):
        remove_compaction_leftovers(workspace)
        _mark(workspace, time.time_ns() // 1_000_000)
        try:
            for name in DATABASES:
                compacted = _rewrite(workspace, name, temp)
                if compacted is not None:
                    done.append(compacted)
            _record(workspace, time.time_ns() // 1_000_000)
        except BaseException:
            # A failure that is not a stop removes what this run wrote; a file it cannot
            # remove stays, with the marker, for the next start.
            with contextlib.suppress(QuoteMemError):
                remove_compaction_leftovers(workspace)
            raise
        (workspace / COMPACTING_NAME).unlink()
        _flush_folder(workspace)
    return done
