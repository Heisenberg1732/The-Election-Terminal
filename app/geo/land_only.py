"""County geometry without the very big lakes the Census boundaries run across (owner, 2026-12-22: land borders only, no lake painted as county land; 2026-12-23: only lakes the size of Lake
Okeechobee or larger -- Great Salt Lake, Lake Pontchartrain, Lake Okeechobee).

The water layer is app/static/data/state_lakes.geojson (ingestion/build_state_lakes.py), the same outlines the state maps draw. `without_water(state_fips, geometry)` cuts them out of a shapely
geometry; a lake on a county line becomes a notch in both counties, a lake inside one a hole. A sliver of land left against the shore by the two sources not matching exactly (under 2 square
kilometres, within a few hundred metres of the removed water) is dropped.

Display only: ids, names, results and every other figure stay as they were.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import unary_union
from shapely.prepared import prep

LAKES_FILE = Path(__file__).resolve().parents[1] / "static" / "data" / "state_lakes.geojson"
SLIVER_DEG2 = 0.0002        # about 2 square kilometres at these latitudes
SLIVER_REACH = 0.004        # degrees, about 400 m


@lru_cache(maxsize=None)
def _water(state_fips: str):
    """(the state's water, prepared) or None where the state has no big lake."""
    try:
        features = json.loads(LAKES_FILE.read_text(encoding="utf-8")).get("features", [])
    except (OSError, ValueError):
        return None
    lakes = [shape(f["geometry"]).buffer(0) for f in features if f.get("geometry") and f["properties"].get("state_fips") == state_fips]
    if not lakes:
        return None
    geometry = unary_union(lakes)
    return geometry, prep(geometry)


def _polygons(geometry):
    if isinstance(geometry, Polygon):
        yield geometry
    elif hasattr(geometry, "geoms"):
        for child in geometry.geoms:
            yield from _polygons(child)


def without_water(state_fips: str, geometry):
    """`geometry` with the state's big bodies of water removed (unchanged when none touch it or nothing is left)."""
    if geometry is None or geometry.is_empty:
        return geometry
    entry = _water(str(state_fips))
    if entry is None:
        return geometry
    water, prepared = entry
    if not prepared.intersects(geometry):
        return geometry
    land = geometry.difference(water)
    if land.is_empty:
        return geometry
    parts = [p for p in _polygons(land) if not p.is_empty]
    if len(parts) > 1:
        reach = water.buffer(SLIVER_REACH)
        big = [p for p in parts if p.area >= SLIVER_DEG2 or not reach.intersects(p)]
        if big:
            parts = big
    parts = [p for p in parts if p.area > 0]
    if not parts:
        return geometry
    return parts[0] if len(parts) == 1 else MultiPolygon(parts)
