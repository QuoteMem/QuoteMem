"""The chat files that wait in the service for their import.

They are private files (mode 600) in ``<data-dir>/console/chats`` (`CHATS_DIR`), of two kinds,
and no word in them can be read:

- **What a person hands over** (`Upload`), one file for each of his. It comes in parts of
  `PART_BYTES`. Each is sealed at once with a random key that only this process holds, so after
  a stop nobody can open it. A part is opened when it is read, also by the ZIP reader.
- **The Adds of a preview** (`Adds`), one file for each preview: every Add exactly as it will be
  sent, hidden as the privacy setting says, and sealed under a key made from the store's key. A
  job reads its Adds here one by one, also after a restart.

An upload stays until its import is confirmed, because an answer of the person can change what
is read, or for `IDLE_MS` without use. The Adds stay while their job may still send or read one
back. `ChatFolder.sweep` removes the rest; a new process keeps no upload. Nothing here is in a
cloud copy, which takes only the files it names.
"""

from __future__ import annotations

import base64
import binascii
import errno
import io
import json
import os
import secrets
import shutil
import threading
from collections.abc import Callable, Iterator, Mapping, Set
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Final, cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from quotemem.agent.chat_files import Part
from quotemem.agent.transcripts import ImportRefused
from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import (
    ensure_private_directory,
    open_private_file,
    sync_descriptor,
)

CHATS_DIR: Final = Path("console") / "chats"
"""The folder, relative to the data directory."""
PART_BYTES: Final = 4 * 1_048_576
PART_BODY: Final = PART_BYTES * 4 // 3 + 65_536
"""The longest request body that hands over one part."""
MAX_UPLOAD_BYTES: Final = 2 << 30
"""All files of an upload together. A ZIP may hold pictures beside its chats."""
MAX_FILES: Final = 1_000
MAX_UPLOADS: Final = 4
"""Uploads that wait at the same time; a further one takes the place of the one that was used
the longest time ago."""
IDLE_MS: Final = 30 * 60_000
ROOM_LEFT: Final = 256 * 1_048_576
"""What an upload leaves free on the disk."""
_NONCE: Final = 12
_SEALED_PART: Final = PART_BYTES + _NONCE + 16
_LABEL: Final = b"quotemem chat files v1"
NO_ROOM: Final = "There is not enough room on this disk"
GONE: Final = "The chat files are no longer here. Choose the file again."


class Seal:
    """Seals bytes with AES-256-GCM, each with a nonce of its own and bound to its place."""

    def __init__(self, key: bytes) -> None:
        self._cipher = AESGCM(key)

    @classmethod
    def under(cls, store_key: bytes, label: bytes = _LABEL) -> Seal:
        """Under a key made from the store's, one for each ``label``: a new process opens what
        an earlier one sealed."""
        return cls(HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                        info=label).derive(store_key))

    def close(self, data: bytes, *place: object) -> bytes:
        nonce = os.urandom(_NONCE)
        return nonce + self._cipher.encrypt(nonce, data, _bound(place))

    def open(self, sealed: bytes, *place: object) -> bytes | None:
        """None for bytes that are damaged, or were sealed for another place or key."""
        try:
            return self._cipher.decrypt(sealed[:_NONCE], sealed[_NONCE:], _bound(place))
        except (InvalidTag, ValueError):
            return None


def _bound(place: tuple[object, ...]) -> bytes:
    return b"\0".join(str(part).encode("utf-8", "surrogatepass") for part in place)


@dataclass(slots=True)
class _Sent:
    """One file of an upload."""

    name: str
    size: int
    received: int = 0


@dataclass(slots=True)
class Upload:
    """What a person handed over.

    Attributes:
        id: Its name in the requests and in the folder.
        keep: The privacy setting it was handed over under (``privacy.Rules.verbatim``).
        used_ms: When it was last used.
        files: Its files, in their order.
        readers: Who reads it now.
        preview: The preview that was made of it last, and `agreed` what goes with it.
    """

    id: str
    keep: bool
    used_ms: int
    seal: Seal = field(default_factory=lambda: Seal(secrets.token_bytes(32)), repr=False)
    files: list[_Sent] = field(default_factory=list[_Sent], repr=False)
    readers: int = 0
    user: str | None = None
    preview: str | None = None
    agreed: object = field(default=None, repr=False)


class Adds:
    """The Adds of one preview while they are written (`ChatFolder.adds`)."""

    def __init__(self, stream: IO[bytes], seal: Seal, job_id: str) -> None:
        self._stream = stream
        self._seal = seal
        self._job_id = job_id
        self._at = 0

    def write(self, add: Mapping[str, object]) -> str:
        """Keep one Add; its place, for `ChatFolder.add`."""
        sealed = self._seal.close(json.dumps(add, separators=(",", ":")).encode("ascii"),
                                  self._job_id, self._at)
        self._stream.write(sealed)
        place = f"{self._at}:{len(sealed)}"
        self._at += len(sealed)
        return place


