"""Indexed glTF triangles in the twin's east, up, south frame, with embedded WebP."""

from __future__ import annotations

import io
import json
import math
import struct
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageColor

GROUND = "ground"

type Point = tuple[float, float]
type Vertex = tuple[float, float, float]


def webp(image: Image.Image, *, exact: bool = False) -> bytes:
    """Encode a surface or preserve the linear samples of a light map."""
    data = io.BytesIO()
    image.save(data, "WEBP", quality=91, lossless=exact, method=2)
    return data.getvalue()


def _turn(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def triangles(points: list[Point]) -> Iterator[tuple[Point, Point, Point]]:
    """Clip convex ears of a simple counterclockwise footprint, including concave corners."""
    points = points.copy()
    while len(points) >= 3:
        for i, b in enumerate(points):
            a, c = points[i - 1], points[(i + 1) % len(points)]
            if _turn(a, b, c) < 0:
                continue
            if _turn(a, b, c) > 0:
                if any(
                    _turn(a, b, p) >= 0 and _turn(b, c, p) >= 0 and _turn(c, a, p) >= 0
                    for p in points
                    if p not in (a, b, c)
                ):
                    continue
                yield a, b, c
            del points[i]
            break
        else:
            return


@dataclass
class Surface:
    """One draw call with flat normals, repeating texture coordinates and optional ground UVs."""

    texture: bytes
    positions: list[Vertex] = field(default_factory=list[Vertex])
    uv: list[Point] = field(default_factory=list[Point])
    indices: list[int] = field(default_factory=list[int])

    def face(self, corners: Sequence[Vertex], uv: Sequence[Point]) -> None:
        start = len(self.positions)
        self.positions.extend(corners)
        self.uv.extend(uv)
        self.indices.extend((start, start + 1, start + 2))
        if len(corners) == 4:
            self.indices.extend((start, start + 2, start + 3))


class Mesh:
    """Collect faces by material and emit a self-contained glTF binary."""

    def __init__(self) -> None:
        self.surfaces: dict[str, Surface] = {}

    def add(self, tag: str, texture: Image.Image) -> Surface:
        surface = Surface(webp(texture))
        self.surfaces[tag] = surface
        return surface

    @staticmethod
    def colour(colour: str) -> str:
        """Convert a colour name or hex value to an opaque six-digit hex colour."""
        if not (
            colour.lower() in ImageColor.colormap
            or colour.startswith("#")
            and len(colour) in (4, 7)
        ):
            return ""
        try:
            rgb = ImageColor.getrgb(colour)
        except ValueError:
            return ""
        return "#" + bytes(rgb).hex()

    def paint(self, colour: str, fallback: str) -> str:
        """Bound draw calls and keep arbitrary map strings out of material names."""
        rgb = self.colour(colour)
        if not rgb:
            return fallback
        tag = "paint-" + rgb[1:]
        if tag not in self.surfaces:
            if sum(key.startswith("paint-") for key in self.surfaces) >= 12:
                return fallback
            self.add(tag, Image.new("RGB", (4, 4), rgb))
        return tag

    def house(
        self,
        ring: list[Point],
        height: float,
        front: str,
        base: float,
        *,
        monumental: bool = False,
        regional: bool = False,
    ) -> list[Point]:
        """Orient a simple outline and tile the waterfront elevations at street scale."""
        if sum(_turn((0.0, 0.0), a, b) for a, b in zip(ring, ring[1:], strict=False)) < 0:
            ring = ring[::-1]
        height -= base
        for a, b in zip(ring, ring[1:], strict=False):
            width = math.dist(a, b)
            if width < 0.01:
                continue
            wall = self.surfaces[
                front if front.startswith("paint-") or width >= 2 and height >= 2.4 else "stucco"
            ]
            bays = max(1, round(width / 6.8))
            floors = max(1, round(height / 3.25))
            # The lower part contains the door. Only upper storeys repeat on tall buildings.
            rows = 3 if front in {"front0", "front7"} else 4 if front in {"front2", "front4"} else 5
            if regional:
                rows = 2
                bays = max(1, round(width / 7.6))
            if monumental:
                # Architectural elevations have a full arch and cornice at any height.
                if front + "-upper" in self.surfaces:
                    rows = 2
                    floors = max(rows, round(height / 4.5))
                else:
                    floors = rows
                bays = max(1, round(width / 10))
            lower = min(height, height * rows / floors)
            for lo, hi, top, bottom in (
                (0.0, lower, max(0.0, 1 - floors / rows), 1.0),
                (lower, height, 0.0, (floors - rows) / rows),
            ):
                if hi <= lo:
                    continue
                side = wall
                if lo:
                    side = (
                        self.surfaces[front + "-upper"]
                        if front + "-upper" in self.surfaces and wall is self.surfaces[front]
                        else wall
                    )
                    bottom *= rows / (rows - 1)
                wall_uv = [(0.0, bottom), (bays, bottom), (bays, top), (0.0, top)]
                lo += base
                hi += base
                side.face(
                    [(a[0], lo, -a[1]), (b[0], lo, -b[1]), (b[0], hi, -b[1]), (a[0], hi, -a[1])],
                    wall_uv,
                )
        return ring

    def drum(
        self,
        tag: str,
        point: Point,
        y: float,
        radius: float,
        h: float,
        top: float,
        *,
        sides: int = 24,
        lid: bool = True,
    ) -> None:
        """A tapered cylinder, with a lid, for basins, shafts and finials."""
        side = self.surfaces[tag]
        x, z = point
        for i in range(sides):
            a, b = i * math.tau / sides, (i + 1) * math.tau / sides

            def vertex(angle: float, level: float, r: float) -> Vertex:
                return (x + r * math.cos(angle), level, -z - r * math.sin(angle))

            left = vertex(a, y + h, top)
            right = vertex(b, y + h, top)
            side.face(
                [vertex(a, y, radius), vertex(b, y, radius), right, left],
                [(0, 1), (1, 1), (1, 0), (0, 0)],
            )
            if lid and top:
                side.face([(x, y + h, -z), left, right], [(0, 0), (0, 1), (1, 0)])

    def box(self, tag: str, x: float, n: float, y: float, w: float, d: float, h: float) -> None:
        shape = [(x - w, n - d), (x + w, n - d), (x + w, n + d), (x - w, n + d)]
        surface = self.surfaces[tag]
        uv = [(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
        for a, b in zip(shape, shape[1:] + shape[:1], strict=True):
            surface.face(
                [(a[0], y, -a[1]), (b[0], y, -b[1]), (b[0], y + h, -b[1]), (a[0], y + h, -a[1])], uv
            )
        surface.face([(e, y + h, -north) for e, north in shape], uv)

    def encode(self, kind: str, files: dict[str, bytes], radius: float = 1.0) -> dict[str, object]:
        """Embed only used materials and align each binary buffer view to four bytes."""
        binary = bytearray()
        views: list[dict[str, int]] = []
        accessors: list[dict[str, Any]] = []
        images: list[dict[str, object]] = []
        materials: list[dict[str, object]] = []
        textures: list[dict[str, object]] = []
        primitives: list[dict[str, object]] = []

        def view(blob: bytes) -> int:
            views.append(dict(buffer=0, byteOffset=len(binary), byteLength=len(blob)))
            binary.extend(blob)
            binary.extend(bytes(-len(blob) % 4))
            return len(views) - 1

        def attribute(data: Sequence[Sequence[float]], size: int) -> int:
            flat = [v for row in data for v in row]
            accessor = dict(
                bufferView=view(struct.pack(f"<{len(flat)}f", *flat)),
                componentType=5126,
                count=len(data),
                type=f"VEC{size}",
                min=list(map(min, zip(*data, strict=True))),
                max=list(map(max, zip(*data, strict=True))),
            )
            accessors.append(accessor)
            return len(accessors) - 1

        verts = tris = 0
        for tag, part in self.surfaces.items():
            if not part.indices:
                continue
            idx = len(materials)
            verts += len(part.positions)
            tris += len(part.indices) // 3
            images.append(dict(bufferView=view(part.texture), mimeType="image/webp"))
            textures.append(dict(extensions=dict(EXT_texture_webp=dict(source=idx))))
            materials.append(
                dict(
                    name=tag,
                    pbrMetallicRoughness=dict(
                        baseColorTexture=dict(index=idx), metallicFactor=0, roughnessFactor=1
                    ),
                )
            )
            attrs = dict(POSITION=attribute(part.positions, 3), TEXCOORD_0=attribute(part.uv, 2))
            if kind == GROUND:
                attrs["TEXCOORD_1"] = attribute(
                    [
                        (
                            max(0.0, min(1.0, 0.5 + e / (2 * radius))),
                            max(0.0, min(1.0, 0.5 + s / (2 * radius))),
                        )
                        for e, _, s in part.positions
                    ],
                    2,
                )
            indices = struct.pack(f"<{len(part.indices)}I", *part.indices)
            primitives.append(dict(attributes=attrs, indices=len(accessors), material=idx))
            accessors.append(
                dict(
                    bufferView=view(indices),
                    componentType=5125,
                    count=len(part.indices),
                    type="SCALAR",
                )
            )
        doc = dict(
            asset=dict(version="2.0"),
            scene=0,
            scenes=[dict(nodes=[0])],
            nodes=[dict(mesh=0)],
            meshes=[dict(primitives=primitives)],
            buffers=[dict(byteLength=len(binary))],
            bufferViews=views,
            accessors=accessors,
            images=images,
            materials=materials,
            textures=textures,
            extensionsUsed=["EXT_texture_webp"],
            extensionsRequired=["EXT_texture_webp"],
        )
        header = json.dumps(doc, separators=(",", ":")).encode()
        header += b" " * (-len(header) % 4)
        path = f"mesh/{kind}.glb"
        files[path] = (
            struct.pack(
                "<4sIII4s", b"glTF", 2, 28 + len(header) + len(binary), len(header), b"JSON"
            )
            + header
            + struct.pack("<I4s", len(binary), b"BIN\x00")
            + binary
        )
        return dict(file=path, kind=kind, bytes=len(files[path]), verts=verts, tris=tris)


def inside(p: Point, path: list[Point]) -> bool:
    x, y = p
    inside = False
    for (e, n), (u, v) in zip(path, path[1:], strict=False):
        if (n > y) != (v > y) and x < e + (u - e) * (y - n) / (v - n):
            inside = not inside
    return inside
