"""Each message a user's tools deliver is stored once, however many times it arrives.

One message can reach the service more than once, from different tools: the live plugin
saves a turn as it happens, and a history import (``quotemem import codex``, or one an
agent writes against the API) reads the same turn again from the host's files, in either
order, and possibly days apart. The store identifies its evidence per delivery, so a second
delivery of the same words would read as the user saying them again (a second quote, a
restatement). The gateway therefore identifies each message by the utterance it delivers and
forwards only the ones not delivered before (`Utterances.admit`).

**The utterance of a message** is its user, its conversation, its role, its named speaker
and its words (after the gateway's own masking), plus where it was said:

- the conversation is the session id without the tool's prefix (``codex:<id>`` and
  ``codex-history-import:<id>`` are one conversation, `conversation`);
- the host's own turn id, when the request carries one in ``x-quotemem-turns`` (`HEADER`:
  a JSON array with one string or null per message): two messages with turn ids are the same
  utterance only when their turn ids are the same, whatever their times, so words really said
  twice in two turns stay two;
- otherwise the time it was said (``timestamp``, else when the gateway received it): a
  message from another tool said within `WINDOW_MS` of a delivered one with the same words is
  that utterance, each delivered message taken at most once per request, nearest first. A tool
  never delivers one of its own messages twice under two request ids (the plugins and the
  importer each keep their own ledger), so without turn ids two messages from the same tool
  are always two utterances: one client's stream, such as a benchmark's, is never changed.

**Words with privacy data** reach the store in two ways: as typed, or with a mark in the place
of each value (``agent.privacy``), and a plugin may have written its own marks before. So a row
also holds the message's *form*, the words with one mark for every value
(``privacy.fixed_form``). In one request and in one turn of the host the form tells a message as
the words do. By the time alone it does so only where the gateway says it (`admit`,
``by_form``): two passwords have one form, and where values are kept both are to be saved. A row
of an earlier release has no form and is told by its words; a resend whose values that release
did not recognize comes in the words the store holds (``AgentGateway._in_held_words``).

**What a delivery does.** A message already delivered is left out of the Add the gateway
forwards; an Add whose every message was delivered before is not forwarded at all and is
answered 200 with zero counts. Either way the receipt's ``agent.already_saved`` counts the
messages left out. A resend of one request (the same session and request id, as a plugin
sends after a lost answer) is the same delivery: it forwards exactly the messages its first
sending forwarded, so the stored request is not changed under its id. Another Add under a used
id, one with a message that no delivery had, goes on as it came: the store refuses it, and no
message is said to be saved that is not.

**Durability and races.** The rows live in ``<data-dir>/console/utterances.sqlite3``
(`UTTERANCES_FILE`): SQLite, one transaction per Add, mode 600 in a private directory, at
most `MAX_ROWS` rows (the oldest go first). A row reserves a message while its Add runs.
Another delivery of it retries until the store confirms or releases the reservation.
A refused Add releases its rows (on 422, and when it is answered ``deleted``, also
those of its earlier sendings: the importer and the plugins send the messages again under a
new id after a conflict, and an erased user may tell the same again), and so
does a restart for an Add still in flight then (`Utterances.admit` drops rows of requests no
longer in flight that were never kept).

**A rebuild** sends the Adds of a journal, which holds each message once, so none of them is
matched (`Utterances.replaying`). It holds no tool's name either: their rows say the tool their
ids tell, the prefix of the session and whether the request is an import's own
(``history_import.imports_own``), and an Add that comes later is of that tool when its ids tell
the same.

**What a row holds.** User ids, times, and keyed hashes (HMAC-SHA256 under a key derived from
the store's key file) of the conversation, role and words, of the same with the form, of the host's
turn id, of the tool and of the request's ids: never a message, a quote, a session id or a
name a tool chose.
A file that cannot be read as this format is started again; a lost file only means a later
second delivery is stored again, as before.

**One life of a user.** What was delivered counts until the user is erased. Deleting a user
drops the user's rows (`Utterances.drop_user`), and the hashes of a later life count the
erasures before it: a row that a deletion did not reach, as when the service stopped after the
store's part of it, never makes an Add count as saved.
"""