class ChatFolder:
    """The waiting chat files of one data directory.

    Args:
        root: The folder (`CHATS_DIR`). The one around it exists.
        store_key: The store's 32-byte key, asked for when an Add is written or read.
        clock_ms: The wall clock.
    """

    def __init__(self, root: Path, store_key: Callable[[], bytes],
                 clock_ms: Callable[[], int]) -> None:
        self.root = root
        self.store_key = store_key
        self.clock_ms = clock_ms
        self._lock = threading.Lock()
        self._uploads: dict[str, Upload] = {}
        self._written: set[str] = set()

    # What a person hands over ----------------------------------------------------------------
    def take(self, request: Mapping[str, object], *, keep: bool) -> dict[str, object]:
        """One part of a file: ``{"upload_id"?, "file", "name", "offset", "total_bytes",
        "data"}``, the first without an id. Files and parts come in their order; the last part
        may come again."""
        number, offset, size = (_whole(request, name)
                                for name in ("file", "offset", "total_bytes"))
        name, data = request.get("name"), _bytes(request.get("data"))
        if not isinstance(name, str) or not 0 < len(name) <= 1024:
            raise QuoteMemError("invalid_request", "name is the name of the file")
        with self._lock:
            named = request.get("upload_id")
            upload = self._begun(keep) if named is None else self._known(named)
            try:
                if number == len(upload.files) and all(
                        file.received == file.size for file in upload.files):
                    self._room(upload, size)
                    upload.files.append(_Sent(name, size))
                if number != len(upload.files) - 1 or upload.files[number].size != size:
                    raise QuoteMemError("invalid_request",
                                        "The files of an upload come one by one")
                self._keep(upload, number, offset, data)
            except BaseException:
                if named is None:
                    self._remove(upload)  # nobody was told its id
                raise
            upload.used_ms = self.clock_ms()
            return {"upload_id": upload.id, "file": number,
                    "received": upload.files[number].received}

    def _keep(self, upload: Upload, number: int, offset: int, data: bytes) -> None:
        """Write one part of a file."""
        file = upload.files[number]
        if offset % PART_BYTES or len(data) != min(PART_BYTES, file.size - offset) \
                or offset + len(data) != file.received and offset != file.received:
            raise QuoteMemError("invalid_request",
                                f"A file comes in parts of {PART_BYTES} bytes, in order")
        index = offset // PART_BYTES
        with os.fdopen(open_private_file(self._file(upload.id, number),
                                         os.O_RDWR | os.O_CREAT), "r+b") as stream:
            stream.seek(index * _SEALED_PART)
            stream.write(upload.seal.close(data, upload.id, number, index))
        file.received = offset + len(data)

    def _begun(self, keep: bool) -> Upload:
        ensure_private_directory(self.root)
        idle = sorted((one for one in self._uploads.values() if not one.readers),
                      key=lambda one: one.used_ms)
        for upload in idle[:max(0, len(self._uploads) - MAX_UPLOADS + 1)]:
            self._remove(upload)
        upload = Upload(f"chat-{secrets.token_hex(8)}", keep, self.clock_ms())
        self._uploads[upload.id] = upload
        return upload

    def _room(self, upload: Upload, size: int) -> None:
        if len(upload.files) >= MAX_FILES:
            raise ImportRefused("chat_too_large", f"More than {MAX_FILES:,} files. Choose fewer "
                                                  "at a time.")
        if sum(file.size for file in upload.files) + size > MAX_UPLOAD_BYTES:
            raise ImportRefused("chat_too_large", "The files are larger than 2 GB. Unpack the "
                                                  "ZIP and choose the JSON files in it.")
        if shutil.disk_usage(self.root).free < size + ROOM_LEFT:
            raise ImportRefused("disk_full", NO_ROOM)

    def _known(self, upload_id: object) -> Upload:
        upload = self._uploads.get(upload_id) if isinstance(upload_id, str) else None
        if upload is None:
            raise ImportRefused("import_expired", GONE, reason="files")
        return upload

    @contextmanager
    def reading(self, upload_id: object) -> Iterator[tuple[Upload, list[Part]]]:
        """An upload and its files, which stay while they are read.

        Raises:
            ImportRefused: ``import_expired`` when it is gone.
        """
        with self._lock:
            upload = self._known(upload_id)
            if not upload.files or any(file.received != file.size for file in upload.files):
                raise QuoteMemError("invalid_request", "A part of the files is missing")
            upload.readers += 1
        try:
            yield upload, [self._part(upload, number, file)
                           for number, file in enumerate(upload.files)]
        finally:
            with self._lock:
                upload.readers -= 1
                upload.used_ms = self.clock_ms()

    def _part(self, upload: Upload, number: int, file: _Sent) -> Part:
        path = self._file(upload.id, number)
        return Part(file.name, file.size, lambda: io.BufferedReader(cast(Any, _Opened(
            path, file.size, lambda sealed, index: upload.seal.open(
                sealed, upload.id, number, index))), 1 << 16))

    def release(self, preview_id: str) -> tuple[str, object] | None:
        """Remove the upload that a preview was made of, for the person agreed to the preview or
        gave it up; its user and what was kept with it (`Upload.agreed`)."""
        with self._lock:
            for upload in self._uploads.values():
                if upload.preview == preview_id and upload.user is not None:
                    self._remove(upload)
                    return upload.user, upload.agreed
        return None

    # The Adds of a preview -------------------------------------------------------------------
    @contextmanager
    def adds(self, job_id: str) -> Iterator[Adds]:
        """Write the Adds of a preview. They stay when the job is noted before the end."""
        ensure_private_directory(self.root)
        path = self._file(job_id)
        with self._lock:
            self._written.add(job_id)
        try:
            with os.fdopen(open_private_file(path, os.O_RDWR | os.O_CREAT | os.O_EXCL),
                           "wb") as stream:
                yield Adds(stream, Seal.under(self.store_key()), job_id)
                stream.flush()
                sync_descriptor(stream.fileno())
        except BaseException:
            _unlink(path)
            raise
        finally:
            with self._lock:
                self._written.discard(job_id)

    def add(self, job_id: str, place: str) -> dict[str, Any] | None:
        """One Add of a preview; None when it is not there."""
        at, _, size = place.partition(":")
        try:
            with os.fdopen(open_private_file(self._file(job_id), os.O_RDONLY), "rb") as stream:
                stream.seek(int(at))
                sealed = stream.read(int(size))
        except (OSError, ValueError):  # a `QuoteMemError` too: it is no private file of ours
            return None
        data = Seal.under(self.store_key()).open(sealed, job_id, at)
        return None if data is None else cast(dict[str, Any], json.loads(data))

    def holds(self, job_id: str) -> bool:
        """Whether the Adds of a preview are here."""
        return self._file(job_id).is_file()

    # Leaving ---------------------------------------------------------------------------------
    def waiting(self) -> bool:
        """Whether anything is here."""
        return bool(self._uploads) or self.root.is_dir() and any(self.root.iterdir())

    def drop_user(self, user: str) -> None:
        """Remove the uploads a user's previews were made of."""
        with self._lock:
            for upload in list(self._uploads.values()):
                if upload.user == user:
                    self._remove(upload)

    def sweep(self, awaited: Callable[[], Set[str]], *, keep: bool) -> None:
        """Remove the uploads that nobody used for `IDLE_MS` or that came under another privacy
        setting than ``keep``, and every file that is of no upload here and of no job that is
        ``awaited``."""
        with self._lock:
            now = self.clock_ms()
            for upload in list(self._uploads.values()):
                if upload.keep != keep or not upload.readers and now - upload.used_ms > IDLE_MS:
                    self._remove(upload)
            if not self.root.is_dir():
                return
            # A preview notes its job before its file is written to the end (`adds`).
            kept = {*self._uploads, *self._written, *awaited()}
            for path in list(self.root.iterdir()):
                if path.name.partition(".")[0] not in kept:
                    _unlink(path)

    def _remove(self, upload: Upload) -> None:
        del self._uploads[upload.id]
        for number in range(len(upload.files)):
            _unlink(self._file(upload.id, number))

    def _file(self, owner: str, number: int | None = None) -> Path:
        return self.root / (owner if number is None else f"{owner}.{number}")


