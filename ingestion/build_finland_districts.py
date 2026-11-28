"""Builds app/static/data/leg_finland_units.geojson: Finland's 13 parliamentary electoral districts (vaalipiirit) with their seat counts.

Seats: English Wikipedia's "Electoral districts of Finland" table (district number, name, seats; 200 in all). That table is the LAST allocation (the
Ministry of Justice re-allocates the 199 mainland seats by population shortly before each election -- Aland always has 1), so the seat counts are labelled
as such and must be refreshed when vaalit.fi publishes the 2027 allocation; re-run this builder then.

Composition (Finnish Election Act): each district is a union of whole regions, except that Helsinki city is its own district and Uusimaa is the rest of
the region. Boundaries: OpenStreetMap's 19 region relations (admin_level 4) and the Helsinki municipality relation (via Overpass; ODbL), clipped to
Finland's land outline (geoBoundaries gbOpen FIN ADM0). The build aborts unless every region is used exactly once and the seats add up to 200.

Usage: python -m ingestion.build_finland_districts
"""
from __future__ import annotations

import json
import re

import shapely
from shapely.geometry import mapping

from ingestion.atomic_write import atomic_write_json
from ingestion.build_bulgaria_geometry import clockwise, relation_polygon
from ingestion.build_legislature_units import CACHE, DATA, land_outline, overpass, polygons_only
from ingestion.load_wikipedia_polls import fetch_wikitext

OUT = DATA / "leg_finland_units.geojson"
HELSINKI_RELATION = 34914
# district name (as the article spells it) -> the OSM region names it contains ("Uusimaa" is Uusimaa minus Helsinki)
COMPOSITION = {
    "Helsinki": [],
    "Uusimaa": ["Uusimaa"],
    "Varsinais-Suomi": ["Southwest Finland"],
    "Satakunta": ["Satakunta"],
    "Åland": ["Åland Islands"],
    "Häme": ["Kanta-Häme", "Päijät-Häme"],
    "Pirkanmaa": ["Pirkanmaa"],
    "Southeast Finland": ["Kymenlaakso", "South Karelia"],
    "Savo-Karelia": ["North Karelia", "North Savo", "South Savo"],
    "Vaasa": ["Ostrobothnia", "South Ostrobothnia", "Central Ostrobothnia"],
    "Central Finland": ["Central Finland"],
    "Oulu": ["North Ostrobothnia", "Kainuu"],
    "Lapland": ["Lapland"],
}
CFG = dict(iso3="FIN")


def fetch_seats() -> dict[str, tuple[int, int]]:
    """{district name: (number, seats)} from the Wikipedia table."""
    text = fetch_wikitext("Electoral districts of Finland")
    out = {}
    for m in re.finditer(r"^\|\s*(\d+)\s*\n\|\s*\[\[[^\]|]+\|([^\]]+)\]\]\s*\|\|\s*(\d+)", text or "", re.M):
        out[m.group(2).strip()] = (int(m.group(1)), int(m.group(3)))
    return out


def regions() -> dict[str, object]:
    path = CACHE / "finland_regions.json"
    if not path.exists():
        data = overpass('[out:json][timeout:800];area["ISO3166-1"="FI"]["admin_level"="2"]->.a;rel(area.a)["boundary"="administrative"]["admin_level"="4"];out geom;')
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    out = {}
    for rel in json.loads(path.read_text(encoding="utf-8"))["elements"]:
        poly = relation_polygon(rel)
        if poly is not None:
            out[rel["tags"].get("name:en") or rel["tags"].get("name")] = poly
    return out


def helsinki():
    path = CACHE / "finland_helsinki.json"
    if not path.exists():
        data = overpass(f"[out:json][timeout:300];rel({HELSINKI_RELATION});out geom;")
        path.write_text(json.dumps(data), encoding="utf-8")
    return relation_polygon(json.loads(path.read_text(encoding="utf-8"))["elements"][0])


def main() -> None:
    seats = fetch_seats()
    if set(seats) != set(COMPOSITION) or sum(s for _n, s in seats.values()) != 200:
        raise RuntimeError(f"seat table: {sorted(seats)} / {sum(s for _n, s in seats.values())} seats")
    reg = regions()
    used = [r for names in COMPOSITION.values() for r in names]
    if sorted(used) != sorted(reg) or len(set(used)) != len(used):
        raise RuntimeError(f"regions not used exactly once: missing {sorted(set(reg) - set(used))}, unknown {sorted(set(used) - set(reg))}")
    hel = helsinki()
    shapes = []
    for name, names in COMPOSITION.items():
        parts = [reg[r] for r in names]
        geom = hel if name == "Helsinki" else shapely.union_all(parts)
        if name == "Uusimaa":
            geom = geom.difference(hel)
        shapes.append(geom)
    outline = land_outline(CFG)
    shapes = [polygons_only(g.intersection(outline)) for g in shapes]
    simplified = list(shapely.coverage_simplify(shapes, 0.003))
    features = []
    for (name, _), geom in zip(COMPOSITION.items(), simplified):
        geom = clockwise(shapely.set_precision(geom, 1e-4))
        assert geom.is_valid, name
        number, n_seats = seats[name]
        uid = f"FI-{number:02d}"
        features.append({"type": "Feature", "id": uid, "properties": {"id": uid, "name": name, "number": number, "seats": n_seats, "kind": "Electoral district"},
                         "geometry": mapping(geom)})
    atomic_write_json(OUT, {"type": "FeatureCollection", "features": features})
    print(f"Wrote {len(features)} districts, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
