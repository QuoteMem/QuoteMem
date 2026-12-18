"""The kept values of one data folder (``QUOTEMEM_PRIVACY_DATA``).

A value said with a label ("my password is hunter22") is recognized there; once a model
wrote it again without the label ("The user's Wi-Fi password, hunter22, ...") nothing
would. So every value found in an Add of a store that keeps secrets is registered here
(``secret-values.sqlite`` in the data folder, a private file):

- ``value``: each value by an HMAC digest under a key derived from the store's own key file,
  with its kind, whether it is short (`quotemem.agent.secrets.is_short`), and the value
  itself sealed (AES-256-GCM under another key derived from the same file, bound to its user
  and digest), so a value written with other characters around it, or escaped, is still
  found by its own characters (``agent.exact_values``). Anyone holding the store's key file
  can already read the store's text; nothing here is readable without it.
- ``alias``: the long cuts of each registered occurrence (the value, its part after a ``:``
  or ``=``, a link's password, the part before an ``@``), tied together as one identity: a
  forget of one takes the others, so a value registered with characters glued on is still
  found bare.
- ``occurrence``: where each short value (a PIN, a plain word) was said with its label: the
  only places a short value is ever looked for.
- ``piece``: what each part of a stored message holds of a value the parts' boundary cuts
  (``cut_values.cut_pieces``), sealed, with the value it belongs to: a value is recognized in
  its whole message, and every text that shows one part alone (a provider request, an
  answer) still hides it. ``piece_scan`` names the users whose stored messages were read
  with every value now registered.
- ``sweep``: each forget of a kept value as a state machine (planned, marked, done,
  incomplete or abandoned) that survives a restart (``agent.value_sweeps``).

A forget marks the values it removes: the mark's time is the line between what was said
before the forget (removed, and withheld when it is stored later) and what was said after
it (kept). A forgotten value stays sealed for `SEALED_DAYS` days after its mark, then only
its digest is kept: the placeholders toward the providers still replace it by its digest,
which a forget's tombstone may still hold (`KeptSecrets.wire_matcher`), and an export hides
every value the folder registered, forgotten ones too, in the statements of its forgets
(`recorded_matchers`).

A registry an earlier version wrote (digests only) gets the new columns and tables when it
opens; its values keep their digests alone, which match whole tokens only.

`KeptSecrets` bundles the service's privacy-data setting with the registry, opened on first use
once the folder keeps or kept privacy data.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence, Set
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal, cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.agent.cut_values import (
    CutPiece,
    CutValues,
    cut_pieces,
    part_starts,
    phrases,
)
from quotemem.agent.exact_values import ExactValues
from quotemem.agent.secrets import (
    Registered,
    SecretMatcher,
    SecretsSetting,
    ValueKey,
    change_setting,
    is_short,
    normalize_value,
    refuse_pinned,
    secret_spans,
)
from quotemem.core import privacy_epoch
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file, sqlite_uri

REGISTRY_FILE: Final = "secret-values.sqlite"
SCHEMA_VERSION: Final = 2
SEALED_DAYS: Final = 8
"""How long a forgotten value stays sealed after its mark."""
SEALED_MS: Final = SEALED_DAYS * 86_400_000
_SCHEMA: Final = (
    "CREATE TABLE IF NOT EXISTS value (user_id TEXT NOT NULL, digest TEXT NOT NULL, "
    "kind TEXT NOT NULL, short INTEGER NOT NULL, first_ms INTEGER NOT NULL, "
    "forgotten_ms INTEGER, PRIMARY KEY (user_id, digest))",
)
_V2: Final = (
    "CREATE TABLE IF NOT EXISTS alias (user_id TEXT NOT NULL, grp TEXT NOT NULL, "
    "digest TEXT NOT NULL, PRIMARY KEY (user_id, grp, digest))",
    "CREATE INDEX IF NOT EXISTS alias_digest ON alias (user_id, digest)",
    "CREATE TABLE IF NOT EXISTS occurrence (user_id TEXT NOT NULL, digest TEXT NOT NULL, "
    "session_id TEXT NOT NULL, request_id TEXT NOT NULL, ordinal INTEGER NOT NULL, "
    "char_start INTEGER NOT NULL, char_end INTEGER NOT NULL, "
    "PRIMARY KEY (user_id, digest, session_id, request_id, ordinal, char_start))",
    "CREATE TABLE IF NOT EXISTS sweep (sweep_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
    "source TEXT NOT NULL, add_ids TEXT NOT NULL, digests TEXT NOT NULL, mark_ms INTEGER, "
    "state TEXT NOT NULL, attempts INTEGER NOT NULL, next_ms INTEGER NOT NULL, "
    "counts TEXT, preread TEXT, created_ms INTEGER NOT NULL)",
    "CREATE INDEX IF NOT EXISTS sweep_state ON sweep (state, next_ms)",
    "CREATE INDEX IF NOT EXISTS sweep_user ON sweep (user_id)",
)
_PIECES: Final = (
    "CREATE TABLE IF NOT EXISTS piece (user_id TEXT NOT NULL, digest TEXT NOT NULL, "
    "owner TEXT NOT NULL, token TEXT, sealed TEXT, PRIMARY KEY (user_id, digest, owner))",
    "CREATE TABLE IF NOT EXISTS piece_scan (user_id TEXT PRIMARY KEY)",
)
"""An earlier version that opens the registry leaves these tables as they are."""
_COLUMNS: Final = (("sealed", "TEXT"), ("mark_ms", "INTEGER"))
type SweepState = Literal["planned", "marked", "done", "incomplete", "abandoned"]
OPEN_STATES: Final = frozenset({"planned", "marked"})
"""The states a sweep still has to leave."""


@dataclass(frozen=True)
class SealKey:
    """Seals and opens one folder's kept values (AES-256-GCM, bound to user and digest)."""

    key: bytes = field(repr=False)

    @classmethod
    def derive(cls, tenant_key: bytes) -> SealKey:
        return cls(HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                        info=b"quotemem secret values seal v1").derive(tenant_key))

    @staticmethod
    def _associated(user_id: str, digest: str) -> bytes:
        return user_id.encode("utf-8", errors="surrogatepass") + b"\x00" + digest.encode("ascii")

    def seal(self, user_id: str, digest: str, value: str) -> str:
        nonce = os.urandom(12)
        sealed = AESGCM(self.key).encrypt(nonce, value.encode("utf-8", errors="surrogatepass"),
                                          self._associated(user_id, digest))
        return base64.b64encode(nonce + sealed).decode("ascii")

    def open(self, user_id: str, digest: str, sealed: str) -> str | None:
        """The value, or None when it does not open (a foreign key or a changed row)."""
        try:
            raw = base64.b64decode(sealed.encode("ascii"), validate=True)
            plain = AESGCM(self.key).decrypt(raw[:12], raw[12:],
                                             self._associated(user_id, digest))
        except (ValueError, InvalidTag):
            return None
        return plain.decode("utf-8", errors="surrogatepass")


