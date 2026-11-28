"""Computes and stores each county's real IANA timezone id, for every state
that spans more than one timezone (see STATE_TIMEZONES) — geometrically,
via timezonefinder (a real, OpenStreetMap-derived timezone-boundary
dataset, the same kind of source most timezone-lookup tools use), never
guessed or hand-assigned county-by-county. Backs the split-timezone
boundary line drawn on the map (see app/geo/timezone_boundary.py).

A county's own `representative_point()` (guaranteed to fall INSIDE the
polygon, unlike `.centroid` for a concave or multi-part shape — a real
concern for coastal/island counties) is the query point, so a single
lookup gives that county's real, geometrically-correct zone.

Single-timezone states are skipped entirely — nothing to disambiguate, and
storing a per-county timezone there would just duplicate what the state
alone already implies.

Usage:
  python -m app.geo.compute_county_timezones [--state KY]
"""
from __future__ import annotations

import argparse
import json

from shapely.geometry import shape
from timezonefinder import TimezoneFinder

from app.db import SessionLocal, init_db
from app.geo.state_timezones import STATE_TIMEZONES
from app.models.election import County, State


def compute_for_state(db, state_abbr: str, tf: TimezoneFinder) -> int:
    state = db.query(State).filter(State.abbr == state_abbr).first()
    if state is None:
        raise ValueError(f"Unknown state abbr {state_abbr!r} — load states first (python -m app.geo.load_boundaries)")
    if len(STATE_TIMEZONES.get(state_abbr, [])) < 2:
        return 0  # single-timezone state -- nothing to disambiguate

    counties = db.query(County).filter(County.state_fips == state.fips).all()
    updated = 0
    for c in counties:
        if not c.geometry_geojson:
            continue  # no geometry loaded yet for this county -- nothing to query
        geom = shape(json.loads(c.geometry_geojson)["features"][0]["geometry"])
        point = geom.representative_point()
        tz = tf.timezone_at(lat=point.y, lng=point.x)
        if tz and tz != c.timezone:
            c.timezone = tz
            updated += 1
    db.commit()
    return updated


def main(state_filter: list[str] | None) -> None:
    init_db()
    db = SessionLocal()
    tf = TimezoneFinder()
    try:
        states = state_filter or sorted(abbr for abbr, tzs in STATE_TIMEZONES.items() if len(tzs) > 1)
        total = 0
        for abbr in states:
            n = compute_for_state(db, abbr, tf)
            total += n
            print(f"{abbr}: {n} counties updated")
        print(f"\nTotal: {total} counties updated across {len(states)} states")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", action="append", dest="states", help="Limit to specific state abbr(s)")
    args = parser.parse_args()
    main(args.states)
