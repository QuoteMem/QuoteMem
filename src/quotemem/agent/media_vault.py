"""The shared encrypted file for portraits and memory attachments.

Items own the data key and sealed parts. Mutable links to subjects and source
passages are outside the authenticated identity so they can change independently.
"""

from __future__ import annotations

import base64
import binascii
import os
import sqlite3
import tempfile
import threading
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Final, cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.agent.photo_debt import PhotoDebts
from quotemem.agent.photo_media import MediaError, clean_image
from quotemem.core import service_log
from quotemem.core.clock import now_ms
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import ensure_private_directory, open_private_file, sqlite_uri
from quotemem.core.sqlite_transaction import transaction
from quotemem.core.storage_faults import is_damage, storage_fault

PHOTOS_FILE: Final = Path("console") / "photos.sqlite3"
"""The photos' file, relative to the data directory."""
USER_SUBJECT: Final = "user"
"""The permanent subject of a user, present even before the first memory."""
FORMAT_VERSION: Final = 4
PORTRAIT_KIND: Final = "portrait"
ATTACHMENT_KIND: Final = "attachment"
SHOWN_STATE: Final = "shown"
HELD_STATE: Final = "held"
ASKING_STATE: Final = "asking"
NOTICE_VERSION: Final = 1
"""The version of the console's notice about stored photos, recorded with each
acknowledgment and each person's permission."""
MAX_PHOTO_BYTES: Final = 4 * 1_048_576
MIN_PHOTO_SIDE: Final = 256
MAX_PHOTO_SIDE: Final = 4096
MAX_THUMB_BYTES: Final = 32 * 1024
MAX_THUMB_SIDE: Final = 256
SEAL_LABEL: Final = b"quotemem subject photos v1"
_PICTURE_TYPES: Final = frozenset({"image/jpeg", "image/png", "image/webp"})
_THUMB_TYPES: Final = frozenset({"image/jpeg", "image/webp"})
_SCHEMA: Final = (
    "CREATE TABLE item (photo_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
    "kind TEXT NOT NULL CHECK (kind IN ('portrait', 'attachment')), "
    "state TEXT NOT NULL DEFAULT 'shown' CHECK (state IN ('shown', 'asking', 'held')), "
    "media_type TEXT NOT NULL, thumb_type TEXT NOT NULL, width INTEGER NOT NULL, "
    "height INTEGER NOT NULL, bytes INTEGER NOT NULL, rev INTEGER NOT NULL, "
    "wrapped_key BLOB NOT NULL, added_ms INTEGER NOT NULL, "
    "permission_confirmed INTEGER NOT NULL, permission_at_ms INTEGER, permission_notice INTEGER)",
    "CREATE INDEX item_user ON item (user_id, kind)",
    "CREATE TABLE portrait (photo_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
    "subject_id TEXT NOT NULL, subject_type TEXT NOT NULL, "
    "subject_keys TEXT NOT NULL, namers TEXT NOT NULL, ask_remove INTEGER NOT NULL DEFAULT 0, "
    "UNIQUE (user_id, subject_id))",
    "CREATE VIEW photo AS SELECT i.*, p.subject_id, p.subject_type, p.subject_keys, "
    "p.namers, p.ask_remove FROM item i JOIN portrait p USING (photo_id, user_id) "
    "WHERE i.kind = 'portrait'",
    "CREATE TABLE document (photo_id TEXT NOT NULL, memory_id TEXT NOT NULL, "
    "revision_id TEXT NOT NULL, passages TEXT NOT NULL, PRIMARY KEY (photo_id, memory_id))",
    "CREATE INDEX memory_photos ON document (memory_id, photo_id)",
    "CREATE TABLE tag (photo_id TEXT NOT NULL, subject_id TEXT NOT NULL, "
    "subject_type TEXT NOT NULL, subject_keys TEXT NOT NULL, PRIMARY KEY (photo_id, subject_id))",
    "CREATE TABLE part (photo_id TEXT NOT NULL, part TEXT NOT NULL, data BLOB NOT NULL, "
    "PRIMARY KEY (photo_id, part))",
    "CREATE TABLE upload (photo_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
    "request_key TEXT NOT NULL, UNIQUE (user_id, request_key))",
    "CREATE TABLE model (photo_id TEXT PRIMARY KEY, provider TEXT NOT NULL, "
    "provider_model TEXT, rig TEXT NOT NULL, bytes INTEGER NOT NULL, rev INTEGER NOT NULL, "
    "added_ms INTEGER NOT NULL)",
    "CREATE TABLE job (job_id TEXT PRIMARY KEY, photo_id TEXT NOT NULL, state TEXT NOT NULL, "
    "provider TEXT NOT NULL, task_id TEXT, created_ms INTEGER NOT NULL)",
    "CREATE INDEX job_photo ON job (photo_id)",
    # A choice needs neither an image nor consent. The integer key orders picks even
    # when the clock repeats, and survives VACUUM and subject reassignment.
    "CREATE TABLE figure (picked INTEGER PRIMARY KEY, user_id TEXT NOT NULL, "
    "subject_id TEXT NOT NULL, look TEXT NOT NULL, figure INTEGER NOT NULL, "
    "subject_keys TEXT NOT NULL, UNIQUE (user_id, subject_id, look))",
    "CREATE TABLE user_state (user_id TEXT PRIMARY KEY, settled TEXT, "
    "gen INTEGER NOT NULL DEFAULT 0, live_seq INTEGER, notice_ms INTEGER, "
    "notice_version INTEGER) WITHOUT ROWID",
    "CREATE TABLE meta (name TEXT PRIMARY KEY, value INTEGER NOT NULL) WITHOUT ROWID",
)
_CREATED: Final = tuple((statement.split()[2], statement) for statement in _SCHEMA
                       if statement.startswith("CREATE TABLE"))