@dataclass(frozen=True)
class KeptValue:
    """One registered value of a user, opened.

    Attributes:
        digest: Its keyed digest.
        kind: The kind of label it had.
        short: Whether it is short (found only where said with its label).
        forgotten_ms: When a forget took it, None while current.
        mark_ms: The latest forget's mark, kept when the value is registered again.
    """

    digest: str
    kind: str
    short: bool
    forgotten_ms: int | None
    mark_ms: int | None


@dataclass(frozen=True)
class UserValues:
    """What the registry holds of one user: the values it can open, by value; the digests
    of those it cannot (an earlier version's, or a forgotten value past `SEALED_DAYS`) with
    whether each is short and forgotten; each value's fellow aliases; and the pieces of cut
    values, each with the digests of the registered values it belongs to (``lost``: the
    digests of those it can open no more)."""

    values: Mapping[str, KeptValue]
    legacy: Mapping[str, tuple[bool, int | None]]
    groups: Mapping[str, frozenset[str]]
    pieces: Mapping[CutPiece, frozenset[str]] = field(
        default_factory=dict[CutPiece, frozenset[str]])
    lost: frozenset[str] = frozenset()

    def long_values(self, *, forgotten: bool = True) -> list[str]:
        return [value for value, kept in self.values.items() if not kept.short
                and (forgotten or kept.forgotten_ms is None)]

    def long_pieces(self, owners: Set[str] | None = None) -> list[str]:
        """The pieces of a registered value that are found by their own characters, as a long
        value is (with ``owners``, those of these values)."""
        return [piece.text for piece, whole in self.pieces.items() if _found_anywhere(piece, whole)
                and (owners is None or whole & owners)]

    def short_pieces(self, owners: Set[str] | None = None) -> list[CutPiece]:
        """Every other piece, found only where it stands (``SecretMatcher.pieces``)."""
        return [piece for piece, whole in self.pieces.items() if not _found_anywhere(
            piece, whole) and (owners is None or whole & owners)]


@dataclass(frozen=True)
class SweepRow:
    """One sweep (``agent.value_sweeps``)."""

    sweep_id: str
    user_id: str
    source: Literal["route", "chat"]
    add_ids: Mapping[str, str]
    digests: tuple[str, ...]
    mark_ms: int | None
    state: SweepState
    attempts: int
    next_ms: int
    counts: Mapping[str, Any] | None
    preread: Mapping[str, Any] | None
    created_ms: int


