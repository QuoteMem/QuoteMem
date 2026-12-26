"""Photos in and models out: what a place model's photos and GLB must be.

An uploaded photo is decoded, turned upright by its EXIF orientation, scaled to at most
`STORED_SIDE` pixels on its long side and stored as a JPEG with no metadata at all; only its
EXIF GPS position is read, to propose where the model stands. A model is one self-contained
glTF 2.0 binary whose POSITION accessors give its bounds.
"""

from __future__ import annotations

import io
import math
import struct
from dataclasses import dataclass
from typing import Final, cast

from PIL import Image, ImageOps, UnidentifiedImageError

from quotemem.agent import photo_media
from quotemem.agent.place_models.vault import VaultError
from quotemem.core.request_json import request_json

__all__ = ["MAX_GLB_BYTES", "MAX_UPLOAD_BYTES", "Cleaned", "bounds", "clean_photo", "sniff",
           "to_jpeg"]

MAX_UPLOAD_BYTES: Final = 12 * 1_048_576
MIN_SIDE: Final = 256
MAX_SIDE: Final = 8192
STORED_SIDE: Final = 2048
MAX_GLB_BYTES: Final = 40 * 1_048_576
_GPS_IFD: Final = 0x8825
_JSON_CHUNK: Final = 0x4E4F534A
GPS_SOUTH: Final = "S"
GPS_WEST: Final = "W"
_BUFFERS: Final = "buffers"
_IMAGES: Final = "images"
_URI: Final = "uri"
HEIF_BRANDS: Final = frozenset({b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1",
                                b"msf1", b"heif"})
VIDEO_BRANDS: Final = frozenset({b"qt  ", b"mp41", b"mp42", b"isom", b"iso2", b"iso4",
                                 b"iso5", b"iso6", b"avc1", b"M4V ", b"M4VP", b"dash", b"3gp4",
                                 b"3gp5", b"3g2a"})
MAX_VIDEO_BYTES: Final = 512 * 1_048_576
MAX_USDZ_BYTES: Final = 100 * 1_048_576


@dataclass(frozen=True, slots=True)
class Cleaned:
    jpeg: bytes
    width: int
    height: int
    gps: tuple[float, float] | None


def _degrees(value: object, ref: object) -> float | None:
    if not isinstance(value, tuple) or len(cast(tuple[object, ...], value)) != 3:
        return None
    try:
        parts = [float(cast(float, part)) for part in cast(tuple[object, ...], value)]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    sign = -1.0 if ref == GPS_SOUTH or ref == GPS_WEST else 1.0
    return sign * (parts[0] + parts[1] / 60 + parts[2] / 3600)


def read_gps(image: Image.Image) -> tuple[float, float] | None:
    """The EXIF GPS position in decimal degrees (latitude, longitude), or None."""
    try:
        gps = image.getexif().get_ifd(_GPS_IFD)
    except (AttributeError, KeyError, ValueError, struct.error):
        return None
    lat, lon = _degrees(gps.get(2), gps.get(1)), _degrees(gps.get(4), gps.get(3))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    if lat == 0 and lon == 0:
        return None
    return lat, lon


def _open(data: bytes) -> Image.Image:
    if len(data) > MAX_UPLOAD_BYTES:
        raise VaultError("photo_too_large", "A photo is at most 12 MiB")
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise VaultError("photo_unreadable", "The photo cannot be read") from error
    # A JPEG with a second picture (such as a thumbnail) can have a different decoder label.
    if photo_media.sniff(data) is None:
        raise VaultError("photo_type_refused", "A photo is JPEG, PNG or WebP")
    if not all(MIN_SIDE <= side <= MAX_SIDE for side in image.size):
        raise VaultError("photo_size_refused", "Each side is 256 to 8192 pixels")
    return image


