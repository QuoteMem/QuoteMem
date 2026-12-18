"""Tiled pitched roofs, overhanging cornices and parapets on mapped building rings."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum

from .mesh import Mesh, Point, triangles


class Shape(StrEnum):
    FLAT = "flat"
    GABLE = "gabled"
    HIP = "hipped"
    PYRAMID = "pyramidal"
    SHED = "skillion"
    MANSARD = "mansard"


class Crown(StrEnum):
    DOME = "dome"
    ONION = "onion"
    CONE = "cone"
    CONICAL = "conical"
    SPIRE = "spire"


@dataclass(frozen=True)
class Plane:
    x: float
    y: float
    offset: float

    def at(self, p: Point) -> float:
        return self.x * p[0] + self.y * p[1] + self.offset


def _planes(ring: list[Point], shape: str, rise: float) -> list[Plane]:
    if not rise:
        return [Plane(0, 0, 0)]
    a, b = max(zip(ring, ring[1:], strict=False), key=lambda edge: math.dist(*edge))
    width = max(math.dist(a, b), 0.01)
    x, y = (b[0] - a[0]) / width, (b[1] - a[1]) / width
    axes: list[tuple[float, float, float, float]] = []
    for u, v in ((x, y), (-y, x)):
        dots = [u * e + v * n for e, n in ring]
        axes.append((max(0.01, max(dots) - min(dots)), u, v, min(dots)))
    planes: list[Plane] = []
    for i, (span, u, v, low) in enumerate(sorted(axes)):
        if i and shape in (Shape.GABLE, Shape.SHED):
            break
        run = span if shape == Shape.SHED else span / 2
        if i and shape in (Shape.HIP, Shape.MANSARD):
            run = min(run, min(axes)[0] / 2)
        k = rise / run
        planes.append(Plane(u * k, v * k, -low * k))
        if shape != Shape.SHED:
            planes.append(Plane(-u * k, -v * k, (low + span) * k))
    if shape == Shape.MANSARD:
        # A steep skirt meets a shallow upper pitch at a third of the run.
        planes = [
            Plane(p.x * k, p.y * k, p.offset * k + rise * intercept)
            for p in planes
            for k, intercept in ((2.0, 0.0), (0.5, 0.5))
        ]
    return planes


def _clip(poly: list[Point], panel: Plane, other: Plane) -> list[Point]:
    """Intersect each roof facet with the visible side of the ridge."""
    out: list[Point] = []
    for a, b in zip(poly, poly[1:] + poly[:1], strict=True):
        da = panel.at(a) - other.at(a)
        db = panel.at(b) - other.at(b)
        if da <= 0:
            out.append(a)
        if da * db < 0:
            t = da / (da - db)
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    return out


def cap(
    mesh: Mesh,
    ring: list[Point],
    height: float,
    rise: float,
    shape: str,
    material: str,
    *,
    parapet: bool = False,
    deep_eaves: bool = False,
) -> None:
    """Cut the roof triangles on the ridges, then close every gable and project a fascia."""
    planes = _planes(ring, shape, rise)
    deck = height - min(0.42, height * 0.15) if parapet else height
    for triangle in triangles(ring[:-1]):
        for panel in planes:
            poly = list(triangle)
            for other in planes:
                if panel != other:
                    poly = _clip(poly, panel, other)
            for k in range(2, len(poly)):
                points = (poly[0], poly[k - 1], poly[k])
                mesh.surfaces[material].face(
                    [(e, deck + panel.at((e, n)), -n) for e, n in points],
                    [(e / 2, n / 2) for e, n in points],
                )
    trim = mesh.surfaces["charcoal" if deep_eaves else "cornice"]
    uv = [(0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)]
    for a, b in zip(ring, ring[1:], strict=False):
        width = math.dist(a, b)
        if width < 0.01:
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        overhang = min(0.48 if deep_eaves else 0.24, 0.2 * width) if rise else 0.11
        u, v = dy / width * overhang, -dx / width * overhang
        if parapet:
            mesh.surfaces["coping"].face(
                [
                    (b[0], deck, -b[1]),
                    (a[0], deck, -a[1]),
                    (a[0], height, -a[1]),
                    (b[0], height, -b[1]),
                ],
                uv,
            )
            trim.face(
                [
                    (a[0], height, -a[1]),
                    (b[0], height, -b[1]),
                    (b[0] - u, height, -b[1] + v),
                    (a[0] - u, height, -a[1] + v),
                ],
                uv,
            )
        # Split each gable where the minimum of the roof planes changes.
        cuts = {0.0, 1.0}
        for i, plane in enumerate(planes):
            for other in planes[:i]:
                left = plane.at(a) - other.at(a)
                right = plane.at(b) - other.at(b)
                if left * right < 0:
                    cuts.add(left / (left - right))
        path = [(a[0] + dx * t, a[1] + dy * t) for t in sorted(cuts)]
        for p, q in zip(path, path[1:], strict=False):
            x, n = p
            z, m = q
            hp = height + min(f.at(p) for f in planes)
            hq = height + min(f.at(q) for f in planes)
            if max(hp, hq) > height + 0.01:
                mesh.surfaces["stucco"].face(
                    [(x, height, -n), (z, height, -m), (z, hq, -m), (x, hp, -n)], uv
                )
            trim.face(
                [
                    (x + u, hp - 0.17, -n - v),
                    (z + u, hq - 0.17, -m - v),
                    (z + u, hq, -m - v),
                    (x + u, hp, -n - v),
                ],
                uv,
            )
            trim.face(
                [
                    (x, hp - 0.17, -n),
                    (z, hq - 0.17, -m),
                    (z + u, hq - 0.17, -m - v),
                    (x + u, hp - 0.17, -n - v),
                ],
                uv,
            )
            trim.face([(x + u, hp, -n - v), (z + u, hq, -m - v), (z, hq, -m), (x, hp, -n)], uv)


def swept_eaves(mesh: Mesh, a: Point, b: Point, height: float, reach: float) -> None:
    """Run a concave tile skirt along one wall, turning its corners towards the ridge."""
    width = math.dist(a, b)
    if width < 1:
        return
    x, y = (b[0] - a[0]) / width, (b[1] - a[1]) / width
    span = min(width * 0.33, reach * 2.5)
    last: list[tuple[float, float, float]] = []
    for along, lift in (
        (0, 1.0),
        (span * 0.4, 0.34),
        (span, 0.0),
        (width - span, 0.0),
        (width - span * 0.4, 0.34),
        (width, 1.0),
    ):
        path: list[tuple[float, float, float]] = []
        for over, up in ((0.0, 0.10), (0.44, -0.15), (1.0, -0.25), (1.0, -0.42), (0.0, -0.53)):
            dist = along + (1 if along > width * 0.5 else -1) * over * lift * reach * 0.7
            e, n = a[0] + x * dist + y * over * reach, a[1] + y * dist - x * over * reach
            path.append((e, height + reach * (up + lift * over * 0.75), -n))
        if last:
            tile = "grey-tile"
            for i, tag in enumerate((tile, tile, "charcoal", "beam")):
                mesh.surfaces[tag].face(
                    [last[i + 1], path[i + 1], path[i], last[i]],
                    [(0.0, 1.0), (width / 3, 1.0), (width / 3, 0.0), (0.0, 0.0)],
                )
        last = path