@dataclass
class SecretRegistry:
    """One folder's kept values; a single writer (the service).

    Args:
        path: The registry file; created private on first write.
        key: The digest key.
        seal: The seal key; None reads and writes digests only.
        clock_ms: Epoch milliseconds.
    """

    path: Path
    key: ValueKey
    seal: SealKey | None = None
    clock_ms: Callable[[], int] = field(default=lambda: time.time_ns() // 1_000_000)
    _lock: threading.RLock = field(default_factory=threading.RLock)
    _connection: sqlite3.Connection | None = None
    _rows: dict[tuple[str, str], tuple[bool, int | None]] | None = None
    _users: dict[str, UserValues] = field(default_factory=dict[str, UserValues])
    generation: int = 0
    """Grows with every change of a value or a mark (cached matchers compare it)."""

    def _open(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection
        fresh = not (self.path.exists() or self.path.is_symlink())
        os.close(open_private_file(self.path, (os.O_CREAT | os.O_EXCL | os.O_RDWR) if fresh
                                   else os.O_RDWR))
        connection = sqlite3.connect(sqlite_uri(self.path), uri=True, isolation_level=None,
                                     check_same_thread=False)
        try:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("PRAGMA journal_mode = DELETE")
            known = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            if known and "value" not in known:
                raise QuoteMemError("schema_invalid", f"{REGISTRY_FILE} is not a registry")
            version = cast(int, connection.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise QuoteMemError("schema_invalid",
                                    f"{REGISTRY_FILE} was written by a newer version")
            if version < SCHEMA_VERSION:
                self._migrate(connection)
            for statement in _PIECES:
                connection.execute(statement)
            self._rows = {
                (user, digest): (bool(short), forgotten)
                for user, digest, short, forgotten in connection.execute(
                    "SELECT user_id, digest, short, forgotten_ms FROM value")
            }
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        return connection

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        """Bring a registry of an earlier version (digests only) up to this one."""
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in _SCHEMA:
                connection.execute(statement)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(value)")}
            for name, kind in _COLUMNS:
                if name not in columns:
                    connection.execute(f"ALTER TABLE value ADD COLUMN {name} {kind}")
            for statement in _V2:
                connection.execute(statement)
            # A value an earlier version forgot keeps its forget as its mark.
            connection.execute("UPDATE value SET mark_ms = forgotten_ms "
                               "WHERE mark_ms IS NULL AND forgotten_ms IS NOT NULL")
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise

    def _loaded(self) -> dict[tuple[str, str], tuple[bool, int | None]]:
        self._open()
        assert self._rows is not None
        return self._rows

    def _changed(self, user_id: str | None) -> None:
        if user_id is None:
            self._users.clear()
        else:
            self._users.pop(user_id, None)
        self.generation += 1

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
                self._rows = None
                self._users.clear()

    # Values -----------------------------------------------------------------------------
    def register(self, user_id: str, values: Iterable[Registered | tuple[str, str]], *,
                 session_id: str | None = None, request_id: str | None = None) -> int:
        """Record each value for the user, sealed, with its group of aliases and, for a
        short value, where its Add said it (``session_id``, ``request_id``); a forgotten one
        is current again (its mark stays). Returns how many rows were new or revived."""
        now = self.clock_ms()
        changed = 0
        with self._lock:
            rows = self._loaded()
            connection = self._open()
            connection.execute("BEGIN IMMEDIATE")
            try:
                for item in values:
                    entry = item if isinstance(item, Registered) else Registered(
                        item[0], (item[1],), ())
                    digests: list[str] = []
                    for value in entry.values:
                        digest = self.key.digest(value)
                        digests.append(digest)
                        known = rows.get((user_id, digest))
                        sealed = None if self.seal is None else self.seal.seal(
                            user_id, digest, value)
                        if known is not None and known[1] is None:
                            if sealed is not None:
                                connection.execute(
                                    "UPDATE value SET sealed = ? WHERE user_id = ? AND "
                                    "digest = ? AND sealed IS NULL", (sealed, user_id, digest))
                            continue
                        short = is_short(value)
                        connection.execute(
                            "INSERT INTO value (user_id, digest, kind, short, first_ms, "
                            "forgotten_ms, sealed) VALUES (?, ?, ?, ?, ?, NULL, ?) "
                            "ON CONFLICT (user_id, digest) DO UPDATE SET forgotten_ms = NULL, "
                            "sealed = coalesce(excluded.sealed, value.sealed)",
                            (user_id, digest, entry.kind, int(short), now, sealed))
                        rows[(user_id, digest)] = (short, None)
                        changed += 1
                    if len(digests) > 1:
                        group = hashlib.sha256("\x00".join(sorted(digests)).encode()).hexdigest()
                        connection.executemany(
                            "INSERT OR IGNORE INTO alias (user_id, grp, digest) VALUES (?, ?, ?)",
                            [(user_id, group, digest) for digest in digests])
                    if session_id is not None and request_id is not None:
                        connection.executemany(
                            "INSERT OR IGNORE INTO occurrence (user_id, digest, session_id, "
                            "request_id, ordinal, char_start, char_end) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            [(user_id, self.key.digest(value), session_id, request_id, ordinal,
                              start, end) for value, ordinal, start, end in entry.places])
                if changed:
                    connection.execute("DELETE FROM piece_scan WHERE user_id = ?", (user_id,))
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                # The cached rows may hold what was rolled back: read them again.
                self.close()
                raise
            self._changed(user_id)
        return changed

    def register_pieces(self, user_id: str, pieces: Iterable[CutPiece], *,
                        whole: bool = False) -> None:
        """Record the pieces the parts of the user's messages hold of cut values
        (``cut_values.cut_pieces``), each sealed, with the registered values it belongs to;
        ``whole``: values of several words as they stand (``cut_values.phrases``), a new one of
        which the stored messages are read for as for any new value (`unread`)."""
        with self._lock:
            rows = self._loaded()
            known = {(piece, owner) for piece, owners in self.user_values(user_id).pieces.items()
                     for owner in owners or ("",)}
            new: list[tuple[str, str, str, str | None, str | None]] = []
            for piece in pieces:
                owners = {digest for value in piece.values
                          if (user_id, digest := self.key.digest(value)) in rows}
                written = _piece_written(piece)
                digest = self.key.digest(written)
                token = None if piece.placed else self.key.digest(normalize_value(piece.text))
                new.extend((user_id, digest, owner, token, None if self.seal is None else
                            self.seal.seal(user_id, digest, written))
                           for owner in sorted(owners or {""}) if (piece, owner) not in known)
            if new:
                self._open().executemany(
                    "INSERT INTO piece (user_id, digest, owner, token, sealed) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (user_id, digest, owner) DO UPDATE SET sealed = "
                    "coalesce(excluded.sealed, piece.sealed)", new)
                if whole:
                    self._open().execute("DELETE FROM piece_scan WHERE user_id = ?", (user_id,))
                self._changed(user_id)

    def unread(self) -> list[str]:
        """The users whose stored messages were not read for cut values since a value of
        theirs was registered (``KeptSecrets.read_stored``)."""
        with self._lock:
            read = {row[0] for row in self._open().execute("SELECT user_id FROM piece_scan")}
        return [user for user in self.users() if user not in read]

    def was_read(self, user_id: str) -> None:
        """The user's stored messages were read with every value now registered."""
        with self._lock:
            self._open().execute("INSERT OR IGNORE INTO piece_scan (user_id) VALUES (?)",
                                 (user_id,))

    def user_values(self, user_id: str) -> UserValues:
        """The user's values, opened (cached until a change)."""
        with self._lock:
            cached = self._users.get(user_id)
            if cached is not None:
                return cached
            connection = self._open()
            values: dict[str, KeptValue] = {}
            legacy: dict[str, tuple[bool, int | None]] = {}
            by_digest: dict[str, str] = {}
            for digest, kind, short, forgotten, mark, sealed in connection.execute(
                    "SELECT digest, kind, short, forgotten_ms, mark_ms, sealed FROM value "
                    "WHERE user_id = ?", (user_id,)):
                opened = None if sealed is None or self.seal is None else self.seal.open(
                    user_id, digest, sealed)
                if opened is None or self.key.digest(opened) != digest:
                    legacy[digest] = (bool(short), forgotten)
                    continue
                values[opened] = KeptValue(digest, kind, bool(short), forgotten, mark)
                by_digest[digest] = opened
            members: dict[str, set[str]] = {}
            for group, digest in connection.execute(
                    "SELECT grp, digest FROM alias WHERE user_id = ?", (user_id,)):
                members.setdefault(group, set()).add(digest)
            groups: dict[str, set[str]] = {}
            for digests in members.values():
                opened_members = {by_digest[digest] for digest in digests if digest in by_digest}
                for value in opened_members:
                    groups.setdefault(value, set()).update(opened_members - {value})
            pieces: dict[CutPiece, set[str]] = {}
            lost: set[str] = set()
            for digest, owner, token, sealed in connection.execute(
                    "SELECT digest, owner, token, sealed FROM piece WHERE user_id = ?",
                    (user_id,)):
                written = None if sealed is None or self.seal is None else self.seal.open(
                    user_id, digest, sealed)
                if written is not None:
                    pieces.setdefault(_piece_read(written), set()).update({owner} - {""})
                elif token is not None:
                    lost.add(token)
            result = UserValues(values, legacy,
                                {value: frozenset(fellows) for value, fellows in groups.items()},
                                {piece: frozenset(owners) for piece, owners in pieces.items()},
                                frozenset(lost))
            self._users[user_id] = result
            return result

    def matcher(self, user_id: str | None = None, *, forgotten: bool = False,
                pieces: bool = False) -> SecretMatcher:
        """A matcher for the current values of one user, or of every user (None); with
        ``forgotten``, for the values forgotten since too; with ``pieces``, for what one part
        of a stored message holds of a cut value too: what hides a text a part was read into,
        never what a new message or query is read with, which holds its values whole."""
        with self._lock:
            users = [user_id] if user_id is not None else self.users()
            parts = [self.user_values(user) for user in users]
        exact = ExactValues.of([*(value for part in parts
                                  for value in part.long_values(forgotten=forgotten)),
                                *(piece for part in parts if pieces
                                  for piece in part.long_pieces())])
        digests: dict[str, bool] = {}
        for part in parts:
            digests.update({kept.digest: True for kept in part.values.values()
                            if kept.short and (forgotten or kept.forgotten_ms is None)})
            digests.update({digest: short for digest, (short, gone) in part.legacy.items()
                            if forgotten or gone is None})
            if pieces:
                digests.update(dict.fromkeys(part.lost, False))
        if not pieces:
            return SecretMatcher(self.key, digests, exact or None)
        return SecretMatcher(
            self.key, digests, exact or None,
            pieces=(*(piece for part in parts for piece in part.short_pieces()),
                    CutValues(tuple({*(value for part in parts for value in part.values),
                                     *(piece.text for part in parts for piece in part.pieces
                                       if not piece.placed)})),
                    CutValues(tuple({piece.text for part in parts for piece in part.pieces
                                     if piece.contact}))))

    def forget(self, user_id: str, values: Iterable[str], *, mark_ms: int | None = None,
               ) -> list[str]:
        """Mark the user's digests of ``values`` forgotten now (or at ``mark_ms``); the
        digests marked."""
        return self.mark(user_id, [self.key.digest(value) for value in values],
                         mark_ms=mark_ms)

    def mark(self, user_id: str, digests: Iterable[str], *, mark_ms: int | None = None,
             ) -> list[str]:
        """Mark the user's ``digests`` forgotten at ``mark_ms`` (now by default)."""
        now = self.clock_ms() if mark_ms is None else mark_ms
        marked: list[str] = []
        with self._lock:
            rows = self._loaded()
            connection = self._open()
            for digest in digests:
                known = rows.get((user_id, digest))
                short = True if known is None else known[0]
                connection.execute(
                    "INSERT INTO value (user_id, digest, kind, short, first_ms, forgotten_ms, "
                    "mark_ms) VALUES (?, ?, 'forgotten', ?, ?, ?, ?) ON CONFLICT "
                    "(user_id, digest) DO UPDATE SET forgotten_ms = excluded.forgotten_ms, "
                    "mark_ms = max(coalesce(value.mark_ms, 0), excluded.mark_ms)",
                    (user_id, digest, int(short), now, now, now))
                rows[(user_id, digest)] = (short, now)
                marked.append(digest)
            self._changed(user_id)
            privacy_epoch.advance()
        return marked

    def forgotten(self, user_id: str) -> Mapping[str, int]:
        """The user's forgotten digests and when each was forgotten."""
        with self._lock:
            return {digest: forgotten for (user, digest), (_, forgotten)
                    in self._loaded().items() if user == user_id and forgotten is not None}

    def marks(self, user_id: str | None = None) -> dict[str, dict[str, int]]:
        """Each user's marked digests (a mark of the last `SEALED_DAYS` days, or of a sweep
        still open) and the time of each mark."""
        now = self.clock_ms()
        with self._lock:
            connection = self._open()
            found: dict[str, dict[str, int]] = {}
            query = ("SELECT user_id, digest, mark_ms FROM value WHERE mark_ms IS NOT NULL "
                     "AND mark_ms >= ?") + ("" if user_id is None else " AND user_id = ?")
            for user, digest, mark in connection.execute(
                    query, (now - SEALED_MS,) if user_id is None else (now - SEALED_MS, user_id)):
                found.setdefault(user, {})[digest] = mark
            for row in self.sweeps(states=OPEN_STATES, user_id=user_id):
                if row.mark_ms is not None:
                    for digest in row.digests:
                        found.setdefault(row.user_id, {}).setdefault(digest, row.mark_ms)
            return found

    def occurrences(self, user_id: str, digests: Iterable[str],
                    ) -> list[tuple[str, str, str, int, int, int]]:
        """The labeled places of the user's short ``digests``: (digest, session id, request
        id, message ordinal, character start, end)."""
        wanted = sorted(set(digests))
        if not wanted:
            return []
        with self._lock:
            connection = self._open()
            found: list[tuple[str, str, str, int, int, int]] = []
            for start in range(0, len(wanted), 500):
                chunk = wanted[start:start + 500]
                found.extend(connection.execute(
                    "SELECT digest, session_id, request_id, ordinal, char_start, char_end FROM "
                    f"occurrence WHERE user_id = ? AND digest IN ({','.join('?' * len(chunk))})",
                    (user_id, *chunk)))
            return found

    def expire(self) -> int:
        """Forget the clear values of forgotten values past `SEALED_DAYS` days (their
        digests stay) and the closed sweeps as old; how many values were unsealed."""
        cutoff = self.clock_ms() - SEALED_MS
        with self._lock:
            connection = self._open()
            changed = connection.execute(
                "UPDATE value SET sealed = NULL WHERE forgotten_ms IS NOT NULL AND "
                "sealed IS NOT NULL AND coalesce(mark_ms, forgotten_ms) < ?", (cutoff,)).rowcount
            occurrences = connection.execute(
                "DELETE FROM occurrence WHERE (user_id, digest) IN (SELECT user_id, digest "
                "FROM value WHERE forgotten_ms IS NOT NULL AND "
                "coalesce(mark_ms, forgotten_ms) < ?)", (cutoff,)).rowcount
            sweeps = connection.execute(
                "DELETE FROM sweep WHERE state NOT IN ('planned', 'marked') AND created_ms < ?",
                (cutoff,)).rowcount
            # A piece of forgotten values alone goes with the last of them.
            pieces = connection.execute(
                "UPDATE piece SET sealed = NULL WHERE sealed IS NOT NULL AND "
                "(user_id, owner) IN (SELECT user_id, digest FROM value WHERE forgotten_ms IS "
                "NOT NULL AND coalesce(mark_ms, forgotten_ms) < ?)", (cutoff,)).rowcount
            if changed or pieces:
                self._changed(None)
            if changed or occurrences or sweeps or pieces:
                privacy_epoch.advance()
            return changed

    def delete_user(self, user_id: str) -> int:
        """Every row of the user, in every table."""
        with self._lock:
            rows = self._loaded()
            gone = [key for key in rows if key[0] == user_id]
            connection = self._open()
            for table in ("value", "alias", "occurrence", "piece", "piece_scan", "sweep"):
                connection.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            for key in gone:
                del rows[key]
            self._changed(user_id)
            privacy_epoch.advance()
        return len(gone)

    def has_values(self) -> bool:
        with self._lock:
            return bool(self._loaded())

    def users(self) -> list[str]:
        with self._lock:
            return sorted({user for user, _ in self._loaded()} | {
                row[0] for row in self._open().execute("SELECT DISTINCT user_id FROM piece")})

    # Sweeps -----------------------------------------------------------------------------
    def sweep_put(self, row: SweepRow) -> None:
        """Write one sweep row; what reads hide changes when its state does (`generation`)."""
        with self._lock:
            connection = self._open()
            before = connection.execute("SELECT state, mark_ms FROM sweep WHERE sweep_id = ?",
                                        (row.sweep_id,)).fetchone()
            connection.execute(
                "INSERT OR REPLACE INTO sweep (sweep_id, user_id, source, add_ids, digests, "
                "mark_ms, state, attempts, next_ms, counts, preread, created_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (row.sweep_id, row.user_id, row.source,
                 json.dumps(dict(row.add_ids), sort_keys=True), json.dumps(list(row.digests)),
                 row.mark_ms, row.state, row.attempts, row.next_ms,
                 None if row.counts is None else json.dumps(dict(row.counts), sort_keys=True),
                 None if row.preread is None else json.dumps(dict(row.preread), sort_keys=True),
                 row.created_ms))
            if before is None or tuple(before) != (row.state, row.mark_ms):
                self.generation += 1
                privacy_epoch.advance()

    def sweep_abandon(self, sweep_id: str) -> bool:
        """Abandon a sweep that is still ``planned``, in one conditional update: a sweep
        marked meanwhile stays marked. Whether it was abandoned."""
        with self._lock:
            changed = self._open().execute(
                "UPDATE sweep SET state = 'abandoned' WHERE sweep_id = ? AND state = 'planned'",
                (sweep_id,)).rowcount
            if changed:
                self.generation += 1
                privacy_epoch.advance()
            return bool(changed)

    def sweeps(self, *, states: Iterable[str] | None = None, user_id: str | None = None,
               add_ids: Mapping[str, str] | None = None) -> list[SweepRow]:
        """Sweep rows by state, user and the Add or request they serve, oldest first."""
        clauses: list[str] = []
        parameters: list[object] = []
        if states is not None:
            wanted = sorted(set(states))
            clauses.append(f"state IN ({','.join('?' * len(wanted))})")
            parameters.extend(wanted)
        if user_id is not None:
            clauses.append("user_id = ?")
            parameters.append(user_id)
        if add_ids is not None:
            clauses.append("add_ids = ?")
            parameters.append(json.dumps(dict(add_ids), sort_keys=True))
        query = "SELECT sweep_id, user_id, source, add_ids, digests, mark_ms, state, attempts, " \
                "next_ms, counts, preread, created_ms FROM sweep"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        with self._lock:
            found = [_sweep_row(row) for row in self._open().execute(
                query + " ORDER BY created_ms, sweep_id", parameters)]
        return found


