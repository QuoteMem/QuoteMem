"""Identify unused SQLite bytes. Only a staged copy can be changed in place."""

from __future__ import annotations

import mmap
import re
import sqlite3
import struct
from collections.abc import Callable, Collection
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from quotemem.core.platform_files import sqlite_uri

_U16: Final = struct.Struct(">H")
_U32: Final = struct.Struct(">I")
_PAIR: Final = struct.Struct(">II")
_BTREE: Final = struct.Struct(">BHHHB")
_BLOCK: Final = struct.Struct(">HH")
_ZERO: Final = bytes(65_536)
_SQL_DATA: Final = re.compile(
    rb"'(?:''|[^'])*'|--[^\n]*|/\*.*?\*/|(?<!\w)\d+(?:\.\d*)?(?:[eE][+-]?\d+)?(?!\w)",
    re.DOTALL)


@dataclass(frozen=True)
class ScrubResult:
    """The free pages identified, free-list damage, and pages skipped as unsafe."""

    free_pages: int
    free_list_damaged: bool
    skipped_pages: int

    @property
    def needs_repair(self) -> bool:
        return self.free_list_damaged or self.skipped_pages > 0


@dataclass(frozen=True)
class _Layout:
    page_size: int
    usable: int
    pages: int
    lock_page: int
    ptrmap_stride: int
    incomplete_pages: int

    @classmethod
    def read(cls, image: mmap.mmap) -> _Layout:
        if len(image) < 100 or image[:16] != b"SQLite format 3\x00":
            raise ValueError("The staged copy is not a database")
        size = _U16.unpack_from(image, 16)[0]
        size = 65_536 if size == 1 else size
        if size < 512 or size & (size - 1) or len(image) < size:
            raise ValueError("The staged copy has an invalid page size")
        usable = size - image[20]
        if usable < 480 or image[18] not in (1, 2) or image[19] not in (1, 2) \
                or image[21:24] != b"\x40\x20\x20":
            raise ValueError("The staged copy has an invalid database header")
        physical_pages, partial = divmod(len(image), size)
        change, declared = _PAIR.unpack_from(image, 24)
        if not declared or change != _U32.unpack_from(image, 92)[0]:
            declared = physical_pages
        pages = min(declared, physical_pages)
        largest_root = _U32.unpack_from(image, 52)[0]
        if largest_root > declared:
            raise ValueError("The staged copy has an invalid root page number")
        incomplete = abs(declared - physical_pages)
        if partial and declared <= physical_pages:
            incomplete += 1
        return cls(size, usable, pages, 0x40000000 // size + 1,
                   usable // 5 + 1 if largest_root else 0, incomplete)

    def offset(self, number: int) -> int:
        return (number - 1) * self.page_size

    def data_page(self, number: int) -> bool:
        if not 1 <= number <= self.pages or number == self.lock_page:
            return False
        if not self.ptrmap_stride or number == 1:
            return True
        # A pointer-map page that would land on the lock-byte page moves one page forward.
        slot = self.lock_page if number == self.lock_page + 1 and (
            self.lock_page - 2) % self.ptrmap_stride == 0 else number
        return (slot - 2) % self.ptrmap_stride != 0


def _varint(page: bytes, start: int) -> tuple[int, int]:
    value = 0
    for index in range(start, min(start + 8, len(page))):
        byte = page[index]
        value = (value << 7) | (byte & 127)
        if byte < 128:
            return value, index + 1
    if start + 8 < len(page):
        return (value << 8) | page[start + 8], start + 9
    raise ValueError("Incomplete cell header")


def _cells(page: bytes, kind: int, pointers: tuple[int, ...], interior: bool,
           ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    usable = len(page)
    minimum = (usable - 12) * 32 // 255 - 23
    maximum = usable - 35 if kind == 13 else (usable - 12) * 64 // 255 - 23
    occupied: list[tuple[int, int]] = []
    links: list[tuple[int, int]] = []
    for cell in pointers:
        pos = cell
        if interior:
            links.append((_U32.unpack_from(page, pos)[0], 0))
            pos += 4
        if kind == 5:
            _, pos = _varint(page, pos)
        else:
            payload, pos = _varint(page, pos)
            if kind == 13:
                _, pos = _varint(page, pos)
            if payload <= maximum:
                pos += payload
            else:
                local = minimum + (payload - minimum) % (usable - 4)
                if local > maximum:
                    local = minimum
                pos += local
                links.append((_U32.unpack_from(page, pos)[0], payload - local))
                pos += 4
        occupied.append((cell, max(pos, cell + 4)))
    return occupied, links


def _btree(page: bytes, header: int) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Return unused byte ranges and live page links with remaining overflow payload."""
    kind, free, count, content, fragments = _BTREE.unpack_from(page, header)
    if kind not in (2, 5, 10, 13) or fragments > 60:
        raise ValueError("Invalid b-tree page header")
    interior = kind in (2, 5)
    first = header + (12 if interior else 8)
    end = first + 2 * count
    content = content or 65_536
    usable = len(page)
    if not end <= content <= usable:
        raise ValueError("Invalid cell pointer array")
    pointers = struct.unpack_from(f">{count}H", page, first)
    if pointers and (min(pointers) < content or max(pointers) > usable - 4):
        raise ValueError("Invalid cell offset")
    occupied, links = _cells(page, kind, pointers, interior)
    if interior:
        links.append((_U32.unpack_from(page, header + 8)[0], 0))

    unused = [(end, content)]
    after = content
    while free:
        if not after <= free <= usable - 4:
            raise ValueError("Invalid freeblock offset")
        following, length = _BLOCK.unpack_from(page, free)
        after = free + length
        if length < 4 or after > usable:
            raise ValueError("Invalid freeblock size")
        occupied.append((free, after))
        unused.append((free + 4, after))
        free = following

    after = content
    fragment_bytes = 0
    occupied.sort()
    occupied.append((usable, usable))
    for start, stop in occupied:
        if start < after:
            raise ValueError("Overlapping cells or freeblocks")
        fragment_bytes += start - after
        if start > after:
            unused.append((after, start))
        after = stop
    # SQLite can leave adjacent fragments. Its integrity check uses their total size.
    if fragment_bytes != fragments:
        raise ValueError("Invalid fragment count")
    return unused, links


def _live_pages(image: mmap.mmap, layout: _Layout, roots: list[int],
                ) -> tuple[set[int], dict[int, list[tuple[int, int]]], set[int]]:
    live: set[int] = set()
    dirty: dict[int, list[tuple[int, int]]] = {}
    skipped: set[int] = set()
    pending = [(root, 0) for root in roots]
    usable = layout.usable
    while pending:
        number, remaining = pending.pop()
        if number in live or not layout.data_page(number) or (remaining and number == 1):
            skipped.add(number)
            continue
        live.add(number)
        start = layout.offset(number)
        try:
            if remaining:
                following = _U32.unpack_from(image, start)[0]
                rest = remaining - (usable - 4)
                if rest > 0:
                    pending.append((following, rest))
                    continue
                if following:
                    raise ValueError("Invalid end of overflow chain")
                unused = [(4 + remaining, usable)]
            else:
                unused, links = _btree(image[start:start + usable], 100 if number == 1 else 0)
                pending.extend(links)
        except (ValueError, struct.error):
            skipped.add(number)
            continue
        ranges = [(start + lo, start + hi) for lo, hi in unused
                  if image[start + lo:start + hi] != _ZERO[:hi - lo]]
        if ranges:
            dirty[number] = ranges
    return live, dirty, skipped


def _free_list(image: mmap.mmap, layout: _Layout, live: set[int],
               ) -> tuple[dict[int, int], set[int], bool]:
    trunk, count = _PAIR.unpack_from(image, 32)
    trunks: dict[int, int] = {}
    leaves: set[int] = set()
    seen: set[int] = set()
    damaged = False
    while trunk:
        if trunk in seen or trunk in live or trunk == 1 or not layout.data_page(trunk):
            damaged = True
            break
        seen.add(trunk)
        start = layout.offset(trunk)
        following, length = _PAIR.unpack_from(image, start)
        if length > layout.usable // 4 - 2:
            damaged = True
        else:
            trunks[trunk] = 8 + length * 4
            for leaf in struct.unpack_from(f">{length}I", image, start + 8):
                if leaf in leaves or leaf in live or leaf == 1 or not layout.data_page(leaf):
                    damaged = True
                else:
                    leaves.add(leaf)
        trunk = following
    if count != len(seen) + len(leaves) or not seen.isdisjoint(leaves):
        damaged = True
    leaves.difference_update(seen)
    return trunks, leaves, damaged


def _roots(db: sqlite3.Connection) -> list[int]:
    return [1, *(row[0] for row in db.execute(
        "SELECT rootpage FROM sqlite_schema WHERE rootpage > 1"))]


def _schema_data(db: sqlite3.Connection) -> bytes:
    """SQL literals, comments and objects other than table and index definitions can hold data."""
    parts: list[bytes] = []
    for kind, name, sql in db.execute(
            "SELECT type, name, sql FROM sqlite_schema WHERE sql IS NOT NULL"):
        if kind == "table":
            # A declared column width is part of its type.
            for column, declared, default in db.execute(
                    "SELECT name, type, dflt_value FROM pragma_table_xinfo(?)", (name,)):
                if default is not None:
                    parts.append(default.encode())
                if "(" in declared:
                    for label in (column, f'"{column}"'):
                        sql = sql.replace(f"{label} {declared}", label, 1)
        if kind in ("table", "index"):
            parts.extend(_SQL_DATA.findall(sql.encode()))
        else:
            parts.append(sql.encode())
    return b"\0".join(parts)


def outside_rows(path: Path, hits: set[bytes], *,
                 declarations: Collection[str] | None = None,
                 matches: Callable[[mmap.mmap, bytes, int], bool] | None = None) -> set[bytes]:
    """Find matches not wholly inside a live page's used bytes.

    With declarations, only the schema and those tables can explain a match.
    The optional match test applies only to live data outside those declarations.
    """
    uri = sqlite_uri(path, "mode=ro" if declarations is None else "mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute("BEGIN")
        roots = _roots(db)
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0,
                                                 access=mmap.ACCESS_READ) as image:
            layout = _Layout.read(image)
            live, dirty, skipped = _live_pages(image, layout, roots)
            trunks, leaves, damaged = _free_list(image, layout, live)
            if skipped or damaged or layout.incomplete_pages or any(
                    layout.data_page(page) and page not in live and page not in trunks
                    and page not in leaves for page in range(1, layout.pages + 1)):
                return hits
            data = b""
            structure = live
            if declarations is not None:
                data = _schema_data(db)
                schema = [1, *(root for root, table in db.execute(
                    "SELECT rootpage, tbl_name FROM sqlite_schema WHERE rootpage > 1")
                    if table in declarations)]
                structure, _, skipped = _live_pages(image, layout, schema)
                if skipped or not structure <= live:
                    return hits

            def outside(text: bytes) -> bool:
                start = image.find(text)
                while start >= 0:
                    number = start // layout.page_size + 1
                    end = start + len(text)
                    if number not in live or end > layout.offset(number) + layout.usable:
                        return True
                    if any(lo < end and start < hi for lo, hi in dirty.get(number, ())):
                        return True
                    if number not in structure and (matches is None or matches(image, text, start)):
                        return True
                    start = image.find(text, start + 1)
                return False

            return {hit for hit in hits if hit in data or outside(hit)}


def scrub_database(path: Path) -> ScrubResult:
    """Clear staged free pages, b-tree slack and final overflow tails in place.

    Identify live pages independently of the free list. A damaged free list cannot
    claim a live or reserved page. If a live traversal is incomplete, leave the
    free list's pages alone because their ownership cannot be established.
    """
    with path.open("r+b") as stream, mmap.mmap(stream.fileno(), 0) as image:
        layout = _Layout.read(image)
        try:
            with closing(sqlite3.connect(sqlite_uri(path, "mode=ro&immutable=1"),
                                         uri=True)) as db:
                roots = _roots(db)
        except sqlite3.Error:
            return ScrubResult(0, False, layout.pages + layout.incomplete_pages)
        live, dirty, skipped = _live_pages(image, layout, roots)
        trunks, leaves, damaged = _free_list(image, layout, live)
        for number, ranges in dirty.items():
            if number not in skipped:
                for start, stop in ranges:
                    image[start:stop] = _ZERO[:stop - start]
        if skipped:
            return ScrubResult(0, damaged, len(skipped) + len(trunks) + len(leaves)
                               + layout.incomplete_pages)
        for number, used in trunks.items():
            start = layout.offset(number)
            image[start + used:start + layout.usable] = _ZERO[:layout.usable - used]
        for number in leaves:
            start = layout.offset(number)
            image[start:start + layout.usable] = _ZERO[:layout.usable]
        return ScrubResult(len(trunks) + len(leaves), damaged, layout.incomplete_pages)
