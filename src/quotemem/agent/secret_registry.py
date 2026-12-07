"""The kept values of one data folder, by keyed digest (``QUOTEMEM_KEEP_SECRETS``).

A value said with a label ("my password is hunter22") is recognized there; once a model
wrote it again without the label ("The user's Wi-Fi password, hunter22, ...") nothing
would. So every value found in an Add of a store that keeps secrets is registered here
(``secret-values.sqlite`` in the data folder, a private file) as an HMAC digest under a
key derived from the store's own key file, with its kind and whether it is short
(`quotemem.agent.secrets.is_short`). The registry holds no value in clear. It serves the
placeholders on the wire, hiding at read, and the forgets: a forget marks the digests of
the values it removed ``forgotten``, and words said before the forget and saved later are
stored with those values hidden. A forgotten digest is kept: the placeholders toward the
providers still replace its value, which the forget's tombstone keeps
(`KeptSecrets.wire_matcher`), and an export hides every value the folder registered,
forgotten ones too, in the statements of its forgets (`recorded_matchers`).

`KeptSecrets` bundles the start's setting with the registry, opened on first use.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from urllib.request import pathname2url

from quotemem.agent.secrets import SecretMatcher, SecretsSetting, ValueKey, is_short
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file

REGISTRY_FILE: Final = "secret-values.sqlite"
_SCHEMA: Final = (
    "CREATE TABLE value (user_id TEXT NOT NULL, digest TEXT NOT NULL, kind TEXT NOT NULL, "
    "short INTEGER NOT NULL, first_ms INTEGER NOT NULL, forgotten_ms INTEGER, "
    "PRIMARY KEY (user_id, digest))",
)


@dataclass
class SecretRegistry:
    """The digests of one folder's kept values; a single writer (the service).

    Args:
        path: The registry file; created private on first write.
        key: The digest key.
        clock_ms: Epoch milliseconds.
    """

    path: Path
    key: ValueKey
    clock_ms: Callable[[], int] = field(default=lambda: time.time_ns() // 1_000_000)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _connection: sqlite3.Connection | None = None
    _rows: dict[tuple[str, str], tuple[bool, int | None]] | None = None

    def _open(self) -> sqlite3.Connection:
        if self._connection is not None:
            return self._connection
        fresh = not (self.path.exists() or self.path.is_symlink())
        os.close(open_private_file(self.path, (os.O_CREAT | os.O_EXCL | os.O_RDWR) if fresh
                                   else os.O_RDWR))
        connection = sqlite3.connect(str(self.path), isolation_level=None,
                                     check_same_thread=False)
        try:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("PRAGMA journal_mode = DELETE")
            known = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            if not known:
                for statement in _SCHEMA:
                    connection.execute(statement)
            elif "value" not in known:
                raise QuoteMemError("schema_invalid", f"{REGISTRY_FILE} is not a registry")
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

    def _loaded(self) -> dict[tuple[str, str], tuple[bool, int | None]]:
        self._open()
        assert self._rows is not None
        return self._rows

    def close(self) -> None:
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
                self._rows = None

    def register(self, user_id: str, values: Iterable[tuple[str, str]]) -> int:
        """Record each (kind, normalized value) for the user; a forgotten one is current
        again. Returns how many rows were new or revived."""
        now = self.clock_ms()
        changed = 0
        with self._lock:
            rows = self._loaded()
            connection = self._open()
            for kind, value in values:
                digest = self.key.digest(value)
                known = rows.get((user_id, digest))
                if known is not None and known[1] is None:
                    continue
                short = is_short(value)
                connection.execute(
                    "INSERT INTO value (user_id, digest, kind, short, first_ms, forgotten_ms) "
                    "VALUES (?, ?, ?, ?, ?, NULL) ON CONFLICT (user_id, digest) "
                    "DO UPDATE SET forgotten_ms = NULL",
                    (user_id, digest, kind, int(short), now))
                rows[(user_id, digest)] = (short, None)
                changed += 1
        return changed

    def matcher(self, user_id: str | None = None, *, forgotten: bool = False) -> SecretMatcher:
        """A matcher for the current values of one user, or of every user (None); with
        ``forgotten``, for the values forgotten since too."""
        with self._lock:
            rows = self._loaded()
            digests = {digest: short for (user, digest), (short, gone) in rows.items()
                       if (forgotten or gone is None) and (user_id is None or user == user_id)}
        return SecretMatcher(self.key, digests)

    def forget(self, user_id: str, values: Iterable[str]) -> list[str]:
        """Mark the user's digests of ``values`` forgotten now; the digests marked."""
        now = self.clock_ms()
        marked: list[str] = []
        with self._lock:
            rows = self._loaded()
            connection = self._open()
            for value in values:
                digest = self.key.digest(value)
                known = rows.get((user_id, digest))
                short = is_short(value) if known is None else known[0]
                connection.execute(
                    "INSERT INTO value (user_id, digest, kind, short, first_ms, forgotten_ms) "
                    "VALUES (?, ?, 'forgotten', ?, ?, ?) ON CONFLICT (user_id, digest) "
                    "DO UPDATE SET forgotten_ms = excluded.forgotten_ms",
                    (user_id, digest, int(short), now, now))
                rows[(user_id, digest)] = (short, now)
                marked.append(digest)
        return marked

    def forgotten(self, user_id: str) -> Mapping[str, int]:
        """The user's forgotten digests and when each was forgotten."""
        with self._lock:
            return {digest: forgotten for (user, digest), (_, forgotten)
                    in self._loaded().items() if user == user_id and forgotten is not None}

    def delete_user(self, user_id: str) -> int:
        with self._lock:
            rows = self._loaded()
            gone = [key for key in rows if key[0] == user_id]
            self._open().execute("DELETE FROM value WHERE user_id = ?", (user_id,))
            for key in gone:
                del rows[key]
        return len(gone)

    def has_values(self) -> bool:
        with self._lock:
            return bool(self._loaded())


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
    key = tenant_value_key(workspace)
    rows: dict[str, dict[str, bool]] = {}
    uri = f"file:{pathname2url(str(path))}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        for user_id, digest, short in connection.execute(
                "SELECT user_id, digest, short FROM value"):
            rows.setdefault(user_id, {})[digest] = bool(short)
    return lambda user_id: SecretMatcher(key, rows.get(user_id, {}))


