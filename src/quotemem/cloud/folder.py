"""A folder as the storage target: an external disk, a network drive or a synced folder.

The copy root is the chosen folder itself when it holds ``folder.json``, else
``<chosen>/quotemem-cloud``. Only `FolderTarget.write_marker` creates the root (at setup
and a new copy); every other method first requires the root's ``folder.json`` and creates
directories only one level at a time below the existing root, so the empty mount point of
an unplugged disk never receives a copy.

Layout: ``folder.json``, ``head.json``, ``.lock`` (orders this computer's head swaps),
``tmp/`` (blobs being written) and ``blobs/<key>`` (the key's slashes are directories).
Files are written with mode 0600 and directories 0700 where the filesystem keeps modes;
nothing here requires an owner, since the folder holds only ciphertext. A blob is written
to ``tmp/``, flushed and renamed into place, so no partial blob is ever visible.

Whoever can write the folder may put anything in it, so every read takes only a regular
file, never through a link, and at most its kind's size (a chunk, a manifest, the head or
the marker); and no folder below the root that a blob path crosses may be a link.
"""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import shutil
import stat
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

from quotemem.cloud.formats import (
    HEAD_NAME,
    MANIFEST_KEY,
    MARKER_NAME,
    MAX_BLOB_BYTES,
    MAX_MANIFEST_BYTES,
    MAX_PACK_BYTES,
    MAX_SMALL_BYTES,
    PACK_KEY,
    ROOT_NAME,
    damaged,
    valid_key,
)
from quotemem.cloud.target import (
    BlobMissing,
    TargetBusy,
    TargetDenied,
    TargetFull,
    TargetInfo,
    TargetUnavailable,
)
from quotemem.core.platform_files import lock_exclusive, unlock_file

LOCK_NAME: Final = ".lock"
TMP_NAME: Final = "tmp"
BLOBS_NAME: Final = "blobs"
LOCK_WAIT_SECONDS: Final = 10.0
_UNAVAILABLE_ERRNO: Final = frozenset(
    code for code in (errno.ENODEV, errno.ENXIO, errno.EIO, getattr(errno, "ESTALE", None),
                      errno.ENOTDIR) if code is not None)
_FULL_ERRNO: Final = frozenset(
    code for code in (errno.ENOSPC, getattr(errno, "EDQUOT", None)) if code is not None)
_NO_LOCKS: Final = frozenset(
    code for code in (errno.ENOLCK, getattr(errno, "ENOTSUP", None),
                      getattr(errno, "EOPNOTSUPP", None)) if code is not None)
_DENIED_ERRNO: Final = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})
_UNAVAILABLE_WINERROR: Final = frozenset({2, 3, 21, 53, 67})
_SHARING_WINERROR: Final = frozenset({32, 33})
_FULL_WINERROR: Final = frozenset({112})
_FLAGS: Final = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0) \
    | getattr(os, "O_NOFOLLOW", 0)
_READ_FLAGS: Final = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) \
    | getattr(os, "O_NONBLOCK", 0)


class NotRegular(Exception):
    """A path that is a link, a pipe, a device or a folder, or a file above its size cap."""


def read_regular(path: Path, limit: int) -> bytes:
    """The bytes of the regular file ``path``, opened without following a link (and without
    waiting on a pipe), when it holds at most ``limit`` bytes.

    Raises:
        FileNotFoundError: When it is missing.
        NotRegular: For anything that is not a regular file of at most ``limit`` bytes.
    """
    try:
        descriptor = os.open(path, _READ_FLAGS)
    except OSError as error:
        if error.errno in (errno.ELOOP, getattr(errno, "EMLINK", None), errno.EISDIR):
            raise NotRegular(path.name) from None
        raise
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise NotRegular(path.name)
        pieces: list[bytes] = []
        left = limit + 1
        while left > 0:
            piece = os.read(descriptor, min(left, 1_048_576))
            if not piece:
                break
            pieces.append(piece)
            left -= len(piece)
    finally:
        os.close(descriptor)
    data = b"".join(pieces)
    if len(data) > limit:
        raise NotRegular(path.name)
    return data


def _no_links(root: Path, relative: str) -> None:
    """Refuse a link at any folder of ``relative`` below ``root`` (that exists)."""
    current = root
    for part in relative.split("/"):
        if not part:
            continue
        current = current / part
        if current.is_symlink():
            raise damaged("a folder of the copy is a link")


def _read_head(root: Path) -> bytes | None:
    try:
        return read_regular(root / HEAD_NAME, MAX_SMALL_BYTES)
    except NotRegular:
        return b""
    except FileNotFoundError:
        return None


def copy_root(chosen: Path) -> Path:
    """The copy root of a chosen folder: itself when it holds a marker, else its
    ``quotemem-cloud`` folder."""
    return chosen if (chosen / MARKER_NAME).is_file() else chosen / ROOT_NAME


