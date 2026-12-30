"""Which tool saved each memory: the ``source`` of the memory list and the console's reads.

The store keeps what the user said, not which program sent it. The gateway knows both
halves when an Add succeeds: the tool the request comes from
(`quotemem.agent.console.clients.caller`: as the tool names itself, never a verified
identity; ``unknown`` for a request that says nothing of it) and, from the Add's items
(``/memory/add-items``), the memories the Add wrote or found. `MemorySources` keeps one
row per memory of a user: the tool's id and version, when the gateway received the Add
(``at_ms``), and what the Add did to that memory (``action``, the item's category):

- ``added``: the Add created the memory;
- ``corrected``: the Add wrote the memory as a correction or update of another, or revised
  it in place (its current statement is then the Add's);
- ``supplemented`` and ``unchanged``: the Add added support to a memory, or found it
  already stated.

A rejected or unresolved fact writes no row. Results are often read in another order than
the Adds ran: a tool that sends ``Prefer: respond-async`` reads its result later, and a
later Add may be read first. The store handles a user's Adds one at a time, in the order the
service received them, so every row keeps its Add's receipt stamp (`MemorySources.stamp`:
strictly increasing) and the row a memory keeps does not depend on the order the results
are read in:

- the newest Add that wrote the memory (``added`` or ``corrected``), whose statement is
  the current one;
- without one, the oldest Add that supported or restated it.

An Add the gateway acknowledged early (202) is kept as pending with its tool and receipt
stamp (`MemorySources.accepted`) until its result is read: by the resend that reads it
back, or by the next memory read or forget of its user (`MemorySources.pending`, the
least tried first); it is dropped unread after `PENDING_TTL_MS`. Each Add is recorded once.

Forgetting covers the rows. A row describes a memory only while the memory exists:
`MemorySources.settle` compares the user's forget mark in the store (``forget_mark``:
counters that every committed forget or erasure advances) with the mark it last
settled, and when they differ it asks the store which of the user's recorded memories
still exist (``existing_memories``: no forget took them) and drops every other row. The
gateway settles a user after answering every forget confirmation, repair, memory list read
and Add whose in-chat forget did something, checks the memories a detail read names before
it serves their ``source`` (`MemorySources.settle_memories`), and the service settles every
user every 30 seconds while it serves, so a forget that completed in the background, or
before a crash, is covered too. A list read serves only the rows of memories the store
lists, never one a forget took. Deleting a user drops all of the user's
rows (`MemorySources.drop_user`). A row written while the user is being settled, or from
items read before a forget, makes the next settle check the user again (``gen`` and the
recorded mark).

A tool's name may itself hold words a forget took. The gateway checks it before it is written,
and at every read (`Source.shown`), under the rule of `quotemem.core.tool_names`; `settle`
writes ``other`` for a kept name the user's forgets hide. So the rows of a user whose settled
mark is the store's (``seen``) hold no such name, which `read_sources` goes by.

The rows live in ``<data-dir>/console/sources.sqlite3`` (`SOURCES_FILE`): SQLite with a
rollback journal, every write one transaction (a crash leaves the last committed state),
``secure_delete`` on (deleted rows are zeroed in the database file; the rollback journal,
removed at each commit, is not), mode 600 in a private
directory, at most `MAX_ROWS` rows (the oldest go first), `MAX_PENDING` pending Adds and
`MAX_RECORDED` recorded Add keys. It holds user ids, memory ids, tool ids and versions,
times, actions, the session and request ids of pending Adds and a hash of each recorded
Add's ids: never a memory, quote or query. A file that cannot be read as this format is
started again. Memories written before it existed, or by the rebuild's replay, have no
row: their ``source`` is null.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final, Literal, Protocol, cast

from quotemem.agent.console.clients import UNKNOWN_CLIENT, valid_client
from quotemem.core import service_log
from quotemem.core.clock import now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file, sqlite_uri
from quotemem.core.sqlite_transaction import transaction
from quotemem.core.storage_faults import is_damage, storage_fault
from quotemem.core.tool_names import NameCheck, name_check, settled_tool, shown_tool, unchecked

type Action = Literal["added", "corrected", "supplemented", "unchanged"]
type Request = tuple[str, str, str]
"""One Add: ``(user_id, session_id, request_id)``."""

SOURCES_FILE: Final = Path("console") / "sources.sqlite3"
"""The rows' file, relative to the data directory."""
FORMAT_VERSION: Final = 3
_UNCHECKED_NAMES: Final = 2
"""The format whose rows may hold names that were never checked: every user is settled again."""
MAX_ROWS: Final = 1_000_000
MAX_PENDING: Final = 10_000
MAX_RECORDED: Final = 200_000
PENDING_TTL_MS: Final = 7 * 86_400_000
"""How long an acknowledged Add whose result was never read stays pending."""
_TRIM_EVERY: Final = 1024
_CHUNK: Final = 500
ACTIONS: Final[frozenset[str]] = frozenset({"added", "corrected", "supplemented", "unchanged"})
WRITING: Final[frozenset[str]] = frozenset({"added", "corrected"})
"""The actions whose Add wrote the memory's current statement."""
_STAMP_SCALE: Final = 1000
"""A receipt stamp is epoch milliseconds times this, plus a counter within the millisecond."""
_MEMORY_ID: Final = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}")
_SCHEMA: Final = (
    "CREATE TABLE memory_source (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
    "user_id TEXT NOT NULL, memory_id TEXT NOT NULL, client TEXT NOT NULL, version TEXT, "
    "received INTEGER NOT NULL, action TEXT NOT NULL, UNIQUE (user_id, memory_id))",
    "CREATE TABLE pending_add (user_id TEXT NOT NULL, session_id TEXT NOT NULL, "
    "request_id TEXT NOT NULL, client TEXT NOT NULL, version TEXT, "
    "received INTEGER NOT NULL, tries INTEGER NOT NULL DEFAULT 0, "
    "PRIMARY KEY (user_id, session_id, request_id)) WITHOUT ROWID",
    "CREATE INDEX pending_age ON pending_add (received)",
    "CREATE TABLE recorded_add (user_id TEXT NOT NULL, request_key TEXT NOT NULL, "
    "at_ms INTEGER NOT NULL, PRIMARY KEY (user_id, request_key)) WITHOUT ROWID",
    "CREATE INDEX recorded_age ON recorded_add (at_ms)",
    "CREATE TABLE source_user (user_id TEXT PRIMARY KEY, seen TEXT, "
    "gen INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID",
)
_TABLES: Final = ("memory_source", "pending_add", "recorded_add", "source_user")


