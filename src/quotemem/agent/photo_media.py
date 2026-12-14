"""Check and decode a photo, keeping only the bytes that draw it.

The console re-encodes every photo in the browser before it sends it, which drops EXIF and
GPS; the service still checks and cleans what it stores (`clean_image`), so a direct API
client gets the same result. Each format is rebuilt from an allow-list of the parts that draw
the picture; anything else is dropped or the file is refused:

- the type comes from the magic bytes, never from the request: JPEG, PNG or WebP;
- the size comes from the one header a decoder reads (JPEG ``SOFn``, PNG ``IHDR``, WebP
  ``VP8 `` or ``VP8L``, which must fill the ``VP8X`` canvas) and each side must be within
  the limits the caller gives;
- JPEG keeps one frame header, its tables (``DQT``, ``DHT``, ``DAC``, ``DRI``, ``DNL``) and
  every scan, each scan's entropy-coded data read up to the marker that ends it, so a
  segment between two progressive scans is checked like any other. ``APP0`` (JFIF) is
  written again as its fixed 16-byte form without a thumbnail and ``APP14`` (Adobe) as its
  fixed 12-byte form with only its colour transform; every other ``APPn`` segment (EXIF,
  XMP, ICC, maker notes, MPF) and every comment is dropped, and everything after the first
  end of image (a second picture, a gain or depth map, a motion photo) is dropped. A second
  frame header or a marker this reader does not know is refused;
- PNG must start with its one ``IHDR`` and keeps the chunks that draw the picture
  (`PNG_KEPT`); text, ``eXIf``, time and every other ancillary chunk is dropped, an unknown
  critical chunk is refused, and nothing after ``IEND`` is kept;
- WebP keeps only ``VP8X`` (written again with only its alpha flag), ``ALPH`` and one
  ``VP8 `` or ``VP8L`` frame; every other chunk is dropped and an animation is refused.

What these rules cannot reach is the compressed picture data itself (a JPEG scan, a PNG
``IDAT``, a WebP frame), which a decoder reads as pixels. A file these rules cannot read is
refused (`MediaError`), never stored as it came.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from io import BytesIO
from typing import Final, Literal

from PIL import Image

type MediaType = Literal["image/jpeg", "image/png", "image/webp"]

MEDIA_TYPES: Final[frozenset[str]] = frozenset({"image/jpeg", "image/png", "image/webp"})
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
PNG_KEPT: Final[frozenset[bytes]] = frozenset(
    {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"pHYs",
     b"sBIT", b"bKGD"})
"""The PNG chunks that draw the picture; every other one is dropped."""
_JPEG_FRAMES: Final = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB,
                                 0xCD, 0xCE, 0xCF})
"""The JPEG ``SOFn`` markers."""
_JPEG_TABLES: Final = frozenset({0xC4, 0xCC, 0xDB, 0xDC, 0xDD})
"""``DHT``, ``DAC``, ``DQT``, ``DNL`` and ``DRI``: kept as they are."""
_JFIF: Final = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
"""``APP0`` as it is written again: JFIF 1.01, no density unit, 1:1, no thumbnail."""
_WEBP_FRAMES: Final = frozenset({b"VP8 ", b"VP8L"})
_WEBP_ANIMATION: Final = frozenset({b"ANIM", b"ANMF"})
_VP8X_ALPHA: Final = 0x10
_VP8X_ANIMATION: Final = 0x02


class MediaError(ValueError):
    """A photo these rules cannot read; ``code`` names why."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Cleaned:
    """A checked image without its metadata."""

    media_type: MediaType
    width: int
    height: int
    data: bytes