def _sweep_row(row: Sequence[Any]) -> SweepRow:
    return SweepRow(
        sweep_id=row[0], user_id=row[1], source=row[2],
        add_ids=cast(dict[str, str], json.loads(row[3])),
        digests=tuple(cast(list[str], json.loads(row[4]))), mark_ms=row[5], state=row[6],
        attempts=row[7], next_ms=row[8],
        counts=None if row[9] is None else cast(dict[str, Any], json.loads(row[9])),
        preread=None if row[10] is None else cast(dict[str, Any], json.loads(row[10])),
        created_ms=row[11])


def recorded_matchers(data_dir: Path, workspace: Path) -> Callable[[str], SecretMatcher]:
    """Each user's matcher of every value the folder's registry holds, forgotten ones too,
    read without writing (an export's); the detector alone for a folder with no registry.

    Raises:
        QuoteMemError: ``keyring_unavailable`` or ``keyring_invalid`` for a registry whose
            store key cannot be read (`tenant_value_key`).
    """
    path = data_dir / REGISTRY_FILE
    if not path.is_file():
        return lambda _: SecretMatcher()
    key, seal = tenant_keys(workspace)
    rows: dict[str, dict[str, bool]] = {}
    clear: dict[str, list[str]] = {}
    alone: dict[str, list[CutPiece]] = {}
    uri = sqlite_uri(path, "mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(value)")}
        query = "SELECT user_id, digest, short" + (", sealed" if "sealed" in columns else
                                                    ", NULL") + " FROM value"
        for user_id, digest, short, sealed in connection.execute(query):
            opened = None if sealed is None else seal.open(user_id, digest, sealed)
            if opened is not None and not short and key.digest(opened) == digest:
                clear.setdefault(user_id, []).append(opened)
            else:
                rows.setdefault(user_id, {})[digest] = bool(short)
        for user_id, digest, owner, token, sealed in _piece_rows(connection):
            written = None if sealed is None else seal.open(user_id, digest, sealed)
            if written is None:
                if token is not None:
                    rows.setdefault(user_id, {})[token] = False
            elif _found_anywhere(piece := _piece_read(written), owner):
                clear.setdefault(user_id, []).append(piece.text)
            else:
                alone.setdefault(user_id, []).append(piece)
    return lambda user_id: SecretMatcher(
        key, rows.get(user_id, {}), ExactValues.of(clear.get(user_id, ())) or None,
        pieces=(*alone.get(user_id, ()), CutValues(tuple(clear.get(user_id, ()))),
                CutValues(tuple(piece.text for piece in alone.get(user_id, ())
                                if piece.contact))))


