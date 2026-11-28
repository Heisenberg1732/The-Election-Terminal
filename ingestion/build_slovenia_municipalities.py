"""Builds app/static/data/slovenia_municipalities.geojson: Slovenia's 212 municipalities (obcine), simplified for the web.

The President of Slovenia is elected nationwide (two rounds), and the State Election Commission reports the result by municipality, so the
municipalities are the map's units. Each feature's id is the municipality's ISO 3166-2 code (e.g. SI-061 Ljubljana). Boundaries:
OpenStreetMap's admin_level 8 relations for Slovenia (via Overpass; ODbL), cached under data/si_osm/. The build aborts unless exactly 212
valid municipalities are found.

Usage: python -m ingestion.build_slovenia_municipalities
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import requests
import shapely
from shapely.geometry import mapping

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "slovenia_municipalities.geojson"
CACHE = ROOT / "data" / "si_osm" / "municipalities.json"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
QUERY = '[out:json][timeout:600];area["ISO3166-1"="SI"]["admin_level"="2"]->.si;rel(area.si)["boundary"="administrative"]["admin_level"="8"];out geom;'
SIMPLIFY = 0.0012
GRID = 1e-4


def elements() -> list[dict]:
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))["elements"]
    for attempt in range(12):
        resp = requests.post("https://overpass-api.de/api/interpreter", data={"data": QUERY}, headers=HEADERS, timeout=900)
        if resp.status_code == 200 and resp.text.startswith("{"):
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(resp.text, encoding="utf-8")
            return resp.json()["elements"]
        time.sleep(15 * (attempt + 1))
    raise RuntimeError("Overpass did not answer; keeping the existing geometry file")


def main() -> None:
    items = []
    for rel in elements():
        tags = rel.get("tags", {})
        poly = relation_polygon(rel)
        if poly is not None and tags.get("ISO3166-2", "").startswith("SI-"):
            items.append((tags["ISO3166-2"], tags.get("name", ""), poly))
    if len(items) != 212:
        raise RuntimeError(f"expected 212 municipalities, found {len(items)}")
    items.sort()
    simplified = shapely.coverage_simplify([p for *_x, p in items], SIMPLIFY)
    features = []
    for (code, name, _), geom in zip(items, simplified):
        geom = clockwise(shapely.set_precision(geom, GRID))
        assert geom.is_valid
        features.append({"type": "Feature", "id": code, "properties": {"id": code, "name": name}, "geometry": mapping(geom)})
    atomic_write_json(OUT, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} municipalities, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
