"""Flush the store's logs before publishing an opening or acknowledging writes.

Every connection of the store zeroes the content it deletes (``secure_delete``), but SQLite
writes each changed page to the write-ahead log as a new image and leaves the older images
there until it reuses the log. After a forget the log can still hold pages as they were
before it, with the forgotten words. ``LogCheckpoint.request`` copies the newest page images
into ``memory.db`` and truncates the log to zero bytes.

A checkpoint does not wait long. It cannot finish while a reader still reads an older
snapshot or another write is in progress; it then stops after ``BUSY_SECONDS`` and a
background thread tries again with growing pauses until it finishes or the store closes.
The store's start truncates a log a crash left behind, and SQLite empties and removes the
log when the store closes.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from quotemem.core import service_log
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file, sqlite_uri, sync_descriptor

BUSY_SECONDS = 0.05
"""How long one attempt waits for readers and a writer to finish before it stops."""
RETRY_FIRST_SECONDS = 0.1
"""The pause before the first background retry; each later pause doubles."""
RETRY_MAX_SECONDS = 5.0
"""The longest pause between background retries."""


def _flush_wal(database: Path, *, missing_ok: bool = False) -> int:
    """Flush without waiting for readers. Return the start of the flush, or zero if absent.

    With normal syncing, SQLite flushes the log before checkpointing and the database
    before reusing the log. Only the WAL needs a flush here. Opening and closing
    the database itself would release this process's SQLite locks on POSIX.
    """
    log = database.with_name(database.name + "-wal")
    try:
        descriptor = open_private_file(log, os.O_RDWR)
    except FileNotFoundError:
        if missing_ok:
            return 0
        raise
    try:
        before = time.monotonic_ns()
        sync_descriptor(descriptor)
        return before
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class CheckpointState:
    """What the checkpoints of a store achieved.

    Attributes:
        pending: Whether a requested checkpoint has not finished yet.
        truncations: How many checkpoints emptied the log since the store opened.
    """

    pending: bool
    truncations: int


class LogCheckpoint:
    """Checkpoint and truncate one SQLite database's write-ahead log on request.

    Args:
        database: The database file; its log is the ``-wal`` file beside it.
    """

    def __init__(self, database: Path) -> None:
        self._database = database
        self._flushing = threading.Lock()
        self._flushed_before = 0
        self._unflushed_registry: Path | None = None
        self._wake = threading.Condition(threading.Lock())
        self._connection: sqlite3.Connection | None = None
        self._thread: threading.Thread | None = None
        self._pending = False
        self._closed = False
        self._truncations = 0
        self._pause = RETRY_FIRST_SECONDS

    def flush_registry(self, database: Path, *, required: bool = False) -> None:
        """Flush the initial registry or a newly registered route.

        The initial flush can retry with the first Writer flush. A new route must
        be durable before the opening mark is published.
        """
        try:
            _flush_wal(database, missing_ok=not required)
        except (OSError, QuoteMemError) as error:
            if required:
                raise
            self._unflushed_registry = database
            service_log.fault(service_log.Place.SERVICE, error, file=LogCheckpoint)

    def flush(self) -> None:
        """Make commits through this call durable without checkpointing or blocking readers.

        Callers queued together share the next flush. A commit arriving during a
        flush must wait for another, even if the first one succeeded.
        """
        arrived = time.monotonic_ns()
        with self._flushing:
            if arrived < self._flushed_before:
                return
            if self._unflushed_registry is not None:
                _flush_wal(self._unflushed_registry)
                self._unflushed_registry = None
            self._flushed_before = _flush_wal(self._database)

    def request(self, *, wait: bool = True) -> bool:
        """Empty the log now, or have the background thread do it as soon as it can.

        Args:
            wait: Make one attempt before returning (it waits at most ``BUSY_SECONDS`` for
                others); False leaves every attempt to the background thread.

        Returns:
            True when this call emptied the log.
        """
        with self._wake:
            if self._closed:
                return False
            if wait and self._attempt():
                return True
            self._pending = True
            self._pause = RETRY_FIRST_SECONDS
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._retry, name="quotemem-log-checkpoint", daemon=True)
                self._thread.start()
            else:
                self._wake.notify_all()
            return False

    def state(self) -> CheckpointState:
        """Whether a checkpoint is still pending, and how many emptied the log."""
        with self._wake:
            return CheckpointState(self._pending, self._truncations)

    def close(self) -> None:
        """Stop the retries and close the connection; SQLite empties the log at the last close."""
        with self._wake:
            self._closed = True
            self._wake.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join()
        with self._wake:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def _attempt(self) -> bool:
        """One checkpoint that truncates the log; held under the condition's lock."""
        try:
            if self._connection is None:
                self._connection = sqlite3.connect(
                    sqlite_uri(self._database), uri=True, timeout=BUSY_SECONDS,
                    isolation_level=None, check_same_thread=False)
            row = self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        except sqlite3.Error as error:
            service_log.fault(service_log.Place.SERVICE, error, file=LogCheckpoint, told=True)
            return False
        if row is None or row[0] != 0:
            return False
        self._pending = False
        self._truncations += 1
        return True

    def _retry(self) -> None:
        with self._wake:
            try:
                while self._pending and not self._closed:
                    self._wake.wait(self._pause)
                    if self._closed or not self._pending or self._attempt():
                        break
                    self._pause = min(self._pause * 2, RETRY_MAX_SECONDS)
            finally:
                self._thread = None
