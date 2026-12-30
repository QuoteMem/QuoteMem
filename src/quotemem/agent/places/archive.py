"""The closed set of Parallel City assets and its format-2 file manifest.

What the console reads of a pack (``universe/real-twin.js``). It holds only formats the console's
content security policy already allows: glTF binaries (quantized meshes allowed, images inside as
WebP), WebP images, JSON and the attribution's Markdown. ``pack.json`` is written by the build,
never by hand (version 1 or 2):

{
  "name": "lyon-bellecour", "version": "1-..." | "2-...",  the site; a version 1 or 2 pack
  "frame": { "lon0": 4.832, "lat0": 45.7578,               the frame's origin (WGS84 degrees)
             "north_deg": 0,                               the true bearing of the frame's north
                                                           axis (0, the default: east-north-up)
             "web_anchor": { "e": 55, "n": 0 } },          where the web stands (frame metres;
                                                           default: the site's own lon/lat)
  "rings": { "hero": [e0, e1, n0, n1] },                   the rebuilt core: trees grow inside it
  "keyframes": [ {                                         baked light, one set per sun direction
      "id": "sun295-el12", "sun_azimuth_deg": 295, "sun_elevation_deg": 12,
      "lightmap": "light/lm.rgbm.webp", "rgbm_range": 0.5, RGBM: rgb * a * range, linear
      "shadow_mask": "light/shadow.webp",                  1 sunlit, 0 in shadow, red channel
                                                           (version 2: red every occluder, green
                                                           the trees)
      "tree_shadow_mask": "light/trees.webp",              optional: the trees' own, multiplied in
      "sky_horizontal_over_sun_normal": 0.079,             the sky ratio at this sun
      "covers": ["mesh/ground.glb"],                       the chunks these maps belong to
                                                           (default, and for prose with no file
                                                           name: the ground and ortho chunks)
      "maps": { "mesh/facade-00.glb": { "lightmap": "...", "shadow_mask": "...",
                "tree_shadow_mask": "...", "rgbm_range": 0.5 } } } ],   other chunks' own maps
  "exposure": {                                            version 2, all optional:
      "sky_horizontal_over_sun_normal": 0.079,             the sky ratio when no keyframe gives one
      "grey_card": 0.18, "key": 0.18,                      the card and its display level (numbers;
                                                           measured cards are read as notes only)
      "ev_bias": [[-6, -2.6], [0, -1.7], ...],             ev by sun height (degrees, stops)
      "sky_haze": [[12, 1], [35, 1.6]],                    the open sky over the bake's, by height
      "lightmap_sun_bounce": 0.15,                         the sun bounce in a lightmap, per sin h
      "ground": { "albedo_scale_k": 0.813 },               photograph value to albedo (sunlit, flat)
      "photomesh": { "capture_sun": { "azimuth_deg": 155, "elevation_deg": 56.5 },
                     "E_horizontal_at_capture": 0.913 },   the capture's sun, and sun plus sky flat
      "photo": { "albedo_scale", "capture_sun_azimuth_deg", "capture_sun_elevation_deg",
                 "capture_sky_ratio", "bounce_albedo": 0.29, "sun_share": 0.6,
                 "max_lift": 6 } },                        the same, overriding, plus the
                                                           relighting's own settings
  "detail": { "gravel_texture": "tex/gravel.webp", "gravel_texture_tile_m": 2,
              "gravel_layers_m": [3, 2, 0.8],              the ortho ground's near detail: three
                                                           square tiles one under the other (loose
                                                           sand, hard ground, grit), their sizes
              "gravel_weight": "tex/gravel-weight.webp",   the weight map (red: sand, green: hard
                                                           ground, blue: the open square, held to
                                                           their colours)
              "weight_box": [e0, e1, n0, n1] },            what it spans, north up (default:
                                                           rings.hero)
  "chunks": [ { "file": "mesh/ground.glb", "kind": <kind>, "bytes": 123 } ],
  "files": [ { "path": "mesh/ground.glb", "sha256": "<hex>" } ],   a wrong file is skipped
  "trees": { "file": "trees.json",                         { "trees": [ { "e", "n", "ground_y",
                                                           "height", "genus" } ] }
             "box": [e0, e1, n0, n1] },                    where they grow (default: rings.hero)
  "attribution": "ATTRIBUTION.md"                          its first section: the French paragraph,
                                                           then the English
}

Chunks are glTF in the frame's metres: x east, y up, z south (minus north). A chunk's images are
decoded from its binary without a blob: request. Kinds:

- "ground" (its albedo with the gravel already in it; one chunk or several tiles) and "ortho" (the
  bare orthophotograph with the gravel detail laid over it by the detail weight): lit, receive
  shadows, take their keyframes' lightmaps and masks on the second UV set (TEXCOORD_1);
- "facade" (version 2: textured rebuilt buildings): lit, cast and receive shadows; lightmapped when
  it has TEXCOORD_1 and a keyframe names maps for it, else lit by the sky and the probe grid. A
  wall with _AO (its openings cut out), the parts named by their materials ("facade-panes",
  "facade-iron": _AT, _LOOK, _KIND) and the statue's "statue-stone" and "statue-bronze" are drawn
  by real-twin-parts.js;
- "statue": lit, its own texture or the place's stone; "column": lit stone;
- "ring": rebuilt houses (material "ring-house") and ground farther out, with their own colour and
  _AO (the share of the sky a point sees): lit plainly, the sun past the still shadow maps;
- "hero", "backdrop", "skyline" and "far": photographed, unlit (real-twin.js takes their light off
  and lights them again); the hero casts shadows; the rest cast nothing and stay out of the probe
  bake;
- "rise" (whole coarse tiles for the egg's climb) is not drawn yet.

``things.json`` names the file of the shapes that stand about the square and how often each stands
where (``universe/real-twin-things.js``):

{
  "file": "mesh/things.glb", "uvs": 32,          the shapes; their texture coordinates are 0 to 1
                                                 over this many tiles
  "static": ["balustrade"],                      shapes already in their place
  "kinds": { "lamp": { "parts": ["lamp"], "far": ["lamp-far"] } },
  "far": [55, 0, 80],                            past this many metres from (east, north) the
                                                 simpler shapes stand
  "places": { "lamp": [[east, north, up, turn, scale, tint]] },   turn in degrees (from east
                                                 towards north)
  "shades": "shades",                            the soft shade on the ground round each (one
                                                 shape, its alpha the shade)
  "pools": "pools",                              after dark: the light on the ground
  "glows": { "lamp": ["lamp-glow", "lamp-glow-far"] },   and the lamps' glass
  "birds": { "parts": [body, head, feet], "at": [[east, north, up, turn, tone]] }
}
"""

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
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO, cast