_TABLES: Final = tuple(name for name, _statement in _CREATED)
_PHOTO_TABLES: Final = tuple(name for name, statement in _CREATED if "photo_id TEXT" in statement)
"""The tables whose rows belong to one photo."""
_PART_TABLE: Final = "part"
_KEY_TABLES: Final = tuple(table for table in _PHOTO_TABLES if table != _PART_TABLE)
_CHECKED: Final = "ok"
"""What ``PRAGMA quick_check`` answers for a sound file."""
_PICTURE: Final = "img"
_THUMB: Final = "thumb"


class PhotoError(ValueError):
    """A refusal of the photo routes; ``code`` names it (the console answers it with its own
    status, ``console.app.PHOTO_ERRORS``)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def mark_text(mark: tuple[int, ...] | None) -> str | None:
    """A forget mark as the file keeps it."""
    return None if mark is None else ".".join(str(value) for value in mark)


class PhotoKey:
    """Seals each photo's data key under the folder's key, and each part under its data key.

    Args:
        store_key: The store's 32-byte key file; only the derived key is kept.
    """

    def __init__(self, store_key: bytes) -> None:
        self._key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                         info=SEAL_LABEL).derive(store_key)

    @staticmethod
    def _bound(*parts: str) -> bytes:
        return b"\0".join(part.encode("utf-8", "surrogatepass") for part in parts)

    def wrap(self, data_key: bytes, user_id: str, photo_id: str) -> bytes:
        nonce = os.urandom(12)
        return nonce + AESGCM(self._key).encrypt(
            nonce, data_key, self._bound("qm-photo-key-v1", user_id, photo_id))

    def unwrap(self, wrapped: bytes, user_id: str, photo_id: str) -> bytes:
        try:
            return AESGCM(self._key).decrypt(wrapped[:12], wrapped[12:], self._bound(
                "qm-photo-key-v1", user_id, photo_id))
        except (InvalidTag, ValueError) as error:
            raise PhotoError("photo_unreadable", "A photo's key does not open") from error

    def seal_part(self, data_key: bytes, data: bytes, user_id: str,
                  photo_id: str, part: str) -> bytes:
        nonce = os.urandom(12)
        return nonce + AESGCM(data_key).encrypt(nonce, data, self._bound(
            "qm-photo-v1", user_id, photo_id, part))

    def open_part(self, data_key: bytes, sealed: bytes, user_id: str,
                  photo_id: str, part: str) -> bytes:
        try:
            return AESGCM(data_key).decrypt(sealed[:12], sealed[12:], self._bound(
                "qm-photo-v1", user_id, photo_id, part))
        except (InvalidTag, ValueError) as error:
            raise PhotoError("photo_unreadable", "A photo does not open") from error


def _decode(value: object, what: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise PhotoError("invalid_request", f"{what} is base64 text")
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as error:
        raise PhotoError("invalid_request", f"{what} is base64 text") from error


def _media(error: MediaError) -> PhotoError:
    return PhotoError(error.code, str(error))


def images(request: Mapping[str, object]) -> tuple[tuple[str, int, int, bytes], tuple[str, bytes]]:
    """Check both parts and remove embedded metadata before storage."""
    picture, thumb = _decode(request.get("image_b64"), "image_b64"), _decode(
        request.get("thumb_b64"), "thumb_b64")
    try:
        cleaned = clean_image(picture, allowed=_PICTURE_TYPES, max_bytes=MAX_PHOTO_BYTES,
                              min_side=MIN_PHOTO_SIDE, max_side=MAX_PHOTO_SIDE)
        small = clean_image(thumb, allowed=_THUMB_TYPES, max_bytes=MAX_THUMB_BYTES,
                            min_side=1, max_side=MAX_THUMB_SIDE)
    except MediaError as error:
        raise _media(error) from error
    return (cleaned.media_type, cleaned.width, cleaned.height, cleaned.data), (
        small.media_type, small.data)


class MediaVault:
    """One data folder's encrypted media; thread-safe (see the module docstring).

    Args:
        path: The SQLite file (`PHOTOS_FILE` under the data directory), created on the
            first upload; None keeps the photos in memory only (tests).
        store_key: Reads the store's key file (``secret_registry.store_key``); called once,
            on first use.
        clock_ms: The wall clock in epoch milliseconds.
        read_only: Open an existing file read only, never changing or replacing it (an
            export of a stopped service's folder).
    """

    def __init__(self, path: Path | None, store_key: Callable[[], bytes], *,
                 clock_ms: Callable[[], int] = now_ms,
                 read_only: bool = False) -> None:
        self._path = path
        self._read_only = read_only
        self._store_key = store_key
        self._clock_ms = clock_ms
        self._lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None
        self._key: PhotoKey | None = None
        self.debts = PhotoDebts(path)

    # File -----------------------------------------------------------------------------
    def _seal(self) -> PhotoKey:
        if self._key is None:
            self._key = PhotoKey(self._store_key())
        return self._key

    def set_aside(self) -> bool:
        """A persistent notice, including after a restart. Never open recovery copies."""
        return self._path is not None and any(self._path.parent.glob("photos-set-aside-*"))

    def _open(self, *, create: bool) -> sqlite3.Connection | None:
        if self._connection is not None:
            return self._connection
        path = self._path
        if path is not None and not create and not (path.exists() or path.is_symlink()):
            return None
        try:
            connection = self._connect()
        except sqlite3.OperationalError:
            # A busy or full disk is transient. Never move a live writer's database.
            raise
        except (sqlite3.DatabaseError, QuoteMemError) as error:
            if path is None or self._read_only or not path.is_file() or path.is_symlink() \
                    or storage_fault(error) is not None:
                raise
            if is_damage(error):
                service_log.fault(service_log.Place.STORE_DAMAGED, error, file=MediaVault)
            ensure_private_directory(path.parent)
            saved = Path(tempfile.mkdtemp(prefix="photos-set-aside-", dir=path.parent))
            for suffix in ("", "-journal", "-wal", "-shm"):
                source = path.with_name(path.name + suffix)
                if source.exists() or source.is_symlink():
                    source.rename(saved / source.name)
            connection = self._connect()
        self._connection = connection
        return connection

    def _connect(self) -> sqlite3.Connection:
        path = self._path
        if path is None:
            connection = sqlite3.connect(":memory:", isolation_level=None,
                                         check_same_thread=False)
        elif self._read_only:
            connection = sqlite3.connect(sqlite_uri(path.resolve(), "mode=ro"), uri=True,
                                         check_same_thread=False)
            connection.execute("PRAGMA query_only = ON")
        else:
            ensure_private_directory(path.parent)
            fresh = not (path.exists() or path.is_symlink())
            # Created (or checked) private and single-link before SQLite opens it; its
            # journal takes the same mode.
            os.close(open_private_file(path, (os.O_CREAT | os.O_EXCL | os.O_RDWR) if fresh
                                       else os.O_RDWR))
            connection = sqlite3.connect(sqlite_uri(path), uri=True, timeout=1,
                                         isolation_level=None,
                                         check_same_thread=False)
        try:
            if not self._read_only:
                # Recover a hot journal before inspecting the file or its schema.
                connection.execute("SELECT COUNT(*) FROM sqlite_schema").fetchone()
                _durable(connection)
                connection.execute("PRAGMA temp_store = MEMORY")
            known = {row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if not known:
                with transaction(connection):
                    for statement in _SCHEMA:
                        connection.execute(statement)
                    connection.execute(f"PRAGMA user_version = {FORMAT_VERSION}")
            elif version != FORMAT_VERSION or not set(_TABLES) <= known or connection.execute(
                    "PRAGMA quick_check").fetchone()[0] != _CHECKED:
                raise sqlite3.DatabaseError("not a photos file of this format")
            if not self._read_only:
                _reclaim(connection)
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

    def _write[T](self, operation: Callable[[sqlite3.Connection], T], *, create: bool = False,
                  retry: bool = True) -> T | None:
        """Run ``operation`` in one transaction (the lock is taken); None without a file."""
        with self._lock:
            connection = self._open(create=create)
            if connection is None:
                return None
            for attempt in range(3):
                try:
                    with transaction(connection):
                        result = operation(connection)
                    break
                except sqlite3.OperationalError as error:
                    # A streaming import is never replayed.
                    if attempt == 2 or not retry or error.sqlite_errorcode not in {
                            sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                        raise
            else:
                raise AssertionError("Unreachable")
            # Never replay a committed mutation if reclaiming space is blocked.
            _reclaim(connection)
            return result

    def reclaim(self) -> None:
        """Finish interrupted ciphertext disposal, including an empty album."""
        self._read(_reclaim, None)

    def _read[T](self, operation: Callable[[sqlite3.Connection], T], empty: T) -> T:
        with self._lock:
            connection = self._open(create=False)
            return empty if connection is None else operation(connection)

    def _insert_item(self, connection: sqlite3.Connection, user_id: str, kind: str,
                     photo_id: str, data_key: bytes, seal: PhotoKey, *,
                     picture: tuple[str, int, int, bytes], thumb: tuple[str, bytes],
                     rev: int, permission: bool, added_ms: int | None = None) -> None:
        media_type, width, height, data = picture
        now = self._clock_ms()
        connection.execute(
            "INSERT INTO item (photo_id, user_id, kind, media_type, thumb_type, width, "
            "height, bytes, rev, wrapped_key, added_ms, permission_confirmed, "
            "permission_at_ms, permission_notice) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "?, ?, ?)",
            (photo_id, user_id, kind, media_type, thumb[0], width, height, len(data), rev,
             seal.wrap(data_key, user_id, photo_id), now if added_ms is None else added_ms,
             int(permission), now if permission else None, NOTICE_VERSION if permission else None))
        for part, value in ((_PICTURE, data), (_THUMB, thumb[1])):
            connection.execute("INSERT INTO part VALUES (?, ?, ?)", (
                photo_id, part, seal.seal_part(data_key, value, user_id, photo_id, part)))
        bump(connection, user_id)


def noticed(connection: sqlite3.Connection, user_id: str) -> bool:
    """Whether the user acknowledged the notice about stored photos in this folder."""
    row = connection.execute("SELECT notice_ms FROM user_state WHERE user_id = ?",
                             (user_id,)).fetchone()
    return row is not None and row[0] is not None


def bump(connection: sqlite3.Connection, user_id: str) -> None:
    """Count one change of the user's photos, so a settle that read the subjects before it
    checks again."""
    connection.execute("INSERT INTO user_state (user_id, settled, gen) VALUES (?, NULL, 1) "
                       "ON CONFLICT (user_id) DO UPDATE SET gen = gen + 1", (user_id,))


def _durable(db: sqlite3.Connection) -> None:
    """EXTRA syncs the directory after unlinking the private rollback journal."""
    db.execute("PRAGMA journal_mode = DELETE")
    db.execute("PRAGMA synchronous = EXTRA")
    db.execute("PRAGMA secure_delete = ON")


def _reclaim(db: sqlite3.Connection) -> None:
    """Delete sealed parts only after the key transaction and its journal are gone.

    Each queued id is removed in the same transaction as its parts. A hot
    journal here contains ciphertext without its key. Bound each journal even
    when erasing a whole album. Another reader may delay this second phase.
    """
    while rows := db.execute(
            "SELECT name FROM meta WHERE name GLOB 'purge:*' LIMIT 4").fetchall():
        with transaction(db):
            for name, in rows:
                db.execute("DELETE FROM part WHERE photo_id = ?", (name[6:],))
                db.execute("DELETE FROM meta WHERE name = ?", (name,))


def shred(connection: sqlite3.Connection, photo_ids: Iterable[str], *,
           counted: bool = True) -> None:
    """Atomically erase the wrapped keys and links and queue their sealed parts."""
    shredded = list(photo_ids)
    for photo_id in shredded:
        for table in _KEY_TABLES:
            connection.execute(f"DELETE FROM {table} WHERE photo_id = ?", (photo_id,))
        connection.execute("INSERT OR IGNORE INTO meta VALUES (?, 1)", ("purge:" + photo_id,))
    if shredded and counted:
        count_shred(connection)


def count_shred(connection: sqlite3.Connection) -> None:
    """Make the next cloud copy replace one that still contains deleted data."""
    connection.execute("INSERT INTO meta (name, value) VALUES ('shred_seq', 1) "
                       "ON CONFLICT (name) DO UPDATE SET value = value + 1")


def shred_seq(path: Path) -> int:
    """How many times photos were shredded in the photos file at ``path`` (0 without the
    file). The cloud copy adds it to the store's own count of deleting transactions, so a
    photo removed after a copy replaces that copy (``cloud.service``).

    Raises:
        sqlite3.Error: When the file cannot be read now (busy past 5 seconds, damaged).
    """
    if not path.is_file():
        return 0
    with closing(sqlite3.connect(sqlite_uri(path.resolve(), "mode=ro"), uri=True,
                                 timeout=5.0)) as connection:
        row = connection.execute("SELECT value FROM meta WHERE name = 'shred_seq'").fetchone()
    return 0 if row is None else int(row[0])


def settled_through(copy: Path) -> int | None:
    """Latest store generation covered by every photo and figure in the staged file."""
    with closing(sqlite3.connect(sqlite_uri(copy, "mode=ro"), uri=True)) as db:
        return db.execute(
            "SELECT MIN(COALESCE(live_seq, -1)) FROM ("
            "SELECT user_id FROM item UNION SELECT user_id FROM figure"
            ") LEFT JOIN user_state USING (user_id)").fetchone()[0]


def prune_copy(copy: Path, marks: Mapping[str, tuple[int, int, int]], seq: int,
               *, source: Path | None = None) -> int:
    """Keep in a staged copy of the photos file only the photos of users settled at the
    forget mark of the store's copy and at or after its change count (``marks``: user scope
    id → counters, and ``seq``, both read with that copy; a user without a scope has no mark
    there), then rewrite the copy so no removed page stays in it. Staging uses the same
    recoverable key deletion as the vault. The page cache stays bounded even if all the photos
    must go.

    A cloud copy taken after a forget, or an Add that took a subject, committed but before
    the photos were settled therefore never carries a photo of that subject. A photo settled
    at a later count has a subject that is live then.
    """
    from quotemem.core.identity import scope_id

    connection = sqlite3.connect(sqlite_uri(copy), uri=True, isolation_level=None)
    try:
        _durable(connection)
        connection.execute("PRAGMA temp_store = FILE")
        connection.execute("PRAGMA cache_size = -4096")
        settled = {cast(str, user): (cast(str | None, mark), cast(int | None, live))
                   for user, mark, live in connection.execute(
                       "SELECT user_id, settled, live_seq FROM user_state")}
        debts = PhotoDebts(source or copy)
        pending = {user for user in settled if debts.pending(user)}
        safe = {user for user, (mark, live) in settled.items()
                if user not in pending and live is not None and live >= seq
                and mark == mark_text(marks.get(scope_id("user", user)))}
        removed = 0
        for user, in connection.execute("SELECT DISTINCT user_id FROM figure").fetchall():
            if user not in safe:
                removed += connection.execute(
                    "DELETE FROM figure WHERE user_id=? AND (subject_id!=? OR ?)",
                    (user, USER_SUBJECT, user in pending)).rowcount
        stale = [photo for photo, user, state in connection.execute(
            "SELECT photo_id, user_id, state FROM item")
            if state != SHOWN_STATE or user not in safe]
        for start in range(0, len(stale), 16):
            with transaction(connection):
                shred(connection, stale[start:start + 16], counted=False)
        _reclaim(connection)
        if stale or removed:
            connection.execute("VACUUM")
        return len(stale)
    finally:
        connection.close()
