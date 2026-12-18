"""Small, offline architectural palettes with approximate geographic ranges."""

from __future__ import annotations

import math
from enum import StrEnum

from PIL import Image, ImageColor, ImageDraw

from .mesh import Mesh


class Style(StrEnum):
    TOWN = "town"
    CHINA = "china"
    COURTYARD = "courtyard"
    XINJIANG = "xinjiang"
    EAST_ASIA = "east_asia"
    GULF = "gulf"
    AMERICA = "america"
    NORTH = "north"


# Smaller regions first. The same decision applies to the whole square.
_COAST = (22.10, 22.23, 113.51, 113.61)
_AREAS = (
    (*_COAST, Style.TOWN),
    (36, 49, 73, 91, Style.XINJIANG),
    (39, 48, 91, 96, Style.XINJIANG),
    (33, 42, 126, 130, Style.EAST_ASIA),  # Korea
    (30, 46, 130, 146, Style.EAST_ASIA),  # Japan
    (24, 30, 123, 132, Style.EAST_ASIA),
    (21, 26, 120, 123, Style.EAST_ASIA),
    (18, 42, 98, 123, Style.CHINA),
    (27, 39, 79, 98, Style.CHINA),
    (39, 54, 118, 135, Style.CHINA),
    (40, 46, 106, 118, Style.CHINA),
    (12, 38, 34, 61, Style.GULF),
    (21, 33, 27, 34, Style.GULF),
    (24, 71, -169, -52, Style.AMERICA),
    (49, 71, -11, 31, Style.NORTH),
)


class Tradition(StrEnum):
    """Fallbacks for places of worship, independent of the surrounding homes."""

    PLAIN = "plain"
    PLASTER = "plaster"
    STONE = "stone"
    EASTERN = "eastern"
    ANATOLIAN = "anatolian"
    MAGHREB = "maghreb"
    SOUTH_ASIAN = "south_asian"


_WORSHIP = (
    (*_COAST, Tradition.PLASTER),
    (36, 43.8, -10, 3.4, Tradition.PLASTER),
    (-56, 23.6, -119, -34, Tradition.PLASTER),
    (23.6, 30, -116, -98, Tradition.PLASTER),
    (35.6, 42.2, 26, 45, Tradition.ANATOLIAN),
    (18, 36.9, -17, 25, Tradition.MAGHREB),
    (5, 35, 66, 92, Tradition.SOUTH_ASIAN),
    (42, 61, 24, 60, Tradition.EASTERN),
    (36, 71, -11, 32, Tradition.STONE),
)


def _region[T](
    lat: float, lon: float, areas: tuple[tuple[float, float, float, float, T], ...], default: T
) -> T:
    for south, north, west, east, style in areas:
        if south <= lat <= north and west <= lon <= east:
            return style
    return default


def regional(lat: float, lon: float) -> Style:
    return _region(lat, lon, _AREAS, Style.TOWN)


def worship(lat: float, lon: float) -> Tradition:
    return _region(lat, lon, _WORSHIP, Tradition.PLAIN)


def elevation(region: Style, historic: bool, pitched: bool, height: float) -> Style:
    if region == Style.CHINA and (historic or pitched and height < 14):
        return Style.COURTYARD
    return region


type Colour = tuple[int, int, int]
_WALLS: dict[Style, tuple[Colour, ...]] = {
    Style.CHINA: ((211, 209, 198), (175, 185, 185), (213, 198, 177), (157, 167, 171)),
    Style.COURTYARD: ((129, 132, 128), (148, 148, 140), (117, 123, 123)),
    Style.XINJIANG: ((214, 164, 94), (201, 143, 78), (225, 183, 114), (194, 132, 74)),
    Style.EAST_ASIA: ((207, 206, 192), (167, 173, 176), (185, 173, 157)),
    Style.GULF: ((222, 202, 169), (231, 212, 184), (200, 168, 125)),
    Style.AMERICA: ((161, 95, 75), (146, 88, 77), (172, 117, 90)),
    Style.NORTH: ((154, 80, 62), (168, 108, 80), (179, 145, 103)),
}


