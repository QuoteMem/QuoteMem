"""One whole transaction in a small SQLite file of the service's own."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Commit what the body writes as one transaction, or undo all of it.

    The body's error is raised as it is. SQLite undoes a transaction itself when the disk is
    full or fails, so nothing may be left to undo: another ROLLBACK would then put its own
    refusal in the place of the disk's.

    Args:
        connection: A connection that begins no transaction by itself (``isolation_level`` None).
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