@dataclass(frozen=True, slots=True)
class Source:
    """The Add behind one memory, as the tool that sent it named itself."""

    client: str
    version: str | None
    at_ms: int
    action: Action

    def document(self) -> dict[str, object]:
        """``{"client", "version", "at_ms", "action"}``: the ``source`` of one memory."""
        return {"client": self.client, "version": self.version, "at_ms": self.at_ms,
                "action": self.action}

    def shown(self, names: NameCheck) -> Source:
        """The source as it is shown under ``names`` (`shown_tool`)."""
        client, version = shown_tool(self.client, self.version, names)
        return replace(self, client=client, version=version)


@dataclass(frozen=True, slots=True)
class Pending:
    """One Add acknowledged before its result was known, with its receipt stamp."""

    request: Request
    client: str
    version: str | None
    received: int


class SourceStore(Protocol):
    """What settling reads from the memory store (``agent.admin.AgentStore``)."""

    @property
    def open(self) -> bool:
        """Whether the store can be read."""
        ...

    def forget_mark(self, user_id: str) -> tuple[int, int, int] | None:
        """Counters every committed forget of the user advances; None without a scope."""
        ...

    def existing_memories(self, user_id: str, memory_ids: Sequence[str]) -> frozenset[str]:
        """Which of ``memory_ids`` exist and no forget took."""
        ...

    def session_labels(self, user_id: str) -> Callable[[str], str | None]:
        """A label as the user's forgets leave it: None for one that holds their words, and
        for every label while a forget is being placed."""
        ...


