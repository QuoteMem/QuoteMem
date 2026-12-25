"""The sealed file of place-model photos, models and jobs.

``<data dir>/console/place_models.sqlite3`` (`MODELS_FILE`), mode 600 in the private console
directory, ``secure_delete`` on, never inside memory.db or ``workspace/``. Each uploaded
photo and each model has its own random 256-bit data key, sealed (AES-256-GCM) under a key
derived with HKDF-SHA256 from the store's key file (label `SEAL_LABEL`); the photo or model
itself is AES-256-GCM under its data key, bound to the user, the id and the part.

A removal deletes the keys and links in one durable transaction and queues the sealed parts;
a second transaction deletes the parts (as the subject photos do, ``agent.media_vault``), so
a rollback journal left by a crash never holds a key with its ciphertext.

A photo's GPS position (from its EXIF, or the one the console read before re-encoding) is
kept only to propose a placement: sealed under the photo's own data key, removed with the
photo, never in a plaintext column; a placement the user or the proposal chose is the only
position kept in the clear. The file is bound to the store's key (a sealed check value,
`KEY_CHECK`): a file the current key does not open belongs to a store that was reset or
replaced, and is removed and started empty when it is opened.

A capture's memory photos are references to the user's memory photos (``agent.attachments``),
never copies: `drop_missing` removes every reference, and every model built from one, whose
memory photo is gone (a held or asking one only hides the model; `service.PlaceModels`).

Nothing here logs; receipts carry ids, counts and sizes only.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.agent.place_models.kinds import ACTIVE_STATES
from quotemem.core.clock import now_ms
from quotemem.core.platform_files import ensure_private_directory, open_private_file, sqlite_uri
from quotemem.core.sqlite_transaction import transaction

__all__ = ["MODELS_FILE", "SEAL_LABEL", "CaptureInput", "FileInfo", "ModelVault", "VaultError"]

MODELS_FILE: Final = Path("console") / "place_models.sqlite3"
SEAL_LABEL: Final = b"quotemem place models v1"
FORMAT_VERSION: Final = 1
MAX_CAPTURE_PHOTOS: Final = 200
MAX_MODELS_BYTES: Final = 2 * 1_073_741_824
MAX_VIDEOS: Final = 3
MEMORY: Final = "memory"
JPEG: Final = "jpeg"
HEIC: Final = "heic"
VIDEO: Final = "video"
MODEL: Final = "model"
KEY_CHECK: Final = "key-check"
"""The `part` row holding a value sealed under the store's key when the file was made."""
_CHECKED: Final = b"quotemem place models"
_WRAPPED: Final = 60
"""The length of a wrapped data key: nonce, key and tag."""
GPS_PART: Final = -1
"""The chunk index a photo's position is sealed under (`_Seal.chunk`)."""
_SCHEMA: Final = (
    "CREATE TABLE capture (capture_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
    "created_ms INTEGER NOT NULL)",
    "CREATE TABLE cphoto (photo_id TEXT PRIMARY KEY, capture_id TEXT NOT NULL, "
    "user_id TEXT NOT NULL, source TEXT NOT NULL CHECK (source IN ('upload', 'memory')), "
    "ref TEXT, kind TEXT NOT NULL CHECK (kind IN ('jpeg', 'heic', 'video', 'model', "
    "'memory')), ext TEXT NOT NULL, width INTEGER, height INTEGER, gps BLOB, "
    "duration_s REAL, bytes INTEGER NOT NULL, total INTEGER NOT NULL, "
    "complete INTEGER NOT NULL, added_ms INTEGER NOT NULL, request_key TEXT, wrapped_key BLOB, "
    "UNIQUE (capture_id, ref), UNIQUE (capture_id, request_key))",
    "CREATE INDEX cphoto_capture ON cphoto (capture_id)",
    "CREATE TABLE model (model_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, "
    "place TEXT NOT NULL, name TEXT NOT NULL, capture_id TEXT NOT NULL, job_id TEXT NOT NULL, "
    "rev INTEGER NOT NULL, bytes INTEGER NOT NULL, wrapped_key BLOB NOT NULL, "
    "bounds TEXT NOT NULL, placement TEXT NOT NULL, provenance TEXT NOT NULL, "
    "sources TEXT NOT NULL, added_ms INTEGER NOT NULL)",
    "CREATE TABLE job (job_id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, "
    "user_id TEXT NOT NULL, body TEXT NOT NULL)",
    "CREATE TABLE part (owner_id TEXT PRIMARY KEY, data BLOB NOT NULL)",
    "CREATE TABLE meta (name TEXT PRIMARY KEY, value INTEGER NOT NULL) WITHOUT ROWID",
)
_TABLES: Final = frozenset(statement.split()[2] for statement in _SCHEMA
                           if statement.startswith("CREATE TABLE"))


class VaultError(ValueError):
    """A refusal; ``code`` is the contract's error code and ``extra`` what the error body
    carries besides it (the ``engine`` of ``engine_not_ready``, the ``job`` of
    ``job_finished``)."""

    def __init__(self, code: str, message: str, extra: Mapping[str, object] | None = None,
                 ) -> None:
        super().__init__(message)
        self.code = code
        self.extra: dict[str, object] = dict(extra or {})


