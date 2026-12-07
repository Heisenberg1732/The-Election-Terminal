"""Builds app/static/data/angola_provinces.geojson: Angola's 21 provinces, the provincial constituencies of the 2027 general election (five deputies each).

The 2024 administrative division raised the provinces from 18 to 21; the only open boundaries that already carry all 21 are OpenStreetMap's (admin_level 4, (c) OpenStreetMap
contributors, ODbL). OSM's coastal provinces take in territorial sea, so each is clipped to the country's land outline from geoBoundaries (gbOpen AGO ADM0). Ids are the ISO 3166-2
codes OSM records; Icolo e Bengo has none yet, so it is given AO-ICB, this app's own id. A build that does not find exactly the 21 provinces writes nothing.

Usage:
  python -m ingestion.build_angola_geography [--cache DIR]
  python -m ingestion.densify_parallel_edges --write app/static/data/angola_provinces.geojson      (after every rebuild)
"""
from __future__ import annotations

import argparse
import json
import time
import unicodedata
from pathlib import Path

import requests
import shapely
from shapely.geometry import mapping, shape

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon

OUT_PATH = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "angola_provinces.geojson"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]
QUERY = '[out:json][timeout:600];area["ISO3166-1"="AO"]["admin_level"="2"]->.a;rel(area.a)["boundary"="administrative"]["admin_level"="4"];out geom;'
LAND_API = "https://www.geoboundaries.org/api/current/gbOpen/AGO/ADM0/"
SEATS = 5
COAST_MARGIN = 0.008          # degrees: how far past geoBoundaries' outline a province may reach, so land borders drawn slightly differently by the two sources are not shaved
TOLERANCE = 0.01

# id -> the name shown. The ids are ISO 3166-2 (AO-ICB excepted, see above).
PROVINCES = {
    "AO-BGO": "Bengo", "AO-BGU": "Benguela", "AO-BIE": "Bié", "AO-CAB": "Cabinda", "AO-CDO": "Cuando", "AO-CGO": "Cubango", "AO-CNN": "Cunene", "AO-CNO": "Cuanza Norte",
    "AO-CUS": "Cuanza Sul", "AO-HUA": "Huambo", "AO-HUI": "Huíla", "AO-ICB": "Icolo e Bengo", "AO-LNO": "Lunda Norte", "AO-LSU": "Lunda Sul", "AO-LUA": "Luanda",
    "AO-MAL": "Malanje", "AO-MLE": "Moxico Leste", "AO-MOX": "Moxico", "AO-NAM": "Namibe", "AO-UIG": "Uíge", "AO-ZAI": "Zaire",
}


def fold(name: str) -> str:
    """A province name without accents, hyphens, spaces or a leading "Província de": how sources are matched to ids."""
    text = "".join(c for c in unicodedata.normalize("NFD", str(name)) if not unicodedata.combining(c)).lower()
    text = "".join(c for c in text if c.isalnum())
    return text.removeprefix("provinciade").removeprefix("provinciado")


ID_BY_NAME = {fold(name): ident for ident, name in PROVINCES.items()}


def fetch(url: str, cache: Path | None, *, data: dict | None = None) -> dict:
    if cache and cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    last = None
    for attempt in range(4):
        try:
            response = requests.post(url, data=data, headers=HEADERS, timeout=900) if data else requests.get(url, headers=HEADERS, timeout=300)
            response.raise_for_status()
            payload = response.json()
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(payload), encoding="utf-8")
            return payload
        except (requests.RequestException, ValueError) as exc:
            last = exc
            time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"{url} did not answer: {last}")


def overpass(cache: Path | None) -> list[dict]:
    errors = []
    for url in OVERPASS:
        try:
            return fetch(url, cache, data={"data": QUERY})["elements"]
        except RuntimeError as exc:
            errors.append(str(exc))
    raise RuntimeError("; ".join(errors))


def land_outline(cache: Path | None):
    if cache and cache.exists():
        payload = json.loads(cache.read_text(encoding="utf-8"))
    else:
        payload = fetch(fetch(LAND_API, None)["gjDownloadURL"], cache)
    return shapely.union_all([shape(f["geometry"]).buffer(0) for f in payload["features"]])


def build(relations: list[dict], land) -> dict:
    shapes = {}
    for relation in relations:
        ident = ID_BY_NAME.get(fold(relation.get("tags", {}).get("name", "")))
        polygon = relation_polygon(relation) if ident else None
        if polygon is not None:
            shapes[ident] = polygon
    if set(shapes) != set(PROVINCES) or len(relations) != len(PROVINCES):
        raise RuntimeError(f"expected the 21 provinces, matched {len(shapes)} of {len(relations)} relations; nothing written")
    mask = land.buffer(COAST_MARGIN)
    ids = sorted(shapes)
    clipped = [shapely.make_valid(shapes[i].intersection(mask)) for i in ids]
    simplified = shapely.coverage_simplify(clipped, TOLERANCE)
    features = []
    for ident, geometry in zip(ids, simplified):
        # specks left by clipping (offshore rocks, border slivers) are not part of the province's drawing
        parts = [p for p in getattr(geometry, "geoms", [geometry]) if p.geom_type == "Polygon" and p.area > 0.0004]
        outline = clockwise(shapely.make_valid(shapely.union_all(parts)))
        if outline.is_empty:
            raise RuntimeError(f"{ident} came out empty; nothing written")
        features.append({"type": "Feature", "id": ident, "properties": {"id": ident, "name": PROVINCES[ident], "seats": SEATS},
                         "geometry": json.loads(json.dumps(mapping(outline)), parse_float=lambda x: round(float(x), 4))})
    return {"type": "FeatureCollection", "attribution": "Provinces (c) OpenStreetMap contributors (ODbL); land outline geoBoundaries (gbOpen).", "features": features}


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--cache", type=Path, help="folder for the downloaded source files")
    options = args.parse_args()
    cache = options.cache
    collection = build(overpass(cache / "osm_prov.json" if cache else None), land_outline(cache / "land_adm0.json" if cache else None))
    atomic_write_json(OUT_PATH, collection)
    print(f"wrote {OUT_PATH} ({len(collection['features'])} provinces, {OUT_PATH.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
