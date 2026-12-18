"""Illustrative silhouettes and entrances selected from structural tags only."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from . import fronts
from .fronts import Tradition
from .mesh import Mesh, Point, inside
from .roofs import Crown, Shape, cap, swept_eaves

if TYPE_CHECKING:
    from .scene import House


class Tag(StrEnum):
    """Structure, use and religion values on mapped outlines."""

    TOWER = "tower"
    MOSQUE = "mosque"
    CHURCH = "church"
    CHAPEL = "chapel"
    CATHEDRAL = "cathedral"
    NAVE = "nave"
    WORSHIP = "place_of_worship"
    CHRISTIAN = "christian"
    MUSLIM = "muslim"
    SHRINE = "shrine"
    PAGODA = "pagoda"
    BUDDHIST = "buddhist"
    SHINTO = "shinto"
    TAOIST = "taoist"
    GATE = "city_gate"
    PAIFANG = "paifang"
    PALACE = "palace"
    TOWNHALL = "townhall"
    OBELISK = "obelisk"
    MEMORIAL = "memorial"
    STELE = "stele"
    WAR = "war_memorial"
    BELL = "bell_tower"
    CLOCK = "clock"
    MINARET = "minaret"


CHURCH = "sanctuary"
TOWER = Tag.TOWER.value
MOSQUE = Tag.MOSQUE.value
GATE = "gate"
TEMPLE = "temple"
MONUMENT = "monument"
CIVIC = "hall"
SHAFT = "shaft"
DIAL = "dial"
STANDALONE = {TOWER, MONUMENT, GATE}
HEIGHTS = {
    TOWER: 18.0,
    MONUMENT: 6.0,
    GATE: 8.0,
    CHURCH: 16.0,
    MOSQUE: 12.0,
    TEMPLE: 9.0,
    CIVIC: 15.0,
}
UV = [(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
TOWERS = (Tag.TOWER, Tag.BELL, Tag.CLOCK, Tag.MINARET, Crown.SPIRE)


def feature(tags: dict[str, str], kind: str) -> str:
    historic, made = tags.get("historic"), tags.get("man_made")
    worship = tags.get("religion") if tags.get("amenity") == Tag.WORSHIP else ""
    if kind in TOWERS or made == Tag.TOWER:
        if tags.get("tower:type") in (Tag.CLOCK, Tag.BELL, Tag.MINARET):
            return TOWER
        return MONUMENT if historic == MONUMENT else TOWER
    if kind in (Tag.CHURCH, Tag.CHAPEL, Tag.CATHEDRAL, Tag.NAVE) or worship == Tag.CHRISTIAN:
        return CHURCH
    if kind == Tag.MOSQUE or worship == Tag.MUSLIM:
        return MOSQUE
    if kind in (TEMPLE, Tag.SHRINE, Tag.PAGODA) or worship in (
        Tag.BUDDHIST,
        Tag.SHINTO,
        Tag.TAOIST,
    ):
        return TEMPLE
    if any(tag in (Tag.GATE, Tag.PAIFANG) for tag in (historic, made, kind)):
        return GATE
    if kind in (Tag.PALACE, Tag.TOWNHALL) or tags.get("amenity") == Tag.TOWNHALL:
        return CIVIC
    if made == Tag.OBELISK or tags.get("memorial") == Tag.OBELISK or historic == MONUMENT:
        return MONUMENT
    if tags.get("tower:type") in TOWERS:
        return TOWER
    if historic == Tag.MEMORIAL and tags.get("memorial", "") in ("", Tag.STELE, Tag.WAR):
        return MONUMENT
    return ""


def footprint(p: Point, mark: str, width: float) -> list[Point]:
    """Give a node a conservative ground footprint for lighting and pedestrian clearance."""
    w = (width or {GATE: 10.0, TOWER: 4.0, MONUMENT: 2.0}[mark]) / 2
    d = w * 0.22 if mark == GATE else w
    x, y = p
    return [(x - w, y - d), (x + w, y - d), (x + w, y + d), (x - w, y + d), (x - w, y - d)]


@dataclass(frozen=True)
class Front:
    centre: Point
    width: float
    east: float
    north: float

    def at(self, along: float, out: float) -> Point:
        e, n = self.centre
        return e + along * self.east + out * self.north, n + along * self.north - out * self.east

    def rectangle(self, width: float, depth: float) -> list[Point]:
        a, b = width / 2, depth / 2
        return [self.at(x, y) for x, y in ((-a, b), (a, b), (a, -b), (-a, -b), (-a, b))]


def front(h: House, eye: Point = (0.0, 0.0)) -> Front:
    """Prefer a broad, visible edge over a short return wall nearest the square."""
    ring = h.ring
    if h.feature == CHURCH and len(ring) > 24:
        # Buttresses split a single entrance into dozens of small returns.
        # Use the supporting line through their tips for the portal only.
        points = sorted(set(ring))
        hull: list[Point] = []
        for order in (points, points[::-1]):
            half: list[Point] = []
            for x, y in order:
                while len(half) >= 2:
                    (a, b), (u, v) = half[-2:]
                    if (u - a) * (y - b) > (v - b) * (x - a):
                        break
                    half.pop()
                half.append((x, y))
            hull.extend(half[:-1])
        if len(hull) > 2:
            ring = hull + hull[:1]
    edges = list(zip(ring, ring[1:], strict=False))
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in edges) < 0:
        edges = [(b, a) for a, b in edges]

    def score(edge: tuple[Point, Point]) -> float:
        a, b = [(e - eye[0], n - eye[1]) for e, n in edge]
        distance = math.dist(a, b) or 0.01
        facing = (a[1] * b[0] - a[0] * b[1]) / distance
        radius = math.hypot(a[0] + b[0], a[1] + b[1]) / 2
        return (facing + 0.2) * min(distance, 15) / (radius + 1) ** 2

    a, b = max(edges, key=score)
    length = max(0.01, math.dist(a, b))
    return Front(
        ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2),
        length,
        (b[0] - a[0]) / length,
        (b[1] - a[1]) / length,
    )


def _panel(mesh: Mesh, tag: str) -> None:
    """Paint one reusable elevation per type. No labels, numerals or external images."""
    if tag in mesh.surfaces:
        return
    stone = (247, 230, 188)
    shadow = (140, 94, 58)
    dark = (48, 54, 57)
    wall = Image.new("RGB", (512, 512), (220, 173, 99) if tag == MOSQUE else (233, 195, 125))
    pen = ImageDraw.Draw(wall)
    if tag == SHAFT:
        pen.rectangle((0, 0, 511, 511), (218, 209, 189))
        for x in (10, 455):
            pen.rectangle((x, 0, x + 46, 511), (171, 146, 115))
            pen.rectangle((x + 5, 0, x + 33, 511), stone)
        for y in range(83, 470, 80):
            pen.rectangle((217, y, 295, y + 23), stone)
            pen.rectangle((226, y + 2, 286, y + 19), dark)
    elif tag == DIAL:
        for r, colour in ((228, shadow), (219, stone), (204, dark), (190, stone)):
            pen.ellipse((256 - r, 256 - r, 256 + r, 256 + r), colour)
        for i in range(12):
            a = i * math.pi / 6
            pen.line([(256 + r * math.cos(a), 256 + r * math.sin(a)) for r in (154, 184)], dark, 10)
        pen.line([(160, 190), (256, 256), (393, 183)], dark, 16)
    elif tag == MOSQUE:
        for pad, paint in (
            (10, shadow),
            (16, stone),
            (27, (58, 127, 125)),
            (42, stone),
            (49, shadow),
        ):
            pen.rectangle((pad, pad, 511 - pad, 511), outline=paint, width=8)
        for pad, paint in (
            (0, stone),
            (11, shadow),
            (19, (53, 111, 124)),
            (33, (35, 63, 70)),
            (54, dark),
        ):
            w = 178 - pad
            arch = [
                (256 + i * w / 32, 82 + pad + 154 * (1 - math.sqrt(1 - abs(i) / 32)))
                for i in range(-32, 33)
            ]
            pen.polygon([(256 - w, 512), *arch, (256 + w, 512)], paint)
        pen.rectangle((170, 306, 342, 511), (97, 58, 38), stone, 8)
        pen.line((256, 310, 256, 511), shadow, 6)
    mesh.add(tag, wall)


def _box(mesh: Mesh, f: Front, w: float, depth: float, lo: float, hi: float, tag: str) -> None:
    ring = f.rectangle(w, depth)
    surface = mesh.surfaces[tag]
    for a, b in zip(ring, ring[1:], strict=False):
        surface.face(
            [(a[0], lo, -a[1]), (b[0], lo, -b[1]), (b[0], hi, -b[1]), (a[0], hi, -a[1])], UV
        )
    mesh.surfaces["cornice"].face([(x, hi, -y) for x, y in ring[:-1]], UV)


def dome(
    mesh: Mesh, p: Point, base: float, r: float, rise: float, material: str, shape: str
) -> None:
    profile = [(0.0, 1.0), (0.30, 0.96), (0.58, 0.82), (0.8, 0.60), (0.95, 0.32), (1.0, 0.0)]
    if shape == Crown.ONION:
        profile = [(0.0, 0.77), (0.25, 1.0), (0.45, 0.95), (0.68, 0.61), (0.85, 0.24), (1.0, 0.0)]
    elif shape in (Crown.CONE, Crown.CONICAL, Crown.SPIRE):
        profile = [(0.0, 1.0), (1.0, 0.0)]
    for (a, w), (b, v) in zip(profile, profile[1:], strict=False):
        mesh.drum(material, p, base + a * rise, w * r, (b - a) * rise, v * r, sides=16, lid=False)


def minaret(
    mesh: Mesh, p: Point, base: float, h: float, radius: float, tradition: Tradition
) -> None:
    if tradition == Tradition.MAGHREB:
        shaft = Front(p, 2 * radius, 1, 0)
        for low, high, width, tag in (
            (0.0, 0.75, 1.0, "stucco"),
            (0.75, 0.86, 1.0, "arcade"),
            (0.86, 0.9, 1.12, "coping"),
            (0.9, 1.0, 0.58, "tower"),
        ):
            w = width * shaft.width
            _box(mesh, shaft, w, w, base + h * low, base + h * high, tag)
        return
    if tradition == Tradition.ANATOLIAN:
        radius *= 0.62
        mesh.drum("stucco", p, base, radius, h * 0.80, radius * 0.70, sides=12)
        for level in (0.52, 0.69):
            mesh.drum("cornice", p, base + h * level, radius, h * 0.035, radius * 1.42, sides=12)
        mesh.drum("metal", p, base + h * 0.8, radius * 0.83, h * 0.20, 0, sides=12)
        return
    for low, high, r, s, tag in (
        (0.0, 0.64, 1.0, 0.67, "stucco"),
        (0.64, 0.69, 0.68, 0.94, "coping"),
        (0.69, 0.74, 0.94, 0.94, "pool"),
        (0.74, 0.77, 0.96, 0.96, "cornice"),
        (0.77, 0.91, 0.58, 0.58, "tower"),
        (0.91, 0.94, 0.76, 0.76, "cornice"),
        (0.94, 1.0, 0.76, 0.04, "metal"),
    ):
        mesh.drum(tag, p, base + h * low, radius * r, h * (high - low), radius * s, sides=10)


def monument(mesh: Mesh, h: House, p: Point, radius: float) -> None:
    """Stepped plinth with a tapered shaft or a monumental tower and lantern."""
    size = h.height - h.base
    r = min(radius / 1.6, size * (0.11 if h.tower else 0.09))
    if h.tower:
        _panel(mesh, SHAFT)
    material = mesh.paint(h.colour, "stucco")
    sides = 8 if h.tower else 4
    for low, high, a, b, tag in (
        (0.0, 0.05, 1.6, 1.6, "coping"),
        (0.05, 0.11, 1.24, 1.24, material),
        (0.11, 0.14, 1.3, 1.3, "cornice"),
        (
            0.14,
            0.80,
            1.0,
            0.89 if h.tower else 0.62,
            SHAFT if h.tower and not h.colour else material,
        ),
    ):
        mesh.drum(tag, p, h.base + size * low, r * a, size * (high - low), r * b, sides=sides)
    if not h.tower:
        mesh.drum(material, p, h.base + 0.8 * size, 0.62 * r, 0.2 * size, 0, sides=4)
        return
    for low, high, a, b, tag in (
        (0.8, 0.82, 0.89, 0.98, "coping"),
        (0.82, 0.90, 0.91, 0.91, "tower"),
        (0.90, 0.92, 0.91, 1.0, "cornice"),
        (0.92, 0.98, 0.94, 0.36, "metal"),
        (0.98, 1.0, 0.1, 0.04, "coping"),
    ):
        mesh.drum(tag, p, h.base + size * low, r * a, size * (high - low), r * b, sides=8)


def nave(mesh: Mesh, h: House, tradition: Tradition, colour: str, arches: str) -> House:
    """Reserve part of the total height for an attached belfry or steeple."""
    h = replace(h, colour=colour)
    spire = h.shape == Crown.SPIRE or h.tower == Crown.SPIRE
    guess = h.unmarked_church == Tag.CATHEDRAL and tradition == Tradition.STONE
    if not (spire or guess or h.tower in (TOWER, Tag.CLOCK, Tag.BELL)):
        return h
    f = front(h)
    height = h.height - h.base
    width = min(6.0, f.width * 0.26, height * 0.27)
    if width < (3.5 if guess else 1.2):
        return h
    centre = f.at(0, -width * 0.65)
    shaft = Front(centre, width, f.east, f.north)
    if not all(inside(p, h.ring) for p in shaft.rectangle(width + 0.48, width + 0.48)):
        return h
    top = h.height - (0.2 if guess else 0)
    shoulder = top - height * (0.25 if spire else 0.13)
    ridge = h.base + height * (0.52 if spire else 0.64)
    _box(mesh, shaft, width, width, h.base + 0.3 * height, ridge, mesh.paint(colour, "stucco"))
    _box(mesh, shaft, width, width, ridge, shoulder, arches)
    for line in (ridge, shoulder):
        _box(mesh, shaft, width + 0.25, width + 0.25, line - 0.22, line, "cornice")
    if h.tower == Tag.CLOCK:
        _panel(mesh, DIAL)
        dial = min(width * 0.72, shoulder - ridge - 0.3)
        face = Front(shaft.at(0, width * 0.50), dial, f.east, f.north)
        _box(mesh, face, dial, 0.12, shoulder - dial - 0.25, shoulder - 0.25, DIAL)
    cap(
        mesh,
        shaft.rectangle(width, width),
        shoulder,
        top - shoulder,
        Shape.PYRAMID,
        mesh.paint(h.roof_colour, "slate"),
    )
    return replace(
        h,
        height=ridge,
        tower="",
        shape=Shape.GABLE if h.shape == Crown.SPIRE or not h.shape else h.shape,
        rise=min(h.rise or height * 0.16, (ridge - h.base) * 0.4),
    )


def entrance(
    mesh: Mesh, h: House, eaves: float, f: Front, tradition: Tradition, pitch: str
) -> None:
    """Relief on the side facing open ground, independent of the way's winding."""
    height = eaves - h.base
    if f.width < 3 or height < 3:
        return
    if h.feature == MOSQUE:
        # A low compound wall can enclose a much taller gateway.
        w = min(f.width * 0.7, max(9.0, height * 1.2), 18.0)
        rise = max(height, 1.22 * w)
        square = tradition == Tradition.MAGHREB
        reach = min(w * 0.89, f.width * 0.43)
        tower_height = rise * 1.38
        if square or tradition in (Tradition.ANATOLIAN, Tradition.SOUTH_ASIAN):
            w = min(f.width * 0.5, height * 0.74, 11.0)
            rise = height * 1.03
            reach = f.width * 0.40
            tower_height = (h.height - h.base) * (1.54 if square else 1.22)
        top = h.base + rise
        _panel(mesh, MOSQUE)
        _box(mesh, f, w, 1.8, h.base, top, MOSQUE)
        _box(mesh, f, w + 0.55, 2.1, top - 0.28, top, "cornice")
        for sign in (1,) if square else (-1, 1):
            minaret(
                mesh,
                f.at(sign * reach, 0),
                h.base,
                tower_height,
                w * (0.16 if square else 0.10),
                tradition,
            )
    elif h.feature == CHURCH:
        w = min(f.width * 0.98, height * 2)
        panel = fronts.church(mesh, tradition, h.colour, h.material, w / height)
        _box(mesh, f, w, 0.85, h.base, eaves, panel)
        _box(mesh, f, w + 0.38, 1.0, eaves - 0.33, eaves, "cornice")
        for k in (-0.47, -0.17, 0.17, 0.47):
            pier = Front(f.at(w * k, 0.46), w * 0.036, f.east, f.north)
            _box(mesh, pier, pier.width, 0.30, h.base, eaves - 0.3, "cornice")
            for y in (0.02, 0.52, 0.92):
                _box(
                    mesh,
                    pier,
                    pier.width * 1.4,
                    0.45,
                    h.base + height * y,
                    h.base + height * y + 0.2,
                    "coping",
                )
        rise = h.height - eaves
        if rise > 0.5 and pitch in (Shape.GABLE, Shape.HIP):
            if tradition == Tradition.STONE:
                _gables(mesh, f, w, eaves, rise, mesh.paint(h.colour, "stucco"))
                return
            cap(mesh, f.rectangle(w, 1.0), eaves, rise, Shape.PYRAMID, "coping")
            for inset, tag in ((0.0, "cornice"), (0.08, "coping"), (0.12, "stucco")):
                a, b = f.at(-w * (0.5 - inset), 0.54 + inset), f.at(w * (0.5 - inset), 0.54 + inset)
                c = f.at(0, 0.54 + inset)
                y = eaves + rise * inset
                mesh.surfaces[tag].face(
                    [(a[0], y, -a[1]), (b[0], y, -b[1]), (c[0], h.height - rise * inset, -c[1])],
                    UV[:3],
                )
            for scale, tag in ((0.21, "cornice"), (0.16, "metal")):
                r = min(w * 0.12, rise) * scale
                for i in range(16):
                    angles = [i * math.pi / 8, (i + 1) * math.pi / 8]
                    circle = [(0.0, 0.0)] + [(r * math.cos(a), r * math.sin(a)) for a in angles]
                    mesh.surfaces[tag].face(
                        [
                            (x, eaves + 0.37 * rise + v, -n)
                            for u, v in circle
                            for x, n in [f.at(u, 0.93 - scale)]
                        ],
                        UV[:3],
                    )
    if h.tower in (Tag.CLOCK, Tag.BELL) and h.feature in (CIVIC, CHURCH, TOWER):
        width = min(f.width * 0.86, height * 0.38, 7.0)
        _box(mesh, f, width, 1.25, eaves - width, eaves, "tower")
        for y in (eaves - width, eaves):
            _box(mesh, f, width + 0.4, 1.57, y - 0.22, y, "cornice")
    if h.tower == Tag.CLOCK or (h.feature == CIVIC and not h.tower):
        _panel(mesh, DIAL)
        w = min(f.width * 0.65, height * 0.34, 4.0)
        _box(mesh, f, w, 1.6, eaves - w - 0.24, eaves - 0.24, DIAL)