from quotemem.core import platform_files as fs

MAX_FILES = 128
MAX_BYTES = 120_000_000
MAX_MANIFEST = 1024 * 1024
BLOCK = 256 * 1024
ROOT_FILES = {"pack.json", "trees.json", "things.json", "SOURCES.json", "ATTRIBUTION.md"}
TYPES: dict[str, str | tuple[str, ...]] = {
    "mesh": ".glb", "tex": ".webp", "light": ".webp", "props": (".glb", ".webp"),
}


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

    @property
    def bundled(self) -> bool:
        return self == LYON and BUNDLE.is_file()


BUNDLE = Path(__file__).with_name("preset.zip")
LYON = Pack(**json.loads(BUNDLE.with_suffix(".json").read_bytes()))
PACKS = {LYON.name: LYON}
WATERFRONT_PACK = Pack(
    name="waterfront", version="2-1.0",
    url="https://github.com/QuoteMem/QuoteMem/releases/download/"
        "waterfront-2-1.0/waterfront-2-1.0.zip",
    size=1_125_618, installed=2_075_382,
    sha256="92944963a8a39d01623190869e155cbc49fd280d6fcaa0b4985b76fc118eb868",
    manifest="aa441174ac3fdd8446598d07b8de5ecb34b7234c40d6c194aab237a80f839fc4",
    credit="Street furniture from Poly Haven, CC0 1.0",
)
if LYON.bundled:
    PACKS[WATERFRONT_PACK.name] = WATERFRONT_PACK


