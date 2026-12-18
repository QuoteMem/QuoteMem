"""The closed set of Parallel City assets and its format-2 file manifest."""

from __future__ import annotations

import hashlib
import json
import lzma
import os
import stat
import string
import struct
import sys
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, cast

from quotemem.core import platform_files as fs

MAX_FILES = 128
MAX_BYTES = 120_000_000
MAX_MANIFEST = 1024 * 1024
BLOCK = 256 * 1024
ROOT_FILES = {"pack.json", "trees.json", "things.json", "SOURCES.json", "ATTRIBUTION.md"}
TYPES = {"mesh": ".glb", "tex": ".webp", "light": ".webp"}


def places_directory(root: Path) -> Path:
    """Keep deep generations usable even when Windows limits ordinary paths to 260 chars."""
    folder = root / "places"
    if sys.platform != "win32":
        return folder
    path = os.path.abspath(folder)
    if path.startswith(("\\\\?\\", "\\\\.\\")):
        return folder
    if path.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + path[2:])
    return Path("\\\\?\\" + path)


@dataclass(frozen=True)
class Pack:
    """Immutable release coordinates, independent of the user's store and settings."""

    name: str
    version: str
    url: str
    size: int
    installed: int
    sha256: str
    manifest: str
    credit: str


LYON = Pack(
    "lyon-bellecour",
    "2-2.0",
    "https://github.com/QuoteMem/QuoteMem/releases/download/"
    "lyon-bellecour-2-2.0/lyon-bellecour-2-2.0.zip",
    50404631,
    96781750,
    "31901c99a12c2454233e07c1bad67231e3758a6b6abe011a9829d02674b6a071",
    "43f685df90447d78c5de7bca0c884117dcf13b11dcf1fa29e1f6601c05b2f29a",
    "Métropole de Lyon and IGN, 2018 to 2026",
)
PACKS = {LYON.name: LYON}


class Refusal(ValueError):
    """A public failure code, never a local path or a download URL."""


ALPHANUMERIC = string.ascii_letters + string.digits


def _allowed(path: str) -> bool:
    if path in ROOT_FILES:
        return True
    folder, _, leaf = path.partition("/")
    return (
        folder in TYPES
        and leaf.endswith(TYPES[folder])
        and len(leaf) <= 100
        and leaf[0] in ALPHANUMERIC
        and ".." not in leaf
        and all(c in ALPHANUMERIC + "-_." for c in leaf)
        and not os.path.isabs(path)
        and not _device(leaf)
    )


def _device(leaf: str) -> bool:
    stem = leaf.split(".")[0].upper()
    return stem in {"CON", "PRN", "AUX", "NUL"} or (
        len(stem) == 4 and stem[:3] in ("COM", "LPT") and stem[3] in string.digits
    )


def _manifest(pack: Pack, data: bytes) -> dict[str, tuple[int, str]]:
    if len(data) > MAX_MANIFEST or hashlib.sha256(data).hexdigest() != pack.manifest:
        raise Refusal("checksum")
    doc: dict[str, Any] = json.loads(data)
    if (
        doc["name"] != pack.name
        or doc["version"] != pack.version
        or doc["pack_format"] != 2
        or len(doc["files"]) >= MAX_FILES
    ):
        raise Refusal("refused")
    files = {"pack.json": (len(data), pack.manifest)}
    for entry in doc["files"]:
        path, size = entry["path"], entry["bytes"]
        if (
            not _allowed(path)
            or path in files
            or type(size) is not int
            or not 0 < size <= MAX_BYTES
        ):
            raise Refusal("refused")
        files[path] = size, entry["sha256"]
    if not ROOT_FILES <= files.keys() or sum(size for size, _ in files.values()) != pack.installed:
        raise Refusal("refused")
    return files


