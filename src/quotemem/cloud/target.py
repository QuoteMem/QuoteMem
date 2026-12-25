"""The storage target interface: where the copy's ciphertext goes.

A target stores blobs by key (`formats.valid_key`), the folder marker and the head. The head
changes only by compare-and-swap against the exact bytes the writer read, so two writers
never both succeed. The one implementation is a folder (``folder.FolderTarget``); a remote
server maps the same methods onto HTTP requests (blob ``PUT``/``GET``/``HEAD``/``DELETE``,
a listing with ``prefix`` and ``after``, and the head swapped with ``If-Match``).

Every method raises `TargetUnavailable`, `TargetDenied` or `TargetFull` for those conditions
and `TargetBusy` when the head's lock stays taken; other ``OSError``s pass through. The
``code`` of each is the word a person and the log get for it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol


class TargetUnavailable(Exception):
    """The folder or the copy root is missing, not mounted or not accessible."""

    code = "cloud_folder_unavailable"


class TargetDenied(TargetUnavailable):
    """The folder is there but refuses this computer: its permissions, or a read-only drive or
    share. A reader may treat it as unavailable; a writer reports it, since connecting the
    disk does not help."""

    code = "cloud_folder_not_writable"


class TargetFull(Exception):
    """No space or quota is left."""

    code = "cloud_folder_full"


class TargetBusy(Exception):
    """The head's lock stayed taken."""

    code = "cloud_folder_busy"


class BlobMissing(Exception):
    """No blob has this key."""


@dataclass(frozen=True)
class TargetInfo:
    """What the user chose (shown; never a secret), the copy root and its free bytes."""

    location: str
    root: str
    free_bytes: int | None


class StorageTarget(Protocol):
    """Where a copy is kept."""

    def info(self) -> TargetInfo: ...

    def available(self) -> bool:
        """Whether the copy root is there (cheap: no listing, no read)."""
        ...

    def read_marker(self) -> bytes | None: ...

    def write_marker(self, data: bytes) -> None:
        """Create the root and its marker; never replaces a marker."""
        ...

    def put(self, key: str, data: bytes) -> None:
        """Create or replace one blob, atomically."""
        ...

    def get(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def list(self, prefix: str) -> Iterator[str]:
        """The blob keys under ``prefix``, sorted."""
        ...

    def delete(self, key: str) -> None:
        """Delete one blob; a missing one is not an error."""
        ...

    def remove_prefix_dirs(self, prefix: str) -> None:
        """Remove what is left under a purged prefix: its directories and any file that is
        not a blob (a file manager's own files)."""
        ...

    def read_head(self) -> bytes | None: ...

    def cas_head(self, expected: bytes | None, new: bytes | None) -> bool:
        """Replace the head (None: delete it) when it is exactly ``expected`` (None:
        absent); False when it is not."""
        ...

    def destroy(self) -> None:
        """Remove the marker, the head, the lock, temporary files and the empty root."""
        ...

    def sweep_temporary(self, older_than_s: float) -> None:
        """Remove temporary files older than ``older_than_s`` (a run's start)."""
        ...
