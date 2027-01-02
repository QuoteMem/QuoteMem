"""A place's files for a phone: the same models, with pictures no larger than a phone keeps them.

A phone draws the place from smaller pictures (``compact`` in ``universe/real-twin.js``), which its
page makes of the full ones after loading them. Here they are that small before they travel.
"""

from __future__ import annotations

import hashlib
import io
import json
import struct
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

NEAR = frozenset({"ground", "ortho", "facade", "statue", "column"})
"""The kinds of model (``LIT`` in ``real-twin.js``) whose pictures a phone keeps at `NEAR_SIZE`."""
NEAR_SIZE, FAR_SIZE, LIGHT_SIZE, LAYER_SIZE = 1024, 512, 768, 384


def smaller(data: bytes, limit: int, *, width_only: bool = False) -> bytes:
    """The WebP picture within `limit` pixels (its width alone: for tiles under one another)."""
    picture = Image.open(io.BytesIO(data))
    scale = limit / (picture.width if width_only else max(picture.size))
    if scale >= 1:
        return data
    # A graphics card keeps pictures in blocks of 4 by 4 pixels.
    size = (max(1, round(picture.width * scale / 4)) * 4,
            max(1, round(picture.height * scale / 4)) * 4)
    # Each channel by itself: the alpha of a light map is a multiplier, no transparency.
    bands = [band.resize(size, Image.Resampling.BOX) for band in picture.split()]
    out = io.BytesIO()
    Image.merge(picture.mode, bands).save(
        out, "WEBP", quality=90, alpha_quality=100, exact=True)
    return out.getvalue()


def smaller_model(data: bytes, limit: int) -> bytes:
    """The binary glTF with its pictures within `limit` pixels."""
    magic, version, _, length = struct.unpack_from("<4sIII", data)
    if magic != b"glTF" or version != 2:
        raise ValueError("not a binary glTF 2.0 model")
    model = json.loads(data[20:20 + length])
    body = data[28 + length:]
    pictures = {image["bufferView"] for image in model.get("images", ())}
    if not pictures:
        return data
    parts = bytearray()
    for at, view in enumerate(model["bufferViews"]):
        start = view.get("byteOffset", 0)
        part = body[start:start + view["byteLength"]]
        if at in pictures:
            part = smaller(part, limit)
        view |= {"byteOffset": len(parts), "byteLength": len(part)}
        parts += part + bytes(-len(part) % 4)
    model["buffers"][0]["byteLength"] = len(parts)
    head = json.dumps(model, separators=(",", ":")).encode()
    head += b" " * (-len(head) % 4)
    return (struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(parts))
            + struct.pack("<I4s", len(head), b"JSON") + head
            + struct.pack("<I4s", len(parts), b"BIN\0") + parts)


def for_phone(place: dict[str, bytes]) -> dict[str, bytes]:
    """The place's files by name, those with pictures smaller, and its list of them corrected."""
    pack = json.loads(place["pack.json"])
    kinds = {chunk["file"]: chunk["kind"] for chunk in pack["chunks"]}
    layers = pack["detail"]["gravel_texture"]

    def small(name: str) -> bytes:
        data = place[name]
        if name.endswith(".glb"):
            return smaller_model(data, NEAR_SIZE if kinds.get(name) in NEAR else FAR_SIZE)
        if name == layers:
            return smaller(data, LAYER_SIZE, width_only=True)
        return smaller(data, LIGHT_SIZE) if name.startswith("light/") else data

    with ThreadPoolExecutor() as work:  # Pillow works outside the interpreter's lock
        out = dict(zip(place, work.map(small, place), strict=True))
    for row in pack["files"]:
        data = out[row["path"]]
        row |= {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    for chunk in pack["chunks"]:
        chunk["bytes"] = len(out[chunk["file"]])
    pack["total_bytes"] = sum(row["bytes"] for row in pack["files"])
    out["pack.json"] = json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode()
    return out
