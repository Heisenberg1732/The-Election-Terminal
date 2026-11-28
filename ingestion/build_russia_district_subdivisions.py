"""Builds app/static/data/russia_subdivisions/<district number>.json: the municipal subdivisions (raions, cities, municipal okrugs)
drawn inside one single-mandate district's detail view, one small file per district so opening a district fetches only its own
shapes instead of one ~8 MB file for all 225.

A district's subdivisions are the municipalities Federal Law 107-FZ puts in it (see russia_law_districts.py): each one the law gives
whole is that municipality's shape; each one the law divides between districts is the part of the municipality inside this district's
shape. Shapes come from the same raion/city files as rebuild_russia_districts_from_law.py and are clipped to the district.
A region whose composition cannot be resolved to shapes (St Petersburg) gets an empty file -- never guessed shapes.

Usage: python -m ingestion.build_russia_district_subdivisions
"""
from __future__ import annotations

import json
from pathlib import Path

import shapely
from shapely.geometry import mapping, shape

from ingestion import russia_law_districts as law
from ingestion.build_russia_duma_results import transliterate_ru
from ingestion.rebuild_russia_districts_from_law import raions, stem, wind_for_d3

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
OUT = DATA / "russia_subdivisions"
SIMPLIFY = 0.002
GRID = 1e-4   # coordinates rounded to ~11 m


def label(item: str) -> str:
    return item.replace('"', "").strip()


def main() -> None:
    districts = json.loads((DATA / "russia_districts.geojson").read_text(encoding="utf-8"))["features"]
    law_by_number = {d.number: d for d in law.load()}
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    total = 0
    for f in districts:
        number, rid = f["properties"]["number"], f["properties"]["regionId"]
        d = law_by_number.get(number)
        district = shape(f["geometry"])
        features = []
        if d is not None:
            try:
                rm = raions(rid)
            except FileNotFoundError:
                rm = {}
            for item in d.items:
                geom = rm.get(stem(item))
                if geom is None or geom.is_empty:
                    continue
                if item in d.parts:
                    geom = geom.intersection(district)       # a municipality shared between districts: this district's part of it
                    if geom.is_empty:
                        continue
                else:
                    geom = geom.intersection(district.buffer(0.01))
                geom = shapely.set_precision(wind_for_d3(geom.simplify(SIMPLIFY, preserve_topology=True)), GRID)
                if geom.is_empty:
                    continue
                features.append({"type": "Feature", "properties": {"districtNumber": number, "regionId": rid,
                                                                    "name": transliterate_ru(label(item))}, "geometry": mapping(geom)})
        (OUT / f"{number}.json").write_text(json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")),
                                            encoding="utf-8")
        total += len(features)
    size = sum(p.stat().st_size for p in OUT.glob("*.json"))
    print(f"Wrote {len(districts)} subdivision files ({total} subdivisions, {size // 1024} KB in all)")


if __name__ == "__main__":
    main()
