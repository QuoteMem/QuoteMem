"""Read the Geofabrik Postpass map as the OSM elements used by Parallel City."""

from __future__ import annotations

from collections import deque
from datetime import datetime
from typing import Any, cast

from .archive import PlaceRefusal

FEATURE = "Feature"
POLYGON = "Polygon"
WAY = "W"


def query(box: str) -> str:
    """The only variable SQL is the outward-rounded envelope, in longitude-first order."""
    south, west, north, east = map(float, box.split(","))
    # The original outer way IDs seed the estimates for buildings without heights.
    return f"""SELECT osm_type, osm_id, tags, geom,
    CASE WHEN osm_type = 'R' THEN
        (SELECT members FROM planet_osm_rels WHERE id = osm_id) END AS members
FROM postpass_pointlinepolygon
WHERE geom && ST_MakeEnvelope({west:.3f},{south:.3f},{east:.3f},{north:.3f},4326)
AND (
    (osm_type IN ('W','R') AND tags ? 'building')
    OR tags->>'amenity' = 'place_of_worship'
    OR (osm_type IN ('N','W') AND (
        tags->>'amenity' IN ('fountain','bicycle_parking') OR tags ? 'tower:type'
        OR tags->>'man_made' IN ('tower','obelisk','city_gate','paifang')
        OR tags->>'historic' IN ('monument','memorial','city_gate','paifang')))
    OR (osm_type = 'W' AND (
        tags ?| ARRAY['building:part','highway','surface','waterway']
        OR tags->>'landuse' = 'grass' OR tags->>'leisure' = 'park'
        OR tags->>'natural' = 'water'))
    OR (osm_type = 'N' AND (
        tags->>'natural' = 'tree' OR tags->>'amenity' = 'bench'
        OR tags->>'highway' = 'street_lamp'))
)"""


def _array(value: Any) -> list[Any]:
    if type(value) is not list or not value:
        raise ValueError
    return cast(list[Any], value)


def _point(pair: Any) -> dict[str, float]:
    lon, lat = _array(pair)
    if not (type(lon) in (int, float) and type(lat) in (int, float)
            and -180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError
    return dict(lon=lon, lat=lat)


def _path(coords: Any, *, ring: bool = False) -> list[dict[str, float]]:
    points = [_point(point) for point in _array(coords)]
    if len(points) < 2 or (ring and (len(points) < 4 or points[0] != points[-1])):
        raise ValueError
    return points


def _id(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError
    return value


def convert(data: dict[str, Any]) -> dict[str, Any]:
    """Keep OSM identities, node positions, open paths and every outer and inner ring."""
    try:
        stamp = data["postpass_properties"]["timestamp"]
        if datetime.fromisoformat(stamp).tzinfo is None:
            raise ValueError
        features = data["features"]
        if data["type"] != "FeatureCollection" or type(features) is not list:
            raise ValueError
        elements: list[dict[str, Any]] = []
        for feature in cast(list[dict[str, Any]], features):
            props, geom = feature["properties"], feature["geometry"]
            kind, tags = props["osm_type"], props["tags"]
            if feature["type"] != FEATURE or type(tags) is not dict or not all(
                type(v) is str for v in cast(dict[str, Any], tags).values()
            ):
                raise ValueError
            ident = _id(props["osm_id"])
            item = dict(id=ident, tags=cast(dict[str, str], tags))
            coords = geom["coordinates"]
            match kind, geom["type"]:
                case "N", "Point":
                    elements.append(dict(item, type="node", **_point(coords)))
                case "W", "LineString" | "MultiLineString":
                    lines = [coords] if geom["type"] == "LineString" else _array(coords)
                    for line in lines:
                        elements.append(dict(item, type="way", geometry=_path(line)))
                case "W" | "R", "Polygon" | "MultiPolygon":
                    polygons = [coords] if geom["type"] == POLYGON else _array(coords)
                    refs: dict[str, deque[int]] = {"outer": deque(), "inner": deque()}
                    for member in cast(list[dict[str, Any]], props.get("members") or []):
                        # Entrances, labels and relations say nothing about the rings.
                        if member["type"] == WAY and member["role"] in (*refs, ""):
                            refs[member["role"] or "outer"].append(_id(member["ref"]))
                    members: list[dict[str, Any]] = []
                    for polygon in polygons:
                        for index, ring in enumerate(_array(polygon)):
                            role = "inner" if index else "outer"
                            ref = refs[role].popleft() if refs[role] else ident
                            members.append(dict(type="way", ref=ref, role=role,
                                                geometry=_path(ring, ring=True)))
                    if kind == WAY and len(members) == 1:
                        elements.append(dict(item, type="way", geometry=members[0]["geometry"]))
                    else:
                        elements.append(dict(item, type="relation", members=members))
                case _:
                    continue  # a site or route has no outline to draw
        # Overpass returns nodes, then ways, then relations, each in ID order.
        order = {"node": 0, "way": 1, "relation": 2}
        elements.sort(key=lambda e: (order[e["type"]], e["id"]))
        return dict(osm3s=dict(timestamp_osm_base=stamp), elements=elements)
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        raise PlaceRefusal("invalid_map") from None
