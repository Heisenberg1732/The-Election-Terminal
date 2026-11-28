"""Trims the Russia map files for faster loading: coordinates rounded to 1e-4 degrees (~11 m, invisible at any zoom the map offers)
and, for the country silhouette (shown only for a moment before the district map), a coarser outline. Idempotent: running it again
changes nothing. Winding is kept clockwise for d3 and every shape stays valid.

Usage: python -m ingestion.optimize_russia_geometry
"""
from __future__ import annotations

import json
from pathlib import Path

import shapely
from shapely.geometry import mapping, shape

from ingestion.atomic_write import atomic_write_json
from ingestion.rebuild_russia_districts_from_law import wind_for_d3

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
GRID = 1e-4
# file -> extra simplification tolerance (degrees); 0 = rounding only
FILES = {"russia_districts.geojson": 0, "russia_regions.geojson": 0, "russia_annexed_regions.geojson": 0, "russia_country.geojson": 0.03}


def main() -> None:
    for name, tol in FILES.items():
        path = DATA / name
        fc = json.loads(path.read_text(encoding="utf-8"))
        before = path.stat().st_size
        for f in fc["features"]:
            g = shape(f["geometry"])
            if tol:
                g = g.simplify(tol, preserve_topology=True)
            g = shapely.set_precision(wind_for_d3(g), GRID)
            f["geometry"] = mapping(wind_for_d3(g))
        atomic_write_json(path, fc)
        print(f"{name}: {before // 1024} KB -> {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
