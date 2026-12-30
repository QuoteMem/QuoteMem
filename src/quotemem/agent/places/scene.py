"""Compile a small OpenStreetMap extract to a format-2 twin."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files as resources
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import architecture, fronts, landmarks, paving
from .archive import PlaceRefusal
from .local import CREDIT, GEOFABRIK, VERSION, BuildPhase
from .mesh import GROUND, Mesh, Point, inside, triangles, webp
from .roofs import Crown

LICENSE = "https://opendatacommons.org/licenses/odbl/1-0/"
COPYRIGHT = "https://www.openstreetmap.org/copyright"
SUN = ((100, 25), (180, 60), (295, 12))
MAX_BUILDING_VERTICES = 800_000


class Tag(StrEnum):
    """OSM feature values used by the renderer."""

    OUTER = "outer"
    FOUNTAIN = "fountain"
    ARCADE = "arcade"
    PUBLIC = "public"
    HISTORIC = "building"
    MANOR = "manor"
    ROOF = "roof"
    TREE = "tree"
    WATER = "water"
    BENCH = "bench"
    BIKE_PARKING = "bicycle_parking"
    LAMP = "street_lamp"
    PARK = "park"
    GRASS = "grass"
    GRAVEL = "gravel"
    FINE = "fine_gravel"
    SETT = "sett"
    COBBLES = "cobblestone"
    BRICK = "bricks"
    ASPHALT = "asphalt"
    PAVING = "paving_stones"
    PEDESTRIAN = "pedestrian"
    FOOT = "footway"
    PATH = "path"
    YES = "yes"
    NO = "no"
    RIVER = "river"
    PRIMARY = "primary"
    SECONDARY = "secondary"


def _json(value: object) -> bytes:
    return json.dumps(value, allow_nan=False, separators=(",", ":")).encode()


def _number(value: object, limit: float) -> float:
    try:
        n = float(str(value).removesuffix("m").strip())
    except ValueError:
        return 0.0
    return n if 0 < n <= limit else 0.0


@dataclass
class House:
    ring: list[Point]
    height: float
    seed: int
    shape: str
    rise: float
    feature: str
    base: float
    historic: bool = False
    colour: str = ""
    roof_colour: str = ""
    tower: str = ""
    part: bool = False
    height_source: str = "default"
    material: str = ""
    unmarked_church: str = ""


@dataclass
class Way:
    path: list[Point]
    material: int
    width: float


def _edges(geometry: list[dict[str, float]]) -> frozenset[tuple[Point, Point]]:
    """Match identical outlines even when the first vertex and winding differ."""
    path = [(p["lon"], p["lat"]) for p in geometry]
    return frozenset((min(a, b), max(a, b)) for a, b in zip(path, path[1:], strict=False))


def _ways(elements: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Also accept relations with closed outer ways. Omit inner courts and split rings."""
    for item in elements:
        if item.get("members") is None:
            yield item
        else:
            for way in item["members"]:
                if way.get("role") == Tag.OUTER and way.get("geometry"):
                    yield dict(id=way["ref"], tags=item["tags"], geometry=way["geometry"])


