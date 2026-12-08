"""Packs: many page groups of a copy compressed together and sealed as one blob.

A pack's plaintext is one zlib stream of its members' pieces, in order, followed by zero
bytes up to its size: `crypto.PACK_BYTES` for a full pack, else `crypto.pack_size` of the
stream's length (three significant bits). The stream is flushed at each member, so a pack
fills to within one page group of its size, and the folder sees only how many packs there
are and, for the last pack of an upload, its size to within an eighth: never the size of a
page group or how well it compresses.

Its member list is a chunk of its own (the same id key, seal, padding and namespace as any
chunk): the pack's plaintext size (4 bytes, big endian), then per member its chunk id (32
bytes) and piece length (4 bytes, big endian). The pack's id is that chunk's id, and the
pack's seal binds the pack id, so a pack cannot be swapped for another's members. Readers
check the member list, the pack's seal and size, the stream's exact end and zero padding,
and every piece against its chunk id.
"""

from __future__ import annotations

import hmac
import struct
import zlib
from collections.abc import Callable, Generator, Iterable, Iterator
from dataclasses import dataclass
from typing import Final

from quotemem.cloud.crypto import (
    CHUNK_BYTES,
    PACK_BYTES,
    EpochKeys,
    SealBroken,
    pack_size,
    valid_pack_size,
)
from quotemem.cloud.formats import Manifest, chunk_key, damaged, pack_key

MEMBER_BYTES: Final = 36
"""A member entry: the 32-byte chunk id and the 4-byte piece length."""
MAX_MEMBERS: Final = (CHUNK_BYTES - 4) // MEMBER_BYTES
"""The most members one member list (a single chunk) can name."""
LEVEL: Final = 6
_INPUT: Final = 65_536


@dataclass(frozen=True)
class PackIndex:
    """A pack's opened member list."""

    pack_id: str
    size: int
    members: tuple[tuple[str, int], ...]

    @property
    def raw_bytes(self) -> int:
        """The pieces' total length."""
        return sum(length for _, length in self.members)


def encode_members(size: int, members: Iterable[tuple[str, int]]) -> bytes:
    """A member list's plaintext."""
    return struct.pack(">I", size) + b"".join(
        bytes.fromhex(chunk) + struct.pack(">I", length) for chunk, length in members)


def decode_members(pack_id: str, plain: bytes) -> PackIndex:
    """Parse a member list's plaintext.

    Raises:
        SealBroken: For any malformed list.
    """
    count, extra = divmod(len(plain) - 4, MEMBER_BYTES)
    if len(plain) < 4 + MEMBER_BYTES or extra or count > MAX_MEMBERS:
        raise SealBroken("The pack's member list is malformed")
    (size,) = struct.unpack_from(">I", plain)
    members: list[tuple[str, int]] = []
    for offset in range(4, len(plain), MEMBER_BYTES):
        (length,) = struct.unpack_from(">I", plain, offset + 32)
        if not 0 < length <= CHUNK_BYTES:
            raise SealBroken("The pack's member list is malformed")
        members.append((plain[offset:offset + 32].hex(), length))
    if not valid_pack_size(size):
        raise SealBroken("The pack's member list is malformed")
    return PackIndex(pack_id, size, tuple(members))


def open_index(keys: EpochKeys, pack_id: str, get_blob: Callable[[str], bytes]) -> PackIndex:
    """Read and open a pack's member list.

    Raises:
        SealBroken: The list does not open or is malformed.
        BlobMissing: It is not in the folder.
    """
    plain = keys.open_chunk(pack_id, get_blob(chunk_key(keys.epoch, pack_id)))
    return decode_members(pack_id, plain)


@dataclass(frozen=True)
class BuiltPack:
    """A finished pack: its member list, the list's plaintext and the pack's plaintext."""

    index: PackIndex
    members_plain: bytes
    plaintext: bytes


def _bound(length: int) -> int:
    """More than one piece can add to the stream, with its flush and the stream's end."""
    return length + (length >> 10) + 64


