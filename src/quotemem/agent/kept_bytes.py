"""Which files of a folder hold one of many byte strings, wherever they stand.

The proof of a removal reads every byte of the data folder (``agent.privacy_removal``): the
free pages of a database and a file nobody knows as well as the rows. It looks for thousands of
values and digests at once, so it compares the first bytes at every position with a table of
all their beginnings, and the whole string only where that matched.
"""

from __future__ import annotations

import json
import mmap
import os
import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from pathlib import Path
from typing import IO, Final

import numpy as np

from quotemem.agent.kept_values import runs_on

HEAD: Final = 4
"""Shorter strings are searched directly."""
NEIGHBOUR: Final = 4
"""One adjacent UTF-8 character."""
_ESCAPES: Final = re.compile(rb'(?:\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt]))+')
_OPEN: Final = (b"{", b"[", b'"')
PART: Final = 4 * 1_048_576
_BITS: Final = 20
_MIX: Final = np.uint64(0x9E3779B97F4A7C15)


def files_of(folder: Path) -> Iterator[Path]:
    """Every regular file below ``folder``; a link is not followed."""
    def fail(error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            raise error

    for place, _, names in os.walk(folder, onerror=fail):
        for name in sorted(names):
            path = Path(place) / name
            if path.is_file() and not path.is_symlink():
                yield path


def _decoded(match: re.Match[bytes]) -> bytes:
    """Decode consecutive escapes together, including surrogate pairs."""
    return str(json.loads(b'"' + match[0] + b'"')).encode(errors="surrogatepass")


def _torn(error: json.JSONDecodeError) -> bool:
    """A log write can stop in an object, a string or its final Unicode escape."""
    text, at = error.doc, error.pos
    if not text.lstrip().startswith("{"):
        return False
    if at == len(text):
        return True
    if text[at] == '"':
        return text[:at].rstrip().endswith((":", ",", "["))
    return re.fullmatch(r"\\u[0-9a-fA-F]{0,4}", text[at - 1:]) is not None


def _record(line: bytes) -> bytes:
    """Read JSON escapes only in a JSON record. Preserve duplicate keys and number spellings."""
    if b"\\" not in line:
        return line
    try:
        json.loads(line.rstrip(b"\r\n"), parse_int=str)
    except json.JSONDecodeError as error:
        if not _torn(error):
            return line
    except (ValueError, RecursionError):
        return line
    return _ESCAPES.sub(_decoded, line)


def _records(stream: IO[bytes]) -> Iterator[bytes]:
    """Group complete lines for the byte search."""
    part = bytearray()
    start = True
    while line := stream.readline(PART):
        if start and line.lstrip().startswith(_OPEN):
            if len(line) == PART and not line.endswith(b"\n"):
                line += stream.readline()
            line = _record(line)
        start = line.endswith(b"\n") or (start and not line.strip())
        part.extend(line)
        if len(part) >= PART:
            yield bytes(part)
            part.clear()
    if part:
        yield bytes(part)


def word_at(data: bytes | mmap.mmap, raw: bytes, at: int) -> bool:
    """Whether this occurrence stands alone."""
    value = raw.decode()
    end = at + len(raw)
    left = data[max(0, at - NEIGHBOUR):at].decode(errors="replace")[-1:]
    right = data[end:end + NEIGHBOUR].decode(errors="replace")[:1]
    return not runs_on(left, value[0]) and not runs_on(value[-1], right)


def _word(data: bytes, raw: bytes, start: int) -> bool:
    """A standalone value with enough bytes to read both neighbours."""
    while (at := data.find(raw, start)) >= 0:
        end = at + len(raw)
        if end + NEIGHBOUR > len(data):
            break
        if word_at(data, raw, at):
            return True
        start = at + 1
    return False


class Wanted:
    """The nonempty strings to look for, including overlapping forms."""

    def __init__(self, texts: Iterable[bytes]) -> None:
        self._by_head: defaultdict[int, list[bytes]] = defaultdict(list)
        self._small = set[bytes]()
        self._longest = HEAD
        for text in set(texts):
            if not text:
                raise ValueError("A string to look for cannot be empty")
            if len(text) < HEAD:
                self._small.add(text)
                continue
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
        return bool(self._by_head or self._small)

    def within(self, data: bytes) -> set[bytes]:
        """Those that stand in ``data``."""
        found = {text for text in self._small if text in data}
        if not self._by_head:
            return found
        for shift in range(HEAD):
            count = (len(data) - shift) // HEAD
            if count <= 0:
                break
            heads = np.frombuffer(data, dtype="<u4", count=count, offset=shift).astype(np.uint64)
            for index in np.flatnonzero(self._table[self._slot(heads)]):
                start = shift + HEAD * int(index)
                found.update(text for text in self._by_head.get(int(heads[index]), ())
                             if data.startswith(text, start))
        return found

    def of(self, stream: IO[bytes], between: Callable[[], None] = lambda: None, *,
           words: Collection[bytes] = (), records: bool = False) -> set[bytes]:
        """Those that stand in a file. ``between`` runs after each part of it."""
        found: set[bytes] = set()
        kept = b""
        start = 0
        parts = _records(stream) if records else iter(lambda: stream.read(PART), b"")
        for part in parts:
            data = kept + part
            hits = self.within(data) - found
            for text in hits:
                if text not in words or _word(data, text, start):
                    found.add(text)
            # A word at the end needs its right neighbour from the next block.
            kept = data[-(self._longest + 2 * NEIGHBOUR):]
            if len(kept) < len(data):
                start = NEIGHBOUR
            between()
        if words:
            tail = kept + b" " * NEIGHBOUR
            found.update(text for text in self.within(kept) - found
                         if text in words and _word(tail, text, start))
        return found


def holding(paths: Iterable[Path], wanted: Collection[bytes], *,
            words: Callable[[Path], Collection[bytes]] = lambda _: (),
            records: Callable[[Path], bool] = lambda _: False,
            between: Callable[[], None] = lambda: None) -> tuple[int, dict[Path, set[bytes]]]:
    """How many files were read, and each one that holds a string of ``wanted``.

    Args:
        paths: The files to inspect.
        wanted: The strings.
        words: Which strings must stand as words in each file.
        records: Which files can contain one JSON record per line.
        between: Runs between two parts, to let others work or to stop.

    Raises:
        OSError: When a file that is there cannot be read: nothing is known of it then.
    """
    looked = Wanted(wanted)
    read = 0
    found: dict[Path, set[bytes]] = {}
    for path in paths:
        try:
            with path.open("rb") as stream:
                hits = looked.of(stream, between, words=words(path),
                                 records=records(path)) if looked else set[bytes]()
        except FileNotFoundError:
            continue  # It went meanwhile, with what it held.
        read += 1
        if hits:
            found[path] = hits
    return read, found
