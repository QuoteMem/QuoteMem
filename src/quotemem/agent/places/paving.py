"""Ground materials at walking distance, with a second set of UVs for the twin's sun masks."""

from __future__ import annotations

from importlib.resources import files as resources
from typing import TYPE_CHECKING

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .mesh import Mesh, Point

if TYPE_CHECKING:
    from .scene import Square


def _repeat(swatch: Image.Image, side: int, size: int) -> Image.Image:
    tile = swatch.resize((side, side), Image.Resampling.LANCZOS)
    layer = Image.new(tile.mode, (size, size))
    # Expand from the same origin in all three rings.
    offset = (size // 2) % side
    for y in (offset - side, offset):
        for x in (offset - side, offset):
            layer.paste(tile, (x, y))
    while side < size:
        layer.paste(layer.crop((0, 0, side, side)), (side, 0))
        layer.paste(layer.crop((0, 0, min(size, side * 2), side)), (0, side))
        side *= 2
    return layer


def _kerb(mask: Image.Image, width: float) -> Image.Image:
    """Light the bevel of a 16 cm border, with a narrow joint on either side."""
    diff = ImageChops.difference(mask, mask.filter(ImageFilter.BoxBlur(max(1, width))))
    return diff.point(
        [
            0 if i < 20 else 88 if i < 33 else 218 if i < 48 else 176 if i < 94 else 116
            for i in range(256)
        ]
    )


def _paint(square: Square, atlas: Image.Image, extent: float, size: int) -> Image.Image:
    scale = size / (2 * extent)

    def pixels(path: list[Point]) -> list[Point]:
        return [(size / 2 + e * scale, size / 2 - n * scale) for e, n in path]

    surface = Image.new("L", (size, size), 1)
    pen = ImageDraw.Draw(surface)
    for way in sorted(square.ways, key=lambda w: (bool(w.width), -w.width)):
        points = pixels(way.path)
        if way.width:
            pen.line(points, way.material, width=max(1, round(scale * way.width)), joint="curve")
        else:
            pen.polygon(points, way.material)
    ground = Image.new("RGB", surface.size, (73, 137, 156))
    for i, count in enumerate(surface.histogram()):
        if not count or i == 4:
            continue
        mask = surface.point([255 if j == i else 0 for j in range(256)])
        pattern = 6 if i == 1 and square.setts > len(square.ways) / 3 else i
        swatch = atlas.crop((0, pattern * 512, 512, (pattern + 1) * 512))
        layer = _repeat(swatch, max(2, round(4 * scale)), size)
        ground.paste(layer, mask=mask)
    counts = surface.histogram()
    if scale >= 6:
        for material in (0, 3):
            if not counts[material]:
                continue
            mask = surface.point([255 if j == material else 0 for j in range(256)])
            kerb = _kerb(mask, 0.105 * scale)
            ground.paste(Image.merge("RGB", (kerb, kerb, kerb)), mask=kerb.point([0] + [255] * 255))

    # A larger, independent octave breaks up the repeated four-metre materials.
    cloud = _repeat(atlas.crop((0, 7 * 512, 512, 8 * 512)).convert("L"), round(13 * scale), size)
    occlusion = Image.new("L", surface.size, 255)
    ink = ImageDraw.Draw(occlusion)
    for h in square.houses:
        if not h.base:
            ink.polygon(pixels(h.ring), 54)
    for centre, radius in square.fountains:
        x, y = pixels([centre])[0]
        r = (radius + 0.18) * scale
        ink.ellipse((x - r, y - r, x + r, y + r), 35)
    for tree in square.trees:
        x, y = pixels([(tree["e"], tree["n"])])[0]
        r = 0.48 * scale
        ink.ellipse((x - r, y - r, x + r, y + r), 42)
    for kind, p in square.things:
        x, y = pixels([p])[0]
        w = (0.95 if kind == BENCH else 0.35) * scale
        ink.ellipse((x - w, y - 0.38 * scale, x + w, y + 0.38 * scale), 55)
        if kind == BENCH:
            for foot in (-0.65, 0.65):
                ink.rectangle(
                    (
                        x + (foot - 0.14) * scale,
                        y - 0.26 * scale,
                        x + (foot + 0.14) * scale,
                        y + 0.26 * scale,
                    ),
                    0,
                )
    near = occlusion.filter(ImageFilter.GaussianBlur(max(0.7, 0.14 * scale)))
    soft = occlusion.filter(ImageFilter.GaussianBlur(max(1, 0.7 * scale)))
    shade = ImageChops.multiply(cloud, Image.blend(near, soft, 0.56))
    return ImageChops.multiply(ground, Image.merge("RGB", (shade, shade, shade)))


BENCH = "bench"
HORIZON = 1.8


def ground(square: Square) -> Mesh:
    """Spend texels on the first ten metres. Share one world-space shadow map across rings."""
    mesh = Mesh()
    inner = 0.0
    far: Image.Image | None = None
    with (
        resources(__package__).joinpath("paving.webp").open("rb") as stream,
        Image.open(stream) as atlas,
    ):
        rings = ((10, 2560), (36, 2048), (square.radius, 2048))
        for i in reversed(range(len(rings))):
            r, size = rings[i]
            inner = rings[i - 1][0] if i else 0.0
            painted = _paint(square, atlas, r, size)
            if far is not None:
                inset = far.width / 2 * (1 - r / rings[i + 1][0])
                shared = far.resize(
                    painted.size,
                    Image.Resampling.BICUBIC,
                    box=(inset, inset, far.width - inset, far.height - inset),
                )
                feather = Image.new("L", painted.size, 0)
                ImageDraw.Draw(feather).rectangle(
                    (size // 10, size // 10, 9 * size // 10, 9 * size // 10), 255
                )
                painted = Image.composite(
                    painted, shared, feather.filter(ImageFilter.GaussianBlur(size / 26))
                )
            far = painted
            surface = mesh.add(f"paving{i}", painted)
            panels = (
                [(-r, -r, r, r)]
                if not inner
                else [
                    (-r, -r, r, -inner),
                    (-r, inner, r, r),
                    (-r, -inner, -inner, inner),
                    (inner, -inner, r, inner),
                ]
            )
            for x, z, u, v in panels:
                corners = [(x, 0.0, v), (u, 0.0, v), (u, 0.0, z), (x, 0.0, z)]
                surface.face(
                    corners, [(0.5 + e / (2 * r), 0.5 + s / (2 * r)) for e, _, s in corners]
                )
    # Continue the edge texels through the fog outside the data, without adding scenery.
    limit = float(square.radius)
    outer = HORIZON * limit
    edge = mesh.surfaces["paving2"]
    for x, u in ((-outer, -limit), (-limit, limit), (limit, outer)):
        for z, v in ((-outer, -limit), (-limit, limit), (limit, outer)):
            if x == -limit and z == -limit:
                continue
            corners = [(x, 0.0, v), (u, 0.0, v), (u, 0.0, z), (x, 0.0, z)]
            edge.face(
                corners,
                [
                    (
                        0.5 + max(-limit, min(limit, e)) / (2 * limit),
                        0.5 + max(-limit, min(limit, n)) / (2 * limit),
                    )
                    for e, _, n in corners
                ],
            )
    return mesh
