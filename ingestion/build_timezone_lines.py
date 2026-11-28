"""Builds the time-zone dividing lines drawn on the maps of countries that
span several time zones (Russia, Brazil, and the Canadian provinces that are split: BC, Quebec) -- the same dashed line the
US state maps use where a state is split.

The line is built from the map's OWN boundaries, so it lies exactly on the borders the map draws and stays on them at every zoom level. Each
subdivision the map draws (a Russian federal subject or district, a Brazilian state, a riding) is assigned the time zone that covers it, and the
line is where subdivisions of two different zones meet. A subdivision that is itself split between zones (Sakha, Amazonas, a Quebec riding on the
Lower North Shore) is cut along the real zone boundary instead, and only inside that subdivision.

Zone source: timezone-boundary-builder (https://github.com/evansiroky/timezone-
boundary-builder), "timezones-now" release asset: one polygon per group of
zones that currently share the same rules, built from OpenStreetMap
boundaries and the IANA tz database. Download timezones-now.geojson.zip from
a release (2026e was used), unzip it into an empty folder, and pass the
combined-now.json path:

  python -I -m ingestion.build_timezone_lines path/to/combined-now.json

Output, app/static/data/timezone_lines_<name>.geojson:
  russia            from russia_regions.geojson   (Russia's silhouette and regions views)
  russia_districts  from russia_districts.geojson (Russia's State Duma district view)
  brazil            from brazil_states.geojson
  canada_bc         from bc_ridings.geojson
  canada_quebec     from quebec_ridings.geojson
Canada gets no national lines: its time zones follow province borders only loosely, so a line is drawn only inside a province that is itself split.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from shapely.geometry import LineString, MultiLineString, mapping, shape
from shapely.ops import linemerge, unary_union
from shapely.prepared import prep

from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

UNIT_FILES = {
    "russia": "russia_regions.geojson",
    "russia_districts": "russia_districts.geojson",
    "brazil": "brazil_states.geojson",
    "canada_bc": "bc_ridings.geojson",
    "canada_quebec": "quebec_ridings.geojson",
}

SINGLE_ZONE_SHARE = 0.8        # a subdivision whose main zone covers at least this much of it belongs wholly to that zone ...
SLIVER_SHARE = 0.1             # ... provided no other zone covers more than this (boundary noise between two sources, not a real split)
MIN_PIECE_SHARE = 0.01         # in a split subdivision, zones covering less than this are noise
MIN_PART_SHARE = 0.02          # in a split subdivision, a secondary zone's separate bodies smaller than this share of it are border specks, not part of the split
EDGE_TOLERANCE = 0.002        # degrees (~200 m): how far apart two sources' copies of the same border may be and still count as one border
MIN_LINE_LENGTH = 0.05         # degrees: shorter pieces are slivers where three borders meet, not part of a zone line
DIGITS = 4
INTERIOR_SIMPLIFY = 0.01      # degrees: thinning of a zone source's cut through a split subdivision


def load_units(name: str) -> list[tuple[str, object]]:
    with open(STATIC_DATA_DIR / UNIT_FILES[name], encoding="utf-8") as f:
        data = json.load(f)
    units = []
    for i, feature in enumerate(data["features"]):
        props = feature["properties"]
        uid = str(props.get("id", props.get("sigla", props.get("number", i))))
        units.append((uid, shape(feature["geometry"]).buffer(0)))
    return units


def _round(geom: dict, digits: int = DIGITS) -> dict:
    def r(c):
        return [round(c[0], digits), round(c[1], digits)] if isinstance(c[0], (int, float)) else [r(x) for x in c]

    return {"type": geom["type"], "coordinates": r(geom["coordinates"])}


def _line_parts(geom) -> list[LineString]:
    parts: list[LineString] = []

    def collect(g):
        if g.is_empty:
            return
        if g.geom_type == "LineString":
            parts.append(g)
        elif hasattr(g, "geoms"):
            for sub in g.geoms:
                collect(sub)

    collect(geom)
    return parts


def assign_zones(units, zones) -> dict[str, dict[str, object]]:
    """{unit id: {zone id: the part of the unit in that zone}}. A subdivision that belongs to one zone maps that zone to the whole subdivision (its own border, untouched); one that is
    really split maps each zone to the piece of it inside that zone."""
    out: dict[str, dict[str, object]] = {}
    for uid, unit in units:
        coverage = []
        for zid, zone in zones:
            zb, ub = zone.bounds, unit.bounds
            if zb[2] < ub[0] or zb[0] > ub[2] or zb[3] < ub[1] or zb[1] > ub[3]:
                continue
            share = unit.intersection(zone).area / unit.area if unit.area else 0
            if share >= MIN_PIECE_SHARE:
                coverage.append((share, zid, zone))
        coverage.sort(key=lambda c: -c[0])
        if not coverage:
            continue
        if coverage[0][0] >= SINGLE_ZONE_SHARE and (len(coverage) == 1 or coverage[1][0] < SLIVER_SHARE):
            out[uid] = {coverage[0][1]: unit}
        else:
            # Only the cut through the interior comes from the zone source, thinned to ~1 km; the subdivision's own outer border stays exactly as drawn.
            local = unit.buffer(0.1)
            pieces = {zid: unit.intersection(zone.intersection(local).simplify(INTERIOR_SIMPLIFY)).buffer(0) for _, zid, zone in coverage}
            out[uid] = _drop_slivers(unit, coverage[0][1], pieces)
    return out


def _drop_slivers(unit, main_zid: str, pieces: dict[str, object]) -> dict[str, object]:
    """Two sources never agree exactly along a country border, so a zone can leave dozens of tiny specks inside a split subdivision (north-west Amazonas along the Colombian
    border). Only each secondary zone's real bodies are kept; everything else, specks included, stays with the subdivision's main zone."""
    kept = {}
    for zid, geom in pieces.items():
        if zid == main_zid:
            continue
        parts = [p for p in getattr(geom, "geoms", [geom]) if p.geom_type == "Polygon" and p.area >= MIN_PART_SHARE * unit.area]
        if parts:
            kept[zid] = unary_union(parts)
    if not kept:
        return {main_zid: unit}
    result = dict(kept)
    result[main_zid] = unit.difference(unary_union(list(kept.values()))).buffer(0)
    return result


def build_lines(zones: list[tuple[str, object]], units: list[tuple[str, object]]) -> dict:
    """GeoJSON LineStrings, one feature per pair of adjacent zones (`from`/`to` are their tz ids), lying on the units' own borders."""
    assigned = assign_zones(units, zones)
    by_zone: dict[str, list] = {}
    for pieces in assigned.values():
        for zid, geom in pieces.items():
            by_zone.setdefault(zid, []).append(geom)
    merged = {zid: unary_union(geoms) for zid, geoms in by_zone.items()}
    ids = sorted(merged)
    features = []
    for i, a_id in enumerate(ids):
        for b_id in ids[i + 1:]:
            a, b = merged[a_id], merged[b_id]
            if not prep(a.buffer(EDGE_TOLERANCE)).intersects(b):
                continue
            shared = a.boundary.intersection(b.buffer(EDGE_TOLERANCE))
            parts = [p for p in _line_parts(shared) if p.length >= MIN_LINE_LENGTH]
            if not parts:
                continue
            line = linemerge(parts)
            if not isinstance(line, (LineString, MultiLineString)) or line.length < MIN_LINE_LENGTH:
                continue
            features.append({"type": "Feature", "properties": {"from": a_id, "to": b_id}, "geometry": _round(mapping(line))})
    return {"type": "FeatureCollection", "features": features}


def main(tz_path: str) -> None:
    with open(tz_path, encoding="utf-8") as f:
        tz_features = json.load(f)["features"]
    zones_all = [(feat["properties"]["tzid"], shape(feat["geometry"]).buffer(0)) for feat in tz_features]
    for name in UNIT_FILES:
        units = load_units(name)
        extent = unary_union([g for _, g in units]).buffer(0.5)
        zones = [(zid, zone) for zid, zone in zones_all if prep(extent).intersects(zone)]
        collection = build_lines(zones, units)
        out = STATIC_DATA_DIR / f"timezone_lines_{name}.geojson"
        atomic_write_json(out, collection)
        used = sorted({z for feat in collection["features"] for z in (feat["properties"]["from"], feat["properties"]["to"])})
        print(f"{name}: {len(collection['features'])} line pieces between zones {used}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    main(sys.argv[1])