def to_jpeg(image: Image.Image, side: int = STORED_SIDE) -> tuple[bytes, int, int]:
    """Upright, at most ``side`` pixels long, RGB, as a JPEG without metadata."""
    upright = ImageOps.exif_transpose(image).convert("RGB")
    upright.thumbnail((side, side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    upright.save(out, "JPEG", quality=90, optimize=True)
    return out.getvalue(), upright.width, upright.height


def clean_photo(data: bytes, gps: tuple[float, float] | None) -> Cleaned:
    """Check, read the position of and re-encode one uploaded photo.

    Raises:
        VaultError: ``photo_too_large``, ``photo_unreadable``, ``photo_type_refused`` or
            ``photo_size_refused``.
    """
    image = _open(data)
    found = gps if gps is not None else read_gps(image)
    jpeg, width, height = to_jpeg(image)
    return Cleaned(jpeg, width, height, found)


def memory_jpeg(data: bytes) -> bytes:
    """A memory photo (already cleaned when it was stored) as a JPEG for an engine."""
    with Image.open(io.BytesIO(data)) as image:
        return to_jpeg(image)[0]


def _document(data: bytes) -> dict[str, object]:
    if not MAX_GLB_BYTES >= len(data) >= 20 or data[:4] != b"glTF":
        raise VaultError("model_invalid", "A model is one glTF binary of at most 40 MiB")
    version, length, size, kind = struct.unpack("<IIII", data[4:20])
    if version != 2 or length != len(data) or kind != _JSON_CHUNK or 20 + size > len(data):
        raise VaultError("model_invalid", "The model is not a glTF 2.0 binary")
    document = request_json(data[20:20 + size])
    if not isinstance(document, dict):
        raise VaultError("model_invalid", "The model's description is unreadable")
    return cast(dict[str, object], document)


def _entries(owner: dict[str, object], name: str) -> list[dict[str, object]]:
    """The objects of one list of the description; none when it has no such list.

    Raises:
        TypeError: For anything else in its place, in which another reader could still find
            what is not noticed here.
    """
    held = owner.get(name)
    if held is None:
        return []
    if not isinstance(held, list) or not all(
            isinstance(entry, dict) for entry in cast(list[object], held)):
        raise TypeError(f"{name} is no list of objects")
    return cast(list[dict[str, object]], held)


def _no_uri(document: dict[str, object]) -> None:
    for name in (_BUFFERS, _IMAGES):
        if any(_URI in entry for entry in _entries(document, name)):
            raise VaultError("model_invalid", "A model keeps all its data inside")


def _positions(document: dict[str, object]) -> list[dict[str, object]]:
    accessors = _entries(document, "accessors")
    found: list[dict[str, object]] = []
    for mesh in _entries(document, "meshes"):
        for primitive in _entries(mesh, "primitives"):
            index = cast(dict[str, object], primitive.get("attributes") or {}).get("POSITION")
            if isinstance(index, int) and 0 <= index < len(accessors):
                found.append(accessors[index])
    return found


def _corner(accessor: dict[str, object], name: str) -> list[float]:
    """The numbers of one corner of an accessor's box.

    Raises:
        TypeError: For anything in it that is no number.
    """
    corner = accessor[name]
    if not isinstance(corner, list) or not all(
            type(value) in (int, float) for value in cast(list[object], corner)):
        raise TypeError(f"{name} is no list of numbers")
    return [float(value) for value in cast(list[float], corner)]


def bounds(data: bytes) -> dict[str, list[float]]:
    """Check a GLB and return its bounds from its POSITION accessors (model units).

    Raises:
        VaultError: ``model_invalid``, also for a description that is no glTF 2.0 document in
            any part read here, or ``model_too_large``.
    """
    if len(data) > MAX_GLB_BYTES:
        raise VaultError("model_too_large", "The model is larger than 40 MiB")
    try:
        return _described_bounds(_document(data))
    except VaultError:
        raise
    except (TypeError, ValueError, AttributeError, LookupError, ArithmeticError,
            RecursionError) as error:
        raise VaultError("model_invalid", "The model's description is unreadable") from error


def _described_bounds(document: dict[str, object]) -> dict[str, list[float]]:
    _no_uri(document)
    low, high = [float("inf")] * 3, [float("-inf")] * 3
    for accessor in _positions(document):
        if accessor.get("min") is None or accessor.get("max") is None:
            raise VaultError("model_invalid", "The model has no bounds")
        low = [min(pair) for pair in zip(low, _corner(accessor, "min"), strict=True)]
        high = [max(pair) for pair in zip(high, _corner(accessor, "max"), strict=True)]
    if not all(map(math.isfinite, (*low, *high))):
        raise VaultError("model_invalid", "The model has no geometry")
    return {"min": low, "max": high}


def sniff(head: bytes) -> tuple[str, str] | None:
    """(kind, extension) of a file from its first bytes: ``heic``, ``video`` or ``model``
    (GLB or USDZ); None for anything else (a JPEG, PNG or WebP goes through `clean_photo`)."""
    if head[:4] == b"glTF":
        return "model", ".glb"
    if head[:4] == b"PK\x03\x04" and len(head) >= 30:
        size = struct.unpack("<H", head[26:28])[0]
        if head[30:30 + size].rsplit(b".", 1)[-1] in (b"usdc", b"usda", b"usd"):
            return "model", ".usdz"
        return None
    if len(head) < 12 or head[4:8] != b"ftyp":
        return None
    brand = head[8:12]
    if brand in HEIF_BRANDS:
        return "heic", ".heic"
    if brand in VIDEO_BRANDS:
        return "video", ".mov" if brand == b"qt  " else ".mp4"
    return None