def mapped(error: OSError) -> Exception:
    """The target exception an operating-system error stands for, else the error itself."""
    winerror = getattr(error, "winerror", None)
    if isinstance(error, FileNotFoundError) or error.errno in _UNAVAILABLE_ERRNO \
            or winerror in _UNAVAILABLE_WINERROR:
        return TargetUnavailable(type(error).__name__)
    if winerror in _SHARING_WINERROR:
        return error  # Another program holds the file for a moment: an ordinary failure.
    if isinstance(error, PermissionError) or error.errno in _DENIED_ERRNO:
        return TargetDenied(errno.errorcode.get(error.errno or 0, type(error).__name__))
    if error.errno in _FULL_ERRNO or winerror in _FULL_WINERROR:
        return TargetFull(type(error).__name__)
    return error


@contextlib.contextmanager
def _mapping() -> Iterator[None]:
    try:
        yield
    except OSError as error:
        found = mapped(error)
        if found is error:
            raise
        raise found from error


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        with contextlib.suppress(OSError):
            os.fsync(descriptor)
    finally:
        os.close(descriptor)


class FolderTarget:
    """The storage target in a chosen folder.

    Args:
        chosen: The folder the user picked (absolute).
        clock: Wall seconds (tests replace it).
        sleep: Waits between lock attempts (tests replace it).
    """

    def __init__(self, chosen: Path, *, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.chosen = chosen
        self._clock = clock
        self._sleep = sleep

    @property
    def root(self) -> Path:
        return copy_root(self.chosen)

    def info(self) -> TargetInfo:
        root = self.root
        try:
            free: int | None = shutil.disk_usage(root if root.is_dir() else self.chosen).free
        except OSError:
            free = None
        return TargetInfo(str(self.chosen), str(root), free)

    def available(self) -> bool:
        try:
            return (self.root / MARKER_NAME).is_file()
        except OSError:
            return False

    def _require(self) -> Path:
        root = self.root
        with _mapping():
            if not (root / MARKER_NAME).is_file():
                raise TargetUnavailable("The copy root is missing")
        return root

    def _directory(self, root: Path, relative: str) -> Path:
        """Create ``relative`` below ``root`` one level at a time; the root must exist."""
        current = root
        for part in relative.split("/"):
            if not part:
                continue
            current = current / part
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                if current.is_symlink() or not current.is_dir():
                    raise TargetUnavailable("A copy folder is not a directory") from None
        return current

    def _blob(self, root: Path, key: str) -> Path:
        if not valid_key(key):
            raise ValueError("Not a blob key")
        _no_links(root, f"{BLOBS_NAME}/{key.rsplit('/', 1)[0]}")
        return root / BLOBS_NAME / key

    def _write_new(self, path: Path, data: bytes) -> None:
        descriptor = os.open(path, _FLAGS, 0o600)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(descriptor, view):]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _replace(self, source: Path, target: Path) -> None:
        for attempt in range(6):
            try:
                os.replace(source, target)
                return
            except PermissionError:
                # A scanner may hold the file on Windows for a moment.
                if os.name != "nt" or attempt == 5:
                    raise
                self._sleep(0.1)

    def _staged(self, root: Path, data: bytes) -> Path:
        temporary = self._directory(root, TMP_NAME) / f"{secrets.token_hex(16)}.part"
        try:
            self._write_new(temporary, data)
        except BaseException:
            with contextlib.suppress(OSError):
                temporary.unlink()
            raise
        return temporary

    def read_marker(self) -> bytes | None:
        """The marker's bytes; empty for one that is not a small regular file."""
        with _mapping():
            try:
                return read_regular(self.root / MARKER_NAME, MAX_SMALL_BYTES)
            except NotRegular:
                return b""
            except FileNotFoundError:
                if not self.chosen.is_dir():
                    raise
                return None

    def write_marker(self, data: bytes) -> None:
        with _mapping():
            if not self.chosen.is_dir():
                raise TargetUnavailable("The chosen folder is missing")
            root = self.root
            with contextlib.suppress(FileExistsError):
                root.mkdir(mode=0o700)
            self._write_new(root / MARKER_NAME, data)
            _sync_directory(root)
            _sync_directory(root.parent)

    def put(self, key: str, data: bytes) -> None:
        with _mapping():
            root = self._require()
            path = self._blob(root, key)
            temporary = self._staged(root, data)
            try:
                parent = self._directory(root, f"{BLOBS_NAME}/{key.rsplit('/', 1)[0]}")
                self._replace(temporary, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    temporary.unlink()
                raise
            _sync_directory(parent)

    def get(self, key: str) -> bytes:
        with _mapping():
            root = self._require()
            limit = MAX_MANIFEST_BYTES if MANIFEST_KEY.fullmatch(key) \
                else MAX_PACK_BYTES if PACK_KEY.fullmatch(key) else MAX_BLOB_BYTES
            try:
                return read_regular(self._blob(root, key), limit)
            except FileNotFoundError:
                raise BlobMissing(key) from None
            except NotRegular:
                raise damaged("a blob is not a regular file of its size") from None

    def exists(self, key: str) -> bool:
        with _mapping():
            path = self._blob(self._require(), key)
            return path.is_file() and not path.is_symlink()

    def list(self, prefix: str) -> Iterator[str]:
        with _mapping():
            base = self._require() / BLOBS_NAME
            found: list[str] = []

            def walk(folder: Path, relative: str) -> None:
                try:
                    entries = list(os.scandir(folder))
                except (FileNotFoundError, NotADirectoryError):
                    return
                for entry in entries:
                    key = relative + entry.name
                    if entry.is_dir(follow_symlinks=False):
                        walk(Path(entry.path), key + "/")
                    elif entry.is_file(follow_symlinks=False) and valid_key(key):
                        found.append(key)

            start = prefix.rstrip("/")
            _no_links(base.parent, f"{BLOBS_NAME}/{start}")
            if start and not (base / start).is_dir():
                return iter(())
            walk(base / start if start else base, start + "/" if start else "")
        return iter(sorted(key for key in found if key.startswith(prefix)))

    def delete(self, key: str) -> None:
        with _mapping():
            root = self._require()
            with contextlib.suppress(FileNotFoundError):
                self._blob(root, key).unlink()

    def remove_prefix_dirs(self, prefix: str) -> None:
        with _mapping():
            root = self._require()
            _no_links(root, f"{BLOBS_NAME}/{prefix.rstrip('/')}")
            start = root / BLOBS_NAME / prefix.rstrip("/")
            if not start.is_dir() or start.is_symlink():
                return
            for folder, directories, files in os.walk(start, topdown=False):
                for name in files:
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(os.path.join(folder, name))
                for name in directories:
                    path = os.path.join(folder, name)
                    if os.path.islink(path):
                        os.unlink(path)
                    else:
                        with contextlib.suppress(FileNotFoundError, OSError):
                            os.rmdir(path)
            with contextlib.suppress(OSError):
                start.rmdir()

    def read_head(self) -> bytes | None:
        """The head's bytes; empty (a damaged head) for one that is not a small regular
        file."""
        with _mapping():
            return _read_head(self._require())

    @contextlib.contextmanager
    def _locked(self, root: Path) -> Iterator[None]:
        descriptor = os.open(root / LOCK_NAME, os.O_CREAT | os.O_RDWR
                             | getattr(os, "O_NOFOLLOW", 0), 0o600)
        locked = False
        try:
            deadline = time.monotonic() + LOCK_WAIT_SECONDS
            while True:
                try:
                    lock_exclusive(descriptor)
                    locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TargetBusy("The folder's lock stayed taken") from None
                    self._sleep(0.1)
                except OSError as error:
                    if error.errno in _NO_LOCKS:
                        # One device per copy is enforced by the head's signature; the lock
                        # only orders this computer's own writers.
                        break
                    raise
            yield
        finally:
            try:
                if locked:
                    with contextlib.suppress(OSError):
                        unlock_file(descriptor)
            finally:
                os.close(descriptor)

    def cas_head(self, expected: bytes | None, new: bytes | None) -> bool:
        with _mapping():
            root = self._require()
            with self._locked(root):
                path = root / HEAD_NAME
                current = _read_head(root)
                if current != expected:
                    return False
                if new is None:
                    if current is not None:
                        path.unlink()
                else:
                    temporary = self._staged(root, new)
                    try:
                        self._replace(temporary, path)
                    except BaseException:
                        with contextlib.suppress(OSError):
                            temporary.unlink()
                        raise
                _sync_directory(root)
                return True

    def destroy(self) -> None:
        with _mapping():
            root = self.root
            if not root.is_dir():
                return
            for name in (HEAD_NAME, MARKER_NAME, LOCK_NAME):
                with contextlib.suppress(FileNotFoundError):
                    (root / name).unlink()
            temporary = root / TMP_NAME
            if temporary.is_dir() and not temporary.is_symlink():
                for entry in os.scandir(temporary):
                    if entry.is_file(follow_symlinks=False) and entry.name.endswith(".part"):
                        os.unlink(entry.path)
            for folder in (temporary, root / BLOBS_NAME / "e", root / BLOBS_NAME):
                with contextlib.suppress(OSError):
                    folder.rmdir()
            if root != self.chosen:
                with contextlib.suppress(OSError):
                    root.rmdir()

    def sweep_temporary(self, older_than_s: float) -> None:
        with _mapping():
            temporary = self._require() / TMP_NAME
            if not temporary.is_dir():
                return
            cutoff = self._clock() - older_than_s
            for entry in os.scandir(temporary):
                with contextlib.suppress(OSError):
                    if entry.is_file(follow_symlinks=False) and entry.name.endswith(".part") \
                            and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                        os.unlink(entry.path)