def saved_memories(items: Sequence[Mapping[str, object]]) -> list[tuple[str, Action]]:
    """What one Add's items record: ``(memory_id, action)``, in item order.

    - An ``added`` item, and a ``history_corrected`` one (a new historical memory), created
      every memory it names.
    - A ``corrected`` item that ends memories (``target_memory_ids``) created each other
      memory it names; one that ends none revised its memory in place.
    - A ``supplemented`` or ``unchanged`` item names a memory that existed already.
    - A ``rejected`` or ``unresolved`` item records nothing.
    """
    saved: list[tuple[str, Action]] = []
    for item in items:
        category, code = item.get("category"), item.get("reason_code")
        memories = _ids(item.get("memory_ids"))
        targets = set(_ids(item.get("target_memory_ids")))
        if category == "added" or code == "history_corrected":
            saved.extend((memory, cast(Action, category)) for memory in memories)
        elif category == "corrected":
            saved.extend((memory, "corrected") for memory in memories if memory not in targets)
        elif category in ("supplemented", "unchanged"):
            saved.extend((memory, cast(Action, category)) for memory in memories)
    return saved


def _replaces(action: str, received: int, held_action: object, held_received: object) -> bool:
    """Whether an Add's row for a memory replaces the row the memory has.

    The newest Add that wrote the memory wins; without one, the oldest that supported or
    restated it. The answer does not depend on the order the two Adds are recorded in.
    """
    if held_action not in ACTIONS or type(held_received) is not int:
        return True
    if action in WRITING:
        return held_action not in WRITING or held_received < received
    return held_action not in WRITING and held_received > received


