"""Adds the CBS's seventh district, Judea and Samaria (the West Bank), to Israel's district boundaries.

Natural Earth's six Israeli districts stop at the Green Line, yet the CBS counts a seventh district, Judea and Samaria, and Israelis living there vote in the Knesset election, so its votes are real and
belong on the map. The shape is the union of the Palestinian Central Bureau of Statistics' West Bank governorates already in app/static/data/com_palestine_units.geojson (Gaza's five governorates are
left out; so is the Jerusalem governorate, which the CBS counts in its Jerusalem district and which is added to that district's shape instead, minus anything the six shapes already cover). The
shape is marked `disputed`, so the map draws it with a dashed border like Kosovo and Russia's annexed Ukrainian regions: internationally disputed territory, not a recognised Israeli district.

  python -m ingestion.build_israel_west_bank      # idempotent: rewrites app/static/data/israel_regions.geojson with the seventh shape
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import shapely.geometry as sg
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from ingestion.atomic_write import atomic_write_json

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
REGIONS = DATA / "israel_regions.geojson"
UNITS = DATA / "com_palestine_units.geojson"
WEST_BANK_ID = "ISR-JS"
WEST_BANK_NAME = "Judea and Samaria"
JERUSALEM_ID = "ISR-3058"
GAZA_UNITS = {"PS-GZA*", "PS-DEB", "PS-KYS", "PS-NGZ", "PS-RFH"}
JERUSALEM_UNIT = "PS-JEM"
SIMPLIFY = 0.008
GAP = 0.006                      # the two boundary sets disagree by up to this many degrees (about 600 m): slivers narrower than it are closed, not left as holes along the border
MIN_PART = 0.004                 # square degrees: a detached fragment smaller than this is a sliver of the boundary mismatch, not a place
MIN_HOLE = 0.002


def _tidy(geom):
    """Drops detached slivers and tiny holes so the outline is one clean shape."""
    parts = [g for g in (geom.geoms if geom.geom_type == "MultiPolygon" else [geom]) if g.area >= MIN_PART]
    parts = [sg.Polygon(g.exterior, [r for r in g.interiors if sg.Polygon(r).area >= MIN_HOLE]) for g in parts]
    return unary_union(parts)


def _cw(geom):
    return orient(geom, sign=-1.0) if geom.geom_type == "Polygon" else sg.MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])


def _feature(shape_id: str, name: str, geom, **extra) -> dict:
    return {"type": "Feature", "id": shape_id, "properties": {"id": shape_id, "name": name, **extra}, "geometry": sg.mapping(_cw(geom))}


def add_west_bank(regions: dict, units: dict) -> dict:
    by_id = {f["id"]: sg.shape(f["geometry"]) for f in units["features"]}
    kept = [f for f in regions["features"] if f["id"] != WEST_BANK_ID]
    israel = unary_union([sg.shape(f["geometry"]) for f in kept])
    governorates = unary_union([g for unit, g in by_id.items() if unit not in GAZA_UNITS and unit != JERUSALEM_UNIT]).buffer(GAP).buffer(-GAP)
    # Close the sliver between the West Bank and the six districts (the boundaries come from different sources), then take what the six shapes do not already cover.
    seam = governorates.buffer(GAP).intersection(israel.buffer(GAP)).difference(israel)
    west_bank = _tidy(unary_union([governorates, seam]).difference(israel))
    jerusalem_add = _tidy(by_id[JERUSALEM_UNIT].buffer(GAP).buffer(-GAP).difference(israel).difference(west_bank))
    out = []
    for f in kept:
        if f["id"] == JERUSALEM_ID and not jerusalem_add.is_empty and not f["properties"].get("eastJerusalemAdded"):
            merged = _tidy(unary_union([sg.shape(f["geometry"]), jerusalem_add]).buffer(GAP).buffer(-GAP)).simplify(0.01, preserve_topology=True)
            f = _feature(JERUSALEM_ID, f["properties"]["name"], merged, eastJerusalemAdded=True)
        out.append(f)
    out.append(_feature(WEST_BANK_ID, WEST_BANK_NAME, west_bank.simplify(SIMPLIFY, preserve_topology=True), disputed=True))
    return {"type": "FeatureCollection", "features": out}


def main() -> int:
    regions = json.loads(REGIONS.read_text(encoding="utf-8"))
    units = json.loads(UNITS.read_text(encoding="utf-8"))
    updated = add_west_bank(regions, units)
    atomic_write_json(REGIONS, updated)
    print(f"{len(updated['features'])} district shapes written to {REGIONS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
