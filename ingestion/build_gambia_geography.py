"""Builds The Gambia's map shapes: app/static/data/gambia_constituencies.geojson (the 53 constituencies) and gambia_areas.geojson (the seven
administrative areas, each the union of its constituencies).

Sources:
  * Constituencies: "2026 Gambian Election Results by Constituency.svg" by Wikimedia Commons user Hlticgh, CC BY 4.0 -- one path per constituency,
    keyed with the same ids the live results feed uses. It is drawn in an equirectangular projection, so a straight scale-and-shift places it exactly.
  * Position and scale: the national outline in OCHA's Common Operational Dataset for The Gambia (HDX, CC BY-IGO, from the National Disaster
    Management Agency). The 41 constituencies that are also districts there overlap those districts almost entirely, which is the check run below.
The official ward shapes could not be used for the three constituencies south of Banjul: they predate the 2015 delimitation.

Usage:
  python -m ingestion.build_gambia_geography
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

import requests
from shapely import affinity
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from ingestion import gambia_candidates as roster
from ingestion.atomic_write import atomic_write_json
from ingestion.build_gambia_baseline_2021 import AREA_OF

STATIC = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
SVG_URL = "https://commons.wikimedia.org/wiki/Special:FilePath/2026%20Gambian%20Election%20Results%20by%20Constituency.svg"
BOUNDARIES_URL = ("https://data.humdata.org/dataset/9f2ce756-2e50-4042-a952-32160977d223/resource/7dec73e0-1c4f-403c-953e-cdad41c01b0e/"
                  "download/gmb_admin_boundaries.geojson.zip")
HEADERS = {"User-Agent": "election-map-builder/1.0"}
PATH_RE = re.compile(r'<path d="([^"]+)"[^>]*?data-key="([a-z-]+)"')
TOKEN = re.compile(r"[A-Za-z]|-?(?:\d*\.\d+|\d+\.?)(?:e-?\d+)?")


def rings(d: str) -> list[list[tuple[float, float]]]:
    """The closed rings of an SVG path made of move, line, horizontal, vertical and close commands (all this file uses; anything else is refused)."""
    tokens, i, command = TOKEN.findall(d), 0, None
    x = y = start_x = start_y = 0.0
    out: list[list[tuple[float, float]]] = []
    ring: list[tuple[float, float]] = []

    def number() -> float:
        nonlocal i
        value = float(tokens[i])
        i += 1
        return value

    while i < len(tokens):
        if tokens[i].isalpha():
            command = tokens[i]
            i += 1
        if command in ("Z", "z"):
            if ring:
                out.append(ring)
            ring, x, y, command = [], start_x, start_y, None
            continue
        if command in ("M", "m"):
            dx, dy = number(), number()
            if ring:
                out.append(ring)
            x, y = (x + dx, y + dy) if command == "m" else (dx, dy)
            start_x, start_y, ring = x, y, [(x, y)]
            command = "l" if command == "m" else "L"
            continue
        if not ring:
            ring = [(x, y)]
        if command == "l":
            x += number()
            y += number()
        elif command == "L":
            x, y = number(), number()
        elif command == "h":
            x += number()
        elif command == "H":
            x = number()
        elif command == "v":
            y += number()
        elif command == "V":
            y = number()
        else:
            raise ValueError(f"unsupported path command {command!r}")
        ring.append((x, y))
    if ring:
        out.append(ring)
    return out


def path_geometry(d: str):
    geometry = None
    for ring in rings(d):
        if len(ring) < 3:
            continue
        polygon = Polygon(ring).buffer(0)
        geometry = polygon if geometry is None else geometry.symmetric_difference(polygon)      # even-odd: an inner ring is a hole
    return geometry


def place(shapes: dict, outline) -> dict:
    """The drawing's coordinates scaled and shifted so its overall box is the national outline's box (y runs down in SVG)."""
    sx0, sy0, sx1, sy1 = unary_union(list(shapes.values())).bounds
    gx0, gy0, gx1, gy1 = outline.bounds
    ax, ay = (gx1 - gx0) / (sx1 - sx0), (gy1 - gy0) / (sy1 - sy0)
    return {key: affinity.affine_transform(g, [ax, 0, 0, -ay, gx0 - ax * sx0, gy1 + ay * sy0]) for key, g in shapes.items()}


def for_web(geometry) -> dict:
    """GeoJSON with d3's winding (exterior rings clockwise) and coordinates to about a metre."""
    polygons = [geometry] if isinstance(geometry, Polygon) else [g for g in geometry.geoms if isinstance(g, Polygon)]
    wound = [orient(p, sign=-1.0) for p in polygons if p.area > 1e-8]
    out = mapping(wound[0] if len(wound) == 1 else MultiPolygon(wound))
    return json.loads(json.dumps(out), parse_float=lambda v: round(float(v), 5))


def build(svg_text: str, outline) -> tuple[dict, dict]:
    shapes = {key: path_geometry(d) for d, key in PATH_RE.findall(svg_text)}
    if set(shapes) != set(AREA_OF):
        raise ValueError(f"the drawing's constituencies do not match the Commission's: {sorted(set(shapes) ^ set(AREA_OF))}")
    placed = place(shapes, outline)
    names = {key: key.replace("-", " ").title() for key in placed}
    names.update({"bundungka-kunda": "Bundungka Kunda", "tallinding-kunjang": "Tallinding Kunjang"})
    constituencies = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": key, "properties": {"id": key, "name": names[key], "area": AREA_OF[key]}, "geometry": for_web(g)} for key, g in sorted(placed.items())]}
    areas = []
    for area, label in roster.AREAS.items():
        # the small buffer closes the hairline gaps between neighbouring drawn shapes
        merged = unary_union([g.buffer(0.0004, join_style=2) for key, g in placed.items() if AREA_OF[key] == area]).buffer(-0.0004, join_style=2).simplify(0.0001)
        areas.append({"type": "Feature", "id": area, "properties": {"id": area, "name": label}, "geometry": for_web(merged)})
    return constituencies, {"type": "FeatureCollection", "features": areas}


def main() -> None:
    svg = requests.get(SVG_URL, headers=HEADERS, timeout=60)
    svg.raise_for_status()
    archive = requests.get(BOUNDARIES_URL, headers=HEADERS, timeout=90)
    archive.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
        outline = shape(json.loads(bundle.read("gmb_admin0.geojson"))["features"][0]["geometry"])
    constituencies, areas = build(svg.content.decode("utf-8"), outline)
    covered = unary_union([shape(f["geometry"]).buffer(0) for f in constituencies["features"]])
    agreement = covered.intersection(outline).area / covered.union(outline).area
    if agreement < 0.95:
        raise ValueError(f"the placed constituencies match the national outline only {agreement:.1%}")
    atomic_write_json(STATIC / "gambia_constituencies.geojson", constituencies)
    atomic_write_json(STATIC / "gambia_areas.geojson", areas)
    print(f"Wrote {len(constituencies['features'])} constituencies and {len(areas['features'])} areas ({agreement:.1%} agreement with the national outline)")


if __name__ == "__main__":
    main()
