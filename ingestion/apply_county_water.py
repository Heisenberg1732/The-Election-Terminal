"""Cut the very big lakes out of the county (and New England town) geometry already in the database (owner, 2026-12-22: counties are land only).

Reads app/static/data/state_lakes.geojson (ingestion/build_state_lakes.py) through app/geo/land_only.py. It only removes: to put water back, restore
`counties.geometry_geojson` from a backup taken before it was cut, then run this. Touched: real counties (the Census county list) and, in the New England states whose state map is made of towns (TOWN_LEVEL_STATE_FIPS), the town rows; safe to
re-run (cutting water that is already gone changes nothing). The 3D Population Map looks a shape's figure up by its longitude/latitude box, so a county whose box changes gets its old figure under
the new box too (app/static/data/population; nobody lives in the water that was removed). A dry run reports what would change; --apply writes it. **Changes the database: run it again on the server
after a publish** (the population files travel with the publish).

Run: python -m ingestion.apply_county_water [--apply]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import geopandas as gpd
from shapely.geometry import shape

from app.db import SessionLocal
from app.geo.land_only import without_water
from app.geo.load_boundaries import TOWN_LEVEL_STATE_FIPS
from app.models.election import County
from ingestion.atomic_write import atomic_write_json

gpd.options.io_engine = "fiona"
ROOT = Path(__file__).resolve().parents[1]
POPULATION = ROOT / "app" / "static" / "data" / "population"
CELL = 10                 # degrees, as static/js/population_3d.js
NEAR = 0.004              # degrees: the box of a shape as served can differ this much from the stored one


def real_county_ids() -> set[str]:
    folder = ROOT / "data" / "boundaries" / "cb_us_county_500k"
    return {str(g) for g in gpd.read_file(next(folder.glob("*.shp")))["GEOID"]}


def box_key(geometry) -> tuple[str, str]:
    """(key, cell) as population_3d.js `boxKey` makes them."""
    text = [f"{value:.3f}" for value in geometry.bounds]
    west, south, east, north = map(float, text)
    return ",".join(text), f"{math.floor((west + east) / 2 / CELL)}_{math.floor((south + north) / 2 / CELL)}"


class PopulationTables:
    def __init__(self) -> None:
        self.tables: dict[str, dict] = {}
        self.changed: set[str] = set()

    def table(self, cell: str) -> dict:
        if cell not in self.tables:
            path = POPULATION / f"pop_{cell}.json"
            self.tables[cell] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return self.tables[cell]

    def figure(self, geometry):
        key, cell = box_key(geometry)
        table = self.table(cell)
        if key in table:
            return table[key]
        bounds = geometry.bounds
        near = []
        for other, value in table.items():
            gap = max(abs(float(a) - b) for a, b in zip(other.split(","), bounds))
            if gap <= NEAR:
                near.append((gap, value))
        return min(near)[1] if near else None

    def carry(self, before, after) -> str:
        """'same', 'carried' or 'none' (the old shape had no figure)."""
        key, cell = box_key(after)
        if key in self.table(cell):
            return "same"
        value = self.figure(before)
        if value is None:
            return "none"
        self.table(cell)[key] = value
        self.changed.add(cell)
        return "carried"

    def save(self) -> None:
        for cell in sorted(self.changed):
            atomic_write_json(POPULATION / f"pop_{cell}.json", self.tables[cell])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    real = real_county_ids()
    tables = PopulationTables()
    changed, outcomes, lost = 0, {"same": 0, "carried": 0, "none": 0}, []
    with SessionLocal() as db:
        for county in db.query(County).filter(County.geometry_geojson.isnot(None)).all():
            if county.fips not in real and county.state_fips not in TOWN_LEVEL_STATE_FIPS:
                continue
            geometry = shape(json.loads(county.geometry_geojson)["features"][0]["geometry"])
            if not geometry.is_valid:
                geometry = geometry.buffer(0)
            cut = without_water(county.state_fips, geometry)
            removed = geometry.area - cut.area
            if removed < 1e-5:                       # under about 0.1 square kilometres: not worth a write
                continue
            changed += 1
            outcome = tables.carry(geometry, cut)
            outcomes[outcome] += 1
            share = removed / geometry.area
            if share > 0.6:
                lost.append(f"{county.fips} {county.name}: {share:.0%} is water")
            if args.apply:
                county.geometry_geojson = gpd.GeoSeries([cut], crs=4326).to_json()
        if args.apply:
            tables.save()
            db.commit()
    print(("applied to" if args.apply else "would change"), changed, "counties and towns")
    print("population figures:", outcomes)
    for line in lost:
        print(" ", line)


if __name__ == "__main__":
    main()
