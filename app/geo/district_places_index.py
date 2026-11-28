"""Every House district's own top cities for one state, computed once and kept on disk.

The statewide House overview shows all of a state's districts at once; a city pin there has to belong to a district, so each district contributes the same top-DISTRICT_TOP_N-plus-capital the single-district map
shows (app/geo/load_places.select_top_places over places_in_district). That takes seconds per district (each place's real Census boundary is intersected with the district), far too slow per request, so the
result per state is cached in data/places/district_index/<fips>[_2024].json, keyed by a signature of the place rows (so a corrected pin or a reloaded place file rebuilds it).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.geo.load_boundaries import load_districts, load_districts_2024
from app.geo.load_places import DISTRICT_TOP_N, places_in_district, select_top_places
from app.models.election import Place

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "places" / "district_index"
VERSION = 1


def _signature(places: list[Place]) -> str:
    digest = hashlib.sha1(f"{VERSION}:{DISTRICT_TOP_N}".encode())
    for p in sorted(places, key=lambda p: p.fips):
        digest.update(f"{p.fips}:{p.lat:.5f}:{p.lon:.5f}:{p.population}:{int(bool(p.is_capital))};".encode())
    return digest.hexdigest()


def build_index(db: Session, state_fips: str, use_2024_boundaries: bool = False) -> dict:
    places = db.query(Place).filter(Place.state_fips == state_fips).all()
    districts = load_districts_2024(state_fips) if use_2024_boundaries else load_districts(state_fips)
    out: dict[str, list[dict]] = {}
    for _, row in districts.iterrows():
        members = places_in_district(places, row["geometry"], state_fips)
        pin = {place.fips: (lat, lon) for place, lat, lon in members}
        selected = select_top_places([place for place, _, _ in members], DISTRICT_TOP_N)
        out[str(row["GEOID"])] = [
            {"fips": p.fips, "name": p.name, "lat": pin[p.fips][0], "lon": pin[p.fips][1], "population": p.population, "is_capital": bool(p.is_capital)}
            for p in selected
        ]
    return {"signature": _signature(places), "districts": out}


def district_index(db: Session, state_fips: str, use_2024_boundaries: bool = False) -> dict[str, list[dict]]:
    """{district GEOID: [place dicts]} -- from the cache when its signature still matches the place rows, otherwise rebuilt and saved."""
    path = CACHE_DIR / f"{state_fips}{'_2024' if use_2024_boundaries else ''}.json"
    places = db.query(Place).filter(Place.state_fips == state_fips).all()
    signature = _signature(places)
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if cached.get("signature") == signature:
            return cached["districts"]
    except (OSError, ValueError):
        pass
    built = build_index(db, state_fips, use_2024_boundaries)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(built), encoding="utf-8")
    tmp.replace(path)
    return built["districts"]


def overview_places(index: dict[str, list[dict]]) -> list[dict]:
    """One entry per distinct place across the districts (a city split between districts is pinned once, at the point of its first district), with the districts it is a top city of."""
    seen: dict[str, dict] = {}
    for district, places in sorted(index.items()):
        for p in places:
            entry = seen.setdefault(p["fips"], {**p, "districts": []})
            entry["districts"].append(district)
    return list(seen.values())
