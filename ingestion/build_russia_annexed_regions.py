"""Builds app/static/data/russia_annexed_regions.geojson: the six Ukrainian regions that Russian law treats as part of Russia
(the Republic of Crimea and Sevastopol, claimed in 2014; the Donetsk, Luhansk, Zaporizhzhia and Kherson regions, claimed in
2022), where State Duma single-mandate constituencies were contested (see build_russia_duma_results.py's
disputedTerritoryConstituencies).

These are internationally disputed: the UN General Assembly does not recognise the annexations. The map draws them the way it
draws Kosovo in Serbia -- as one shape each with a dashed border and a "disputed" note -- not as ordinary Russian regions.
Boundaries: geoBoundaries gbOpen UKR ADM1 (OpenStreetMap-derived, ODbL), i.e. the regions' whole administrative areas as
Russian law claims them; Russia does not control all of that territory. `name` matches the `region` string the Duma results
use for each region's constituencies. Geometry is wound for d3 (clockwise exteriors).

Usage: python -m ingestion.build_russia_annexed_regions
"""
from __future__ import annotations

import json
from pathlib import Path

import requests
from shapely.geometry import MultiPolygon, mapping, shape
from shapely.geometry.polygon import orient

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "russia_annexed_regions.geojson"
CACHE = ROOT / "data" / "sv_src" / "ukr_adm1.geojson"
URL = "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/UKR/ADM1/geoBoundaries-UKR-ADM1.geojson"

# geoBoundaries name -> (id, name as the Duma results spell the region, year Russia claimed it)
REGIONS = {
    "Autonomous Republic of Crimea": ("crimea", "Crimea", 2014),
    "Sevastopol": ("sevastopol", "Sevastopol", 2014),
    "Donetsk Oblast": ("donetsk_region", "Donetsk region", 2022),
    "Luhansk Oblast": ("luhansk_region", "Luhansk region", 2022),
    "Zaporizhia Oblast": ("zaporizhzhia_region", "Zaporizhzhia region", 2022),
    "Kherson Oblast": ("kherson_region", "Kherson region", 2022),
}


def build(raw: dict) -> dict:
    features = []
    for f in raw["features"]:
        key = f["properties"]["shapeName"]
        if key not in REGIONS:
            continue
        rid, name, year = REGIONS[key]
        geom = shape(f["geometry"]).simplify(0.01, preserve_topology=True)
        polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
        geom = MultiPolygon([orient(g, sign=-1.0) for g in polys])
        features.append({"type": "Feature", "id": rid, "properties": {"id": rid, "name": name, "annexed": year}, "geometry": mapping(geom)})
    if len(features) != len(REGIONS):
        raise RuntimeError(f"expected {len(REGIONS)} regions, got {len(features)}")
    features.sort(key=lambda f: f["id"])
    return {"type": "FeatureCollection", "features": features}


def main() -> None:
    if CACHE.exists():
        raw = json.loads(CACHE.read_text(encoding="utf-8"))
    else:
        r = requests.get(URL, timeout=180)
        r.raise_for_status()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(r.text, encoding="utf-8")
        raw = r.json()
    atomic_write_json(OUT, build(raw))
    print(f"Wrote russia_annexed_regions.geojson ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
