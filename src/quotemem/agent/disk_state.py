"""Whether the disk refuses the memory folder, as the status of a running service says it.

A disk's fault ends only the request that met it and the service goes on by itself
(`quotemem.core.storage_faults`), so nothing else would tell a person who looks at the status that
no new message can be saved. Work without a request, such as the rest of a message that was
answered 202, meets the same disk and is answered to nobody: so a disk without room is found by
looking, too.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Final

from quotemem.core.storage_faults import STORAGE_CODES, StorageFault, storage_fault

_TRIED: Final = 1 << 20
"""Bytes written to see whether the folder takes them."""


class DiskState:
    """The fault of the folder's disk, from the request it refused, or the first look that finds
    no room, until the folder takes a file.

    Args:
        folder: The data folder.
    """

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._fault: StorageFault | None = None
        self._lock = threading.Lock()

    def answered(self, code: str | None) -> None:
        """Take the ``code`` of a refused request; any but a disk's says nothing here."""
        if code in STORAGE_CODES:
            with self._lock:
                self._fault = code

    def fault(self) -> StorageFault | None:
        """The fault that lasts. After a refusal, and while the disk has no room, each look writes
        a file and removes it: the state ends when the disk works again, not with the next
        message."""
        with self._lock:
            if self._fault is not None or self._lacks_room():
                try:
                    with tempfile.TemporaryFile(dir=self._folder) as tried:
                        tried.write(bytes(_TRIED))
                        tried.flush()
                        os.fsync(tried.fileno())
                    self._fault = None
                except OSError as error:
                    self._fault = storage_fault(error) or self._fault
            return self._fault

    def _lacks_room(self) -> bool:
        """Whether the disk has less room than the file that is tried; a look at it is cheap."""
        try:
            return shutil.disk_usage(self._folder).free < _TRIED
        except OSError:
            return False