def tenant_value_key(workspace: Path) -> ValueKey:
    """The registry key, derived from the store's key file (``tenant.key``).

    Raises:
        QuoteMemError: ``keyring_unavailable`` when the key file cannot be read.
    """
    try:
        descriptor = open_private_file(workspace / "tenant.key", os.O_RDONLY)
        with os.fdopen(descriptor, "rb") as stream:
            key = stream.read(33)
    except (OSError, QuoteMemError) as error:
        raise QuoteMemError("keyring_unavailable", "The store key is unavailable") from error
    if len(key) != 32:
        raise QuoteMemError("keyring_invalid", "The store key must contain 32 bytes")
    return ValueKey.derive(key)


@dataclass
class KeptSecrets:
    """One service's secrets setting and, in a kept store, its registry (opened on first
    use, once the store's key file exists).

    Attributes:
        setting: The start's switch.
        data_dir: The data folder (the registry's home).
        workspace: The store directory (its ``tenant.key``).
    """

    setting: SecretsSetting
    data_dir: Path
    workspace: Path
    clock_ms: Callable[[], int] = field(default=lambda: time.time_ns() // 1_000_000)
    _registry: SecretRegistry | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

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
                    key = tenant_value_key(self.workspace)
                except QuoteMemError:
                    return None
                self._registry = SecretRegistry(self.data_dir / REGISTRY_FILE, key,
                                                clock_ms=self.clock_ms)
            return self._registry

    def matcher(self, user_id: str | None = None) -> SecretMatcher:
        """The detector with the registered values (of ``user_id``, or of everyone)."""
        registry = self.registry()
        return SecretMatcher() if registry is None else registry.matcher(user_id)

    def wire_matcher(self) -> SecretMatcher:
        """What never goes to a model provider: the detector with every value the folder
        registered, of every user, forgotten ones too (a forget's tombstone keeps the words
        of the memory it forgot, and later reviews and forgets read them)."""
        registry = self.registry()
        return SecretMatcher() if registry is None else registry.matcher(forgotten=True)

    def close(self) -> None:
        with self._lock:
            if self._registry is not None:
                self._registry.close()
