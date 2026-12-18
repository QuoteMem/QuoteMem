"""Photos in and models out: what a place model's photos and GLB must be.

An uploaded photo is decoded, turned upright by its EXIF orientation, scaled to at most
`STORED_SIDE` pixels on its long side and stored as a JPEG with no metadata at all; only its
EXIF GPS position is read, to propose where the model stands. A model is one self-contained
glTF 2.0 binary whose POSITION accessors give its bounds.
"""

from __future__ import annotations

import io
import json
import struct
from dataclasses import dataclass
from typing import Final, cast

from PIL import Image, ImageOps, UnidentifiedImageError

from quotemem.agent.place_models.vault import VaultError

__all__ = ["MAX_GLB_BYTES", "MAX_UPLOAD_BYTES", "Cleaned", "bounds", "clean_photo", "sniff",
           "to_jpeg"]

MAX_UPLOAD_BYTES: Final = 12 * 1_048_576
MIN_SIDE: Final = 256
MAX_SIDE: Final = 8192
STORED_SIDE: Final = 2048
MAX_GLB_BYTES: Final = 40 * 1_048_576
_FORMATS: Final = frozenset({"JPEG", "PNG", "WEBP"})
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
    if image.format not in _FORMATS:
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
    try:
        document = cast(object, json.loads(data[20:20 + size]))
    except ValueError as error:
        raise VaultError("model_invalid", "The model's description is unreadable") from error
    if not isinstance(document, dict):
        raise VaultError("model_invalid", "The model's description is unreadable")
    return cast(dict[str, object], document)


def _no_uri(document: dict[str, object]) -> None:
    for name in (_BUFFERS, _IMAGES):
        for entry in cast(list[object], document.get(name) or []):
            if isinstance(entry, dict) and _URI in cast(dict[str, object], entry):
                raise VaultError("model_invalid", "A model keeps all its data inside")


def _positions(document: dict[str, object]) -> list[dict[str, object]]:
    accessors = cast(list[dict[str, object]], document.get("accessors") or [])
    found: list[dict[str, object]] = []
    for mesh in cast(list[dict[str, object]], document.get("meshes") or []):
        for primitive in cast(list[dict[str, object]], mesh.get("primitives") or []):
            index = cast(dict[str, object], primitive.get("attributes") or {}).get("POSITION")
            if isinstance(index, int) and 0 <= index < len(accessors):
                found.append(accessors[index])
    return found


def bounds(data: bytes) -> dict[str, list[float]]:
    """Check a GLB and return its bounds from its POSITION accessors (model units).

    Raises:
        VaultError: ``model_invalid`` or ``model_too_large``.
    """
    if len(data) > MAX_GLB_BYTES:
        raise VaultError("model_too_large", "The model is larger than 40 MiB")
    document = _document(data)
    _no_uri(document)
    low, high = [float("inf")] * 3, [float("-inf")] * 3
    for accessor in _positions(document):
        least, most = accessor.get("min"), accessor.get("max")
        if not (isinstance(least, list) and isinstance(most, list)):
            raise VaultError("model_invalid", "The model has no bounds")
        for axis in range(3):
            low[axis] = min(low[axis], float(cast(list[float], least)[axis]))
            high[axis] = max(high[axis], float(cast(list[float], most)[axis]))
    if low[0] == float("inf"):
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
