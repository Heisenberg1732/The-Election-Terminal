"""Builds Latvia's map geometry: app/static/data/latvia_municipalities.geojson (the 42 municipalities the CVK reports results
for), latvia_constituencies.geojson (the 5 Saeima constituencies) and latvia_country.geojson (the silhouette).

Boundaries: geoBoundaries' ADM1 layer for Latvia, which is the State Land Service's (Valsts zemes dienests) official 2021
administrative-territorial reform map (43 units: 36 novadi + 7 republic cities), CC BY 4.0, pinned to a fixed release commit.
The CVK reports 42 units: the 2025 reform folded Varakļāni municipality into Madona municipality (the CVK's own Madona polling
stations include the Varakļāni cultural centre), so those two shapes are merged here.

The constituency of each municipality comes from the CVK itself (the municipality files under each constituency in
/data/rezultati/apgabali/<constituency>/novadi.json), never from a hand-written table; a municipality the CVK lists that this
map cannot find (or the reverse) aborts the build. A constituency's shape is the union of its municipalities.

Geometry is simplified as one coverage (shared borders stay shared) and wound clockwise for d3.

Usage: python -m ingestion.build_latvia_geometry
"""
from __future__ import annotations

from pathlib import Path

import requests
import shapely
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient

from app.services import latvia_client as client
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
ADM1_URL = "https://github.com/wmgeolab/geoBoundaries/raw/9469f09/releaseData/gbOpen/LVA/ADM1/geoBoundaries-LVA-ADM1.geojson"
SIMPLIFY = 0.0006   # degrees (~65 m)
GRID = 1e-4         # coordinates rounded to ~11 m

# geoBoundaries names the seven republic cities in the genitive; the CVK uses the nominative.
CITY_NAMES = {"Jelgavas": "Jelgava", "Rēzeknes": "Rēzekne", "Jūrmalas": "Jūrmala", "Liepājas": "Liepāja"}
MERGED = {"Varakļānu novads": "Madonas novads"}   # folded into Madona municipality (see module docstring)
CONSTITUENCY_NAMES = {"riga": "Rīga", "vidzeme": "Vidzeme", "latgale": "Latgale", "kurzeme": "Kurzeme", "zemgale": "Zemgale"}


def clockwise(geom):
    """Exterior rings clockwise, holes counter-clockwise (what d3 expects)."""
    polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    return MultiPolygon([orient(p, sign=-1.0) for p in polys if isinstance(p, Polygon) and not p.is_empty])


def main() -> None:
    raw = requests.get(ADM1_URL, headers=client.HEADERS, timeout=180)
    raw.raise_for_status()
    shapes: dict[str, object] = {}
    for f in raw.json()["features"]:
        name = f["properties"]["shapeName"]
        name = MERGED.get(name, CITY_NAMES.get(name, name))
        geom = shape(f["geometry"]).buffer(0)
        shapes[name] = shapes[name].union(geom) if name in shapes else geom

    units: dict[str, tuple[str, str]] = {}   # CVK name -> (unit code, constituency id)
    for cid in client.CONSTITUENCIES:
        for n in client.fetch_json(f"/apgabali/{cid}/novadi.json")["novadi"]:
            if n["unitCode"] != client.ABROAD_UNIT_CODE:
                units[n["name"]] = (n["unitCode"], cid)
    if set(units) != set(shapes):
        raise RuntimeError(f"CVK municipalities and boundary shapes differ: only CVK {sorted(set(units) - set(shapes))}, "
                           f"only boundaries {sorted(set(shapes) - set(units))}")

    names = sorted(shapes)
    coverage = shapely.coverage_simplify([shapes[n] for n in names], SIMPLIFY)
    simplified = dict(zip(names, coverage))

    munis, by_constituency = [], {}
    for name in names:
        code, cid = units[name]
        geom = clockwise(shapely.set_precision(simplified[name], GRID))
        by_constituency.setdefault(cid, []).append(geom)
        munis.append({"type": "Feature", "id": code, "properties": {"name": name, "constituency_id": cid}, "geometry": mapping(geom)})
    constituencies = []
    for cid in client.CONSTITUENCIES:
        geom = clockwise(shapely.set_precision(shapely.union_all(by_constituency[cid]), GRID))
        constituencies.append({"type": "Feature", "id": cid, "properties": {"name": CONSTITUENCY_NAMES[cid]}, "geometry": mapping(geom)})
    country = clockwise(shapely.set_precision(shapely.union_all([g for gs in by_constituency.values() for g in gs]), GRID))

    for g in [f["geometry"] for f in munis + constituencies] + [mapping(country)]:
        assert shape(g).is_valid
    atomic_write_json(DATA / "latvia_municipalities.geojson", {"type": "FeatureCollection", "features": munis})
    atomic_write_json(DATA / "latvia_constituencies.geojson", {"type": "FeatureCollection", "features": constituencies})
    atomic_write_json(DATA / "latvia_country.geojson", {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "LVA", "properties": {"name": "Latvia"}, "geometry": mapping(country)}]})
    sizes = {p: (DATA / p).stat().st_size // 1024 for p in ("latvia_municipalities.geojson", "latvia_constituencies.geojson", "latvia_country.geojson")}
    print(f"Wrote {len(munis)} municipalities, {len(constituencies)} constituencies; KB: {sizes}")


if __name__ == "__main__":
    main()