def _outlines(elements: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    # A place of worship and a building relation can have separate IDs.
    worship = {
        _edges(item["geometry"]): item["tags"]
        for item in _ways(elements)
        if item.get("geometry")
        and item["tags"].get("amenity") == landmarks.Tag.WORSHIP
        and len(item["geometry"]) <= 300
    }
    for item in _ways(elements):
        path = item.get("geometry")
        if worship and path and len(path) <= 300 and item["tags"].get("building"):
            tags = worship.get(_edges(path))
            if tags:
                item = {**item, "tags": {**tags, **item["tags"]}}
        yield item


def _area(h: House) -> float:
    return abs(sum(x * v - y * u for (x, y), (u, v) in zip(h.ring, h.ring[1:], strict=False))) / 2


class Square:
    """Keep only visible geometry and approximate heights in a local tangent plane."""

    def __init__(self, site: dict[str, Any]) -> None:
        self.site = site
        self.radius: int = site["radius"]
        self.houses: list[House] = []
        self.trees: list[dict[str, float]] = []
        self.things: list[tuple[str, Point]] = []
        self.parking: list[tuple[float, float, float, float]] = []
        self.ways: list[Way] = []
        self.heights: Counter[str] = Counter()
        self.fountains: list[tuple[Point, float]] = []
        self.setts = 0
        self._eye: Point = (0.0, 0.0)

    def point(self, node: dict[str, Any]) -> Point:
        lat, lon = float(node["lat"]), float(node["lon"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise PlaceRefusal("invalid_map")
        scale = math.pi * 6378137 / 180
        return (
            (lon - self.site["lon"]) * scale * math.cos(math.radians(self.site["lat"])),
            (lat - self.site["lat"]) * scale,
        )

    def collect(self, elements: list[dict[str, Any]]) -> None:
        """Drop names, addresses, remote identifiers and all non-rendering tags."""
        node_count = 0
        for item in _outlines(elements):
            t: dict[str, str] = item["tags"]
            part = t.get("building:part", "")
            if part == Tag.NO:
                part = ""
            kind = part or t.get("building", "")
            mark = landmarks.feature(t, kind)
            if item.get("geometry") is None:
                e, n = self.point(item)
                if max(abs(e), abs(n)) > self.radius:
                    continue
                if t.get("natural") == Tag.TREE:
                    height = _number(t.get("height"), 45) or 7.0
                    self.trees.append(
                        dict(
                            e=e,
                            n=n,
                            height=height,
                            ground_y=0.0,
                            crown_d=_number(t.get("diameter_crown"), 30) or height * 0.58,
                        )
                    )
                elif t.get("amenity") == Tag.FOUNTAIN:
                    self.fountains.append(((e, n), 1.4))
                elif t.get("amenity") == Tag.BENCH:
                    self.things.append((Tag.BENCH, (e, n)))
                elif t.get("amenity") == Tag.BIKE_PARKING:
                    self.parking.append((round(e, 2), round(n, 2), 0.0, 0.0))
                elif t.get("highway") == Tag.LAMP:
                    self.things.append((Tag.LAMP, (e, n)))
                if mark not in landmarks.STANDALONE:
                    continue
                path = landmarks.footprint((e, n), mark, _number(t.get("width"), 40))
            else:
                path = [self.point(node) for node in item["geometry"]]
            # Queries round out to a wider box. Discard geometry wholly outside this
            # square before charging the local budget, but keep crossing streets.
            area = len(path) > 3 and path[0] == path[-1]
            road = t.get("highway")
            walk = road in (Tag.FOOT, Tag.PEDESTRIAN, Tag.PATH)
            water = t.get("natural") == Tag.WATER or bool(t.get("waterway"))
            width = 0.0
            if water and not area:
                width = _number(t.get("width"), 250) or (
                    12 if t.get("waterway") == Tag.RIVER else 3
                )
            elif road and not water and not (area and t.get("area") == Tag.YES):
                width = _number(t.get("width"), 60) or (
                    2 if walk else 10 if road in (Tag.PRIMARY, Tag.SECONDARY) else 5
                )
            if not path or any(
                all(sign * p[axis] > self.radius + width / 2 for p in path)
                for axis in (0, 1) for sign in (-1, 1)
            ):
                continue
            node_count += len(path)
            if node_count > 80000 or len(self.trees) > 1500 or len(self.things) > 1000:
                raise PlaceRefusal("too_dense")
            if len(path) < 2 or any(max(abs(v) for v in p) > 100000 for p in path):
                continue
            if t.get("amenity") == Tag.BIKE_PARKING:
                # Park along the longest edge of a marked bay.
                es, ns = zip(*path, strict=True)
                e, n = (min(es) + max(es)) / 2, (min(ns) + max(ns)) / 2
                if max(abs(e), abs(n)) <= self.radius:
                    a, b = max(zip(path, path[1:], strict=False), key=lambda p: math.dist(*p))
                    turn = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
                    self.parking.append((round(e, 2), round(n, 2), 0.0, round(turn, 1)))
            if t.get("amenity") == Tag.FOUNTAIN and area:
                x0, y0 = map(min, zip(*path, strict=True))
                x1, y1 = map(max, zip(*path, strict=True))
                self.fountains.append(
                    (((x0 + x1) / 2, (y0 + y1) / 2), max(0.65, min(16.0, (x1 - x0 + y1 - y0) / 4)))
                )
                continue
            if (kind and kind != Tag.NO) or mark in landmarks.STANDALONE:
                if not area or len(path) > 300:
                    continue
                direct = _number(t.get("height"), 900)
                levels = _number(t.get("building:levels"), 200)
                seed = int(item.get("id", 0))
                h = direct or levels * 3.25 or landmarks.HEIGHTS.get(mark, 6.5 + 3.25 * (seed % 3))
                feature = mark
                if mark == architecture.CHURCH and not direct and not part:
                    h = max(h, 13.0)
                if not mark and (kind in (Tag.ARCADE, Tag.PUBLIC) or t.get("arcade") == Tag.YES):
                    feature = architecture.ARCADE
                elif not mark and t.get("historic") in (Tag.HISTORIC, Tag.MANOR) and not part:
                    feature = architecture.HERITAGE
                base = _number(t.get("min_height"), 900)
                if not base:
                    base = _number(t.get("building:min_level"), 200) * 3.25
                if kind == Tag.ROOF and h > 1 and not part:
                    feature = architecture.CANOPY
                    if not direct and not levels:
                        h = 7.0
                    base = max(base, h - min(1.6, 0.28 * h))
                if base >= h:
                    continue
                roof = t.get("roof:shape", "")
                tower = t.get("tower:type", "") or (kind if kind in landmarks.TOWERS else "")
                if part in Crown and not roof:
                    roof = part
                unmarked = ""
                if mark == architecture.CHURCH:
                    if not roof and t.get("dome") == Tag.YES:
                        roof = Crown.DOME
                    if t.get("spire") == Tag.YES:
                        tower = Crown.SPIRE
                    elif not tower and t.get("tower") == Tag.YES:
                        tower = landmarks.Tag.BELL
                    elif not tower and t.get("tower") in landmarks.TOWERS:
                        tower = t["tower"]
                    reserved = (landmarks.Tag.TOWER, Crown.DOME, Crown.SPIRE, "roof:height")
                    if not (part or roof or tower or any(key in t for key in reserved)):
                        if kind != landmarks.Tag.CATHEDRAL or not (direct or levels):
                            unmarked = kind
                self.houses.append(
                    House(
                        path,
                        h,
                        seed,
                        roof,
                        _number(t.get("roof:height"), 100),
                        feature,
                        base,
                        bool(t.get("historic") or t.get("heritage"))
                        and t.get("historic") != Tag.NO,
                        t.get("building:colour", ""),
                        t.get("roof:colour", ""),
                        tower,
                        bool(part),
                        "height" if direct else "levels" if levels else "default",
                        t.get("building:material", ""),
                        unmarked,
                    )
                )
                continue
            if water:
                self.ways.append(Way(path, 4, width))
            elif area and (t.get("leisure") == Tag.PARK or t.get("landuse") == Tag.GRASS):
                self.ways.append(Way(path, 3, 0))
            elif road or (area and t.get("surface")):
                if t.get("tunnel") == Tag.YES or t.get("area") == Tag.NO and not road:
                    continue
                surface = t.get("surface")
                material = 1 if walk or surface == Tag.PAVING else 0
                if surface in (Tag.SETT, Tag.COBBLES, Tag.BRICK):
                    material = 5
                    self.setts += 1
                elif surface == Tag.ASPHALT:
                    material = 0
                elif surface in (Tag.GRAVEL, Tag.FINE):
                    material = 2
                elif t.get("surface") == Tag.GRASS:
                    material = 3
                self.ways.append(Way(path, material, width))
        if len(self.trees) > 1500 or len(self.things) + len(self.parking) > 1000:
            raise PlaceRefusal("too_dense")
        if len(self.fountains) > 128:
            raise PlaceRefusal("too_dense")
        if not self.houses:
            raise PlaceRefusal("no_buildings")
        self._parts()
        self.heights.update(h.height_source for h in self.houses)
        self._eye, room = self._open_ground()
        if self.site.get("autoBearing"):
            self.site["bearing"] = self._bearing(self._eye)
        self.site["maxPlaza"] = max(7, math.floor(room - 2))

    def _parts(self) -> None:
        """Drop a redundant envelope only where ground-level parts cover its plan."""
        features = [p for p in self.houses if p.part or p.feature == landmarks.TOWER]
        for h in self.houses:
            if h.unmarked_church and any(inside(p.ring[0], h.ring) for p in features):
                h.unmarked_church = ""
        boxes: list[tuple[House, float, float, float, float]] = []
        for part in self.houses:
            if part.part and not part.base:
                xs, ys = zip(*part.ring, strict=True)
                boxes.append((part, min(xs), min(ys), max(xs), max(ys)))
        if not boxes:
            return
        keep: list[House] = []
        for h in self.houses:
            if h.part or h.base:
                keep.append(h)
                continue
            xs, ys = zip(*h.ring, strict=True)
            x, y, u, v = min(xs), min(ys), max(xs), max(ys)
            enclosed = [p for p, a, b, c, d in boxes if x <= a and y <= b and c <= u and d <= v]
            if not enclosed or u == x or v == y:
                keep.append(h)
                continue
            # Erase the parts from a small plan. A partial wing leaves the parent intact.
            plan = Image.new("1", (64, 64))
            draw = ImageDraw.Draw(plan)
            for outline in (h, *enclosed):
                draw.polygon(
                    [((e - x) * 63 / (u - x), (n - y) * 63 / (v - y)) for e, n in outline.ring],
                    fill=int(outline is h),
                )
            if plan.getbbox():
                keep.append(h)
            elif h.feature in landmarks.HEIGHTS:
                # Carry the use of the building to the main block, never to every wing.
                matching = [p for p in enclosed if p.feature == h.feature]
                main = max(matching or enclosed, key=_area)
                if not main.feature or main.feature == h.feature:
                    main.feature = h.feature
                    main.tower = main.tower or h.tower
                    main.historic = h.historic or main.historic
                    main.colour = main.colour or h.colour
                    main.material = main.material or h.material
                    main.roof_colour = main.roof_colour or h.roof_colour
        self.houses = keep

    def _bearing(self, eye: Point) -> float:
        """Look towards an unobstructed street front, in order of apparent size."""
        targets: list[tuple[float, Point, int]] = []
        for h in self.houses:
            if h.feature not in landmarks.HEIGHTS:
                continue
            facade = landmarks.front(h, eye)
            e, n = facade.centre
            p = e - eye[0], n - eye[1]
            distance = math.hypot(*p)
            if 1 < distance <= 120:
                # A narrow spire needs room beside the upper row of memory cards.
                offset = 32 if h.height > 2 * facade.width else 20
                targets.append((distance / max(1, h.height), p, offset))
        for _, (x, y), offset in sorted(targets)[:12]:

            def blocks(a: Point, b: Point, x: float = x, y: float = y) -> bool:
                u, v = b[0] - a[0], b[1] - a[1]
                e, n = a[0] - eye[0], a[1] - eye[1]
                det = x * v - y * u
                return bool(
                    det and 0 < (e * v - n * u) / det < 0.999 and 0 <= (e * y - n * x) / det <= 1
                )

            if not any(
                blocks(a, b)
                for h in self.houses
                if h.base < 1.65
                for a, b in zip(h.ring, h.ring[1:], strict=False)
            ):
                # Leave the middle of the view free for the people and their cards.
                return (math.degrees(math.atan2(x, y)) - offset) % 360
        return 0.0

    @property
    def sparse(self) -> bool:
        """Warn below four outlines per hectare, or with fewer than six in a tiny square."""
        return len(self.houses) < max(6, 4 * (self.radius / 50) ** 2)

    def viewpoint(self) -> Point:
        """The same point determines bearing, layout scale, haze and the web anchor."""
        return self._eye

    def _open_ground(self) -> tuple[Point, float]:
        """Keep the pin when clear. Otherwise prefer a nearby opening over a wall edge."""
        obstacles = [
            (
                (t["e"], t["n"]),
                max(3.0, min(t["height"] * 0.65, max(t["height"] * 0.30, t["crown_d"] * 0.57)))
                + 0.8,
            )
            for t in self.trees
        ]
        obstacles.extend((p, r + 1.0) for p, r in self.fountains)
        obstacles.extend((p, 1.0) for _, p in self.things)
        barriers = [(h.ring, 0.0) for h in self.houses if h.base < 1.65]
        barriers.extend((w.path, w.width) for w in self.ways if w.material == 4)
        radius = self.radius

        def clearance(
            p: Point,
            circles: Sequence[tuple[Point, float]] = obstacles,
            shapes: Sequence[tuple[list[Point], float]] = barriers,
        ) -> float:
            # Recheck against the original polygons, including narrow waterways.
            e, n = p
            room = min(85.0, radius / 2, radius - max(abs(e), abs(n)))
            for centre, size in circles:
                room = min(room, math.dist(p, centre) - size)
                if room < 0.9995:
                    return 0.0
            for path, width in shapes:
                if not width and inside(p, path):
                    return 0.0
                for (x, y), (u, v) in zip(path, path[1:], strict=False):
                    a, b = u - x, v - y
                    k = ((e - x) * a + (n - y) * b) / (a * a + b * b or 1)
                    k = max(0.0, min(1.0, k))
                    room = min(room, math.hypot(x + k * a - e, y + k * b - n) - width / 2)
                    if room < 0.9995:
                        return 0.0
            # Compare at millimetre precision so projection noise cannot reject
            # an exactly two-metre passage at its centre.
            return round(room, 3)

        nearby = self.site.get("autoBearing") and any(
            h.feature in landmarks.STANDALONE and math.hypot(*landmarks.front(h).centre) < 6
            for h in self.houses
        )
        target: Point = (0.0, -min(radius // 4, 16) if nearby else 0.0)
        room = clearance(target)
        if room >= 1.0:
            return target, room

        # A bounded one-metre grid covers the full site, even when the centre falls
        # deep inside a block. Erode free space to estimate up to nine metres of room.
        side = 2 * radius + 1
        free = Image.new("L", (side, side), 1)
        draw = ImageDraw.Draw(free)
        for path, width in barriers:
            points = [(round(x) + radius, round(y) + radius) for x, y in path]
            if width:
                draw.line(points, fill=0, width=max(1, math.ceil(width)))
            else:
                draw.polygon(points, fill=0)
        for (x, y), size in obstacles:
            cx, cy = x + radius, y + radius
            draw.ellipse((cx - size, cy - size, cx + size, cy + size), fill=0)
        space = free
        for _ in range(8):
            free = free.filter(ImageFilter.MinFilter(3))
            space = ImageChops.add(space, free)

        def candidates() -> Iterator[tuple[float, Point]]:
            for i, gap in enumerate(space.tobytes()):
                if gap:
                    point = (float(i % side - radius), float(i // side - radius))
                    if math.hypot(*point) <= radius - 7:
                        yield math.dist(point, target) - 3 * gap, point

        # Only what lies within a metre can refuse a point. Asking the point's own tile
        # first keeps a square full of narrow gaps from costing a full pass for each.
        near_circles: defaultdict[Point, list[tuple[Point, float]]] = defaultdict(list)
        near_shapes: defaultdict[Point, list[tuple[list[Point], float]]] = defaultdict(list)

        def tiles(path: list[Point], reach: float) -> Iterator[Point]:
            (w, e), (s, n) = (
                (max(min(axis) - reach, -radius), min(max(axis) + reach, radius))
                for axis in zip(*path, strict=True)
            )
            for i in range(int(w // 8), int(e // 8) + 1):
                for j in range(int(s // 8), int(n // 8) + 1):
                    yield i, j

        for centre, size in obstacles:
            for key in tiles([centre], size + 1):
                near_circles[key].append((centre, size))
        for path, width in barriers:
            for key in tiles(path, width / 2 + 1):
                near_shapes[key].append((path, width))

        # Raster gaps determine priority only. A whole passage can round up.
        for _, point in sorted(candidates()):
            key = point[0] // 8, point[1] // 8
            if clearance(point, near_circles[key], near_shapes[key]) < 1.0:
                continue
            room = clearance(point)
            if room >= 1.0:
                return point, room
        raise PlaceRefusal("no_clear_view")

    def buildings(self, atlas: Image.Image) -> Mesh:
        mesh = Mesh()
        # Orthographic elevations of real-town.js townKit rows, with its own tiling materials.
        for i, rows in enumerate((3, 5, 4, 5, 4, 5, 5, 3)):
            x, y = i % 4 * 256, i // 4 * 256
            page = atlas.crop((x, y, x + 256, y + 256))
            mesh.add(f"front{i}", page)
            mesh.add(f"front{i}-upper", page.crop((0, 0, 256, 4 * round(64 * (rows - 1) / rows))))
        mesh.add("tile", atlas.crop((512, 512, 640, 640)))
        grey = (
            atlas.crop((512, 512, 640, 640))
            .convert("L")
            .point([round(v * 0.54) for v in range(256)])
        )
        mesh.add("grey-tile", grey.convert("RGB"))
        mesh.add("slate", atlas.crop((640, 512, 768, 640)))
        mesh.add("plain", atlas.crop((768, 512, 896, 640)))
        mesh.add("wood", Image.new("RGB", (4, 4), (123, 83, 51)))
        mesh.add("metal", Image.new("RGB", (4, 4), (57, 64, 61)))
        mesh.add("glass", Image.new("RGB", (4, 4), (252, 227, 159)))
        architecture.materials(mesh)
        tiled = (
            18 < self.site["lat"] < 24
            and -85 < self.site["lon"] < -73
            or 36 < self.site["lat"] < 47
            and 6 < self.site["lon"] < 19
        )
        lat, lon = self.site["lat"], self.site["lon"]
        region = fronts.regional(lat, lon)
        tradition = fronts.worship(lat, lon)
        # Give foreground buildings first use of the detail budget. Reserve enough
        # for two wall quads per edge and a flat roof on every other footprint.
        ordered = sorted(self.houses, key=lambda h: min(math.dist(self._eye, p) for p in h.ring))
        reserve = sum(11 * (len(h.ring) - 1) - 6 for h in ordered)
        compact = False
        for house in ordered:
            reserve -= 11 * (len(house.ring) - 1) - 6
            if not compact:
                before = {k: (len(s.positions), len(s.indices)) for k, s in mesh.surfaces.items()}
                architecture.house(mesh, house, tiled, region, tradition)
                used = sum(len(s.positions) for s in mesh.surfaces.values())
                if used + reserve <= MAX_BUILDING_VERTICES:
                    continue
                # Rewind just this facade. Keep the building at its real location
                # and height, dropping relief and roof ornaments on distant blocks.
                for key, surface in mesh.surfaces.items():
                    vertices, indices = before.get(key, (0, 0))
                    del surface.positions[vertices:]
                    del surface.uv[vertices:]
                    del surface.indices[indices:]
                compact = True
            ring = mesh.house(house.ring, house.height, f"front{house.seed % 8}", house.base)
            for triangle in triangles(ring[:-1]):
                mesh.surfaces["slate"].face(
                    [(e, house.height, -n) for e, n in triangle],
                    [(e / 2, n / 2) for e, n in triangle],
                )
            if sum(len(s.positions) for s in mesh.surfaces.values()) > MAX_BUILDING_VERTICES:
                raise PlaceRefusal("too_dense")
        for point, radius in self.fountains:
            architecture.fountain(mesh, point, radius)
        for kind, (e, n) in self.things:
            if kind == Tag.BENCH:
                for i in range(4):
                    mesh.box("wood", e, n - 0.18 + i * 0.12, 0.435, 0.86, 0.05, 0.047)
                for i in range(3):
                    mesh.box("wood", e, n + 0.21 + i * 0.015, 0.56 + i * 0.12, 0.86, 0.025, 0.095)
                for offset in (-0.65, 0.65):
                    mesh.box("metal", e + offset, n, 0.39, 0.04, 0.23, 0.045)
                    mesh.box("metal", e + offset, n + 0.26, 0.35, 0.028, 0.026, 0.54)
                    for leg in (-0.18, 0.18):
                        mesh.box("metal", e + offset, n + leg, 0, 0.03, 0.035, 0.42)
            else:
                mesh.box("metal", e, n, 0, 0.07, 0.07, 4.1)
                mesh.box("glass", e, n, 4.1, 0.2, 0.2, 0.45)
                mesh.box("metal", e, n, 4.55, 0.26, 0.26, 0.08)
        return mesh

    def pixels(self, path: list[Point], size: int) -> list[Point]:
        scale = size / (2 * self.radius)
        return [(size / 2 + e * scale, size / 2 - n * scale) for e, n in path]

    def lighting(self, files: dict[str, bytes]) -> list[dict[str, object]]:
        """Bake contact occlusion and project walls onto three directional ground masks."""
        size = 1024
        scale = size / (2 * self.radius)
        contact = Image.new("L", (size, size), 255)
        ink = ImageDraw.Draw(contact)
        shapes = [(self.pixels(h.ring, size), h.height) for h in self.houses]
        for house, (ring, _) in zip(self.houses, shapes, strict=True):
            if not house.base:
                ink.polygon(ring, 12)
        for x, y in self.pixels(
            [p for _, p in self.things] + [(t["e"], t["n"]) for t in self.trees], size
        ):
            ink.ellipse((x - scale, y - scale, x + scale, y + scale), 42)
        soft = contact.filter(ImageFilter.GaussianBlur(1.6 * scale))
        wide = contact.filter(ImageFilter.GaussianBlur(8 * scale))
        ao = ImageChops.multiply(soft, wide)
        frames: list[dict[str, object]] = []
        for az, el in SUN:
            shadow = Image.new("L", contact.size, 255)
            draw = ImageDraw.Draw(shadow)
            for kind, (e, n) in self.things:
                x = size / 2 + e * scale
                y = size / 2 - n * scale
                w = (0.85 if kind == Tag.BENCH else 0.18) * scale
                shift = (0.75 if kind == Tag.BENCH else 4.3) * scale / math.tan(math.radians(el))
                offset = -shift * math.sin(math.radians(az))
                delta = shift * math.cos(math.radians(az))
                draw.polygon(
                    [
                        (x - w, y),
                        (x + w, y),
                        (x + w + offset, y + delta),
                        (x - w + offset, y + delta),
                    ],
                    18,
                )
            for tree in self.trees:
                x = size / 2 + tree["e"] * scale
                y = size / 2 - tree["n"] * scale
                crown = tree["height"] * scale
                shift = 0.7 * crown / math.tan(math.radians(el))
                x -= shift * math.sin(math.radians(az))
                y += shift * math.cos(math.radians(az))
                w = crown * 0.32
                draw.ellipse((x - w, y - w, x + w, y + w), 54)
            for house, (ring, h) in zip(self.houses, shapes, strict=True):
                reach = h * scale / math.tan(math.radians(el))
                dx = -reach * math.sin(math.radians(az))
                dy = reach * math.cos(math.radians(az))
                if house.base:
                    draw.polygon([(x + dx, y + dy) for x, y in ring], 26)
                    continue
                for a, b in zip(ring, ring[1:], strict=False):
                    draw.polygon([a, b, (b[0] + dx, b[1] + dy), (a[0] + dx, a[1] + dy)], 0)
            key = f"sun{az}-el{el}"
            mask = f"light/{key}.webp"
            light = f"light/{key}.rgbm.webp"
            files[mask] = webp(shadow.filter(ImageFilter.GaussianBlur(1)), exact=True)
            # Sky and a diffuse bounce only. The renderer adds the direct sun once.
            brightness = 0.079 + 0.035 * math.sin(math.radians(el))
            value = ao.point([round((0.3 + 0.7 * i / 255) * brightness * 1020) for i in range(256)])
            files[light] = webp(value, exact=True)
            frames.append(
                dict(
                    id=key,
                    sun_azimuth_deg=az,
                    sun_elevation_deg=el,
                    lightmap=light,
                    shadow_mask=mask,
                    rgbm_range=0.25,
                    sky_horizontal_over_sun_normal=0.079,
                )
            )
        return frames


def render(
    square: Square, source: dict[str, Any], digest: str, operator: tuple[str, str],
    progress: Callable[[BuildPhase], None] | None = None,
) -> dict[str, bytes]:
    """Produce the same closed file inventory and checksums as the downloadable twin."""
    site = square.site
    east, north = square.viewpoint()
    reach = square.radius - max(abs(east), abs(north))
    site["haze"] = dict(near=round(reach, 2), far=round(paving.HORIZON * reach, 2))
    files: dict[str, bytes] = {}
    with (
        resources(__package__).joinpath("town.webp").open("rb") as stream,
        Image.open(stream) as atlas,
    ):
        if progress:
            progress(BuildPhase.GROUND)
        chunks = [paving.ground(square).encode(GROUND, files, square.radius)]
        if progress:
            progress(BuildPhase.BUILDINGS)
        chunks.append(square.buildings(atlas).encode("facade", files))
    if progress:
        progress(BuildPhase.LIGHTING)
    files["trees.json"] = _json(dict(trees=square.trees))
    files["things.json"] = _json(dict(
        embedded="mesh/facade.glb", count=len(square.things),
        places={Tag.BIKE_PARKING: square.parking},
    ))
    service = "Postpass" if operator[1] == GEOFABRIK else "Overpass"
    files["ATTRIBUTION.md"] = (
        f"## OpenStreetMap\n\n{CREDIT}. {COPYRIGHT}\n\n"
        f"{CREDIT}. Map database under {LICENSE} via {operator[0]} {service}. "
        "Illustrative elevations. Untagged heights are estimates.\n"
    ).encode()
    files["SOURCES.json"] = _json(
        dict(
            source=COPYRIGHT,
            credit=CREDIT,
            license=LICENSE,
            operator=operator[0],
            endpoint=operator[1],
            sha256=digest,
            snapshot=source["osm3s"]["timestamp_osm_base"],
            buildings=len(square.houses),
            heights=square.heights,
            ways=len(square.ways),
            estimates=(
                "3.25 m per storey or 2 to 4 storeys. Untagged open roofs default "
                "to 7 m. Churches without metric height rise to at least 13 m. "
                "Illustrative landmark silhouettes, portals, spires and roof profiles. "
                "Untagged materials, domes, minarets and bell towers are guesses. "
                "Flat terrain and approximate regional elevations."
                + (" Sparse building coverage." if square.sparse else "")
            ),
            materials="QuoteMem waterfront town and Poly Haven Brick Gravel (CC0) https://polyhaven.com/a/brick_gravel",
            fountains=len(square.fountains),
            landmarks=sum(bool(h.feature) for h in square.houses),
        )
    )
    r = square.radius
    box = [-r, r, -r, r]
    frames = square.lighting(files)
    inventory = [
        dict(path=k, bytes=len(v), sha256=hashlib.sha256(v).hexdigest())
        for k, v in sorted(files.items())
    ]
    files["pack.json"] = _json(
        dict(
            name=site["name"],
            site=site,
            version=VERSION,
            pack_format=2,
            frame=dict(lon0=site["lon"], lat0=site["lat"], web_anchor=dict(e=east, n=north, y=0)),
            rings=dict(hero=box),
            chunks=chunks,
            keyframes=frames,
            trees=dict(file="trees.json", box=box, count=len(square.trees)),
            things=dict(doc="things.json"),
            sources="SOURCES.json",
            attribution="ATTRIBUTION.md",
            files=inventory,
            total_bytes=sum(map(len, files.values())),
        )
    )
    return files