def _chunks(
    source: BinaryIO, info: zipfile.ZipInfo, limit: int, check: Callable[[], None]
) -> Iterator[bytes]:
    """Bound decoder output before allocation, including ZIP method 14 (raw LZMA)."""
    source.seek(info.header_offset)
    header = struct.unpack("<4s5H3I2H", source.read(30))
    if (
        header[0] != b"PK\x03\x04"
        or header[2:4] != (info.flag_bits, info.compress_type)
        or header[6:9] != (info.CRC, info.compress_size, info.file_size)
        or header[10]
        or source.read(header[9]) != info.filename.encode("ascii")
    ):
        raise Refusal("refused")
    left = info.compress_size
    remaining = min(limit, info.file_size)
    crc = 0
    if info.compress_type == zipfile.ZIP_LZMA:
        # The ZIP LZMA header is two version bytes, a property size, one
        # lc/lp/pb byte and a little-endian dictionary size. Cap the latter too.
        props = source.read(9)
        left -= 9
        if len(props) != 9 or props[2:4] != b"\x05\x00" or left <= 0:
            raise Refusal("refused")
        dictionary = int.from_bytes(props[5:], "little")
        if dictionary > 16 * 1024 * 1024:
            raise Refusal("refused")
        decoder = lzma.LZMADecompressor(
            format=lzma.FORMAT_RAW,
            filters=[
                {
                    "id": lzma.FILTER_LZMA1,
                    "dict_size": dictionary,
                    "lc": props[4] % 9,
                    "lp": (props[4] // 9) % 5,
                    "pb": props[4] // 45,
                }
            ],
        )
    else:
        decoder = zlib.decompressobj(-15)
    pending = b""
    while not decoder.eof:
        check()
        if not pending and (not isinstance(decoder, lzma.LZMADecompressor) or decoder.needs_input):
            pending = source.read(min(BLOCK, left))
            if not pending:
                raise Refusal("refused")
            left -= len(pending)
        piece = decoder.decompress(pending, min(BLOCK, remaining + 1))
        pending = b"" if isinstance(decoder, lzma.LZMADecompressor) else decoder.unconsumed_tail
        if len(piece) > remaining:
            raise Refusal("refused")
        remaining -= len(piece)
        crc = zlib.crc32(piece, crc)
        yield piece
    if remaining or left or decoder.unused_data or crc != info.CRC:
        raise Refusal("checksum")


def unpack(pack: Pack, source: BinaryIO, stage: Path, check: Callable[[], None]) -> None:
    """Check the exact private copy before parsing even the ZIP directory.

    Args:
        pack: Pinned asset.
        source: Seekable private file, held throughout verification and extraction.
        stage: New private directory.
        check: Cancellation checkpoint.

    Raises:
        Refusal: Digest, size, type, path or manifest mismatch.
    """
    if not 42 <= pack.size <= MAX_BYTES or source.seek(0, os.SEEK_END) != pack.size:
        raise Refusal("checksum")
    source.seek(0)
    digest = hashlib.sha256()
    while piece := source.read(BLOCK):
        check()
        digest.update(piece)
    if digest.hexdigest() != pack.sha256:
        raise Refusal("checksum")
    # Release ZIPs are built without comments, ZIP64 or extra fields.
    # Bound the central directory before ZipFile allocates its member list.
    source.seek(-42, os.SEEK_END)
    # ZipFile gives a ZIP64 locator precedence over the ordinary end record.
    # Reject it before a second set of offsets can override these bounds.
    if source.read(20).startswith(b"PK\x06\x07"):
        raise Refusal("refused")
    sig, disk, start, local, count, size, offset, comment = struct.unpack(
        "<4s4H2IH", source.read(22)
    )
    if (
        sig != b"PK\x05\x06"
        or disk
        or start
        or comment
        or local != count
        or count > MAX_FILES
        or size > MAX_FILES * 256
        or offset + size + 22 != pack.size
    ):
        raise Refusal("refused")
    with zipfile.ZipFile(source) as archive:
        members: dict[str, zipfile.ZipInfo] = {}
        total = 0
        prefix = pack.name + "/"
        for info in archive.infolist():
            name = info.filename.removeprefix(prefix)
            total += info.file_size
            if (
                not _allowed(name)
                or info.orig_filename != prefix + name
                or name.lower() in members
                or info.extra
                or info.flag_bits & ~0x802
                or info.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_LZMA)
                or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                or info.external_attr & 0x418
                or total > MAX_BYTES
            ):
                raise Refusal("refused")
            members[name.lower()] = info
        if (
            len(members) != count
            or "pack.json" not in members
            or total != pack.installed
            or members["pack.json"].file_size > MAX_MANIFEST
        ):
            raise Refusal("refused")
        raw = b"".join(_chunks(source, members["pack.json"], MAX_MANIFEST, check))
        files = _manifest(pack, raw)
        if {prefix + path for path in files} != set(archive.namelist()):
            raise Refusal("refused")
        times: dict[str, list[int]] = {}
        for path, (length, expected) in files.items():
            check()
            info = members[path.lower()]
            if info.file_size != length:
                raise Refusal("checksum")
            dest = stage / path
            if dest.parent != stage:
                fs.ensure_private_directory(dest.parent)
            digest = hashlib.sha256()
            with os.fdopen(
                fs.open_private_file(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "wb"
            ) as output:
                for piece in _chunks(source, info, length, check):
                    digest.update(piece)
                    output.write(piece)
                if output.tell() != length or digest.hexdigest() != expected:
                    raise Refusal("checksum")
            times[path] = _times(dest.lstat())
        # Private metadata moves with this generation. Never included in the
        # public file inventory and never trusted for a read or reinstall.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        with os.fdopen(fs.open_private_file(stage / ".verified", flags), "wb") as stamp:
            stamp.write(json.dumps(times).encode("ascii"))


def _times(info: os.stat_result) -> list[int]:
    return [info.st_mtime_ns, info.st_ctime_ns]


def _read(root: Path, pack: Pack, path: str, limit: int, digest: str | None = None) -> bytes:
    """Walk from the data directory by retained no-follow handles on both platforms."""
    with ExitStack() as stack:
        parent = fs.open_directory(root)
        stack.callback(os.close, parent)
        fs.validate_private_descriptor(parent, directory=True)

        def descend(fd: int, part: str) -> int:
            child = fs.open_file_at(fd, part, os.O_RDONLY, directory=True)
            stack.callback(os.close, child)
            fs.validate_private_descriptor(child, directory=True)
            return child

        for part in ("places", pack.name, pack.sha256):
            parent = descend(parent, part)
        generation = parent
        *parts, leaf = path.split("/")
        for part in parts:
            parent = descend(parent, part)
        fd = fs.open_file_at(parent, leaf, os.O_RDONLY)
        stack.callback(os.close, fd)
        fs.validate_private_descriptor(fd)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        if digest is not None and (
            len(data) != limit or hashlib.sha256(data).hexdigest() != digest
        ):
            # Even a coarse clock can hide a change. Invalidate the timestamp
            # shortcut only in the generation we actually read.
            with suppress(OSError, ValueError):
                stamp = fs.stat_at(generation, ".verified")
                fs.unlink_at(generation, ".verified", (stamp.st_dev, stamp.st_ino))
                fs.sync_descriptor(generation)
            raise Refusal("checksum")
        return data


def _installed(
    root: Path, pack: Pack, *, verify: bool = False
) -> tuple[bytes, dict[str, tuple[int, str]], int]:
    """Use the same completeness check for status and every file request."""
    base = places_directory(root) / pack.name / pack.sha256
    data = _read(root, pack, "pack.json", MAX_MANIFEST)
    files = _manifest(pack, data)
    times: dict[str, list[int]] = {}
    if not verify:
        try:
            stamp = _read(root, pack, ".verified", 64 * 1024)
            saved = json.loads(stamp)
            if type(saved) is dict:
                times = cast(dict[str, list[int]], saved)
        except (FileNotFoundError, ValueError, RecursionError):
            # Without the shortcut, compare every file with its pinned digest.
            pass
    total = 0
    for path, (size, digest) in files.items():
        item = base / path
        if item.parent != base:
            fs.validate_private_path(item.parent, directory=True)
        fs.validate_private_path(item)
        actual = item.lstat()
        if actual.st_size != size:
            raise Refusal("checksum")
        if path != "pack.json" and (verify or times.get(path) != _times(actual)):
            _read(root, pack, path, size, digest)
        total += actual.st_size
    return data, files, total


def installed_size(root: Path, pack: Pack, *, verify: bool = False) -> int:
    """Measure the published files and reject an incomplete installation."""
    try:
        return _installed(root, pack, verify=verify)[2]
    except FileNotFoundError as error:
        raise Refusal("checksum") from error


def asset(root: Path, pack: Pack, path: str) -> tuple[bytes, str]:
    """Return a named asset and its content digest from a published generation."""
    if not _allowed(path):
        raise Refusal("refused")
    data, files, _ = _installed(root, pack)
    if path not in files:
        raise Refusal("refused")
    length, digest = files[path]
    if path != "pack.json":
        data = _read(root, pack, path, length, digest)
    return data, digest