class Packer:
    """Compresses pieces into packs, in the order given."""

    def __init__(self, keys: EpochKeys) -> None:
        self._keys = keys
        self._stream: zlib._Compress | None = None  # pyright: ignore[reportPrivateUsage]
        self._out = bytearray()
        self._members: list[tuple[str, int]] = []

    def add(self, chunk_id: str, piece: bytes) -> BuiltPack | None:
        """Add one piece; returns the pack it closed when it did not fit there."""
        done = None
        if self._members and (len(self._out) + _bound(len(piece)) > PACK_BYTES
                              or len(self._members) >= MAX_MEMBERS):
            done = self._close(full=len(self._members) < MAX_MEMBERS)
        if self._stream is None:
            self._stream = zlib.compressobj(LEVEL)
        self._out += self._stream.compress(piece)
        self._out += self._stream.flush(zlib.Z_SYNC_FLUSH)
        self._members.append((chunk_id, len(piece)))
        return done

    def finish(self) -> BuiltPack | None:
        """Close the last pack; None when no piece is left."""
        return self._close(full=False) if self._members else None

    def _close(self, *, full: bool) -> BuiltPack:
        assert self._stream is not None
        self._out += self._stream.flush()
        size = PACK_BYTES if full else pack_size(len(self._out))
        assert len(self._out) <= size
        plaintext = bytes(self._out) + bytes(size - len(self._out))
        members_plain = encode_members(size, self._members)
        index = PackIndex(self._keys.chunk_id(members_plain), size, tuple(self._members))
        self._stream, self._out, self._members = None, bytearray(), []
        return BuiltPack(index, members_plain, plaintext)


def pieces(keys: EpochKeys, index: PackIndex, blob: bytes) -> Iterator[tuple[str, bytes]]:
    """Each member's checked piece, in order.

    Raises:
        SealBroken: The pack does not open, is not of its listed size, its stream is
            damaged or does not end exactly after the last member and its zero padding, or a
            piece does not match its chunk id.
    """
    plain = memoryview(keys.open_pack(index.pack_id, blob))
    if len(plain) != index.size:
        raise SealBroken("The pack is not of its listed size")
    stream = zlib.decompressobj()
    pending = b""
    position = 0

    def more(limit: int) -> bytes:
        nonlocal pending, position
        if pending:
            out = stream.decompress(pending, limit)
        elif position < len(plain) and not stream.eof:
            out = stream.decompress(plain[position:position + _INPUT], limit)
            position += _INPUT
        else:
            raise SealBroken("The pack ends early")
        pending = stream.unconsumed_tail
        return out

    try:
        for chunk, length in index.members:
            parts: list[bytes] = []
            got = 0
            while got < length:
                out = more(length - got)
                parts.append(out)
                got += len(out)
            piece = b"".join(parts)
            if not hmac.compare_digest(keys.chunk_id(piece), chunk):
                raise SealBroken("A piece does not match its id")
            yield chunk, piece
        while not stream.eof:
            if more(1):
                raise SealBroken("The pack holds more than its members")
    except zlib.error:
        raise SealBroken("The pack does not decompress") from None
    rest = stream.unused_data + pending + bytes(plain[position:])
    if rest.count(0) != len(rest):
        raise SealBroken("The pack's padding is not zero")


def open_packs(keys: EpochKeys, manifest: Manifest,
               get_blob: Callable[[str], bytes]) -> list[PackIndex]:
    """The member lists of a manifest's packs, checked to hold every page group it names.

    Raises:
        CloudError: ``cloud_copy_damaged`` when a list does not open or a group is in none.
        BlobMissing: A member list is not in the folder.
    """
    indexes: list[PackIndex] = []
    held: set[str] = set()
    for pack in manifest.packs:
        try:
            index = open_index(keys, pack, get_blob)
        except SealBroken:
            raise damaged("a pack's member list does not open") from None
        indexes.append(index)
        held.update(chunk for chunk, _ in index.members)
    if not manifest.data_chunks() <= held:
        raise damaged("a page group is in no pack")
    return indexes


def copy_pieces(keys: EpochKeys, indexes: Iterable[PackIndex],
                get_blob: Callable[[str], bytes]) -> Generator[tuple[str, bytes], None, None]:
    """Every checked piece of the packs, pack by pack.

    Raises:
        CloudError: ``cloud_copy_damaged`` for a pack that does not open or check.
        BlobMissing: A pack is not in the folder.
    """
    for index in indexes:
        blob = get_blob(pack_key(keys.epoch, index.pack_id))
        try:
            yield from pieces(keys, index, blob)
        except SealBroken:
            raise damaged("a pack does not open") from None
