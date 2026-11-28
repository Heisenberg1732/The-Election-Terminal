"""Audit (and optionally fix) the map's city pins against an independent source of where each city is.

Run: python -m ingestion.audit_city_locations [--fetch] [--apply]

1. Works out every place the map can show: each state's top STATEWIDE_TOP_N plus its capital, and each congressional district's top DISTRICT_TOP_N plus the capital (the same rule the API uses).
2. --fetch asks OpenStreetMap's Nominatim for each place's centre (one request a second, cached in data/places/city_audit_cache.json) and writes data/places/city_audit.csv with the distance
   between the Census Gazetteer point the map uses today and OSM's centre.
3. --apply writes ingestion/place_coordinate_overrides.json for every place that is more than MIN_ERROR_KM off AND whose OSM centre lies inside (or within 1.5 km of) the place's own Census boundary:
   a point outside the boundary is not trusted. app/geo/load_places.py merges that file over the Gazetteer points, so a re-run of the place loader keeps them.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data/places/city_audit_cache.json"
REPORT = ROOT / "data/places/city_audit.csv"
OVERRIDES = ROOT / "ingestion/place_coordinate_overrides.json"
MIN_ERROR_KM = 2.0
TRUST_KM_OUTSIDE_BOUNDARY = 1.5
USER_AGENT = "ElectionTerminal/1.0 (city pin audit; one request per second)"


def km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))


def _plain(name: str) -> str:
    """Lower-case, with 'Saint'/'St.' and OSM's 'City of' / 'Town of' prefixes made comparable."""
    name = name.strip().lower().replace("saint ", "st. ").replace("st ", "st. ")
    for prefix in ("city of ", "town of ", "village of "):
        name = name.removeprefix(prefix)
    return name


def shown_places(db) -> dict[str, dict]:
    """{place fips: {name, state, lat, lon, contexts}} for every place any state or House-district view can show."""
    from app.geo.load_boundaries import load_districts
    from app.geo.load_places import DISTRICT_TOP_N, STATEWIDE_TOP_N, places_in_district, select_top_places
    from app.models.election import Place, State

    out: dict[str, dict] = {}

    def add(place, state, context):
        row = out.setdefault(place.fips, {"fips": place.fips, "name": place.name, "state": state.name, "abbr": state.abbr, "lat": place.lat, "lon": place.lon, "pop": place.population, "contexts": set()})
        row["contexts"].add(context)

    for state in db.query(State).order_by(State.fips).all():
        places = db.query(Place).filter(Place.state_fips == state.fips).all()
        if not places:
            continue
        for place in select_top_places(places, STATEWIDE_TOP_N):
            add(place, state, "state")
        try:
            districts = load_districts(state.fips)
        except Exception as error:               # a state without district boundaries has no district views to audit
            print(f"  no districts for {state.abbr}: {error}", file=sys.stderr)
            continue
        for _, row in districts.iterrows():
            members = places_in_district(places, row["geometry"], state.fips)
            for place in select_top_places([m[0] for m in members], DISTRICT_TOP_N):
                add(place, state, "district")
    return out


def lookup(row: dict, cache: dict) -> dict | None:
    key = row["fips"]
    if key in cache:
        return cache[key]
    params = {"city": row["name"], "state": row["state"], "country": "us", "format": "jsonv2", "limit": 5}
    for attempt in range(3):
        response = requests.get("https://nominatim.openstreetmap.org/search", params=params, headers={"User-Agent": USER_AGENT}, timeout=30)
        if response.status_code == 429:
            time.sleep(10 * (attempt + 1))
            continue
        response.raise_for_status()
        break
    else:
        return None
    time.sleep(1.1)
    hits = [h for h in response.json() if h.get("category") in ("boundary", "place") and row["state"] in h.get("display_name", "")]
    best = hits[0] if hits else None
    cache[key] = {"lat": float(best["lat"]), "lon": float(best["lon"]), "display": best["display_name"], "type": best.get("type")} if best else {}
    return cache[key]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    from app.db import SessionLocal
    from app.geo.load_places import place_footprints
    from shapely.geometry import Point

    db = SessionLocal()
    try:
        places = shown_places(db)
    finally:
        db.close()
    print(f"{len(places)} distinct places can appear on the map")
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    rows = []
    for i, row in enumerate(sorted(places.values(), key=lambda r: r["fips"]), 1):
        if args.fetch:
            lookup(row, cache)
            if i % 25 == 0:
                CACHE.write_text(json.dumps(cache), encoding="utf-8")
                print(f"  {i}/{len(places)}", flush=True)
        found = cache.get(row["fips"]) or {}
        row["osm"] = found
        row["error_km"] = km(row["lat"], row["lon"], found["lat"], found["lon"]) if found else None
        rows.append(row)
    if args.fetch:
        CACHE.write_text(json.dumps(cache), encoding="utf-8")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["fips", "name", "state", "population", "contexts", "census_lat", "census_lon", "osm_lat", "osm_lon", "error_km", "osm_display"])
        for r in sorted(rows, key=lambda r: -(r["error_km"] or -1)):
            o = r["osm"]
            w.writerow([r["fips"], r["name"], r["abbr"], r["pop"], "+".join(sorted(r["contexts"])), r["lat"], r["lon"], o.get("lat", ""), o.get("lon", ""), f"{r['error_km']:.2f}" if r["error_km"] is not None else "", o.get("display", "")])
    far = [r for r in rows if r["error_km"] is not None and r["error_km"] > MIN_ERROR_KM]
    print(f"{sum(1 for r in rows if r['osm'])} located, {len(far)} more than {MIN_ERROR_KM} km from OSM's centre; report: {REPORT}")
    if not args.apply:
        return
    overrides = json.loads(OVERRIDES.read_text(encoding="utf-8")) if OVERRIDES.exists() else {}
    skipped = []
    footprints_by_state: dict = {}
    for r in far:
        state_fips = r["fips"][:2]
        footprints = footprints_by_state.setdefault(state_fips, place_footprints(state_fips))
        footprint = footprints.get(r["fips"])
        point = Point(r["osm"]["lon"], r["osm"]["lat"])
        first_part = _plain(r["osm"].get("display", "").split(",")[0])
        if not first_part.startswith(_plain(r["name"]).removesuffix(" city")) or "township" in first_part or "county" in first_part:    # OSM matched a different, similarly named place
            skipped.append(r)
            continue
        if footprint is None or not (footprint.contains(point) or footprint.distance(point) * 111.0 <= TRUST_KM_OUTSIDE_BOUNDARY):
            skipped.append(r)
            continue
        overrides[r["fips"]] = [round(r["osm"]["lat"], 5), round(r["osm"]["lon"], 5), r["name"]]
    OVERRIDES.write_text(json.dumps(overrides, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {len(overrides)} overrides to {OVERRIDES}; {len(skipped)} not trusted (OSM point outside the place's boundary): " + ", ".join(f"{r['name']}, {r['abbr']}" for r in skipped[:20]))


if __name__ == "__main__":
    main()
