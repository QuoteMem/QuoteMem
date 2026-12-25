"""Small durable work records for the gap between memory and album commits."""

from __future__ import annotations

import hashlib
import os
import stat
import threading
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from quotemem.core.errors import QuoteMemError
from quotemem.core.platform_files import open_private_file, sync_descriptor, sync_directory


class PhotoDebt(BaseModel):
    """A count and published ids only. Never keep a photo, key, statement or request."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    user: str
    request: str
    before: int
    mark: str | None
    hidden: frozenset[str]
    plan: str | None = None
    target: str | None = None
    memory_verified: bool | None = None


class PhotoDebts:
    """One outstanding forget per user, independent of readers of the large database.

    The service exclusively owns the data directory. A new service reads the
    work records before opening its listener. An interrupted replacement leaves
    either the original record or the published verdict, both recoverable.
    """

    def __init__(self, vault: Path | None) -> None:
        self.lock = threading.RLock()
        self.active: set[str] = set()
        self._dir = None if vault is None else vault.parent
        self._memory: dict[str, PhotoDebt] = {}

    def _path(self, user: str) -> Path:
        assert self._dir is not None
        return self._dir / ("photos-pending-" + hashlib.sha256(user.encode()).hexdigest())

    def _read(self, path: Path) -> PhotoDebt:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Expected a photo work record")
        with os.fdopen(open_private_file(path, os.O_RDONLY), "rb") as stream:
            debt = PhotoDebt.model_validate_json(stream.read())
        if path != self._path(debt.user):
            raise ValueError("Photo work record belongs to another user")
        return debt

    def users(self) -> set[str]:
        with self.lock:
            if self._dir is None:
                return set(self._memory)
            # Discovery is for recovery only. Never use it as permission to read or
            # copy an album. Its own path remains a fence, even without a readable id.
            users: set[str] = set()
            for path in self._dir.glob("photos-pending-*"):
                if path.suffix == ".tmp":
                    continue
                try:
                    users.add(self._read(path).user)
                except (OSError, ValueError):
                    continue
            return users

    def pending(self, user: str) -> bool:
        """An unreadable record also excludes this user's pictures from copies."""
        with self.lock:
            if self._dir is None:
                return user in self._memory
            try:
                self._path(user).lstat()
            except FileNotFoundError:
                return False
            except OSError:
                return True
            return True

    def get(self, user: str) -> PhotoDebt | None:
        with self.lock:
            if self._dir is None:
                return self._memory.get(user)
            if not self.pending(user):
                return None
            try:
                return self._read(self._path(user))
            except (OSError, ValueError) as error:
                raise QuoteMemError("photos_settling", "Cannot read the photo deletion record. "
                                    "Run quotemem doctor.") from error

    def require_clear(self, user: str) -> None:
        """Portrait actions that do not read the store cannot settle a pending forget."""
        if self.get(user) is not None:
            raise QuoteMemError("photos_settling", "Photo deletion is still pending")

    def save(self, debt: PhotoDebt) -> None:
        with self.lock:
            if self._dir is None:
                self._memory[debt.user] = debt
                return
            path = self._path(debt.user)
            staged = path.with_suffix(".tmp")
            staged.unlink(missing_ok=True)
            fd = open_private_file(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            with os.fdopen(fd, "wb") as stream:
                stream.write(debt.model_dump_json().encode())
                stream.flush()
                sync_descriptor(fd)
            os.replace(staged, path)
            sync_directory(path.parent)

    def clear(self, user: str) -> None:
        with self.lock:
            if self._dir is None:
                self._memory.pop(user, None)
                return
            path = self._path(user)
            path.with_suffix(".tmp").unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            sync_directory(path.parent)