def _unlink(path: Path) -> None:
    """Remove a file. One that a reader has open goes with a later sweep where the system does
    not remove open files."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _whole(request: Mapping[str, object], name: str) -> int:
    value = request.get(name)
    if type(value) is not int or value < 0:
        raise QuoteMemError("invalid_request", f"{name} is a whole number")
    return value


def _bytes(value: object) -> bytes:
    try:
        return base64.b64decode(cast(str, value).encode("ascii"), validate=True)
    except (binascii.Error, AttributeError, UnicodeEncodeError):
        raise QuoteMemError("invalid_request", "data is base64 text") from None


class _Opened(io.RawIOBase):
    """A file of an upload as it was, opened part by part."""

    def __init__(self, path: Path, size: int,
                 unseal: Callable[[bytes, int], bytes | None]) -> None:
        super().__init__()
        self._stream = os.fdopen(open_private_file(path, os.O_RDONLY), "rb")
        self._size = size
        self._unseal = unseal
        self._at = 0
        self._part: int | None = None
        self._held = b""

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._at

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        at = offset + {io.SEEK_SET: 0, io.SEEK_CUR: self._at, io.SEEK_END: self._size}[whence]
        if at < 0:
            raise OSError(errno.EINVAL, "a place before the beginning")  # as a file does
        self._at = at
        return at

    def readinto(self, buffer: Any) -> int:
        if self._at >= self._size:
            return 0
        part, start = self._at // PART_BYTES, self._at % PART_BYTES
        if part != self._part:
            self._stream.seek(part * _SEALED_PART)
            held = self._unseal(self._stream.read(_SEALED_PART), part)
            if held is None:
                raise OSError("a part of the file does not open")
            self._part, self._held = part, held
        data = self._held[start:start + len(buffer)]
        buffer[:len(data)] = data
        self._at += len(data)
        return len(data)

    def close(self) -> None:
        self._stream.close()
        super().close()