def sniff(data: bytes) -> MediaType | None:
    """The image type its magic bytes name; None for any other file."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(PNG_SIGNATURE):
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def clean_image(data: bytes, *, allowed: frozenset[str], max_bytes: int, min_side: int,
                max_side: int) -> Cleaned:
    """Check ``data`` and strip its metadata (see the module docstring).

    Raises:
        MediaError: ``photo_too_large``, ``photo_type_refused``, ``photo_unreadable`` or
            ``photo_size_refused``.
    """
    if len(data) > max_bytes:
        raise MediaError("photo_too_large", f"A photo is at most {max_bytes} bytes")
    kind = sniff(data)
    if kind is None or kind not in allowed:
        raise MediaError("photo_type_refused", "Send a JPEG, PNG or WebP picture")
    try:
        if kind == "image/jpeg":
            width, height, cleaned = _jpeg(data)
        elif kind == "image/png":
            width, height, cleaned = _png(data)
        else:
            width, height, cleaned = _webp(data)
    except (IndexError, struct.error) as error:
        raise MediaError("photo_unreadable", "The picture's file is damaged") from error
    if not (min_side <= width <= max_side and min_side <= height <= max_side):
        raise MediaError("photo_size_refused",
                         f"Each side of the picture is {min_side} to {max_side} pixels")
    # Decode only the bounded, metadata-free file that will actually be served.
    try:
        with Image.open(BytesIO(cleaned), formats=[kind.split("/")[1].upper()]) as image:
            if image.size != (width, height):
                raise _unreadable("The picture size does not match its header")
            image.load()
    except (OSError, ValueError, SyntaxError, EOFError, struct.error, zlib.error) as error:
        raise _unreadable("The picture's file is damaged") from error
    return Cleaned(kind, width, height, cleaned)


def _unreadable(message: str) -> MediaError:
    return MediaError("photo_unreadable", message)


def _scan_end(data: bytes, position: int) -> int:
    """Where the entropy-coded data that starts at ``position`` ends: the first marker
    that is neither a stuffed zero nor a restart (fill bytes before it are part of it)."""
    while True:
        found = data.find(b"\xff", position)
        if found < 0 or found + 1 >= len(data):
            raise _unreadable("The JPEG has no end")
        following = data[found + 1]
        if following == 0x00 or 0xD0 <= following <= 0xD7:
            position = found + 2
        elif following == 0xFF:
            position = found + 1
        else:
            return found


def _jpeg(data: bytes) -> tuple[int, int, bytes]:
    out = bytearray(b"\xff\xd8")
    position, size = 2, None
    scanned = jfif = adobe = False
    while True:
        if position + 1 >= len(data):
            raise _unreadable("The JPEG has no end")
        if data[position] != 0xFF:
            raise _unreadable("The JPEG's segments are damaged")
        marker = data[position + 1]
        if marker == 0xFF:  # Fill byte.
            position += 1
            continue
        if marker == 0xD9:
            if not scanned:
                raise _unreadable("The JPEG has no picture data")
            out += b"\xff\xd9"  # Nothing after the first end of image is kept.
            break
        if marker == 0x01:  # TEM: no data.
            position += 2
            continue
        if 0xD0 <= marker <= 0xD8:
            raise _unreadable("The JPEG's segments are damaged")
        length = struct.unpack(">H", data[position + 2:position + 4])[0]
        end = position + 2 + length
        if length < 2 or end > len(data):
            raise _unreadable("The JPEG's segments are damaged")
        payload = data[position + 4:end]
        if marker in _JPEG_FRAMES:
            if size is not None:
                raise _unreadable("The JPEG has a second frame header")
            height, width = struct.unpack(">HH", payload[1:5])
            size = (width, height)
            out += data[position:end]
        elif marker in _JPEG_TABLES:
            out += data[position:end]
        elif marker == 0xDA:
            if size is None:
                raise _unreadable("The JPEG has a scan before its frame header")
            stop = _scan_end(data, end)
            out += data[position:stop]
            scanned = True
            position = stop
            continue
        elif marker == 0xE0:
            if not jfif and payload.startswith(b"JFIF\x00"):
                out += _JFIF
                jfif = True
        elif marker == 0xEE:
            if not adobe and payload.startswith(b"Adobe") and len(payload) >= 12:
                transform = payload[11]
                if transform > 2:
                    raise _unreadable("The JPEG names an unknown colour transform")
                out += b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00" + bytes([transform])
                adobe = True
        elif not (0xE1 <= marker <= 0xEF or marker == 0xFE):
            raise _unreadable("The JPEG has a segment this reader cannot draw")
        position = end
    if size is None:
        raise _unreadable("The JPEG has no frame header")
    return size[0], size[1], bytes(out)


def _png(data: bytes) -> tuple[int, int, bytes]:
    out = bytearray(PNG_SIGNATURE)
    position, size, ended = len(PNG_SIGNATURE), None, False
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        end = position + 12 + length
        if end > len(data) or len(kind) != 4:
            raise _unreadable("The PNG's chunks are damaged")
        if (kind == b"IHDR") != (position == len(PNG_SIGNATURE)):
            raise _unreadable("The PNG's header is not its first and only one")
        if kind == b"IHDR":
            if length != 13:
                raise _unreadable("The PNG's header is damaged")
            size = struct.unpack(">II", data[position + 8:position + 16])
        if kind in PNG_KEPT:
            if zlib.crc32(data[position + 4:end - 4]) != int.from_bytes(data[end - 4:end]):
                raise _unreadable("The PNG checksum does not match")
            out += data[position:end]
        elif kind[0] & 0x20 == 0:
            raise _unreadable("The PNG has a chunk this reader cannot draw")
        position = end
        if kind == b"IEND":
            ended = True
            break
    if size is None or not ended:
        raise _unreadable("The PNG has no header or no end")
    return int(size[0]), int(size[1]), bytes(out)


def _riff_chunk(kind: bytes, payload: bytes) -> bytes:
    return kind + struct.pack("<I", len(payload)) + payload + (b"\x00" if len(payload) & 1
                                                               else b"")


def _webp_frame(kind: bytes, payload: bytes) -> tuple[int, int]:
    if kind == b"VP8 ":
        if payload[3:6] != b"\x9d\x01\x2a":
            raise _unreadable("The WebP's frame is damaged")
        width, height = struct.unpack("<HH", payload[6:10])
        return width & 0x3FFF, height & 0x3FFF
    if payload[0] != 0x2F:
        raise _unreadable("The WebP's frame is damaged")
    bits = struct.unpack("<I", payload[1:5])[0]
    return 1 + (bits & 0x3FFF), 1 + ((bits >> 14) & 0x3FFF)


def _webp(data: bytes) -> tuple[int, int, bytes]:
    declared = struct.unpack("<I", data[4:8])[0]
    if declared + 8 > len(data) or declared < 4:
        raise _unreadable("The WebP's size is damaged")
    position, stop = 12, declared + 8
    canvas: tuple[int, int] | None = None
    alpha_flag = False
    alpha: bytes | None = None
    frame: tuple[bytes, bytes] | None = None
    while position + 8 <= stop:
        kind = data[position:position + 4]
        length = struct.unpack("<I", data[position + 4:position + 8])[0]
        if position + 8 + length > stop:
            raise _unreadable("The WebP's chunks are damaged")
        payload = data[position + 8:position + 8 + length]
        if kind == b"VP8X":
            if position != 12 or length < 10:
                raise _unreadable("The WebP's extended header is damaged")
            if payload[0] & _VP8X_ANIMATION:
                raise _unreadable("An animated picture is not a photo")
            alpha_flag = bool(payload[0] & _VP8X_ALPHA)
            canvas = (1 + int.from_bytes(payload[4:7], "little"),
                      1 + int.from_bytes(payload[7:10], "little"))
        elif kind in _WEBP_ANIMATION:
            raise _unreadable("An animated picture is not a photo")
        elif kind == b"ALPH":
            if canvas is None or alpha is not None or frame is not None:
                raise _unreadable("The WebP's alpha is damaged")
            alpha = payload
        elif kind in _WEBP_FRAMES:
            if frame is not None:
                raise _unreadable("The WebP has a second frame")
            frame = (kind, payload)
        position += 8 + length + (length & 1)
    if frame is None:
        raise _unreadable("The WebP has no frame")
    width, height = _webp_frame(*frame)
    if canvas is None:
        return width, height, _riff_file(_riff_chunk(*frame))
    if canvas != (width, height):
        raise _unreadable("The WebP's frame does not fill its canvas")
    flags = _VP8X_ALPHA if alpha is not None or (alpha_flag and frame[0] == b"VP8L") else 0
    header = bytes([flags, 0, 0, 0]) + (width - 1).to_bytes(3, "little") + (
        height - 1).to_bytes(3, "little")
    chunks = _riff_chunk(b"VP8X", header)
    if alpha is not None:
        if frame[0] != b"VP8 ":
            raise _unreadable("The WebP's alpha is damaged")
        chunks += _riff_chunk(b"ALPH", alpha)
    return width, height, _riff_file(chunks + _riff_chunk(*frame))


def _riff_file(chunks: bytes) -> bytes:
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WEBP" + chunks
