"""Builds app/static/data/switzerland_municipalities/<canton code>.geojson: the municipalities (Gemeinden / communes / comuni) of each canton, one
small file per canton so opening a canton fetches only its own shapes.

Municipalities are the level at which the Federal Statistical Office reports National Council results, so they are what a canton's results
break down into (some cantons also have districts, but not all do). Boundaries: OpenStreetMap's admin_level 8 relations inside each canton (via
Overpass; ODbL), cached under data/ch_osm/municipalities/. Each feature's id is its BFS number when OSM carries it, else the OSM relation id.

The build checks, per canton, that the municipalities together cover the canton shape in switzerland_cantons.geojson (within 10% by area, lakes
aside) and aborts the canton otherwise, leaving its previous file in place. Run ingestion/build_switzerland_cantons.py first.

Usage: python -m ingestion.build_switzerland_municipalities [CH-ZH ...]      (no arguments: all 26 cantons)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests
import shapely
from shapely.geometry import mapping, shape

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
OUT_DIR = DATA / "switzerland_municipalities"
CACHE_DIR = ROOT / "data" / "ch_osm" / "municipalities"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
SIMPLIFY = 0.0006
GRID = 1e-5
MIN_COVERAGE = 0.80   # lakes (Constance for Thurgau, Lucerne/Sarnen for Obwalden) are in the canton shape but in no municipality


def query(code: str) -> str:
    return f'[out:json][timeout:600];rel["ISO3166-2"="{code}"]->.c;.c map_to_area->.a;rel(area.a)["boundary"="administrative"]["admin_level"="8"];out geom;'


def elements(code: str) -> list[dict]:
    path = CACHE_DIR / f"{code}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))["elements"]
    for attempt in range(12):
        resp = requests.post("https://overpass-api.de/api/interpreter", data={"data": query(code)}, headers=HEADERS, timeout=900)
        if resp.status_code == 200 and resp.text.startswith("{") and resp.json().get("elements"):
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(resp.text, encoding="utf-8")
            return resp.json()["elements"]
        time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"Overpass gave no municipalities for {code}")


def build_canton(code: str, canton_shape) -> int:
    items = []
    for rel in elements(code):
        poly = relation_polygon(rel)
        if poly is None or poly.is_empty:
            continue
        tags = rel.get("tags", {})
        poly = poly.intersection(canton_shape.buffer(0.002))     # a border municipality's lake / neighbour overlap never spills out of the canton
        if poly.is_empty:
            continue
        items.append((str(tags.get("swisstopo:BFS_NUMMER") or rel["id"]), tags.get("name", ""), poly))
    if not items:
        raise RuntimeError(f"{code}: no municipality shapes")
    covered = shapely.union_all([p for *_x, p in items]).intersection(canton_shape).area / canton_shape.area
    if covered < MIN_COVERAGE:
        raise RuntimeError(f"{code}: municipalities cover only {covered:.1%} of the canton")
    items.sort()
    simplified = shapely.coverage_simplify([p for *_x, p in items], SIMPLIFY)
    features = []
    for (ident, name, _), geom in zip(items, simplified):
        geom = clockwise(shapely.set_precision(geom, GRID))
        if geom.is_empty or not geom.is_valid:
            continue
        features.append({"type": "Feature", "id": ident, "properties": {"id": ident, "name": name, "canton": code}, "geometry": mapping(geom)})
    atomic_write_json(OUT_DIR / f"{code}.geojson", {"type": "FeatureCollection", "features": features})
    return len(features)


def main(codes: list[str]) -> None:
    cantons = {f["id"]: shape(f["geometry"]) for f in json.loads((DATA / "switzerland_cantons.geojson").read_text(encoding="utf-8"))["features"]}
    failed = []
    for code in codes or sorted(cantons):
        try:
            print(code, build_canton(code, cantons[code]), "municipalities", flush=True)
        except Exception as exc:                 # one canton failing leaves its previous file and does not stop the others
            failed.append(code)
            print(code, "FAILED:", exc, flush=True)
    if failed:
        raise SystemExit(f"failed: {failed}")
    total = sum(len(json.loads(p.read_text(encoding="utf-8"))["features"]) for p in OUT_DIR.glob("*.geojson"))
    print(f"Wrote {total} municipalities in {len(list(OUT_DIR.glob('*.geojson')))} cantons, {sum(p.stat().st_size for p in OUT_DIR.glob('*.geojson')) // 1024} KB")


if __name__ == "__main__":
    main(sys.argv[1:])