from __future__ import annotations

import hmac
import json
import os
import sqlite3
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Final, cast

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.agent.history_import import imports_own
from quotemem.core.clock import now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file, sqlite_uri
from quotemem.core.sqlite_transaction import transaction
from quotemem.core.storage_faults import storage_fault
from quotemem.core.time_zone import in_calendar

UTTERANCES_FILE: Final = Path("console") / "utterances.sqlite3"
HEADER: Final = b"x-quotemem-turns"
"""The request header naming the host's turn of each message: a JSON array, one string
(the host's own turn id, at most `MAX_TURN_CHARS` characters) or null per message."""
WINDOW_MS: Final = 10 * 60_000
"""How far apart two tools may date one untagged message."""
MAX_ROWS: Final = 500_000
MAX_TURN_CHARS: Final = 256
FORMAT_VERSION: Final = 2
_PLAIN_TOOLS: Final = 1
"""The format whose rows hold the tools' names as they were sent; they are hashed in place."""
_KEY_INFO: Final = b"quotemem-utterances-v1"
_TRIM_EVERY: Final = 1024
_SCHEMA: Final = (
    "CREATE TABLE utterance (seq INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, "
    "said TEXT NOT NULL, turn TEXT, at_ms INTEGER NOT NULL, "
    "client TEXT NOT NULL, request TEXT NOT NULL, kept INTEGER NOT NULL)",
    "CREATE INDEX utterance_said ON utterance (user_id, said)",
    "CREATE INDEX utterance_request ON utterance (request)",
)
_FORMS: Final = (
    "ALTER TABLE utterance ADD COLUMN same TEXT",
    "CREATE INDEX utterance_same ON utterance (user_id, same)",
)
"""The column of the forms. The format stays: a release without it writes and reads its rows
beside those that have one."""
_TABLES: Final = ("utterance",)


def conversation(session_id: str) -> str:
    """The conversation of a session id: what follows the tool's prefix (``codex:<id>``,
    ``codex-history-import:<id>``), or the whole id without one."""
    head, colon, tail = session_id.partition(":")
    return tail if colon and head and tail else session_id


