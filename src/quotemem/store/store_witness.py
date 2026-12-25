"""What ``memory.db`` itself says of its owner and its commit sequence, read past every cache.

The service keeps rows and SQLite keeps pages in memory. When the content of the database file
is replaced under a running service (another store or an earlier copy written over it), both
would go on showing the store that was, and the next write would mix the two. Each start
stores a Writer lease of its own and every change of what is read moves the commit sequence, so
these two rows tell whether the file still is the store this service left
(``Writer._prove_store``).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from quotemem.core.identity import control_id
from quotemem.core.platform_files import sqlite_uri

_LEASE, _SEQUENCE = "lease:writer", "commit_seq"


class StoreWitness:
    """Reads the two rows on a connection that keeps no page between two reads.

    The caller serializes the calls (the Writer mutex does).

    Args:
        database: The database file.
    """

    def __init__(self, database: Path) -> None:
        self._database = database
        self._connection: sqlite3.Connection | None = None

    def read(self, table: str) -> tuple[object, object]:
        """The stored Writer lease and commit sequence; None for a row that is not there.

        Args:
            table: The table of the Control rows.

        Raises:
            sqlite3.Error: The file did not answer, or it is no such database.
        """
        if self._connection is None:
            connection = sqlite3.connect(sqlite_uri(self._database), uri=True,
                                         isolation_level=None, check_same_thread=False)
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA cache_size=0")
            self._connection = connection
        # A Control's value is stored as the JSON text of its canonical JSON.
        found = {key: json.loads(json.loads(value)) for key, value in self._connection.execute(
            f'SELECT key, value FROM "{table}" WHERE object_id IN (?, ?)',
            (control_id(_LEASE), control_id(_SEQUENCE)))}
        return found.get(_LEASE), found.get(_SEQUENCE, {}).get("seq")

    def close(self) -> None:
        """Close the connection; a later read opens another one."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None
