"""Builds app/static/data/andorra_parishes.geojson: Andorra's 7 parishes (parroquies), each with the 2 General Council seats it elects.

Andorra elects 28 General Council members: 14 from the national list (one nationwide constituency) and 14 from the 7 parishes (the list with the
most votes in a parish wins both of its seats). The map therefore shows the parishes; the national list has no territory. Boundaries:
OpenStreetMap's admin_level 8 relations for Andorra (via Overpass; ODbL), cached under data/ad_osm/. The build aborts unless exactly 7
parishes are found.

Usage: python -m ingestion.build_andorra_parishes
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
OUT = ROOT / "app" / "static" / "data" / "andorra_parishes.geojson"
CACHE = ROOT / "data" / "ad_osm" / "parishes.json"
HEADERS = {"User-Agent": "ElectionTerminal/1.0 (research; contact 311897474+Heisenberg1732@users.noreply.github.com)"}
QUERY = '[out:json][timeout:300];area["ISO3166-1"="AD"]["admin_level"="2"]->.ad;rel(area.ad)["boundary"="administrative"]["admin_level"="7"];out geom;'
QUERY_8 = QUERY.replace('"7"', '"8"')
SEATS_PER_PARISH = 2
SIMPLIFY = 0.0003
GRID = 1e-5


def elements() -> list[dict]:
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))["elements"]
    for query in (QUERY, QUERY_8):          # the parishes are admin_level 7 in OpenStreetMap; 8 is kept as a fallback
        for attempt in range(10):
            resp = requests.post("https://overpass-api.de/api/interpreter", data={"data": query}, headers=HEADERS, timeout=600)
            if resp.status_code == 200 and resp.text.startswith("{"):
                found = resp.json()["elements"]
                if len(found) == 7:
                    CACHE.parent.mkdir(parents=True, exist_ok=True)
                    CACHE.write_text(resp.text, encoding="utf-8")
                    return found
                break
            time.sleep(10 * (attempt + 1))
    raise RuntimeError("could not fetch Andorra's 7 parishes from Overpass; keeping the existing geometry file")


def main() -> None:
    parishes = []
    for rel in elements():
        poly = relation_polygon(rel)
        tags = rel.get("tags", {})
        if poly is not None and tags.get("ISO3166-2", "").startswith("AD-"):
            # The parishes' own (Catalan) names keep their accents: Sant Julià de Lòria, Escaldes-Engordany.
            parishes.append((tags["ISO3166-2"], tags.get("name") or tags.get("name:en", ""), tags.get("name:en", ""), poly))
    if len(parishes) != 7:
        raise RuntimeError(f"expected 7 parishes, found {len(parishes)}")
    parishes.sort()
    simplified = shapely.coverage_simplify([p for *_x, p in parishes], SIMPLIFY)
    features = []
    for (code, name, native, _), geom in zip(parishes, simplified):
        geom = clockwise(shapely.set_precision(geom, GRID))
        assert geom.is_valid
        features.append({"type": "Feature", "id": code, "properties": {"id": code, "name": name, "nameEnglish": native, "seats": SEATS_PER_PARISH},
                         "geometry": mapping(geom)})
    atomic_write_json(OUT, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} parishes, {OUT.stat().st_size // 1024} KB:", [f["properties"]["name"] for f in features])


if __name__ == "__main__":
    main()