def gate(mesh: Mesh, h: House) -> None:
    """Span the long axis of a gateway with open bays beneath a swept roof."""
    a, b = max(zip(h.ring, h.ring[1:], strict=False), key=lambda edge: math.dist(*edge))
    w = max(0.01, math.dist(a, b))
    xs, ys = zip(*h.ring, strict=True)
    f = Front(
        ((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2), w, (b[0] - a[0]) / w, (b[1] - a[1]) / w
    )
    size = h.height - h.base
    for k in [-0.45, -0.2, 0.2, 0.45] if w > 7 else [-0.42, 0.42]:
        p = f.at(w * k, 0)
        r = min(0.44, w * 0.055)
        mesh.drum("coping", p, h.base, 1.45 * r, size * 0.09, 1.4 * r, sides=8)
        mesh.drum("beam", p, h.base + size * 0.09, r, size * 0.66, r, sides=8)
    _box(mesh, f, w, 1.0, h.base + 0.65 * size, h.base + 0.8 * size, "beam")
    ring = f.rectangle(w * 1.1, min(3.0, w * 0.31))
    for p, q in zip(ring, ring[1:], strict=False):
        swept_eaves(mesh, p, q, h.base + 0.8 * size, min(1.0, size * 0.22))
    cap(mesh, ring, h.base + 0.8 * size, 0.2 * size, Shape.HIP, "grey-tile")


def _gables(mesh: Mesh, f: Front, width: float, eaves: float, rise: float, wall: str) -> None:
    """A high central gable over the rose and lower gables above the side doors."""
    for offset, size, scale in ((-0.34, 0.32, 0.64), (0, 0.44, 1.0), (0.34, 0.32, 0.64)):
        for inset, tag in ((0, "coping"), (0.05, "cornice"), (0.12, wall)):
            span = width * size * (0.5 - inset)
            x = width * offset
            corners = [(x - span, inset), (x + span, inset), (x, 1 - inset)]
            mesh.surfaces[tag].face(
                [
                    (e, eaves + scale * rise * v, -n)
                    for u, v in corners
                    for e, n in [f.at(u, 0.55 + inset)]
                ],
                UV[:3],
            )
    for offset in (-0.47, -0.17, 0.17, 0.47):
        centre = f.at(width * offset, 0.47)
        height = rise * (0.89 if abs(offset) < 0.2 else 0.65)
        post = Front(centre, width * 0.033, f.east, f.north)
        _box(mesh, post, post.width, post.width, eaves, eaves + 0.49 * height, "cornice")
        cap(
            mesh,
            post.rectangle(post.width, post.width),
            eaves + 0.49 * height,
            0.51 * height,
            Shape.PYRAMID,
            "coping",
        )
