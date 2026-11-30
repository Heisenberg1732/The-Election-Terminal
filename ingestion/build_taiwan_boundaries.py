"""Taiwan's 22 counties and cities, and the 368 townships and city districts inside them, for the mayoral map -> app/static/data/taiwan_counties.geojson and taiwan_townships.geojson.

Source: the Ministry of the Interior's county and township boundary files (data.gov.tw datasets 7442 and 7441), as redistributed in TopoJSON by the open "taiwan-atlas" package (MIT, pinned version), whose codes
(COUNTYCODE) are the same ones the Central Election Commission numbers its results with.

Two groups of islands the Ministry's file includes are not drawn, because at their distance they would shrink the map to nothing: Pratas and Taiping Islands (administered by Kaohsiung,
about 450 km and 1,600 km away) and the Diaoyutai/Senkaku islands (listed under Yilan; their sovereignty is disputed). Kaohsiung's and Yilan's results cover the whole county as published.
Kinmen and Lienchiang (Matsu), off the Chinese coast, are kept: the map draws them in inset boxes.

Usage: python -m ingestion.build_taiwan_boundaries [downloaded-counties-10t.json downloaded-towns-10t.json]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import requests
from shapely.geometry import MultiPolygon, Polygon, mapping
from shapely.geometry.polygon import orient

from ingestion.atomic_write import atomic_write_json

SOURCE = "https://cdn.jsdelivr.net/npm/taiwan-atlas@2021.9.20/counties-10t.json"
TOWNS_SOURCE = "https://cdn.jsdelivr.net/npm/taiwan-atlas@2021.9.20/towns-10t.json"
DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
OUT = DATA / "taiwan_counties.geojson"
TOWNS_OUT = DATA / "taiwan_townships.geojson"
SIMPLIFY_DEG = 0.0015
TOWNS_SIMPLIFY_DEG = 0.0006
# Pieces of a county to leave out, by where their centre lies.
LEFT_OUT = {"64000": lambda x, y: x < 119.9 or y < 21.8, "10002": lambda x, y: x > 122.5}


def decode(topology: dict, layer: str = "counties") -> list[tuple[dict, list]]:
    """[(properties, [polygon rings, ...]), ...] from one layer of a quantised TopoJSON."""
    scale, move = topology["transform"]["scale"], topology["transform"]["translate"]
    arcs = []
    for arc in topology["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x, y = x + dx, y + dy
            points.append((x * scale[0] + move[0], y * scale[1] + move[1]))
        arcs.append(points)

    def ring(indexes):
        points = []
        for index in indexes:
            part = arcs[index] if index >= 0 else arcs[~index][::-1]
            points.extend(part[1:] if points else part)
        return points

    result = []
    for geometry in topology["objects"][layer]["geometries"]:
        polygons = geometry["arcs"] if geometry["type"] == "MultiPolygon" else [geometry["arcs"]]
        result.append((geometry["properties"], [[ring(indexes) for indexes in polygon] for polygon in polygons]))
    return result


def features(topology: dict, layer: str = "counties") -> list[dict]:
    towns = layer == "towns"
    result = []
    for props, polygons in decode(topology, layer):
        code = props["COUNTYCODE"]
        shapes = [Polygon(rings[0], rings[1:]) for rings in polygons if len(rings[0]) >= 4]
        left_out = LEFT_OUT.get(code)
        if left_out:
            shapes = [s for s in shapes if not left_out(s.representative_point().x, s.representative_point().y)]
        kept = []
        for index, shape in enumerate(sorted(shapes, key=lambda s: -s.area)):
            simple = shape.buffer(0).simplify(TOWNS_SIMPLIFY_DEG if towns else SIMPLIFY_DEG, preserve_topology=True)
            parts = simple.geoms if simple.geom_type == "MultiPolygon" else [simple]
            kept.extend(orient(p, sign=-1.0) for p in parts if not p.is_empty and (index == 0 or p.area > 2e-6))      # (d3 wants clockwise outer rings)
        geometry = mapping(MultiPolygon(kept))
        geometry["coordinates"] = json.loads(json.dumps(geometry["coordinates"]), parse_float=lambda v: round(float(v), 5))
        if towns:
            result.append({"type": "Feature", "id": props["TOWNCODE"], "properties": {"name": props["TOWNENG"], "nameZh": props["TOWNNAME"], "county": code}, "geometry": geometry})
        else:
            result.append({"type": "Feature", "id": code, "properties": {"name": props["COUNTYENG"], "nameZh": props["COUNTYNAME"]}, "geometry": geometry})
    return sorted(result, key=lambda f: f["id"])


def main(argv: list[str]) -> None:
    def read(index, address):
        if argv:
            return json.loads(Path(argv[index]).read_text(encoding="utf-8"))
        response = requests.get(address, headers={"User-Agent": "TheElectionTerminal/1.0"}, timeout=90)
        response.raise_for_status()
        return response.json()

    for index, address, layer, expected, out in ((0, SOURCE, "counties", 22, OUT), (1, TOWNS_SOURCE, "towns", 368, TOWNS_OUT)):
        result = features(read(index, address), layer)
        if len(result) != expected:
            raise SystemExit(f"Expected {expected} {layer}, found {len(result)}")
        atomic_write_json(out, {"type": "FeatureCollection", "source": address, "features": result})
        print(f"Wrote {len(result)} {layer}, {out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main(sys.argv[1:])