def _ids(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [entry for entry in cast(list[object], value)
            if isinstance(entry, str) and _MEMORY_ID.fullmatch(entry)]


def _mark_text(mark: tuple[int, ...] | None) -> str | None:
    return None if mark is None else ".".join(str(value) for value in mark)


def _request_key(session_id: str, request_id: str) -> str:
    return hashlib.sha256(
        b"quotemem-add\0" + session_id.encode("utf-8", errors="surrogatepass") + b"\0"
        + request_id.encode("utf-8", errors="surrogatepass")).hexdigest()


class MemorySources:
    """The tool behind each memory of each user; thread-safe (see the module docstring).

    Args:
        path: The SQLite file (`SOURCES_FILE` under the data directory), created on the
            first write; None keeps the rows in memory only.
        clock_ms: The wall clock in epoch milliseconds.
    """

    def __init__(self, path: Path | None, *,
                 clock_ms: Callable[[], int] = now_ms) -> None:
        self._path = path
        self._clock_ms = clock_ms
        self._lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None
        self._written = 0
        self._stamped = 0
        self._stamp_lock = threading.Lock()
        self.published: dict[tuple[str, str], Source] = {}

    # Connection ---------------------------------------------------------------------
    def _open(self, *, create: bool) -> sqlite3.Connection | None:
        """The connection (the lock is held); None when there is no file and ``create`` is
        false. A file that is not this format is started again."""
        if self._connection is not None:
            return self._connection
        path = self._path
        if path is not None and not create and not (path.exists() or path.is_symlink()):
            return None
        try:
            connection = self._connect()
        except (sqlite3.DatabaseError, QuoteMemError) as error:
            if path is None or storage_fault(error) is not None:
                raise
            if is_damage(error):
                service_log.fault(service_log.Place.STORE_DAMAGED, error, file=MemorySources)
            # Damaged or of another format: the rows are a convenience, start them again.
            for leftover in (path, path.with_name(path.name + "-journal")):
                leftover.unlink(missing_ok=True)
            connection = self._connect()
        self._connection = connection
        return connection

    def _connect(self) -> sqlite3.Connection:
        path = self._path
        if path is None:
            connection = sqlite3.connect(":memory:", isolation_level=None,
                                         check_same_thread=False)
        else:
            ensure_private_directory(path.parent)
            fresh = not (path.exists() or path.is_symlink())
            # Created (or checked) private and single-link before SQLite opens it; its
            # journal takes the same mode.
            os.close(open_private_file(path, (os.O_CREAT | os.O_EXCL | os.O_RDWR) if fresh
                                       else os.O_RDWR))
            connection = sqlite3.connect(sqlite_uri(path), uri=True, isolation_level=None,
                                         check_same_thread=False)
        try:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.execute("PRAGMA synchronous = FULL")
            known = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if not known - {"sqlite_sequence"}:
                with transaction(connection):
                    for statement in _SCHEMA:
                        connection.execute(statement)
                    connection.execute(f"PRAGMA user_version = {FORMAT_VERSION}")
            elif version not in (FORMAT_VERSION, _UNCHECKED_NAMES) or not set(_TABLES) <= known \
                    or connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("not a sources file of this format")
            elif version == _UNCHECKED_NAMES:
                with transaction(connection):
                    connection.execute("UPDATE source_user SET seen = NULL")
                    connection.execute(f"PRAGMA user_version = {FORMAT_VERSION}")
        except BaseException:
            connection.close()
            raise
        return connection

    def close(self) -> None:
        """Close the file; the next call opens it again."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def _write[T](self, operation: Callable[[sqlite3.Connection], T], *, create: bool = True,
                  ) -> T | None:
        """Run ``operation`` in one transaction (the lock is taken); None without a file."""
        with self._lock:
            connection = self._open(create=create)
            if connection is None:
                return None
            with transaction(connection):
                return operation(connection)

    def _read[T](self, operation: Callable[[sqlite3.Connection], T], empty: T) -> T:
        with self._lock:
            connection = self._open(create=False)
            return empty if connection is None else operation(connection)

    # Adds ---------------------------------------------------------------------------
    def stamp(self) -> int:
        """A receipt stamp for one Add the gateway received now: epoch milliseconds times
        1000 plus a counter, strictly increasing within this process (`Source.at_ms` is its
        millisecond). The store handles a user's Adds in the order they were received, so
        the stamps order them as the store did."""
        with self._stamp_lock:
            self._stamped = max(self._clock_ms() * _STAMP_SCALE, self._stamped + 1)
            return self._stamped

    def accepted(self, request: Request, client: str, version: str | None, *,
                 received: int | None = None) -> None:
        """Keep one Add acknowledged before its result was known, with its tool and receipt
        stamp (`stamp`; a new one when None).

        A resend acknowledged again keeps the first acknowledgement.
        """
        if not valid_client(client, version):
            client, version = UNKNOWN_CLIENT, None
        stamped = self.stamp() if received is None else received

        def write(connection: sqlite3.Connection) -> None:
            connection.execute(
                "INSERT OR IGNORE INTO pending_add (user_id, session_id, request_id, client, "
                "version, received) VALUES (?, ?, ?, ?, ?, ?)",
                (*request, client, version, stamped))
            excess = connection.execute("SELECT COUNT(*) FROM pending_add").fetchone()[0] \
                - MAX_PENDING
            if excess > 0:
                connection.execute(
                    "DELETE FROM pending_add WHERE (user_id, session_id, request_id) IN "
                    "(SELECT user_id, session_id, request_id FROM pending_add "
                    "ORDER BY received LIMIT ?)", (excess,))

        self._write(write)

    def recorded(self, request: Request, items: Sequence[Mapping[str, object]], *,
                 client: str, version: str | None,
                 mark: tuple[int, ...] | None, received: int | None = None) -> int:
        """Record what one completed Add saved; the number of rows written.

        Args:
            request: The Add.
            items: Its add-items (``category``, ``reason_code``, ``memory_ids``,
                ``target_memory_ids``), as `quotemem.agent.gateway.add_items` reads them.
            client: The tool the request named; a pending acknowledgement of the same
                Add names it instead, with its receipt stamp.
            version: The tool's version.
            mark: The user's forget mark read before ``items`` were read; None when unknown.
            received: The Add's receipt stamp (`stamp`); a new one when None.

        An Add recorded before is not recorded again. Each memory keeps the row of the newest
        Add that wrote it, else of the oldest that supported or restated it, by receipt stamp:
        whatever order the Adds are recorded in.
        """
        if not valid_client(client, version):
            client, version = UNKNOWN_CLIENT, None
        user_id, session_id, request_id = request
        stamped = self.stamp() if received is None else received
        now = self._clock_ms()
        saved = saved_memories(items)

        def write(connection: sqlite3.Connection) -> int:
            nonlocal client, version, stamped
            row = connection.execute(
                "SELECT client, version, received FROM pending_add WHERE user_id = ? AND "
                "session_id = ? AND request_id = ?", request).fetchone()
            if row is not None:
                connection.execute("DELETE FROM pending_add WHERE user_id = ? AND "
                                   "session_id = ? AND request_id = ?", request)
                if valid_client(row[0], row[1]) and type(row[2]) is int:
                    client, version, stamped = row[0], row[1], row[2]
            key = _request_key(session_id, request_id)
            if connection.execute("SELECT 1 FROM recorded_add WHERE user_id = ? AND "
                                  "request_key = ?", (user_id, key)).fetchone() is not None:
                return 0
            connection.execute("INSERT INTO recorded_add VALUES (?, ?, ?)", (user_id, key, now))
            written = 0
            for memory, action in saved:
                held = connection.execute(
                    "SELECT action, received FROM memory_source WHERE user_id = ? AND "
                    "memory_id = ?", (user_id, memory)).fetchone()
                if held is not None:
                    if not _replaces(action, stamped, held[0], held[1]):
                        continue
                    # Deleted and inserted again, so the row takes a new ``seq``.
                    connection.execute("DELETE FROM memory_source WHERE user_id = ? AND "
                                       "memory_id = ?", (user_id, memory))
                written += connection.execute(
                    "INSERT INTO memory_source (user_id, memory_id, client, version, received, "
                    "action) VALUES (?, ?, ?, ?, ?, ?)",
                    (user_id, memory, client, version, stamped, action)).rowcount
            if saved:
                # Items read before a forget that the user's settled mark already covers, or
                # rows written while a settle checks the user, make the next settle check again.
                connection.execute("INSERT OR IGNORE INTO source_user (user_id, seen, gen) "
                                   "VALUES (?, NULL, 0)", (user_id,))
                connection.execute(
                    "UPDATE source_user SET gen = gen + 1, seen = CASE WHEN ? IS NULL OR "
                    "seen IS NOT ? THEN NULL ELSE seen END WHERE user_id = ?",
                    (_mark_text(mark), _mark_text(mark), user_id))
            self._written += written + 1
            if self._written >= _TRIM_EVERY:
                self._written = 0
                _trim(connection)
            return written

        return self._write(write) or 0

    def pending(self, user_id: str, *, limit: int = 8) -> list[Pending]:
        """Up to ``limit`` of the user's acknowledged Adds still pending, after dropping the
        expired: the least tried first, then the oldest. Each one returned counts one try, so
        Adds that stay unfinished never hold every slot."""
        cutoff = (self._clock_ms() - PENDING_TTL_MS) * _STAMP_SCALE

        def write(connection: sqlite3.Connection) -> list[Pending]:
            connection.execute("DELETE FROM pending_add WHERE user_id = ? AND received < ?",
                               (user_id, cutoff))
            rows = connection.execute(
                "SELECT session_id, request_id, client, version, received FROM pending_add "
                "WHERE user_id = ? ORDER BY tries, received LIMIT ?", (user_id, limit)).fetchall()
            for row in rows:
                connection.execute("UPDATE pending_add SET tries = tries + 1 WHERE user_id = ? "
                                   "AND session_id = ? AND request_id = ?",
                                   (user_id, row[0], row[1]))
            return [Pending((user_id, row[0], row[1]), row[2], row[3], row[4]) for row in rows
                    if valid_client(row[2], row[3]) and type(row[4]) is int]

        return self._write(write, create=False) or []

    # Reads ---------------------------------------------------------------------------
    def lookup(self, user_id: str, memory_ids: Iterable[str]) -> dict[str, Source]:
        """The rows of ``memory_ids`` of the user that have one; unreadable rows are left out."""
        wanted = sorted(set(memory_ids))
        found = self._read(lambda connection: _rows(connection, user_id, wanted), {})
        if self.published:
            for memory in wanted:
                if source := self.published.get((user_id, memory)):
                    found.setdefault(memory, source)
        return found

    def users(self) -> list[str]:
        """The users that have rows or pending Adds."""
        return self._read(lambda connection: [row[0] for row in connection.execute(
            "SELECT user_id FROM source_user UNION SELECT user_id FROM pending_add "
            "ORDER BY 1")], [])

    # Forgetting ----------------------------------------------------------------------
    def drop_user(self, user_id: str) -> None:
        """Drop every row, pending Add and recorded Add of one user."""
        def write(connection: sqlite3.Connection) -> None:
            for table in _TABLES:
                connection.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))

        self._write(write, create=False)

    def settle(self, user_id: str, store: SourceStore) -> int:
        """Drop the user's rows of memories that no longer exist or that a forget took (the
        store's ``existing_memories``), and the names of tools the user's forgets hide
        (`_settle_names`); the rows dropped.

        No row is read again while the user's forget mark is the one last settled; the few
        pending Adds are, since one is written without a mark. A user the store holds no scope
        for loses every row.

        Raises:
            QuoteMemError: When the store cannot be read; nothing is dropped then.
        """
        state = self._read(lambda connection: connection.execute(
            "SELECT seen, gen, (SELECT MAX(seq) FROM memory_source WHERE user_id = ?) "
            "FROM source_user WHERE user_id = ?", (user_id, user_id)).fetchone(), None)
        self._settle_names("pending_add", user_id, store)
        if state is None:
            return 0
        mark = _mark_text(store.forget_mark(user_id))
        seen, generation, last = cast(tuple[str | None, int, int | None], tuple(state))
        if mark is not None and mark == seen:
            return 0
        recorded = self._read(lambda connection: [row[0] for row in connection.execute(
            "SELECT memory_id FROM memory_source WHERE user_id = ? AND seq <= ?",
            (user_id, last if last is not None else 0))], [])
        # Read after the mark: every memory a forget up to the mark took is gone by then.
        live: set[str] = set()
        for start in range(0, len(recorded), _CHUNK):
            live |= store.existing_memories(user_id, recorded[start:start + _CHUNK])
        stale = [(user_id, memory, last) for memory in recorded if memory not in live]
        named = self._settle_names("memory_source", user_id, store)

        def write(connection: sqlite3.Connection) -> int:
            # A row a later Add replaced (seq above ``last``) describes the memory anew.
            dropped = sum(connection.execute(
                "DELETE FROM memory_source WHERE user_id = ? AND memory_id = ? AND seq <= ?",
                row).rowcount for row in stale)
            connection.execute("UPDATE source_user SET seen = ? WHERE user_id = ? AND gen = ?",
                               (mark if named else None, user_id, generation))
            if mark is None:
                connection.execute("DELETE FROM recorded_add WHERE user_id = ?", (user_id,))
            if connection.execute("SELECT 1 FROM memory_source WHERE user_id = ? LIMIT 1",
                                  (user_id,)).fetchone() is None:
                connection.execute("DELETE FROM source_user WHERE user_id = ?", (user_id,))
            return dropped

        return self._write(write, create=False) or 0

    def _settle_names(self, table: Literal["memory_source", "pending_add"], user_id: str,
                      store: SourceStore) -> bool:
        """Write each tool of the user's rows as it may be kept (`settled_tool`); whether every
        name could be checked now."""
        kept = self._read(lambda connection: cast(list[tuple[str, str | None]], connection.execute(
            f"SELECT DISTINCT client, version FROM {table} WHERE user_id = ?",
            (user_id,)).fetchall()), [])
        found: list[NameCheck] = []

        def check(name: str) -> bool | None:
            if not found:
                found.append(name_check(store.session_labels(user_id)))
            return found[0](name)

        settled = [settled_tool(*tool, check) for tool in kept]
        changed = [(*now, user_id, *tool) for tool, now in zip(kept, settled, strict=True)
                   if now != tool]
        if changed:
            self._write(lambda connection: connection.executemany(
                f"UPDATE {table} SET client = ?, version = ? "
                "WHERE user_id = ? AND client = ? AND version IS ?", changed), create=False)
        return found != [unchecked]

    def settle_memories(self, user_id: str, store: SourceStore,
                        memory_ids: Iterable[str]) -> int:
        """Drop the rows of those of ``memory_ids`` that no longer exist or that a forget
        took, whatever the user's forget mark; the rows dropped. One store read per
        `_CHUNK` recorded ids, so a read that names a few memories checks only those.

        Raises:
            QuoteMemError: When the store cannot be read; nothing is dropped then.
        """
        wanted = sorted(set(memory_ids))

        def held(connection: sqlite3.Connection) -> list[tuple[str, int]]:
            found: list[tuple[str, int]] = []
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start:start + _CHUNK]
                marks = ", ".join("?" for _ in chunk)
                found.extend(connection.execute(
                    "SELECT memory_id, seq FROM memory_source WHERE user_id = ? AND "
                    f"memory_id IN ({marks})", (user_id, *chunk)))
            return found

        recorded = self._read(held, [])
        live: set[str] = set()
        for start in range(0, len(recorded), _CHUNK):
            live |= store.existing_memories(
                user_id, [memory for memory, _seq in recorded[start:start + _CHUNK]])
        stale = [(user_id, memory, seq) for memory, seq in recorded if memory not in live]
        if not stale:
            return 0
        # A row a later Add wrote again has another ``seq`` and describes the memory anew.
        return self._write(lambda connection: sum(connection.execute(
            "DELETE FROM memory_source WHERE user_id = ? AND memory_id = ? AND seq = ?",
            row).rowcount for row in stale), create=False) or 0

    def sweep(self, store: SourceStore, stopped: threading.Event | None = None) -> int:
        """Settle every user with rows and say how many rows were dropped; a user who could not
        be read is told to the log and comes again with the next sweep.

        Nothing is read while the store is not open, and no other user once ``stopped``.
        """
        dropped = 0
        if not store.open or (stopped is not None and stopped.is_set()):
            return dropped
        for user_id in self.users():
            if stopped is not None and stopped.is_set():
                break
            try:
                dropped += self.settle(user_id, store)
            except (QuoteMemError, sqlite3.Error, ValueError, RuntimeError) as error:
                service_log.not_done(service_log.Place.MEMORY_SOURCES_SWEEP, error)
        return dropped


def _trim(connection: sqlite3.Connection) -> None:
    """Keep at most `MAX_ROWS` rows and `MAX_RECORDED` recorded Adds, the oldest dropped."""
    excess = connection.execute("SELECT COUNT(*) FROM memory_source").fetchone()[0] - MAX_ROWS
    if excess > 0:
        connection.execute("DELETE FROM memory_source WHERE seq IN (SELECT seq FROM "
                           "memory_source ORDER BY seq LIMIT ?)", (excess,))
    excess = connection.execute("SELECT COUNT(*) FROM recorded_add").fetchone()[0] - MAX_RECORDED
    if excess > 0:
        connection.execute("DELETE FROM recorded_add WHERE (user_id, request_key) IN (SELECT "
                           "user_id, request_key FROM recorded_add ORDER BY at_ms LIMIT ?)",
                           (excess,))


def _rows(connection: sqlite3.Connection, user_id: str, wanted: Sequence[str],
          ) -> dict[str, Source]:
    """The readable rows of ``wanted`` (sorted, unique) of the user."""
    found: dict[str, Source] = {}
    for start in range(0, len(wanted), _CHUNK):
        chunk = wanted[start:start + _CHUNK]
        marks = ", ".join("?" for _ in chunk)
        for memory, client, version, received, action in connection.execute(
                "SELECT memory_id, client, version, received, action FROM memory_source "
                f"WHERE user_id = ? AND memory_id IN ({marks})", (user_id, *chunk)):
            if valid_client(client, version) and type(received) is int and action in ACTIONS:
                found[memory] = Source(client, version, received // _STAMP_SCALE, action)
    return found


def read_sources(data_dir: Path, user_id: str, memory_ids: Iterable[str],
                 mark: tuple[int, int, int] | None) -> dict[str, Source]:
    """The rows of a service's file as they are shown, read only (the file is never written);
    empty when there is none or it cannot be read.

    A tool's name was checked against the user's forgets when the user was last settled, so it
    is shown when ``mark``, the user's forget mark in the store now, is the settled one. The
    caller applies the privacy setting (``memories.as_served``)."""
    path = data_dir / SOURCES_FILE
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        connection = sqlite3.connect(sqlite_uri(path.resolve(), "mode=ro"), uri=True)
    except sqlite3.Error:
        return {}
    try:
        seen = connection.execute("SELECT seen FROM source_user WHERE user_id = ?",
                                  (user_id,)).fetchone()
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        checked = version == FORMAT_VERSION and mark is not None and seen == (_mark_text(mark),)
        names: NameCheck = (lambda _: True) if checked else unchecked
        return {memory: source.shown(names) for memory, source in _rows(
            connection, user_id, sorted(set(memory_ids))).items()}
    except sqlite3.Error:
        return {}
    finally:
        connection.close()