def _found_anywhere(piece: CutPiece, owners: Collection[str]) -> bool:
    """Whether a piece of the registered values ``owners`` is found by its own characters
    wherever it stands, as a long value is."""
    return bool(owners) and not piece.placed and not is_short(piece.text)


def _piece_written(piece: CutPiece) -> str:
    return json.dumps([piece.text, piece.before, piece.after, piece.placed, piece.contact,
                       piece.begins, piece.ends])


def _piece_read(written: str) -> CutPiece:
    return CutPiece(*cast(tuple[str, str, str, bool, bool, bool, bool], json.loads(written)))


def _piece_rows(connection: sqlite3.Connection,
                ) -> list[tuple[str, str, str, str | None, str | None]]:
    """Every row of the registry's pieces; none in a registry of an earlier version."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND "
                          "name = 'piece'").fetchone() is None:
        return []
    return connection.execute(
        "SELECT user_id, digest, owner, token, sealed FROM piece").fetchall()


def marked_values(data_dir: Path, workspace: Path,
                  now_ms: int | None = None) -> Callable[[str], ExactValues | None]:
    """Each user's long values a forget marked in the last `SEALED_DAYS` days, or whose
    sweep has not finished, read without writing (an export's, a stopped store's listing's):
    what the service's answers hide while the switch is on. None for a user without any.

    Raises:
        QuoteMemError: The store key's refusals (`tenant_keys`).
    """
    path = data_dir / REGISTRY_FILE
    if not path.is_file():
        return lambda _: None
    key, seal = tenant_keys(workspace)
    cutoff = (time.time_ns() // 1_000_000 if now_ms is None else now_ms) - SEALED_MS
    marked: dict[str, set[str]] = {}
    found: dict[str, list[str]] = {}
    uri = sqlite_uri(path, "mode=ro")
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        columns = {row[1] for row in connection.execute("PRAGMA table_info(value)")}
        if "mark_ms" not in columns or "sweep" not in tables:
            return lambda _: None
        for user_id, digest in connection.execute(
                "SELECT user_id, digest FROM value WHERE mark_ms >= ?", (cutoff,)):
            marked.setdefault(user_id, set()).add(digest)
        for user_id, digests in connection.execute(
                "SELECT user_id, digests FROM sweep WHERE state IN ('planned', 'marked', "
                "'incomplete')"):
            marked.setdefault(user_id, set()).update(cast(list[str], json.loads(digests)))
        for user_id, digest, short, sealed in connection.execute(
                "SELECT user_id, digest, short, sealed FROM value WHERE sealed IS NOT NULL"):
            if short or digest not in marked.get(user_id, ()):
                continue
            opened = seal.open(user_id, digest, sealed)
            if opened is not None and key.digest(opened) == digest:
                found.setdefault(user_id, []).append(opened)
        for user_id, digest, owner, _, sealed in _piece_rows(connection):
            written = None if sealed is None or owner not in marked.get(user_id, ()) else (
                seal.open(user_id, digest, sealed))
            if written is not None and _found_anywhere(piece := _piece_read(written), owner):
                found.setdefault(user_id, []).append(piece.text)
    exact = {user_id: ExactValues.of(values) for user_id, values in found.items()}
    return exact.get


def _tenant_key(workspace: Path) -> bytes:
    try:
        descriptor = open_private_file(workspace / "tenant.key", os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as stream:
            key = stream.read(33)
    except (OSError, QuoteMemError) as error:
        raise QuoteMemError("keyring_unavailable", "The store key is unavailable") from error
    if len(key) != 32:
        raise QuoteMemError("keyring_invalid", "The store key must contain 32 bytes")
    return key


def store_key(workspace: Path) -> bytes:
    """The store's 32-byte key file (``workspace/tenant.key``), from which each sidecar derives
    its own key (HKDF with its own label).

    Raises:
        QuoteMemError: ``keyring_unavailable`` or ``keyring_invalid``.
    """
    return _tenant_key(workspace)


def tenant_value_key(workspace: Path) -> ValueKey:
    """The registry key, derived from the store's key file (``tenant.key``).

    Raises:
        QuoteMemError: ``keyring_unavailable`` when the key file cannot be read.
    """
    return ValueKey.derive(_tenant_key(workspace))


def tenant_keys(workspace: Path) -> tuple[ValueKey, SealKey]:
    """The registry's digest and seal keys, both derived from the store's key file."""
    key = _tenant_key(workspace)
    return ValueKey.derive(key), SealKey.derive(key)


@dataclass
class KeptSecrets:
    """One service's privacy-data setting and, in a kept store, its registry (opened on
    first use, once the store's key file exists). The setting changes while the service
    runs (`change`): the object is replaced whole under the lock and `epoch` counts the
    changes, so the ingest side and every read take one consistent snapshot of it for each
    use (``AgentGateway.privacy``, ``AgentGateway.privacy_epoch``).

    Attributes:
        setting: The current setting.
        data_dir: The data folder (the registry's home).
        workspace: The store directory (its ``tenant.key``).
    """

    setting: SecretsSetting
    data_dir: Path
    workspace: Path
    clock_ms: Callable[[], int] = field(default=lambda: time.time_ns() // 1_000_000)
    epoch: int = 0
    """How many times the setting changed while the service runs (`change`): what a cache of
    anything a read shows keys on, with the setting itself."""
    _registry: SecretRegistry | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _wire: tuple[int, SecretMatcher] | None = None

    @property
    def keep(self) -> bool:
        return self.setting.keep

    @property
    def kept_store(self) -> bool:
        return self.setting.kept_store

    @property
    def hidden(self) -> bool:
        return self.setting.hidden

    def registry(self) -> SecretRegistry | None:
        """The registry of a kept store; None otherwise or while the key file is missing."""
        if not self.setting.kept_store:
            return None
        with self._lock:
            if self._registry is None:
                try:
                    key, seal = tenant_keys(self.workspace)
                except QuoteMemError:
                    return None
                self._registry = SecretRegistry(self.data_dir / REGISTRY_FILE, key, seal,
                                                clock_ms=self.clock_ms)
            return self._registry

    def matcher(self, user_id: str | None = None, *, forgotten: bool = False,
                pieces: bool = False) -> SecretMatcher:
        """The detector with the registered values (of ``user_id``, or of everyone); with
        ``forgotten``, the values forgotten since too; with ``pieces``, the pieces of cut
        ones too (`SecretRegistry.matcher`)."""
        registry = self.registry()
        return SecretMatcher() if registry is None else registry.matcher(
            user_id, forgotten=forgotten, pieces=pieces)

    def read_parts(self, user_id: str, messages: Iterable[tuple[str, Sequence[int]]]) -> None:
        """Register the pieces the parts of ``messages`` hold of every value recognized in a
        message read whole: those a detector finds, with the registered ones of every user.
        Each message is its text and the characters its second and later parts begin at. A
        value of several words is registered as it stands too (``cut_values.phrases``)."""
        registry = self.registry()
        if registry is None:
            return
        held = list(messages)
        registry.register_pieces(user_id, [piece for text, _ in held
                                           for piece in phrases(text, secret_spans(text))],
                                 whole=True)
        # Known now in every message, also where it is said without its label.
        matcher = registry.matcher(forgotten=True, pieces=True)
        registry.register_pieces(user_id, [piece for text, starts in held
                                           for piece in cut_pieces(text, starts,
                                                                   matcher.spans(text))])

    def read_add(self, user_id: str, texts: Sequence[str]) -> None:
        """`read_parts` of one Add's messages, cut as the store will cut them, before
        anything of the Add goes to a provider."""
        self.read_parts(user_id, [(text, part_starts(text)) for text in texts])

    def read_stored(self, messages: Callable[[str], Iterable[tuple[str, Sequence[int]]]],
                    users: Iterable[str] | None = None) -> None:
        """`read_parts` of the stored messages of each user (of ``users``) not read since a
        value of theirs was registered: the messages an earlier version stored, and those
        that said a value before it was known for one."""
        registry = self.registry()
        if registry is None:
            return
        wanted = None if users is None else set(users)
        for user in registry.unread():
            if wanted is None or user in wanted:
                self.read_parts(user, messages(user))
                registry.was_read(user)

    def change(self, keep: bool,
               prepare: Callable[[SecretsSetting], None] = lambda _setting: None,
               ) -> SecretsSetting:
        """Change the setting to ``keep`` and save it (`secrets.change_setting`); the new
        setting. ``prepare`` runs first with the setting to come (the service marks a folder
        that is to keep privacy data), so its failure changes nothing. A change also advances
        the process's privacy epoch (``core.privacy_epoch``): every cache of what an answer
        shows is dropped, as after a forget.

        Raises:
            QuoteMemError: ``operation_conflict`` for a pinned setting.
            OSError: When ``prepare`` or the file write fails; nothing changed.
        """
        with self._lock:
            refuse_pinned(self.setting)
            prepare(SecretsSetting(keep, "data_dir", keep or self.setting.marker))
            self.setting = change_setting(self.setting, keep, self.data_dir,
                                          clock_ms=self.clock_ms)
            self.epoch += 1
            privacy_epoch.advance()
            return self.setting

    def wire(self) -> SecretMatcher | None:
        """What never goes to a model provider (`wire_matcher`), read for each request: None
        while the folder has never kept privacy data, whose Adds and queries carry redaction
        markers instead of secrets (a label before a marker is no value to replace)."""
        return self.wire_matcher() if self.setting.kept_store else None

    def wire_matcher(self) -> SecretMatcher:
        """What never goes to a model provider: the detector with every value the folder
        registered, of every user, forgotten ones too (a forget's tombstone keeps the words
        of the memory it forgot, and later reviews and forgets read them)."""
        registry = self.registry()
        if registry is None:
            return SecretMatcher()
        cached = self._wire
        if cached is not None and cached[0] == registry.generation:
            return cached[1]
        generation = registry.generation
        matcher = registry.matcher(forgotten=True, pieces=True)
        self._wire = (generation, matcher)
        return matcher

    def close(self) -> None:
        with self._lock:
            if self._registry is not None:
                self._registry.close()
