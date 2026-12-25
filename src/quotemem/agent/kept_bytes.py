"""Which files of a folder hold one of many byte strings, wherever they stand.

The proof of a removal reads every byte of the data folder (``agent.privacy_removal``): the
free pages of a database and a file nobody knows as well as the rows. It looks for thousands of
values and digests at once, so it compares the eight bytes at every position with a table of
all their beginnings, and the whole string only where that matched.
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from pathlib import Path
from typing import IO, Final

import numpy as np

HEAD: Final = 8
"""The shortest string that can be looked for, in bytes."""
PART: Final = 4 * 1_048_576
_BITS: Final = 20
_MIX: Final = np.uint64(0x9E3779B97F4A7C15)


def files_of(folder: Path) -> Iterator[Path]:
    """Every regular file below ``folder``; a link is not followed."""
    for place, _, names in os.walk(folder):
        for name in sorted(names):
            path = Path(place) / name
            if path.is_file() and not path.is_symlink():
                yield path


class Wanted:
    """The strings to look for, each of at least `HEAD` bytes."""

    def __init__(self, texts: Iterable[bytes]) -> None:
        self._by_head: defaultdict[int, list[bytes]] = defaultdict(list)
        self._longest = HEAD
        for text in set(texts):
            if len(text) < HEAD:
                raise ValueError("A string to look for has at least eight bytes")
            self._by_head[int.from_bytes(text[:HEAD], "little")].append(text)
            self._longest = max(self._longest, len(text))
        heads = np.fromiter(self._by_head, dtype=np.uint64, count=len(self._by_head))
        self._table = np.zeros(1 << _BITS, dtype=np.bool_)
        self._table[self._slot(heads)] = True

    @staticmethod
    def _slot(heads: np.ndarray) -> np.ndarray:
        return (heads * _MIX) >> np.uint64(64 - _BITS)

    def __bool__(self) -> bool:
        """Whether there is anything to look for."""
        return bool(self._by_head)

    def within(self, data: bytes) -> set[bytes]:
        """Those that stand in ``data``."""
        found: set[bytes] = set()
        for shift in range(HEAD):
            count = (len(data) - shift) // HEAD
            if count <= 0:
                break
            heads = np.frombuffer(data, dtype="<u8", count=count, offset=shift)
            for index in np.flatnonzero(self._table[self._slot(heads)]):
                start = shift + HEAD * int(index)
                found.update(text for text in self._by_head.get(int(heads[index]), ())
                             if data.startswith(text, start))
        return found

    def of(self, stream: IO[bytes], between: Callable[[], None] = lambda: None) -> set[bytes]:
        """Those that stand in a file. ``between`` runs after each part of it."""
        found: set[bytes] = set()
        kept = b""
        while part := stream.read(PART):
            data = kept + part
            found |= self.within(data)
            kept = data[1 - self._longest:]
            between()
        return found


def holding(folder: Path, wanted: Collection[bytes], *, but: Collection[Path] = (),
            between: Callable[[], None] = lambda: None) -> tuple[int, dict[Path, set[bytes]]]:
    """How many files of ``folder`` were read, and each one that holds a string of ``wanted``.

    Args:
        folder: The data folder.
        wanted: The strings.
        but: Files that are not read.
        between: Runs between two parts, to let others work or to stop.

    Raises:
        OSError: When a file that is there cannot be read: nothing is known of it then.
    """
    looked = Wanted(wanted)
    read = 0
    found: dict[Path, set[bytes]] = {}
    for path in files_of(folder):
        if path in but:
            continue
        try:
            with path.open("rb") as stream:
                hits = looked.of(stream, between) if looked else set[bytes]()
        except FileNotFoundError:
            continue  # It went meanwhile, with what it held.
        read += 1
        if hits:
            found[path] = hits
    return read, found
