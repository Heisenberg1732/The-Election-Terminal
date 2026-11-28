"""Builds app/static/data/france_departments.geojson: France's 101 departments (96 metropolitan, incl. Corsica,
and the 5 overseas departments Guadeloupe, Martinique, French Guiana, La Reunion, Mayotte), simplified for
the web.

Source: gregoiredavid/france-geojson `departements-avec-outre-mer.geojson`, derived from IGN's Admin Express
(Licence Ouverte / Open Licence). Each feature's id is the official department code ("01" ... "95", "2A",
"2B", "971" ... "976"); overseas departments are flagged so the map can draw them as insets.
Geometry is wound for d3 (clockwise exteriors).

Usage: python -m ingestion.build_france_departments
"""
from __future__ import annotations

import json
from pathlib import Path

import requests
from shapely.geometry import mapping, shape
from shapely.geometry.polygon import orient

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "france_departments.geojson"
CACHE = ROOT / "data" / "fr_src" / "departements-avec-outre-mer.geojson"
URL = "https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/departements-avec-outre-mer.geojson"
OVERSEAS = {"971", "972", "973", "974", "976"}


def build(raw: dict) -> dict:
    features = []
    for f in raw["features"]:
        code, name = str(f["properties"]["code"]), f["properties"]["nom"]
        geom = shape(f["geometry"]).simplify(0.002 if code in OVERSEAS else 0.006, preserve_topology=True)
        polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
        from shapely.geometry import MultiPolygon

        geom = MultiPolygon([orient(p, sign=-1.0) for p in polys])
        features.append({"type": "Feature", "id": code, "properties": {
            "id": code, "name": name, "overseas": code in OVERSEAS}, "geometry": mapping(geom)})
    if len(features) != 101:
        raise RuntimeError(f"expected 101 departments, got {len(features)}")
    return {"type": "FeatureCollection", "features": features}


def main() -> None:
    if CACHE.exists():
        raw = json.loads(CACHE.read_text(encoding="utf-8"))
    else:
        r = requests.get(URL, timeout=120)
        r.raise_for_status()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(r.text, encoding="utf-8")
        raw = r.json()
    atomic_write_json(OUT, build(raw))
    print(f"Wrote france_departments.geojson ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