class PlaceRefusal(ValueError):
    """A public failure code, never a local path or a download URL."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = str(code)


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
        raise PlaceRefusal("checksum")
    doc: dict[str, Any] = json.loads(data)
    if (
        doc["name"] != pack.name
        or doc["version"] != pack.version
        or doc["pack_format"] != 2
        or len(doc["files"]) >= MAX_FILES
    ):
        raise PlaceRefusal("refused")
    files = {"pack.json": (len(data), pack.manifest)}
    for entry in doc["files"]:
        path, size = entry["path"], entry["bytes"]
        if (
            not _allowed(path)
            or path in files
            or type(size) is not int
            or not 0 < size <= MAX_BYTES
        ):
            raise PlaceRefusal("refused")
        files[path] = size, entry["sha256"]
    if not ROOT_FILES <= files.keys() or sum(size for size, _ in files.values()) != pack.installed:
        raise PlaceRefusal("refused")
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
        raise PlaceRefusal("refused")
    left = info.compress_size
    remaining = min(limit, info.file_size)
    crc = 0
    if info.compress_type == zipfile.ZIP_LZMA:
        # The ZIP LZMA header is two version bytes, a property size, one
        # lc/lp/pb byte and a little-endian dictionary size. Cap the latter too.
        props = source.read(9)
        left -= 9
        if len(props) != 9 or props[2:4] != b"\x05\x00" or left <= 0:
            raise PlaceRefusal("refused")
        dictionary = int.from_bytes(props[5:], "little")
        if dictionary > 16 * 1024 * 1024:
            raise PlaceRefusal("refused")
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
                raise PlaceRefusal("refused")
            left -= len(pending)
        piece = decoder.decompress(pending, min(BLOCK, remaining + 1))
        pending = b"" if isinstance(decoder, lzma.LZMADecompressor) else decoder.unconsumed_tail
        if len(piece) > remaining:
            raise PlaceRefusal("refused")
        remaining -= len(piece)
        crc = zlib.crc32(piece, crc)
        yield piece
    if remaining or left or decoder.unused_data or crc != info.CRC:
        raise PlaceRefusal("checksum")


def unpack(pack: Pack, source: BinaryIO, stage: Path, check: Callable[[], None]) -> None:
    """Check the exact private copy before parsing even the ZIP directory.

    Args:
        pack: Pinned asset.
        source: Seekable private file, held throughout verification and extraction.
        stage: New private directory.
        check: Cancellation checkpoint.

    Raises:
        PlaceRefusal: Digest, size, type, path or manifest mismatch.
    """
    if not 42 <= pack.size <= MAX_BYTES or source.seek(0, os.SEEK_END) != pack.size:
        raise PlaceRefusal("checksum")
    source.seek(0)
    digest = hashlib.sha256()
    while piece := source.read(BLOCK):
        check()
        digest.update(piece)
    if digest.hexdigest() != pack.sha256:
        raise PlaceRefusal("checksum")
    # Release ZIPs are built without comments, ZIP64 or extra fields.
    # Bound the central directory before ZipFile allocates its member list.
    source.seek(-42, os.SEEK_END)
    # ZipFile gives a ZIP64 locator precedence over the ordinary end record.
    # Reject it before a second set of offsets can override these bounds.
    if source.read(20).startswith(b"PK\x06\x07"):
        raise PlaceRefusal("refused")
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
        raise PlaceRefusal("refused")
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
                raise PlaceRefusal("refused")
            members[name.lower()] = info
        if (
            len(members) != count
            or "pack.json" not in members
            or total != pack.installed
            or members["pack.json"].file_size > MAX_MANIFEST
        ):
            raise PlaceRefusal("refused")
        raw = b"".join(_chunks(source, members["pack.json"], MAX_MANIFEST, check))
        files = _manifest(pack, raw)
        if {prefix + path for path in files} != set(archive.namelist()):
            raise PlaceRefusal("refused")
        times: dict[str, list[int]] = {}
        for path, (length, expected) in files.items():
            check()
            info = members[path.lower()]
            if info.file_size != length:
                raise PlaceRefusal("checksum")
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
                    raise PlaceRefusal("checksum")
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
            raise PlaceRefusal("checksum")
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
            raise PlaceRefusal("checksum")
        if path != "pack.json" and (verify or times.get(path) != _times(actual)):
            _read(root, pack, path, size, digest)
        total += actual.st_size
    return data, files, total


def installed_size(root: Path, pack: Pack, *, verify: bool = False) -> int:
    """Measure the published files and reject an incomplete installation."""
    try:
        return _installed(root, pack, verify=verify)[2]
    except FileNotFoundError as error:
        raise PlaceRefusal("checksum") from error


@lru_cache(maxsize=1)
def _inventory(
    pack: Pack, path: Path, identity: tuple[int, ...],
) -> tuple[bytes, dict[str, tuple[int, str]]]:
    """Retain only the small manifest while the package file stays unchanged."""
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if identity[0] != pack.size or digest != pack.sha256:
            raise PlaceRefusal("checksum")
        with zipfile.ZipFile(stream) as archive:
            raw = archive.read(pack.name + "/pack.json")
            return raw, _manifest(pack, raw)


def bundled_files(pack: Pack) -> tuple[bytes, dict[str, tuple[int, str]]]:
    info = BUNDLE.stat()
    return _inventory(pack, BUNDLE, (info.st_size, info.st_ino, *_times(info)))


def managed_download(root: Path, pack: Pack, folder: Path) -> bool:
    """Recognise a complete service download, including one from an earlier release."""
    fs.validate_private_path(folder, directory=True)
    old = replace(pack, sha256=folder.name)
    data = _read(root, old, "pack.json", MAX_MANIFEST)
    doc = json.loads(data)
    old = replace(old, version=doc["version"], manifest=hashlib.sha256(data).hexdigest(),
                  installed=len(data) + sum(entry["bytes"] for entry in doc["files"]))
    files = _manifest(old, data)
    stamp = json.loads(_read(root, old, ".verified", 64 * 1024))
    if not isinstance(stamp, dict) or stamp.keys() != files.keys():
        return False
    # A pack has at most one level of folders. Never descend into unrelated data.
    expected = {Path(name) for name in files} | {Path(".verified")}
    parents = {item.parent for item in expected}
    expected.update(parents - {Path(".")})
    for parent in parents:
        fs.validate_private_path(folder / parent, directory=True)
        if any(item.relative_to(folder) not in expected for item in (folder / parent).iterdir()):
            return False
    _installed(root, old, verify=True)
    return True


def asset(root: Path, pack: Pack, path: str) -> tuple[bytes, str]:
    """Return a named asset and its content digest from a published generation."""
    if not _allowed(path):
        raise PlaceRefusal("refused")
    bundled = pack.bundled
    if bundled:
        data, files = bundled_files(pack)
    else:
        data, files, _ = _installed(root, pack)
    if path not in files:
        raise PlaceRefusal("refused")
    length, digest = files[path]
    if path != "pack.json" and bundled:
        with zipfile.ZipFile(BUNDLE) as archive:
            data = archive.read(pack.name + "/" + path)
        if len(data) != length or hashlib.sha256(data).hexdigest() != digest:
            raise PlaceRefusal("checksum")
    elif path != "pack.json":
        data = _read(root, pack, path, length, digest)
    return data, digest
