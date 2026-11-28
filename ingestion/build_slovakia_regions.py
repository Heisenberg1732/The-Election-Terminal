"""Builds app/static/data/slovakia_regions.geojson: Slovakia's 8 regions (kraje), simplified for the web.

Slovakia elects all 150 National Council seats in ONE nationwide constituency, so there is no electoral district to draw; the 8 regions are a
geographic layer (each id is the region's ISO 3166-2 code, e.g. SK-BL). Boundaries: OpenStreetMap's admin_level 4 relations for Slovakia
(via Overpass; ODbL), cached under data/sk_osm/. The build aborts unless exactly 8 valid regions are found.

Usage: python -m ingestion.build_slovakia_regions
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
OUT = ROOT / "app" / "static" / "data" / "slovakia_regions.geojson"
CACHE = ROOT / "data" / "sk_osm" / "regions.json"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
QUERY = '[out:json][timeout:600];area["ISO3166-1"="SK"]["admin_level"="2"]->.sk;rel(area.sk)["boundary"="administrative"]["admin_level"="4"];out geom;'
SIMPLIFY = 0.002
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
    regions = []
    for rel in elements():
        poly = relation_polygon(rel)
        tags = rel.get("tags", {})
        if poly is not None and tags.get("ISO3166-2", "").startswith("SK-"):
            name = (tags.get("name:en") or tags.get("name", "")).replace("Region of ", "").replace(" Region", "").strip()
            regions.append((tags["ISO3166-2"], name, poly))
    if len(regions) != 8:
        raise RuntimeError(f"expected 8 regions, found {len(regions)}")
    regions.sort()
    simplified = shapely.coverage_simplify([p for _c, _n, p in regions], SIMPLIFY)
    features = []
    for (code, name, _), geom in zip(regions, simplified):
        geom = clockwise(shapely.set_precision(geom, GRID))
        assert geom.is_valid
        features.append({"type": "Feature", "id": code, "properties": {"id": code, "name": f"{name} Region"}, "geometry": mapping(geom)})
    atomic_write_json(OUT, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} regions, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
