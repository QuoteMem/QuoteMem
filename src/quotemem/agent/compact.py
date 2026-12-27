"""``quotemem compact``: rewrite a stopped store's database files without their free pages.

SQLite keeps a deleted row's bytes in the page it lay on until it reuses that page. A store
an earlier version wrote, before it zeroed deleted content, may therefore keep the words of
its forgets in pages it freed. Compaction rewrites each database file of the store
(``memory.db`` and ``hb-system.db``) with only its live rows, as ``VACUUM INTO`` writes it,
then puts the new file in the old one's place.

`rewrite_open` does the one thing of this that a running service can do itself, at the end of a
removal of kept privacy data (``agent.privacy_removal``): it writes the open file anew in
place.

The command runs only while no service owns the store (the owner lock), never by itself, and at
every step a stop leaves a usable store. It first removes what a stopped compaction left
(``records_scrub.remove_compaction_leftovers``) and keeps a marker while it runs
(``records_scrub.COMPACTING_NAME``, which ``quotemem doctor`` reads); then, for each file:

1. the free space of the data folder and of SQLite's temporary folder is checked against the
   size of the file and its log;
2. the new file is created empty and private to this user (``open_private_file``: mode 0600,
   or the user's own owner and ACL on Windows), as the store opens only such files;
   ``VACUUM INTO`` writes into it, its indexes are made anew from its rows, and it is checked
   (``integrity_check``, its privacy again) and flushed to disk;
3. the log is checkpointed into the old file and emptied (``wal_checkpoint(TRUNCATE)``), so
   that it is not read into the new one; a log that cannot be emptied stops it. Not before: a
   log that does not belong to the file, as beside a copy put back alone, would spoil it;
4. the new file replaces the old one in one rename (``os.replace``), and the folder is
   flushed.

So a compaction also repairs a file of which only an index is damaged, which no start opens
(``store.offline``). It is the person who asks for it: SQLite cannot tell a damaged index from
a damaged row, and what a damaged row says stays.

A stop before step 4 leaves the old file with all it held. The new file beside it holds every
live row the store had, and no later forget or erase reaches it, so the service's next start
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
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from quotemem.agent.settings import no_store
from quotemem.core.clock import now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.identity import canonical_json
from quotemem.core.platform_files import (
    exclusive_owner,
    open_private_file,
    own_new_files,
    sqlite_uri,
    validate_private_path,
)
from quotemem.core.storage_faults import UNREADABLE, damage_in, damaged, is_damage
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
    """One rewritten database file: its name, and its size in bytes before, with its log, and
    after."""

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
    """A connection that zeroes what it frees or moves, and so does the file it writes anew:
    VACUUM takes the setting from here. Else the first page of each table keeps the bytes of
    the rows that moved off it as the table grew, and no later forget or erase reaches them."""
    connection = sqlite3.connect(sqlite_uri(path), uri=True, isolation_level=None)
    connection.execute("PRAGMA secure_delete = ON")
    return connection


def _rewrite(workspace: Path, name: str, temp: Path) -> CompactedFile | None:
    database = workspace / name
    if not database.is_file():
        return None
    new = workspace / (name + COMPACT_SUFFIX)
    before = _size(database) + _size(workspace / (name + "-wal"))
    _check_space(workspace, before, "the data folder")
    _check_space(temp, before, "the temporary folder")
    try:
        # A file SQLite creates gets the process's default permissions; VACUUM INTO keeps
        # those of an existing empty file.
        os.close(open_private_file(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        with closing(_open_database(database)) as connection:
            # Else the log goes into the old file when the connection closes.
            connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
            journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
            connection.execute("VACUUM INTO ?", (str(new),))
        with closing(_open_database(new)) as connection:
            # VACUUM INTO copies an index as it is. A file that no one reads yet needs no
            # journal.
            connection.execute("PRAGMA journal_mode = OFF")
            try:
                connection.execute("REINDEX")
            except sqlite3.IntegrityError as error:
                raise damaged(name, "two rows have one key", "rebuild") from error
            if (found := damage_in(connection)) is not None:
                raise damaged(name, found, "rebuild")
            if journal == "wal":
                connection.execute("PRAGMA journal_mode = WAL")
        descriptor = open_private_file(new, os.O_RDWR)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        with closing(_open_database(database)) as connection:
            busy, frames, moved = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy or frames > 0 and moved != frames:
                raise QuoteMemError("workspace_locked", "The store's log could not be emptied")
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


def rewrite_open(database: Path) -> bool:
    """Rewrite the open database in one transaction while the caller holds the Writer.

    The new pages commit to the log. The caller copies them into the database
    and empties the log after it releases the Writer.

    Returns:
        False when a folder lacks room for it; nothing changed then.

    Raises:
        sqlite3.Error: When the file did not let it.
    """
    size = _size(database)
    try:
        _check_space(database.parent, size, "the data folder")
        _check_space(temp_directory(os.environ), size, "the temporary folder")
    except QuoteMemError:
        return False
    with closing(_open_database(database)) as connection:
        # A full rewrite can fill the log many times over its automatic checkpoint threshold.
        connection.execute("PRAGMA wal_autocheckpoint = 0")
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        connection.execute("VACUUM")
    return True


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
            folder lacks room, ``parity_mismatch`` for a file with more damage than an index's,
            ``workspace_unsafe`` when a new file would not be private to this user or a
            file a stopped compaction left cannot be removed.
    """
    workspace = data_dir.expanduser() / "workspace"
    if not (workspace / "memory.db").is_file():
        raise no_store(data_dir)
    temp = temp_directory(environment)
    done: list[CompactedFile] = []
    # On Windows the files SQLite creates beside the store are then owned by this user, as
    # the service's are, also under an elevated token.
    own_new_files()
    with exclusive_owner(workspace):
        remove_compaction_leftovers(workspace)
        _mark(workspace, now_ms())
        try:
            for name in DATABASES:
                try:
                    compacted = _rewrite(workspace, name, temp)
                except sqlite3.DatabaseError as error:
                    if not is_damage(error):
                        raise
                    raise damaged(name, UNREADABLE, "rebuild") from error
                if compacted is not None:
                    done.append(compacted)
            _record(workspace, now_ms())
        except BaseException:
            # A failure that is not a stop removes what this run wrote; a file it cannot
            # remove stays, with the marker, for the next start.
            with contextlib.suppress(QuoteMemError):
                remove_compaction_leftovers(workspace)
            raise
        (workspace / COMPACTING_NAME).unlink()
        _flush_folder(workspace)
    return done