@dataclass(frozen=True, slots=True)
class CaptureInput:
    """One file of a capture as a job reads it: a photo's bytes, a chunked file (video or
    model) by id only (`ModelVault.write_file`), or a memory photo by its ``ref``."""

    photo_id: str
    kind: str
    ext: str
    ref: str | None
    data: bytes | None


@dataclass(frozen=True, slots=True)
class FileInfo:
    """What the upload's check read of a file."""

    kind: str
    ext: str
    width: int | None = None
    height: int | None = None
    gps: tuple[float, float] | None = None
    duration_s: float | None = None
    total: int = 0


class _Seal:
    def __init__(self, store_key: bytes) -> None:
        self._key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                         info=SEAL_LABEL).derive(store_key)

    @staticmethod
    def _bound(*parts: str) -> bytes:
        return b"\0".join(part.encode("utf-8", "surrogatepass") for part in parts)

    def new(self, user: str, owner: str, data: bytes) -> tuple[bytes, bytes]:
        """A fresh data key sealed under the folder key, and ``data`` sealed under it."""
        data_key, nonce, inner = AESGCM.generate_key(256), os.urandom(12), os.urandom(12)
        wrapped = nonce + AESGCM(self._key).encrypt(nonce, data_key,
                                                    self._bound("qm-pm-key-v1", user, owner))
        sealed = inner + AESGCM(data_key).encrypt(inner, data,
                                                  self._bound("qm-pm-v1", user, owner))
        return wrapped, sealed

    def _data_key(self, user: str, owner: str, wrapped: bytes) -> bytes:
        try:
            return AESGCM(self._key).decrypt(wrapped[:12], wrapped[12:], self._bound(
                "qm-pm-key-v1", user, owner))
        except (InvalidTag, ValueError) as error:
            raise VaultError("store_unavailable", "A sealed key does not open") from error

    def chunk(self, user: str, owner: str, wrapped: bytes, index: int, data: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + AESGCM(self._data_key(user, owner, wrapped)).encrypt(
            nonce, data, self._bound("qm-pm-chunk-v1", user, owner, str(index)))

    def unchunk(self, user: str, owner: str, wrapped: bytes, index: int,
                sealed: bytes) -> bytes:
        try:
            return AESGCM(self._data_key(user, owner, wrapped)).decrypt(
                sealed[:12], sealed[12:], self._bound("qm-pm-chunk-v1", user, owner,
                                                      str(index)))
        except (InvalidTag, ValueError) as error:
            raise VaultError("store_unavailable", "A sealed part does not open") from error

    def open(self, user: str, owner: str, wrapped: bytes, sealed: bytes) -> bytes:
        try:
            data_key = AESGCM(self._key).decrypt(wrapped[:12], wrapped[12:], self._bound(
                "qm-pm-key-v1", user, owner))
            return AESGCM(data_key).decrypt(sealed[:12], sealed[12:], self._bound(
                "qm-pm-v1", user, owner))
        except (InvalidTag, ValueError) as error:
            raise VaultError("store_unavailable", "A sealed part does not open") from error


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(12)}"


def _iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms / 1000)) + f".{ms % 1000:03d}Z"