def _masonry(pen: ImageDraw.ImageDraw, base: Colour, step: int) -> None:
    mortar = tuple(max(0, c - 22) for c in base)
    for y in range(0, 512, step):
        pen.line((0, y, 511, y), mortar)
        offset = step if y // step % 2 else 0
        for x in range(offset, 512, 2 * step):
            pen.line((x, y, x, y + step), mortar)


def _panes(
    pen: ImageDraw.ImageDraw, x: int, top: int, w: int, bottom: int, frame: Colour, columns: int
) -> None:
    pen.rectangle((x - w - 6, top - 6, x + w + 6, bottom + 8), (107, 101, 91))
    pen.rectangle((x - w - 4, top - 4, x + w + 4, bottom + 5), frame)
    pen.rectangle((x - w, top, x + w, bottom), (44, 66, 75))
    pen.rectangle((x - w, top + 8, x + w, top + (bottom - top) // 3), (72, 96, 106))
    for j in range(1, columns):
        u = x - w + 2 * w * j // columns
        pen.rectangle((u - 2, top, u + 1, bottom), frame)
    pen.rectangle((x - w, top + (bottom - top) // 3, x + w, top + (bottom - top) // 3 + 3), frame)
    pen.rectangle((x - w - 8, bottom + 5, x + w + 8, bottom + 10), frame)


def _front(style: Style, variant: int) -> Image.Image:
    base = _WALLS[style][variant]
    wall = Image.new("RGB", (512, 512), base)
    pen = ImageDraw.Draw(wall)
    light = (231, 221, 199)
    dark = (61, 64, 61)
    wood = ((105, 51, 33), (91, 53, 39), (112, 50, 34), (86, 65, 41))[variant]
    if style in (Style.XINJIANG, Style.AMERICA, Style.COURTYARD, Style.NORTH):
        _masonry(pen, base, 8)
    elif style in (Style.CHINA, Style.EAST_ASIA):
        _masonry(pen, base, 16)
    pen.rectangle((0, 482, 511, 511), (118, 119, 110))
    if style in (Style.XINJIANG, Style.GULF):
        frame = (122, 82, 47) if style == Style.XINJIANG else (116, 98, 81)
        for floor in (0, 256):
            pen.rectangle((0, floor, 511, floor + 8), frame)
            for x in range(0, 512, 32):
                pen.rectangle((x, floor + 9, x + 16, floor + 17), light)
            for x in (85, 256, 427):
                width = 59 if floor and x == 256 else 43 if style == Style.GULF else 50
                y = floor + 110
                bottom = floor + 248 if floor and x == 256 else floor + 201
                for d, colour in (
                    (12, frame),
                    (9, light),
                    (0, wood if bottom > 490 else (53, 76, 76)),
                ):
                    r = width + d
                    pen.pieslice((x - r, y - r, x + r, y + r), 180, 360, colour)
                    pen.rectangle((x - r, y, x + r, bottom + d), colour)
                pen.rectangle((x - width, y, x + width, y + 4), frame)
                for dx in range(-24, 25, 12):
                    pen.line((x + dx, y - 40, x + dx, y), light, 2)
                pen.rectangle((x - 2, y, x + 2, bottom), frame)
                if bottom < 490:
                    pen.rectangle((x - width - 12, bottom + 6, x + width + 12, bottom + 13), light)
    elif style == Style.COURTYARD:
        for y in (0, 256):
            pen.rectangle((0, y, 511, y + 30), (60, 65, 65))
            pen.rectangle((0, y + 30, 511, y + 37), (154, 152, 137))
            pen.rectangle((0, y + 38, 511, y + 51), wood)
            for x in (0, 170, 341, 511):
                pen.rectangle((x - 7, y + 36, x + 7, y + 246), wood)
            for x in (85, 256, 427):
                _panes(pen, x, y + 72, 59, y + 179, wood, 5)
                for line in (88, 116, 145):
                    pen.line((x - 59, y + line, x + 59, y + line), wood, 4)
                pen.rectangle((x - 63, y + 184, x + 63, y + (255 if y else 222)), wood)
                for dx in (-39, 0, 39):
                    pen.rectangle(
                        (x + dx - 15, y + 189, x + dx + 15, y + (245 if y else 215)), (134, 72, 45)
                    )
    elif style in (Style.AMERICA, Style.NORTH):
        north = style == Style.NORTH
        for y in (0, 256):
            for x in (85, 256, 427):
                _panes(
                    pen,
                    x,
                    y + 48,
                    43 if north else 53,
                    y + 190,
                    light if north else dark,
                    2 if north else 3,
                )
                pen.rectangle((x - 56, y + 31, x + 56, y + 42), light)
        pen.rectangle((195, 290, 317, 511), light)
        pen.rectangle((204, 299, 308, 511), (39, 72, 68))
        pen.rectangle((218, 317, 294, 381), (63, 89, 93))
    else:
        # Muted tile or panel cladding with broad windows and blank shop fascias.
        east = style == Style.EAST_ASIA
        count = 4 if east else 2 if variant % 2 else 3
        for x in range(256 // count, 512, 512 // count):
            _panes(
                pen,
                x,
                42,
                256 // count - 24,
                194 if variant % 2 else 167,
                light if variant % 2 else dark,
                2 if east else 4,
            )
        pen.rectangle((0, 243, 511, 260), dark)
        pen.rectangle((0, 259, 511, 264), light)
        shade = ((61, 96, 99), (113, 76, 65), (82, 93, 112), (132, 120, 95))[variant]
        pen.rectangle((15, 274, 496, 324), shade)
        pen.rectangle((10, 325, 501, 334), dark)
        pen.rectangle((10, 325, 501, 328), light)
        for x in (102, 410):
            _panes(pen, x, 345, 78, 473, dark, 2)
        _panes(pen, 256, 345, 57, 510, dark, 2)
        for x in (31, 111, 362, 436):
            pen.rectangle((x, 351, x + 53, 378), (107, 127, 132))
        if east:
            pen.rectangle((18, 70, 42, 288), shade)
    return wall


def material(mesh: Mesh, style: Style, seed: int) -> str:
    """Create only the wall pairs used here. The upper row repeats without the shop."""
    variant = seed % len(_WALLS[style])
    key = f"{style}-{variant}"
    if key not in mesh.surfaces:
        front = _front(style, variant)
        mesh.add(key, front)
        mesh.add(key + "-upper", front.crop((0, 0, 512, 256)))
    return key


class Material(StrEnum):
    BRICK = "brick"
    STONE = "stone"
    LIMESTONE = "limestone"
    SANDSTONE = "sandstone"
    MARBLE = "marble"
    CONCRETE = "concrete"
    WOOD = "wood"


_MATERIALS: dict[str, str] = {
    Material.BRICK: "#bd765b",
    Material.STONE: "#d8caba",
    Material.LIMESTONE: "#e2d9c6",
    Material.SANDSTONE: "#d9b585",
    Material.MARBLE: "#ece7da",
    Material.CONCRETE: "#c9c5bc",
    Material.WOOD: "#a77a55",
}
_PLASTER = {
    Tradition.PLASTER: "#e9c37d",
    Tradition.STONE: "#d9cdb4",
    Tradition.EASTERN: "#f1ecdf",
}


def church_colour(colour: str, material: str, tradition: Tradition) -> str:
    return Mesh.colour(colour) or _MATERIALS.get(material, _PLASTER.get(tradition, "#eee1c5"))


def _rose(pen: ImageDraw.ImageDraw, aspect: float) -> None:
    """Keep the tracery circular when the elevation spans a wide nave."""
    pale, lead, glass = "#f7edd6", "#63564d", "#314e66"

    def point(x: float, y: float) -> tuple[float, float]:
        return 256 + x / aspect, 135 + y

    def disc(x: float, y: float, r: float, fill: str) -> None:
        pen.ellipse([point(x - r, y - r), point(x + r, y + r)], fill)

    for r, paint in ((110, lead), (105, pale), (98, lead), (93, pale), (85, lead), (78, glass)):
        disc(0, 0, r, paint)
    for i in range(12):
        x, y = math.cos(i * math.pi / 6), math.sin(i * math.pi / 6)
        pen.line([point(0, 0), point(82 * x, 82 * y)], pale, 5)
        for r, paint in ((16, pale), (12, lead), (8, "#8db5c0")):
            disc(62 * x, 62 * y, r, paint)
    for r, paint in ((31, pale), (24, lead), (18, "#a35141"), (9, "#efc469")):
        disc(0, 0, r, paint)


def church(mesh: Mesh, tradition: Tradition, colour: str, material: str, aspect: float) -> str:
    """One plaster elevation and one stone elevation with a wheel window."""
    gothic = tradition == Tradition.STONE
    # Share panels of the same proportions. Limit unique swatches on crowded maps.
    ratio = max(0.75, min(2.0, round(aspect * 4) / 4)) if gothic else 1.0
    default = church_colour("", "", tradition)
    prefix = "rose" if gothic else "portal"
    courses = 10 if material == Material.BRICK else 23
    tag = prefix
    if colour != default or tradition != Tradition.PLAIN or material:
        tag += f"-{colour[1:]}-{ratio}-{courses}"
    if tag in mesh.surfaces:
        return tag
    panels = [key for key in mesh.surfaces if key.startswith(prefix)]
    if len(panels) >= 6:
        return panels[0]
    wall = Image.new("RGB", (512, 512), colour)
    pen = ImageDraw.Draw(wall)
    if (material in _MATERIALS or gothic) and material not in (Material.CONCRETE, Material.WOOD):
        red, green, blue = ImageColor.getrgb(colour)[:3]
        _masonry(pen, (red, green, blue), courses)
    trim, shade, glass = "#fff6df", "#856850", "#283c42"
    for y in (0, 251, 489) if gothic else (0, 26, 209, 230, 489):
        pen.rectangle((0, y, 511, y + 13), shade)
        pen.rectangle((0, y, 511, y + 9), trim)
    for x in (15, 167, 345, 497):
        pen.rectangle((x - 10, 0, x + 10, 511), trim)
        for y in (38, 241, 459):
            pen.rectangle((x - 15, y, x + 15, y + 15), trim)
    for x in (91, 256, 421):
        for y in (128, 352):
            door = y > 200
            if not door and gothic and x == 256:
                continue
            high = 511 if door else (224 if gothic else 193)
            width = (56 if x == 256 else 41) if door else (25 if gothic else 42)
            inner = (
                "#694634" if door else "#42665f" if tradition == Tradition.PLASTER else "#425e72"
            )
            for pad, paint in ((14, shade), (10, trim), (4, shade), (0, glass), (-6, inner)):
                w = width + pad
                if gothic:
                    arc = [
                        (x + w * i / 16, y - w * 1.45 * math.sqrt(1 - abs(i) / 16))
                        for i in range(-16, 17)
                    ]
                    pen.polygon([(x - w, y), *arc, (x + w, y)], paint)
                else:
                    pen.pieslice((x - w, y - w, x + w, y + w), 180, 360, paint)
                pen.rectangle((x - w, y - 1, x + w, high), paint)
            pen.line((x, y - width + 6, x, high), shade if door else trim, 4)
            if door:
                for side in (-1, 1):
                    mid = x + side * (width - 5) // 2
                    for start in (y + 12, y + 84):
                        pen.rectangle(
                            (mid - 11, start, mid + 11, start + 53), outline="#ab8059", width=3
                        )
            else:
                pen.line((x - width + 6, y + 16, x + width - 6, y + 16), trim, 4)
                pen.rectangle((x - width - 16, high, x + width + 16, high + 8), trim)
    if gothic:
        _rose(pen, ratio)
    mesh.add(tag, wall)
    return tag