def turns_header(headers: Sequence[tuple[bytes, bytes]], count: int) -> list[str | None] | None:
    """The host turn id of each of ``count`` messages from ``x-quotemem-turns``; None when
    the header is absent or malformed (each message then counts as untagged)."""
    values = [value for name, value in headers if name.lower() == HEADER]
    if len(values) != 1:
        return None
    try:
        parsed: object = json.loads(values[0].decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(parsed, list):
        return None
    entries = cast(list[object], parsed)
    if len(entries) != count or not all(
            entry is None or isinstance(entry, str) and 0 < len(entry) <= MAX_TURN_CHARS
            for entry in entries):
        return None
    return cast(list[str | None], entries)


@dataclass(frozen=True, slots=True)
class _Message:
    index: int
    said: str
    same: str | None
    turn: str | None
    at_ms: int


@dataclass(frozen=True, slots=True)
class Admission:
    """What `Utterances.admit` decided for one Add."""

    user_id: str
    request: str
    kept: list[int]
    """The indexes of the messages to forward, in order."""
    left_out: int
    """The messages left out as delivered before."""
    body: bytes
    """The Add to forward: the original bytes when nothing is left out."""

    @property
    def nothing_new(self) -> bool:
        """Whether every message was delivered before: nothing is forwarded."""
        return not self.kept


def _moment(value: object) -> int | None:
    """The time a message states; None for a value that the store refuses."""
    return value if type(value) is int and in_calendar(value, None) else None


class Utterances:
    """The delivered messages of each user; thread-safe (see the module docstring).

    Args:
        path: The SQLite file (`UTTERANCES_FILE` under the data directory); None keeps
            the rows in memory only.
        store_key: The store's 32-byte key file, from which the hash key is derived.
        erasures: How often a user was erased (``AgentStore.erasures``).
        clock_ms: The wall clock in epoch milliseconds.
    """

    def __init__(self, path: Path | None, store_key: Callable[[], bytes],
                 erasures: Callable[[str], int], *,
                 clock_ms: Callable[[], int] = now_ms) -> None:
        self._path = path
        self._store_key = store_key
        self._erasures = erasures
        self._key: bytes | None = None
        self._clock_ms = clock_ms
        self._lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None
        self._in_flight: dict[tuple[str, str], int] = {}
        self._written = 0
        self.replaying = False
        """Whether the Adds are a rebuild's (see the module docstring)."""

    # Connection ---------------------------------------------------------------------
    def _open(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection
        try:
            connection = self._connect()
        except (sqlite3.DatabaseError, QuoteMemError) as error:
            if self._path is None or storage_fault(error) is not None:
                raise
            for leftover in (self._path, self._path.with_name(self._path.name + "-journal")):
                leftover.unlink(missing_ok=True)
            connection = self._connect()
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] == _PLAIN_TOOLS:
                self._hash_tools(connection)
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        return connection

    def _hash_tools(self, connection: sqlite3.Connection) -> None:
        names = [cast(str, row[0]) for row in connection.execute(
            "SELECT DISTINCT client FROM utterance")]
        hashed = [(self._hash("tool", name), name) for name in names]
        with transaction(connection):
            connection.executemany("UPDATE utterance SET client = ? WHERE client = ?", hashed)
            connection.execute(f"PRAGMA user_version = {FORMAT_VERSION}")

    def _connect(self) -> sqlite3.Connection:
        path = self._path
        if path is None:
            connection = sqlite3.connect(":memory:", isolation_level=None,
                                         check_same_thread=False)
        else:
            ensure_private_directory(path.parent)
            fresh = not (path.exists() or path.is_symlink())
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
            elif version not in (FORMAT_VERSION, _PLAIN_TOOLS) or not set(_TABLES) <= known:
                raise sqlite3.DatabaseError("not an utterances file of this format")
            if "same" not in {row[1] for row in connection.execute(
                    "PRAGMA table_info(utterance)")}:
                with transaction(connection):
                    for statement in _FORMS:
                        connection.execute(statement)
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

    def _hash(self, *parts: str) -> str:
        if self._key is None:
            self._key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                             info=_KEY_INFO).derive(self._store_key())
        data = b"\0".join(part.encode("utf-8", "surrogatepass") for part in parts)
        return hmac.new(self._key, data, sha256).hexdigest()

    # Adds ---------------------------------------------------------------------------
    def admit(self, body: bytes, *, client: str, turns: Sequence[str | None] | None,
              forms: Sequence[tuple[str, str]] | None = None, by_form: bool = False,
              ) -> Admission | None:
        """Leave out of one normalized ``/add`` body the messages delivered before, and
        record the others as delivered by this request.

        Args:
            body: The normalized Add (`gateway.add_request` reads its ids).
            client: The tool the request names, ``unknown`` for one that names none.
            turns: The host turn id of each message (`turns_header`), or None.
            forms: The form of each message's speaker and words, or None when nobody read them.
            by_form: Whether the form tells a message by the time alone too.

        Returns:
            The decision, with the body to forward; None for a body that is not one Add,
            or another one under a used id (it is forwarded unchanged and the store answers it).

        Raises:
            QuoteMemError: ``service_unhealthy`` while the store is not open or stopping.
                ``delivery_busy`` while another delivery of a message is unconfirmed.
        """
        try:
            document: object = json.loads(body)
        except (ValueError, RecursionError):
            return None
        if not isinstance(document, dict):
            return None
        fields = cast(dict[str, object], document)
        user, session, request_id, raw = (fields.get(name) for name in (
            "user_id", "session_id", "request_id", "messages"))
        if not (isinstance(user, str) and isinstance(session, str)
                and isinstance(request_id, str) and isinstance(raw, list)):
            return None
        entries = cast(list[object], raw)
        if not entries or not all(isinstance(entry, dict) for entry in entries):
            return None
        messages = cast(list[dict[str, object]], entries)
        if turns is not None and len(turns) != len(messages):
            turns = None
        if forms is not None and len(forms) != len(messages):
            forms = None
        now = self._clock_ms()
        erased = self._erasures(user)
        life = f":{erased}" if erased else ""
        with self._lock:
            self._open()
            place = conversation(session)
            request = self._hash(f"request{life}", session, request_id)
            said: list[_Message] = []
            for index, message in enumerate(messages):
                role, content = message.get("role"), message.get("content")
                speaker = message.get("speaker")
                if not isinstance(role, str) or not isinstance(content, str):
                    return None
                stamp = _moment(message.get("timestamp"))
                turn = None if turns is None else turns[index]
                said.append(_Message(
                    index, self._hash(f"said{life}", place, role,
                                      speaker if isinstance(speaker, str) else "", content),
                    None if forms is None else self._hash(f"same{life}", place, role,
                                                          *forms[index]),
                    None if turn is None else self._hash("turn", place, turn),
                    now if stamp is None else stamp))
            tools = (self._hash("tool", client),
                     self._hash("ids", session.removesuffix(place),
                                "import" if imports_own(session, request_id) else ""))
            decision = self._write(lambda connection: self._admit(
                connection, user, request, tools, said, by_form, fields, messages, body))
            if decision is not None and decision.kept:
                owner = user, request
                self._in_flight[owner] = self._in_flight.get(owner, 0) + 1
            return decision

    def _write(self, operation: Callable[[sqlite3.Connection], Admission | None],
               ) -> Admission | None:
        connection = self._open()
        try:
            with transaction(connection):
                return operation(connection)
        except sqlite3.DatabaseError as error:
            if storage_fault(error) is not None:
                raise
            # Damaged: the rows are a convenience, the next Add starts them again.
            connection.close()
            self._connection = None
            if self._path is not None:
                for leftover in (self._path, self._path.with_name(self._path.name + "-journal")):
                    leftover.unlink(missing_ok=True)
            raise

    def _admit(self, connection: sqlite3.Connection, user: str, request: str,
               tools: tuple[str, str], said: list[_Message], by_form: bool,
               fields: dict[str, object],
               messages: list[dict[str, object]], body: bytes) -> Admission | None:
        # Rows of a request that is no longer in flight and was never kept: its sender
        # died before the store answered (a restart), so nothing of it is known stored.
        stale = [(seq,) for seq, who, owner in connection.execute(
            "SELECT seq, user_id, request FROM utterance WHERE kept = 0")
            if (who, owner) not in self._in_flight]
        connection.executemany("DELETE FROM utterance WHERE seq = ?", stale)
        own = connection.execute(
            "SELECT said, same FROM utterance WHERE user_id = ? AND request = ?",
            (user, request)).fetchall()
        kept: list[int] = []
        if own:
            # A resend of one request: exactly the messages its first sending forwarded, told
            # by their words. A row no message has the words of keeps each one of its form:
            # where two have it, one too many is forwarded rather than one lost.
            left = list(own)
            for message in said:
                if (row := next((row for row in left if row[0] == message.said), None)):
                    left.remove(row)
                    kept.append(message.index)
            forms = {row[1] for row in left} - {None}
            kept = [message.index for message in said
                    if message.index in kept or message.same in forms]
            rest = [message for message in said if message.index not in kept]
            if len(self._match(connection, user, request, tools, rest, again=True)) < len(rest):
                return None
        else:
            matched = set[int]() if self.replaying else self._match(
                connection, user, request, tools, said, by_form=by_form)
            fresh = [message for message in said if message.index not in matched]
            kept = [message.index for message in fresh]
            connection.executemany(
                "INSERT INTO utterance (user_id, said, same, turn, at_ms, client, request, kept)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
                [(user, message.said, message.same, message.turn, message.at_ms,
                  tools[self.replaying], request)
                 for message in fresh])
            self._written += len(fresh)
            if self._written >= _TRIM_EVERY:
                self._written = 0
                connection.execute(
                    "DELETE FROM utterance WHERE seq <= (SELECT MAX(seq) FROM utterance) - ?",
                    (MAX_ROWS,))
        left_out = len(said) - len(kept)
        if left_out and kept:
            body = json.dumps({**fields, "messages": [messages[index] for index in kept]},
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return Admission(user, request, kept, left_out, body)

    @staticmethod
    def _match(connection: sqlite3.Connection, user: str, request: str,
               tools: tuple[str, str], said: list[_Message], *, by_form: bool = False,
               again: bool = False) -> set[int]:
        """The indexes of the messages delivered before by another request, each delivered
        row taken once, one with the same words before one with the same form alone, and then
        nearest in time first. ``tools``: what a row of the same tool says, by its name and by
        its ids. ``again``: a resend's messages that its first sending may have
        left out, whenever it arrives and however values are kept now."""
        pairs: list[tuple[bool, int, int, int, str | None, bool, int]] = []
        for message in said:
            for seq, words, turn, at_ms, sender, kept in connection.execute(
                    "SELECT seq, said, turn, at_ms, client, kept FROM utterance "
                    "WHERE user_id = ? AND (said = ? OR same = ?) AND request != ?",
                    (user, message.said, message.same, request)):
                reworded = words != message.said
                if message.turn is not None and turn is not None:
                    if message.turn != turn:
                        continue  # two turns of the host: said twice
                    gap = 0
                else:
                    if sender in tools or reworded and not (by_form or again):
                        continue  # one tool never delivers its own message twice
                    gap = abs(message.at_ms - at_ms)
                    if gap > WINDOW_MS and not again:
                        continue
                pairs.append((reworded, gap, message.index, seq, message.turn, turn is None, kept))
        pairs.sort()
        matched: set[int] = set()
        taken: set[int] = set()
        for _reworded, _gap, index, seq, turn, untagged, kept in pairs:
            if index in matched or seq in taken:
                continue
            if not kept:
                raise QuoteMemError("delivery_busy", "Another delivery of this message is pending")
            matched.add(index)
            taken.add(seq)
            if turn is not None and untagged:
                connection.execute("UPDATE utterance SET turn = ? WHERE seq = ?", (turn, seq))
        return matched

    def settle(self, admission: Admission, status: int | None) -> None:
        """Keep confirmed rows. Release unconfirmed ones when the last attempt ends.
        A conflict also releases the rows an earlier sending kept."""
        if not admission.kept:
            return
        with self._lock:
            owner = admission.user_id, admission.request
            count = self._in_flight.get(owner, 0) - 1
            if count > 0:
                self._in_flight[owner] = count
                if status not in (200, 202):
                    return
            else:
                self._in_flight.pop(owner, None)
            connection = self._open()
            if status == 422:
                # Nothing is stored under this request (a refused body, or a conflict after
                # which its sender sends the messages again under a new id).
                connection.execute("DELETE FROM utterance WHERE user_id = ? AND request = ?",
                                   owner)
            elif status not in (200, 202):
                connection.execute(
                    "DELETE FROM utterance WHERE user_id = ? AND request = ? AND kept = 0", owner)
            else:
                connection.execute(
                    "UPDATE utterance SET kept = 1 WHERE user_id = ? AND request = ?", owner)

    def drop_user(self, user_id: str) -> None:
        """Drop every row of one user (the user's memory was deleted)."""
        with self._lock:
            self._open().execute("DELETE FROM utterance WHERE user_id = ?", (user_id,))