def _durable(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA journal_mode = DELETE")
    db.execute("PRAGMA synchronous = EXTRA")
    db.execute("PRAGMA secure_delete = ON")
    db.execute("PRAGMA temp_store = MEMORY")


def _queue_purge(db: sqlite3.Connection, owners: Iterable[str]) -> None:
    for owner in owners:
        db.execute("INSERT OR IGNORE INTO meta VALUES (?, 1)", ("purge:" + owner,))


def _purge(db: sqlite3.Connection) -> None:
    """Delete queued sealed parts, a few per transaction, after their keys are gone."""
    while rows := db.execute("SELECT name FROM meta WHERE name GLOB 'purge:*' LIMIT 8"
                             ).fetchall():
        with transaction(db):
            for name, in rows:
                owner = cast(str, name)[6:]
                db.execute("DELETE FROM part WHERE owner_id = ? OR owner_id GLOB ?",
                           (owner, owner + "#*"))
                db.execute("DELETE FROM meta WHERE name = ?", (name,))


def _gps_mean(points: list[tuple[float, float]]) -> tuple[float, float] | None:
    if not points:
        return None
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


class ModelVault:
    """One data folder's place-model file; thread-safe.

    Args:
        path: The SQLite file (`MODELS_FILE` under the data directory); None keeps everything
            in memory (tests).
        store_key: Reads the store's key file; called once, on first use.
        clock_ms: The wall clock in epoch milliseconds.
    """

    def __init__(self, path: Path | None, store_key: Callable[[], bytes], *,
                 clock_ms: Callable[[], int] = now_ms) -> None:
        self._path = path
        self._store_key = store_key
        self.clock_ms = clock_ms
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._seal_cache: _Seal | None = None
        self.discarded = False
        """Whether a file of a reset or replaced store was removed when it was opened."""

    # File -------------------------------------------------------------------------------
    def _seal(self) -> _Seal:
        if self._seal_cache is None:
            self._seal_cache = _Seal(self._store_key())
        return self._seal_cache

    def _connect(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        if self._path is None:
            db = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        else:
            ensure_private_directory(self._path.parent)
            fresh = not self._path.exists()
            os.close(open_private_file(self._path, (os.O_CREAT | os.O_EXCL | os.O_RDWR)
                                       if fresh else os.O_RDWR))
            db = sqlite3.connect(sqlite_uri(self._path), uri=True, timeout=5,
                                 isolation_level=None, check_same_thread=False)
        try:
            self._prepare(db)
            opened = self._opens(db)
        except BaseException:
            db.close()
            raise
        if not opened:
            # The store was reset or replaced: nothing here can be opened, or is still its.
            db.close()
            self._discard()
            return self._connect()
        self._db = db
        return db

    def _opens(self, db: sqlite3.Connection) -> bool:
        """Whether the store's key opens this file; a file without a check gets one."""
        seal = self._seal()
        row = db.execute("SELECT data FROM part WHERE owner_id = ?", (KEY_CHECK,)).fetchone()
        if row is None:
            wrapped, sealed = seal.new("", KEY_CHECK, _CHECKED)
            db.execute("INSERT INTO part VALUES (?, ?)", (KEY_CHECK, wrapped + sealed))
            return True
        blob = cast(bytes, row[0])
        try:
            return seal.open("", KEY_CHECK, blob[:_WRAPPED], blob[_WRAPPED:]) == _CHECKED
        except VaultError:
            return False

    def _discard(self) -> None:
        """Remove a file sealed under another store's key, with its rollback journal."""
        assert self._path is not None
        self.discarded = True
        for suffix in ("-journal", ""):
            self._path.with_name(self._path.name + suffix).unlink(missing_ok=True)

    @staticmethod
    def _prepare(db: sqlite3.Connection) -> None:
        db.execute("SELECT COUNT(*) FROM sqlite_schema").fetchone()
        _durable(db)
        known = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not known:
            with transaction(db):
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {FORMAT_VERSION}")
        elif db.execute("PRAGMA user_version").fetchone()[0] != FORMAT_VERSION \
                or not _TABLES <= known:
            raise VaultError("store_unavailable", "Not a place models file of this format")
        _purge(db)

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def write[T](self, operation: Callable[[sqlite3.Connection], T]) -> T:
        """Run ``operation`` in one transaction, then purge queued parts."""
        with self._lock:
            db = self._connect()
            with transaction(db):
                result = operation(db)
            _purge(db)
            return result

    def read[T](self, operation: Callable[[sqlite3.Connection], T]) -> T:
        with self._lock:
            return operation(self._connect())

    def exists(self) -> bool:
        return self._path is None or self._path.exists()

    # Captures ---------------------------------------------------------------------------
    def new_capture(self, user: str) -> str:
        capture = _new_id("cap")
        self.write(lambda db: db.execute("INSERT INTO capture VALUES (?, ?, ?)",
                                         (capture, user, self.clock_ms())))
        return capture

    def _owned_capture(self, db: sqlite3.Connection, user: str, capture: str) -> None:
        if db.execute("SELECT 1 FROM capture WHERE capture_id = ? AND user_id = ?",
                      (capture, user)).fetchone() is None:
            raise VaultError("capture_not_found", "No such photo set")

    @staticmethod
    def _room(db: sqlite3.Connection, capture: str, kind: str, adding: int) -> None:
        counts = dict(db.execute("SELECT kind, COUNT(*) FROM cphoto WHERE capture_id = ? "
                                 "GROUP BY kind", (capture,)).fetchall())
        photos = sum(counts.get(k, 0) for k in (JPEG, HEIC, MEMORY))
        if kind in (JPEG, HEIC, MEMORY) and photos + adding > MAX_CAPTURE_PHOTOS:
            raise VaultError("too_many_photos", "A photo set holds at most 200 photos")
        if kind == VIDEO and counts.get(VIDEO, 0) + adding > MAX_VIDEOS:
            raise VaultError("too_many_photos", "A photo set holds at most 3 videos")
        if kind == MODEL and (counts.get(MODEL, 0) or photos or counts.get(VIDEO, 0)):
            raise VaultError("capture_busy", "A model file is imported on its own")
        if kind != MODEL and counts.get(MODEL, 0):
            raise VaultError("capture_busy", "This set holds a model file to import")

    def _busy(self, db: sqlite3.Connection, capture: str) -> bool:
        return any(body.get("capture_id") == capture and body.get("state") in ACTIVE_STATES
                   for body in (cast(dict[str, object], json.loads(text)) for text, in
                                db.execute("SELECT body FROM job")))

    def upload_state(self, user: str, capture: str,
                     request_key: str) -> tuple[str, bool] | None:
        """(id, complete) of the file a request key stored in a capture; None before it."""
        row = self.read(lambda db: db.execute(
            "SELECT photo_id, complete FROM cphoto WHERE capture_id = ? AND request_key = ? "
            "AND user_id = ?", (capture, request_key, user)).fetchone())
        return None if row is None else (cast(str, row[0]), bool(row[1]))

    def add_upload(self, user: str, capture: str, request_key: str, data: bytes,
                   info: FileInfo) -> str:
        """Seal one checked photo into a capture; its id (the same id for the same key)."""
        seal = self._seal()

        def write(db: sqlite3.Connection) -> str:
            self._owned_capture(db, user, capture)
            known = db.execute("SELECT photo_id FROM cphoto WHERE capture_id = ? AND "
                               "request_key = ?", (capture, request_key)).fetchone()
            if known is not None:
                return cast(str, known[0])
            self._room(db, capture, info.kind, 1)
            photo = _new_id("cp")
            wrapped, sealed = seal.new(user, photo, data)
            self._insert(db, (photo, capture, user, request_key, wrapped), info, len(data), 1)
            db.execute("INSERT INTO part VALUES (?, ?)", (photo, sealed))
            return photo

        return self.write(write)

    def _insert(self, db: sqlite3.Connection, ids: tuple[str, str, str, str, bytes],
                info: FileInfo, size: int, complete: int) -> None:
        photo, capture, user, request_key, wrapped = ids
        db.execute(
            "INSERT INTO cphoto (photo_id, capture_id, user_id, source, ref, kind, ext, "
            "width, height, gps, duration_s, bytes, total, complete, added_ms, "
            "request_key, wrapped_key) VALUES (?, ?, ?, 'upload', NULL, ?, ?, ?, ?, ?, ?, ?, "
            "?, ?, ?, ?, ?)",
            (photo, capture, user, info.kind, info.ext, info.width, info.height,
             self._sealed_gps(user, photo, wrapped, info.gps), info.duration_s, size,
             info.total or size, complete, self.clock_ms(), request_key, wrapped))

    def _sealed_gps(self, user: str, photo: str, wrapped: bytes,
                    gps: tuple[float, float] | None) -> bytes | None:
        """A photo's position sealed under its own data key; None without one."""
        if gps is None:
            return None
        return self._seal().chunk(user, photo, wrapped, GPS_PART, json.dumps(gps).encode())

    def _opened_gps(self, user: str, photo: str, wrapped: bytes,
                    sealed: bytes) -> tuple[float, float]:
        lat, lon = json.loads(self._seal().unchunk(user, photo, wrapped, GPS_PART, sealed))
        return float(lat), float(lon)

    def put_chunk(self, user: str, capture: str, request_key: str, info: FileInfo,
                  offset: int, data: bytes) -> tuple[str, int]:
        """Append one chunk of a video or model file; (its id, bytes received). A chunk
        already received is acknowledged again; one that skips ahead is refused."""
        seal = self._seal()

        def write(db: sqlite3.Connection) -> tuple[str, int]:
            self._owned_capture(db, user, capture)
            row = db.execute("SELECT photo_id, bytes, total, wrapped_key FROM cphoto WHERE "
                             "capture_id = ? AND request_key = ?",
                             (capture, request_key)).fetchone()
            if row is None:
                if offset != 0:
                    raise VaultError("invalid_request", "A file starts at offset 0")
                self._room(db, capture, info.kind, 1)
                photo = _new_id("cf")
                wrapped, _sealed = seal.new(user, photo, b"")
                self._insert(db, (photo, capture, user, request_key, wrapped), info, 0, 0)
                row = (photo, 0, info.total, wrapped)
            photo, received, total, wrapped = cast(tuple[str, int, int, bytes], tuple(row))
            if offset < received:
                return photo, received
            if offset > received or received + len(data) > total:
                raise VaultError("invalid_request", "The chunk does not follow the last one")
            index = db.execute("SELECT COUNT(*) FROM part WHERE owner_id GLOB ?",
                               (photo + "#*",)).fetchone()[0]
            db.execute("INSERT INTO part VALUES (?, ?)", (f"{photo}#{index:05d}", seal.chunk(
                user, photo, wrapped, index, data)))
            db.execute("UPDATE cphoto SET bytes = bytes + ? WHERE photo_id = ?",
                       (len(data), photo))
            return photo, received + len(data)

        return self.write(write)

    def finish_file(self, user: str, photo: str, info: FileInfo) -> None:
        """Mark a fully received file checked, with what its check read."""
        def write(db: sqlite3.Connection) -> None:
            row = db.execute("SELECT wrapped_key FROM cphoto WHERE photo_id = ? AND "
                             "user_id = ?", (photo, user)).fetchone()
            if row is None:
                return
            db.execute(
                "UPDATE cphoto SET complete = 1, width = ?, height = ?, duration_s = ?, "
                "gps = ? WHERE photo_id = ? AND user_id = ? AND bytes = total",
                (info.width, info.height, info.duration_s,
                 self._sealed_gps(user, photo, cast(bytes, row[0]), info.gps), photo, user))

        self.write(write)

    def replace_file(self, user: str, photo: str, source: Path, chunk: int) -> None:
        """Replace a chunked file's content with ``source`` (its location data removed), in
        one transaction: the earlier chunks are deleted with ``secure_delete``."""
        seal = self._seal()
        data = source.read_bytes()

        def write(db: sqlite3.Connection) -> None:
            row = db.execute("SELECT wrapped_key FROM cphoto WHERE photo_id = ? AND "
                             "user_id = ?", (photo, user)).fetchone()
            if row is None:
                raise VaultError("photo_not_found", "No such file")
            db.execute("DELETE FROM part WHERE owner_id GLOB ?", (photo + "#*",))
            for index, start in enumerate(range(0, len(data), chunk)):
                db.execute("INSERT INTO part VALUES (?, ?)", (f"{photo}#{index:05d}", seal.chunk(
                    user, photo, cast(bytes, row[0]), index, data[start:start + chunk])))
            db.execute("UPDATE cphoto SET bytes = ?, total = ? WHERE photo_id = ?",
                       (len(data), len(data), photo))

        self.write(write)

    def write_file(self, user: str, photo: str, destination: Path) -> None:
        """Open a chunked file into ``destination`` (a private work folder)."""
        seal = self._seal()

        def read(db: sqlite3.Connection) -> list[bytes]:
            wrapped = db.execute("SELECT wrapped_key FROM cphoto WHERE photo_id = ? AND "
                                 "user_id = ?", (photo, user)).fetchone()
            if wrapped is None:
                raise VaultError("photo_not_found", "No such file")
            return [seal.unchunk(user, photo, wrapped[0], index, sealed) for index, (sealed,)
                    in enumerate(db.execute("SELECT data FROM part WHERE owner_id GLOB ? "
                                            "ORDER BY owner_id", (photo + "#*",)))]

        with destination.open("wb") as out:
            for chunk in self.read(read):
                out.write(chunk)

    def add_memory(self, user: str, capture: str,
                   refs: Mapping[str, tuple[int, int]]) -> int:
        """Reference memory photos (id → width, height); how many were new."""
        def write(db: sqlite3.Connection) -> int:
            self._owned_capture(db, user, capture)
            fresh = [ref for ref in refs if db.execute(
                "SELECT 1 FROM cphoto WHERE capture_id = ? AND ref = ?",
                (capture, ref)).fetchone() is None]
            self._room(db, capture, MEMORY, len(fresh))
            for ref in fresh:
                db.execute(
                    "INSERT INTO cphoto (photo_id, capture_id, user_id, source, ref, kind, ext, "
                    "width, height, bytes, total, complete, added_ms) VALUES (?, ?, ?, "
                    "'memory', ?, 'memory', '.jpg', ?, ?, 0, 0, 1, ?)",
                    (_new_id("cm"), capture, user, ref, refs[ref][0], refs[ref][1],
                     self.clock_ms()))
            return len(fresh)

        return self.write(write)

    def remove_photo(self, user: str, capture: str, photo: str) -> None:
        def write(db: sqlite3.Connection) -> None:
            self._owned_capture(db, user, capture)
            if self._busy(db, capture):
                raise VaultError("capture_busy", "A model is being built from these photos")
            found = [row[0] for row in db.execute(
                "SELECT photo_id FROM cphoto WHERE capture_id = ? AND (photo_id = ? OR "
                "ref = ?)", (capture, photo, photo))]
            if not found:
                raise VaultError("photo_not_found", "No such photo in this set")
            db.execute("DELETE FROM cphoto WHERE photo_id = ?", (found[0],))
            _queue_purge(db, found)

        self.write(write)

    def inputs(self, user: str, capture: str) -> list[CaptureInput]:
        """The capture's complete files; a single-part upload opened, a chunked one by id."""
        seal = self._seal()

        def read(db: sqlite3.Connection) -> list[CaptureInput]:
            self._owned_capture(db, user, capture)
            found: list[CaptureInput] = []
            for photo, kind, ext, ref, wrapped, sealed in db.execute(
                    "SELECT c.photo_id, c.kind, c.ext, c.ref, c.wrapped_key, p.data FROM "
                    "cphoto c LEFT JOIN part p ON p.owner_id = c.photo_id WHERE "
                    "c.capture_id = ? AND c.complete = 1 ORDER BY c.added_ms, c.photo_id",
                    (capture,)):
                data = None if sealed is None else seal.open(user, photo, wrapped, sealed)
                found.append(CaptureInput(photo, kind, ext, ref, data))
            return found

        return self.read(read)

    def capture_view(self, user: str, capture: str) -> dict[str, object]:
        return self.read(lambda db: self._capture_view(db, user, capture))

    @staticmethod
    def _photo_view(row: tuple[object, ...]) -> dict[str, object]:
        photo, source, ref, kind, width, height, gps, size, total, complete, duration, added = row
        view: dict[str, object] = {
            "photo_id": ref if source == MEMORY else photo, "source": source,
            "kind": "photo" if kind in (JPEG, MEMORY) else kind, "width": width,
            "height": height, "has_gps": gps is not None, "added_at": _iso(cast(int, added))}
        if kind in (VIDEO, MODEL):
            view.update(bytes=size, total_bytes=total, complete=bool(complete),
                        duration_s=duration)
        return view

    def _capture_view(self, db: sqlite3.Connection, user: str,
                      capture: str) -> dict[str, object]:
        self._owned_capture(db, user, capture)
        created = db.execute("SELECT created_ms FROM capture WHERE capture_id = ?",
                             (capture,)).fetchone()[0]
        rows = db.execute("SELECT photo_id, source, ref, kind, width, height, gps, bytes, total, "
                          "complete, duration_s, added_ms, wrapped_key FROM cphoto WHERE "
                          "capture_id = ? ORDER BY added_ms, photo_id", (capture,)).fetchall()
        photos = [self._photo_view(tuple(row[:12])) for row in rows]
        mean = _gps_mean([self._opened_gps(user, row[0], row[12], row[6])
                          for row in rows if row[6] is not None])
        used = [row[0] for row in db.execute(
            "SELECT model_id FROM model WHERE capture_id = ?", (capture,))]
        used += [job for job, body in db.execute("SELECT job_id, body FROM job")
                 if json.loads(body).get("capture_id") == capture]
        kinds = [row[3] for row in rows if row[9]]
        return {"capture_id": capture, "photos": photos,
                "count": sum(1 for kind in kinds if kind in (JPEG, HEIC, MEMORY)),
                "videos": kinds.count(VIDEO), "model_files": kinds.count(MODEL),
                "gps_count": sum(1 for row in rows if row[6] is not None),
                "proposed_placement": None if mean is None else {
                    "lat": mean[0], "lon": mean[1], "heading_deg": 0.0, "scale_m": 1.0,
                    "source": "exif"},
                "created_at": _iso(created), "used_by": used}

    def captures(self, user: str) -> list[dict[str, object]]:
        return self.read(lambda db: [self._capture_view(db, user, row[0]) for row in db.execute(
            "SELECT capture_id FROM capture WHERE user_id = ? ORDER BY created_ms", (user,)
        ).fetchall()])

    # Jobs -------------------------------------------------------------------------------
    def put_job(self, user: str, job: str, body: Mapping[str, object], *,
                insert: bool = False) -> bool:
        """Replace a job's body; with ``insert``, add it at the end of the queue if it is new.
        A job removed meanwhile (its capture, place or user went) stays removed: False, and
        nothing is written."""
        text = json.dumps(dict(body), sort_keys=True)

        def write(db: sqlite3.Connection) -> bool:
            if db.execute("UPDATE job SET body = ? WHERE job_id = ? AND user_id = ?",
                          (text, job, user)).rowcount:
                return True
            if not insert:
                return False
            seq = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM job").fetchone()[0]
            db.execute("INSERT INTO job VALUES (?, ?, ?, ?)", (job, seq, user, text))
            return True

        return self.write(write)

    def job(self, user: str | None, job: str) -> dict[str, object]:
        row = self.read(lambda db: db.execute(
            "SELECT user_id, body FROM job WHERE job_id = ?", (job,)).fetchone())
        if row is None or user is not None and row[0] != user:
            raise VaultError("job_not_found", "No such job")
        return cast(dict[str, object], json.loads(row[1]))

    def jobs(self, user: str | None = None) -> list[tuple[str, dict[str, object]]]:
        """(user, body) of every job in queue order."""
        rows = self.read(lambda db: db.execute(
            "SELECT user_id, body FROM job ORDER BY seq").fetchall())
        return [(row[0], cast(dict[str, object], json.loads(row[1]))) for row in rows
                if user is None or row[0] == user]

    def drop_job(self, user: str, job: str) -> int:
        return self.write(lambda db: db.execute(
            "DELETE FROM job WHERE job_id = ? AND user_id = ?", (job, user)).rowcount)

    def drop_finished(self, before_ms: int) -> int:
        def write(db: sqlite3.Connection) -> int:
            old = [job for job, body in db.execute("SELECT job_id, body FROM job")
                   if (finished := json.loads(body).get("finished_ms")) is not None
                   and finished < before_ms]
            for job in old:
                db.execute("DELETE FROM job WHERE job_id = ?", (job,))
            return len(old)

        return self.write(write)

    # Models -----------------------------------------------------------------------------
    def save_model(self, user: str, glb: bytes, fields: Mapping[str, object],
                   still_valid: Callable[[], None] = lambda: None) -> str:
        """Seal a checked GLB as a new model; its id. ``still_valid`` runs inside the
        inserting transaction and raises to refuse the model (a photo or the place went).

        Raises:
            VaultError: ``model_space_full``; ``capture_not_found`` if the capture went.
        """
        seal, model = self._seal(), _new_id("pm")
        wrapped, sealed = seal.new(user, model, glb)

        def write(db: sqlite3.Connection) -> str:
            capture = cast(str, fields["capture_id"])
            self._owned_capture(db, user, capture)
            still_valid()
            total = db.execute("SELECT COALESCE(SUM(bytes), 0) FROM model").fetchone()[0]
            if total + len(glb) > MAX_MODELS_BYTES:
                raise VaultError("model_space_full", "The models' space is full")
            db.execute("INSERT INTO model VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)", (
                model, user, fields["place"], fields["name"], capture, fields["job_id"],
                len(glb), wrapped, json.dumps(fields["bounds"]), json.dumps(fields["placement"]),
                json.dumps(fields["provenance"]), json.dumps(sorted(cast(
                    Iterable[str], fields["sources"]))), self.clock_ms()))
            db.execute("INSERT INTO part VALUES (?, ?)", (model, sealed))
            return model

        return self.write(write)

    _MODEL_COLUMNS: Final = ("model_id, place, name, rev, bytes, bounds, placement, "
                             "provenance, job_id, capture_id")

    @staticmethod
    def _model_view(row: tuple[object, ...]) -> dict[str, object]:
        model, place, name, rev, size, bounds, placement, provenance, job, capture = row
        return {"model_id": model, "place": place, "name": name, "rev": rev, "bytes": size,
                "format": "glb", "bounds": json.loads(cast(str, bounds)),
                "placement": json.loads(cast(str, placement)),
                "provenance": json.loads(cast(str, provenance)), "job_id": job,
                "capture_id": capture}

    def models(self, user: str) -> list[dict[str, object]]:
        rows = self.read(lambda db: db.execute(
            f"SELECT {self._MODEL_COLUMNS} FROM model WHERE user_id = ? ORDER BY added_ms",
            (user,)).fetchall())
        return [self._model_view(row) for row in rows]

    def model(self, user: str, model: str) -> dict[str, object]:
        row = self.read(lambda db: db.execute(
            f"SELECT {self._MODEL_COLUMNS} FROM model WHERE user_id = ? AND model_id = ?",
            (user, model)).fetchone())
        if row is None:
            raise VaultError("model_not_found", "No such model")
        return self._model_view(row)

    def glb(self, user: str, model: str) -> tuple[bytes, int]:
        row = self.read(lambda db: db.execute(
            "SELECT m.wrapped_key, p.data, m.rev FROM model m JOIN part p ON p.owner_id = "
            "m.model_id WHERE m.user_id = ? AND m.model_id = ?", (user, model)).fetchone())
        if row is None:
            raise VaultError("model_not_found", "No such model")
        return self._seal().open(user, model, row[0], row[1]), int(row[2])

    def update_model(self, user: str, model: str, column: str, value: str) -> None:

        def write(db: sqlite3.Connection) -> None:
            if db.execute(f"UPDATE model SET {column} = ?, rev = rev + 1 WHERE model_id = ? "
                          "AND user_id = ?", (value, model, user)).rowcount == 0:
                raise VaultError("model_not_found", "No such model")

        self.write(write)

    def rename(self, user: str, named: Callable[[str], str]) -> int:
        """Give every model of the user, and every job, the name ``named`` makes of its own;
        how many changed."""
        def write(db: sqlite3.Connection) -> int:
            changed = 0
            for model, name in db.execute("SELECT model_id, name FROM model WHERE user_id = ?",
                                          (user,)).fetchall():
                if (after := named(name)) != name:
                    db.execute("UPDATE model SET name = ?, rev = rev + 1 WHERE model_id = ?",
                               (after, model))
                    changed += 1
            for job, text in db.execute("SELECT job_id, body FROM job WHERE user_id = ?",
                                        (user,)).fetchall():
                body = cast(dict[str, object], json.loads(text))
                name = body.get("name")
                if isinstance(name, str) and (after := named(name)) != name:
                    db.execute("UPDATE job SET body = ? WHERE job_id = ?", (
                        json.dumps({**body, "name": after}, sort_keys=True), job))
                    changed += 1
            return changed

        return self.write(write) if self.exists() else 0

    def names(self) -> dict[str, set[str]]:
        """Each user's names of models and of jobs."""
        found: dict[str, set[str]] = {}
        if self.exists():
            for user, name in self.read(lambda db: db.execute(
                    "SELECT user_id, name FROM model").fetchall()):
                found.setdefault(user, set()).add(name)
            for user, body in self.jobs():
                if isinstance(name := body.get("name"), str):
                    found.setdefault(user, set()).add(name)
        return found

    # Removal ----------------------------------------------------------------------------
    @staticmethod
    def _drop_models(db: sqlite3.Connection, models: list[str]) -> int:
        for model in models:
            db.execute("DELETE FROM model WHERE model_id = ?", (model,))
        _queue_purge(db, models)
        return len(models)

    @staticmethod
    def _drop_captures(db: sqlite3.Connection, captures: list[str]) -> dict[str, int]:
        removed = {"models": 0, "photos": 0, "jobs": 0}
        for capture in captures:
            photos = [row[0] for row in db.execute(
                "SELECT photo_id FROM cphoto WHERE capture_id = ?", (capture,))]
            db.execute("DELETE FROM cphoto WHERE capture_id = ?", (capture,))
            _queue_purge(db, photos)
            removed["photos"] += len(photos)
            removed["models"] += ModelVault._drop_models(db, [row[0] for row in db.execute(
                "SELECT model_id FROM model WHERE capture_id = ?", (capture,))])
            jobs = [job for job, body in db.execute("SELECT job_id, body FROM job")
                    if json.loads(body).get("capture_id") == capture]
            for job in jobs:
                db.execute("DELETE FROM job WHERE job_id = ?", (job,))
            removed["jobs"] += len(jobs)
            db.execute("DELETE FROM capture WHERE capture_id = ?", (capture,))
        return removed

    def delete_model(self, user: str, model: str) -> int:
        def write(db: sqlite3.Connection) -> int:
            owned = [row[0] for row in db.execute(
                "SELECT model_id FROM model WHERE model_id = ? AND user_id = ?", (model, user))]
            if not owned:
                raise VaultError("model_not_found", "No such model")
            return self._drop_models(db, owned)

        return self.write(write)

    def delete_capture(self, user: str, capture: str) -> dict[str, int]:
        def write(db: sqlite3.Connection) -> dict[str, int]:
            self._owned_capture(db, user, capture)
            return self._drop_captures(db, [capture])

        return self.write(write)

    def delete_user(self, user: str) -> dict[str, int]:
        """Every capture, photo, model and job of one user."""
        def write(db: sqlite3.Connection) -> dict[str, int]:
            removed = self._drop_captures(db, [row[0] for row in db.execute(
                "SELECT capture_id FROM capture WHERE user_id = ?", (user,)).fetchall()])
            removed["models"] += self._drop_models(db, [row[0] for row in db.execute(
                "SELECT model_id FROM model WHERE user_id = ?", (user,)).fetchall()])
            removed["jobs"] += db.execute("DELETE FROM job WHERE user_id = ?",
                                          (user,)).rowcount
            return removed

        return self.write(write) if self.exists() else {"models": 0, "photos": 0, "jobs": 0}

    def remove_place(self, place: str) -> dict[str, int]:
        """Every model of a place, and the captures only it used."""
        def write(db: sqlite3.Connection) -> dict[str, int]:
            models = db.execute("SELECT model_id, capture_id FROM model WHERE place = ?",
                                (place,)).fetchall()
            jobs = [(job, json.loads(body)) for job, body in db.execute(
                "SELECT job_id, body FROM job")]
            placed = {cast(str, body["capture_id"]) for _job, body in jobs
                      if body.get("place") == place} | {row[1] for row in models}
            others = {row[0] for row in db.execute(
                "SELECT capture_id FROM model WHERE place != ?", (place,))} | {
                cast(str, body["capture_id"]) for _job, body in jobs
                if body.get("place") != place}
            removed = self._drop_captures(db, sorted(placed - others))
            removed["models"] += self._drop_models(db, [row[0] for row in db.execute(
                "SELECT model_id FROM model WHERE place = ?", (place,)).fetchall()])
            for job, body in jobs:
                if body.get("place") == place and db.execute(
                        "DELETE FROM job WHERE job_id = ?", (job,)).rowcount:
                    removed["jobs"] += 1
            return removed

        return self.write(write) if self.exists() else {"models": 0, "photos": 0, "jobs": 0}

    def memory_refs(self, user: str) -> set[str]:
        """Every memory photo the user's captures and models use."""
        def read(db: sqlite3.Connection) -> set[str]:
            refs = {cast(str, row[0]) for row in db.execute(
                "SELECT ref FROM cphoto WHERE user_id = ? AND ref IS NOT NULL", (user,))}
            for sources, in db.execute("SELECT sources FROM model WHERE user_id = ?", (user,)):
                refs.update(cast(list[str], json.loads(sources)))
            return refs

        return self.read(read) if self.exists() else set()

    def drop_missing(self, user: str, live: set[str]) -> dict[str, int]:
        """Remove every model built from, and every reference to, a memory photo of ``user``
        that is not in ``live``, with the finished job that built each such model (its name
        and placement went with the model)."""
        def write(db: sqlite3.Connection) -> dict[str, int]:
            stale = [(model, job) for model, job, sources in db.execute(
                "SELECT model_id, job_id, sources FROM model WHERE user_id = ?",
                (user,)).fetchall() if not set(cast(list[str], json.loads(sources))) <= live]
            refs = [photo for photo, ref in db.execute(
                "SELECT photo_id, ref FROM cphoto WHERE user_id = ? AND ref IS NOT NULL",
                (user,)).fetchall() if ref not in live]
            for photo in refs:
                db.execute("DELETE FROM cphoto WHERE photo_id = ?", (photo,))
            jobs = sum(db.execute("DELETE FROM job WHERE job_id = ? AND user_id = ?",
                                  (job, user)).rowcount for _model, job in stale)
            return {"models": self._drop_models(db, [model for model, _job in stale]),
                    "photos": len(refs), "jobs": jobs}

        return self.write(write)

    def model_sources(self, user: str) -> dict[str, set[str]]:
        """Each model of the user and the memory photos it was built from."""
        if not self.exists():
            return {}
        return self.read(lambda db: {row[0]: set(cast(list[str], json.loads(row[1])))
                                     for row in db.execute(
            "SELECT model_id, sources FROM model WHERE user_id = ?", (user,))})

    def models_from(self, user: str, items: set[str]) -> list[tuple[str, str, str]]:
        """(model id, place, name) of every model built from one of ``items``."""
        if not self.exists():
            return []
        rows = self.read(lambda db: db.execute(
            "SELECT model_id, place, name, sources FROM model WHERE user_id = ? "
            "ORDER BY added_ms", (user,)).fetchall())
        return [(row[0], row[1], row[2]) for row in rows
                if items & set(cast(list[str], json.loads(row[3])))]

    def captures_using(self, user: str, refs: set[str]) -> set[str]:
        """The captures of the user that reference one of the memory photos ``refs``."""
        return self.read(lambda db: {row[0] for row in db.execute(
            "SELECT capture_id, ref FROM cphoto WHERE user_id = ? AND ref IS NOT NULL",
            (user,)) if row[1] in refs})

    def places(self) -> set[str]:
        """Every place a model or a job names."""
        if not self.exists():
            return set()

        def read(db: sqlite3.Connection) -> set[str]:
            found = {cast(str, row[0]) for row in db.execute("SELECT DISTINCT place FROM model")}
            found.update(cast(str, json.loads(body)["place"]) for body, in db.execute(
                "SELECT body FROM job"))
            return found

        return self.read(read)

    def users(self) -> list[str]:
        if not self.exists():
            return []
        return self.read(lambda db: [row[0] for row in db.execute(
            "SELECT user_id FROM capture UNION SELECT user_id FROM model "
            "UNION SELECT user_id FROM job ORDER BY 1")])
