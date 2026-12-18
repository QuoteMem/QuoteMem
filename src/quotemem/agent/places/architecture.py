"""Street elevations and simple silhouettes for recognisable mapped structures."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from . import fronts, landmarks
from .fronts import Tradition
from .mesh import Mesh, Point, Vertex, inside, triangles
from .roofs import Crown, Shape, cap, swept_eaves

if TYPE_CHECKING:
    from .scene import House


def _arches(colour: tuple[int, int, int] | str, count: int) -> Image.Image:
    wall = Image.new("RGB", (512, 512), colour)
    pen = ImageDraw.Draw(wall)
    trim = (241, 226, 193)
    shade = (122, 92, 71)
    for y in (34, 108, 475):
        pen.rectangle((0, y, 511, y + 7), shade)
        pen.rectangle((0, y - 7, 511, y), trim)
    step = 512 // count
    r = int(0.34 * step)
    for x in range(step // 2, 512, step):
        for pad, paint in ((16, shade), (12, trim), (0, (64, 55, 48)), (-6, (47, 61, 65))):
            w = r + pad
            pen.pieslice((x - w, 287 - w, x + w, 287 + w), 180, 360, paint)
            pen.rectangle((x - w, 286, x + w, 464), paint)
        for sign in (-1, 1):
            mid = x + sign * (r + 7)
            pen.rectangle((mid - 14, 278, mid + 14, 295), trim)
            pen.rectangle((mid - 12, 432, mid + 12, 470), trim)
        if count == 2:
            pen.rectangle((x - 4, 290 - r, x + 4, 464), trim)
            pen.rectangle((x - r, 299, x + r, 306), trim)
    return wall


def materials(mesh: Mesh) -> None:
    mesh.add("arcade", _arches((212, 173, 110), 3))
    mesh.add("sanctuary", _arches((229, 209, 173), 2))
    mesh.add("tower", _arches((195, 151, 101), 2))
    # Window surrounds and shutters above the ground-floor arches.
    historic = _arches((206, 159, 102), 3)
    pen = ImageDraw.Draw(historic)
    for x in range(85, 512, 171):
        pen.rectangle((x - 38, 132, x + 38, 202), (239, 215, 172))
        pen.rectangle((x - 29, 141, x + 29, 196), (60, 65, 61))
        pen.rectangle((x - 3, 141, x + 3, 196), (196, 157, 111))
        pen.rectangle((x - 45, 198, x + 45, 205), (233, 206, 168))
        pen.rectangle((x - 45, 206, x + 45, 212), (135, 86, 54))
        pen.rectangle((x - 3, 236, x + 3, 464), (137, 112, 85))
        pen.rectangle((x - 53, 307, x + 53, 313), (169, 133, 93))
        pen.rectangle((x - 53, 318, x + 53, 461), (99, 76, 58))
        for sign in (-1, 1):
            mid = x + sign * 26
            for y in (325, 393):
                pen.rectangle((mid - 21, y, mid + 21, y + 58), (125, 86, 56))
    mesh.add("heritage", historic)
    civic = _arches((231, 223, 203), 3)
    pen = ImageDraw.Draw(civic)
    for x in range(85, 512, 171):
        pen.polygon([(x - 52, 99), (x, 60), (x + 52, 99)], (163, 141, 114))
        pen.polygon([(x - 44, 96), (x, 67), (x + 44, 96)], (246, 235, 213))
        for pad, paint in ((40, (189, 175, 153)), (34, (243, 235, 220)), (27, (42, 59, 64))):
            pen.rectangle((x - pad, 123, x + pad, 212), paint)
        pen.rectangle((x - 3, 123, x + 3, 212), (236, 223, 199))
        pen.rectangle((x - 54, 156, x - 40, 211), (57, 80, 75))
        pen.rectangle((x + 40, 156, x + 54, 211), (57, 80, 75))
        pen.rectangle((x - 44, 208, x + 44, 215), (158, 137, 112))
        pen.rectangle((x - 3, 237, x + 3, 464), (193, 176, 149))
        pen.rectangle((x - 49, 316, x + 49, 322), (193, 176, 149))
        pen.rectangle((x - 48, 412, x + 48, 417), (193, 176, 149))
    mesh.add("civic", civic)
    # Pediments belong only to the first floor. Repeat plain window bays above.
    upper = civic.crop((0, 60, 512, 228))
    ImageDraw.Draw(upper).rectangle((0, 156, 511, 167), (231, 223, 203))
    ImageDraw.Draw(upper).rectangle((0, 0, 511, 41), (231, 223, 203))
    mesh.add("civic-upper", upper)
    for name, colour in (
        ("stucco", (214, 192, 158)),
        ("charcoal", (72, 76, 74)),
        ("beam", (103, 48, 31)),
        ("cornice", (230, 213, 179)),
        ("coping", (179, 153, 122)),
        ("pool", (60, 157, 168)),
    ):
        mesh.add(name, Image.new("RGB", (4, 4), colour))


def fountain(mesh: Mesh, point: Point, r: float) -> None:
    mesh.drum("coping", point, 0, r + 0.15, 0.14, r + 0.15)
    mesh.drum("stucco", point, 0.14, r, 0.35, r)
    mesh.drum("cornice", point, 0.49, r, 0.08, r + 0.09)
    mesh.drum("pool", point, 0.57, r - 0.12, 0.012, r - 0.12)
    mesh.drum("coping", point, 0.58, 0.32, 0.94, 0.16)
    mesh.drum("cornice", point, 1.52, 0.2, 0.32, r * 0.45)
    mesh.drum("pool", point, 1.84, r * 0.41, 0.01, r * 0.41)
    mesh.drum("stucco", point, 1.85, 0.12, 0.48, 0.07)


def _relief(
    mesh: Mesh, ring: list[Point], base: float, top: float, feature: str, *, swept: bool = False
) -> None:
    """Shallow stone piers and projecting window heads scale with the bay spacing."""
    if top - base < 2.5:
        return
    for a, b in zip(ring, ring[1:], strict=False):
        length = math.dist(a, b)
        if length < 2.5 or length > 300:
            continue
        ex, ny = (b[0] - a[0]) / length, (b[1] - a[1]) / length

        def band(
            left: float,
            right: float,
            bottom: float,
            high: float,
            depth: float,
            tag: str,
            a: Point = a,
            ex: float = ex,
            ny: float = ny,
        ) -> None:
            def point(along: float, across: float) -> Point:
                return a[0] + ex * along + ny * across, a[1] + ny * along - ex * across

            outline = [point(left, depth), point(right, depth), point(right, 0), point(left, 0)]
            uv = [(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
            surface = mesh.surfaces[tag]
            for (x, y), (u, v) in zip(outline, outline[1:], strict=False):
                surface.face([(x, bottom, -y), (u, bottom, -v), (u, high, -v), (x, high, -y)], uv)
            surface.face([(x, high, -y) for x, y in outline], uv)

        if feature == fronts.Style.COURTYARD:
            floors = max(1, round((top - base) / 3.25))
            for floor in range(1, min(6, floors) + 1):
                line = base + (top - base) * floor / floors
                band(0, length, line - 0.32, line - 0.16, 0.32, "beam")
                if swept:
                    swept_eaves(
                        mesh, a, b, line, min(1.4, length * 0.15, (top - base) / floors * 0.36)
                    )
                else:
                    band(0, length, line - 0.16, line, 0.54, "charcoal")
            continue
        if feature == fronts.Style.XINJIANG:
            band(0, length, top - 0.40, top - 0.24, 0.16, "coping")
            band(0, length, base, base + 0.18, 0.18, "coping")
            count = max(1, round(length / 7.6))
            for j in range(1, count):
                x = j * length / count
                band(x - 0.14, x + 0.14, base, top - 0.22, 0.23, "coping")
            continue
        bays = max(1, round(length / 10)) * (2 if feature in (CHURCH, TOWER) else 3)
        band(0, length, top - 0.43, top - 0.28, 0.23, "coping")
        band(0, length, top - 0.28, top - 0.18, 0.30, "cornice")
        band(0, length, base, base + 0.39, 0.20, "coping")
        for index in range(bays + 1):
            at = length * index / bays
            band(at - 0.13, at + 0.13, base, top - 0.36, 0.17, "cornice")
            band(at - 0.20, at + 0.20, base, base + 0.68, 0.26, "coping")
            band(at - 0.20, at + 0.20, top - 0.68, top - 0.42, 0.26, "cornice")


def _arch(mesh: Mesh, p: Point, step: Point, spring: float, ceiling: float) -> None:
    """Stone spandrel over one bay. Face the street, the gallery and the intrados."""
    dx, dy = step
    scale = 0.18 / math.hypot(dx, dy)
    material = mesh.surfaces["cornice"]
    uv = [(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
    path: list[tuple[Vertex, Vertex]] = []
    for i in range(17):
        angle = math.pi * i / 16
        t = 0.5 - 0.5 * math.cos(angle)
        x, y = p[0] + dx * t, p[1] + dy * t
        h = spring + (ceiling - spring - 0.16) * math.sin(angle)
        path.append(((x + dy * scale, h, -y + dx * scale), (x - dy * scale, h, -y - dx * scale)))
    for (a, b), (c, d) in zip(path, path[1:], strict=False):
        material.face([a, c, (c[0], ceiling, c[2]), (a[0], ceiling, a[2])], uv)
        material.face([d, b, (b[0], ceiling, b[2]), (d[0], ceiling, d[2])], uv)
        material.face([b, d, c, a], uv)


def _canopy(mesh: Mesh, ring: list[Point], base: float, arched: bool) -> None:
    """Give a mapped open roof a soffit and simple column supports."""
    for a, b, c in triangles(ring[:-1]):
        mesh.surfaces["stucco"].face(
            [(x, base, -n) for x, n in (c, b, a)], [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)]
        )
    for a, b in zip(ring, ring[1:], strict=False):
        length = math.dist(a, b)
        count = min(32, max(1, round(length / (5 if arched else 4))))
        step = ((b[0] - a[0]) / count, (b[1] - a[1]) / count)
        spring = base - min(length / count * 0.38, base * 0.34) if arched and length > 1.5 else base
        for j in range(count):
            p = (a[0] + (b[0] - a[0]) * j / count, a[1] + (b[1] - a[1]) * j / count)
            if spring < base:
                _arch(mesh, p, step, spring, base)
            mesh.drum("cornice", p, 0, 0.26, spring, 0.20)
            mesh.drum("coping", p, 0, 0.38, 0.48, 0.35)
            mesh.drum("cornice", p, spring - 0.36, 0.25, 0.36, 0.44)


def house(
    mesh: Mesh,
    h: House,
    tiled: bool,
    region: fronts.Style = fronts.Style.TOWN,
    tradition: Tradition = Tradition.PLAIN,
) -> None:
    near = min(math.hypot(*p) for p in h.ring) < 160
    high = h.height >= 22
    face = 6 + h.seed % 2 if high else h.seed % 6
    front = h.feature or (f"front{face}" if near else "stucco")
    if h.feature == HERITAGE and h.height - h.base > 10:
        front = "civic"
    style = fronts.elevation(
        region, h.historic, h.shape in (Shape.HIP, Shape.GABLE, Shape.MANSARD), h.height
    )
    xs, ys = zip(*h.ring, strict=True)
    span = min(max(xs) - min(xs), max(ys) - min(ys))
    centre = ((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2)
    if h.feature == landmarks.MONUMENT:
        landmarks.monument(mesh, h, centre, span / 2)
        return
    if h.feature == landmarks.GATE:
        landmarks.gate(mesh, h)
        return
    if h.feature == TOWER and h.tower == landmarks.Tag.MINARET:
        landmarks.minaret(mesh, centre, h.base, h.height - h.base, span / 2, tradition)
        return
    if h.feature == CHURCH:
        colour = fronts.church_colour(h.colour, h.material, tradition)
        key = "arches-" + colour[1:]
        if key not in mesh.surfaces and sum(k.startswith("arches-") for k in mesh.surfaces) < 6:
            mesh.add(key, _arches(colour, 2))
        front = key if key in mesh.surfaces else CHURCH
        h = landmarks.nave(mesh, h, tradition, colour, front)
    if h.feature == landmarks.TEMPLE and region in (fronts.Style.CHINA, fronts.Style.EAST_ASIA):
        style = fronts.Style.COURTYARD
        front = "sanctuary"
    elif h.feature in landmarks.HEIGHTS:
        style = fronts.Style.TOWN
        if h.feature == landmarks.CIVIC:
            front = "civic"
        elif h.feature in (landmarks.MOSQUE, landmarks.TEMPLE):
            front = "arcade"
    regional = style != fronts.Style.TOWN and h.feature != CANOPY
    if regional:
        front = fronts.material(mesh, style, h.seed)

    if h.feature != CHURCH and (h.part or h.feature in landmarks.HEIGHTS):
        front = mesh.paint(h.colour, front)
    pitch = h.shape
    if not pitch:
        pitch = (
            Shape.PYRAMID
            if h.feature == TOWER
            else Shape.GABLE
            if h.feature == CHURCH
            else (Shape.HIP if tiled and h.height < 16 else Shape.FLAT)
        )
    if not h.shape:
        if style == fronts.Style.COURTYARD:
            pitch = Shape.HIP
        elif h.feature == landmarks.MOSQUE:
            if tradition == Tradition.MAGHREB or h.height - h.base < 9:
                pitch = Shape.FLAT
            else:
                pitch = Crown.ONION if tradition == Tradition.SOUTH_ASIAN else Crown.DOME
        elif h.unmarked_church and tradition == Tradition.EASTERN and span >= 6:
            r = min(span * 0.4, (h.height - h.base) * 0.34)
            if all(
                inside((centre[0] + x, centre[1] + y), h.ring)
                for x in (-r, 0, r)
                for y in (-r, 0, r)
            ):
                pitch = Crown.ONION
                if h.unmarked_church == landmarks.Tag.CATHEDRAL:
                    h = replace(h, height=h.height - 0.2)
        elif h.feature == TOWER and h.tower in (landmarks.Tag.BELL, Crown.SPIRE):
            pitch = Crown.CONE
        elif style in (fronts.Style.XINJIANG, fronts.Style.GULF):
            pitch = Shape.FLAT
        elif style == fronts.Style.NORTH and not h.feature and h.height < 20:
            pitch = Shape.GABLE
    round_roof = pitch in Crown
    rise = (
        0.0
        if pitch == Shape.FLAT
        else min(
            h.height - h.base,
            h.rise
            or min(
                (h.height - h.base) * 0.4,
                max(0.6, span * 0.5 if round_roof else min(4.5, span * 0.19)),
            ),
        )
    )
    stepped = h.feature == landmarks.TEMPLE and tradition == Tradition.SOUTH_ASIAN and not h.shape
    if stepped or (
        not h.shape
        and pitch in Crown
        and (pitch == Crown.ONION or tradition == Tradition.ANATOLIAN)
    ):
        # Allow for the drum so a dome is still visible behind the front wall.
        rise = min(h.height - h.base, h.rise or min(span * 0.64, (h.height - h.base) * 0.55))
    eaves = h.height - rise
    ring = mesh.house(
        h.ring, eaves, front, h.base, monumental=bool(h.feature) and not regional, regional=regional
    )
    if h.feature == CANOPY:
        _canopy(mesh, ring, h.base, tiled and h.base > 3)
    elif near and style in (fronts.Style.COURTYARD, fronts.Style.XINJIANG):
        _relief(mesh, ring, h.base, eaves, style, swept=rise > 0)
    elif h.feature and near and not regional and h.feature != TOWER:
        _relief(mesh, ring, h.base, eaves, h.feature)
    roof = "tile" if tiled and rise else "slate"
    if style == fronts.Style.COURTYARD and rise:
        roof = "grey-tile"
    roof = mesh.paint(h.roof_colour, roof)
    if near and h.feature in landmarks.HEIGHTS:
        landmarks.entrance(mesh, h, eaves, landmarks.front(h), tradition, pitch)
    if stepped:
        cap(mesh, ring, eaves, 0, Shape.FLAT, "coping")
        for level in range(4):
            r = span * (0.36 - level * 0.07)
            base = eaves + level * rise / 4
            mesh.drum(roof, centre, base, r, rise * 0.21, r * 0.82, sides=8)
            mesh.drum("cornice", centre, base + rise * 0.21, r * 0.89, rise * 0.04, r, sides=8)
        return
    if round_roof:
        cap(mesh, ring, eaves, 0, Shape.FLAT, "coping")
        radius = span / 2
        if pitch == Crown.ONION and not h.shape:
            radius = min(radius, rise * 0.60)
            mesh.drum(front, centre, eaves, radius * 0.73, rise * 0.34, radius * 0.73, sides=12)
            eaves += rise * 0.34
            rise *= 0.66
        landmarks.dome(mesh, centre, eaves, radius, rise, roof, pitch)
        return
    cap(
        mesh,
        ring,
        eaves,
        rise,
        pitch,
        roof,
        parapet=regional and not rise,
        deep_eaves=style == fronts.Style.COURTYARD and rise > 0,
    )


CANOPY = "canopy"
TOWER = landmarks.TOWER
CHURCH = landmarks.CHURCH
ARCADE = "arcade"
HERITAGE = "heritage"
