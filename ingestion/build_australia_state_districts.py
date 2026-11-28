"""Builds the state-election district boundaries for South Australia and Victoria:

  app/static/data/australia_sa_districts.geojson    47 House of Assembly districts (2026 boundaries)
  app/static/data/australia_vic_districts.geojson   88 Legislative Assembly districts (2022 boundaries)

South Australia: "State Electorates 2026" from data.sa.gov.au (Electoral Districts
Boundaries Commission determination; GeoJSON, CC BY) --
https://www.dptiapps.com.au/dataportal/StateElectorates2026_geojson.zip ; the 47
names match the Electoral Commission of South Australia's (ECSA) results.

Victoria: Vicmap Admin "State Assembly 2022" layer (WFS layer
open-data-platform:state_assembly_2022 at https://opendata.maps.vic.gov.au/geoserver/wfs,
CC BY 4.0) -- the districts in force for the Victorian Electoral Commission's (VEC)
2022 election and the November 2026 election (the VEC lists 88 districts).

Each feature's id is the district's name as a slug (the ECSA and VEC results are
joined by exact name; the build stops on any name that does not match one-to-one).

Usage: python -m ingestion.build_australia_state_districts <sa geojson> <vic geojson>
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.geometry.polygon import orient

from ingestion.atomic_write import atomic_write_json

DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def title_name(name: str) -> str:
    """'MOUNT GAMBIER' -> 'Mount Gambier', 'MACKILLOP' -> 'MacKillop' is restored from the results' own spelling."""
    return name.title()


def _tolerance(area_deg2: float) -> float:
    return 0.0003 if area_deg2 < 0.01 else 0.001 if area_deg2 < 0.1 else 0.004 if area_deg2 < 1 else 0.01


def _features(raw_features, name_of, jurisdiction, display_names):
    out = []
    for f in raw_features:
        raw_name = name_of(f["properties"])
        display = display_names.get(raw_name.casefold())
        if display is None:
            raise SystemExit(f"{jurisdiction}: boundary district {raw_name!r} has no match in the results")
        geom = shape(f["geometry"]).buffer(0)
        simple = geom.simplify(_tolerance(geom.area), preserve_topology=True)
        polys = list(simple.geoms) if isinstance(simple, MultiPolygon) else [simple]
        polys = [orient(p, sign=-1.0) for p in polys if isinstance(p, Polygon) and not p.is_empty]
        out.append({
            "type": "Feature", "id": slug(display),
            "properties": {"id": slug(display), "name": display, "state": jurisdiction},
            "geometry": mapping(MultiPolygon(polys)),
        })
    out.sort(key=lambda f: f["properties"]["name"])
    return out


def build(sa_path: Path, vic_path: Path, sa_names: dict[str, str], vic_names: dict[str, str]) -> None:
    sa = json.loads(sa_path.read_text(encoding="utf-8"))
    vic = json.loads(vic_path.read_text(encoding="utf-8"))
    sa_f = _features(sa["features"], lambda p: p["electorate"], "SA", sa_names)
    vic_f = _features(vic["features"], lambda p: p["district"], "VIC", vic_names)
    if len(sa_f) != 47 or {f["id"] for f in sa_f} != {slug(n) for n in sa_names.values()}:
        raise SystemExit("SA districts do not match the 47 in the results")
    if len(vic_f) != 88 or {f["id"] for f in vic_f} != {slug(n) for n in vic_names.values()}:
        raise SystemExit("VIC districts do not match the 88 in the results")
    atomic_write_json(DATA_DIR / "australia_sa_districts.geojson", {"type": "FeatureCollection", "features": sa_f})
    atomic_write_json(DATA_DIR / "australia_vic_districts.geojson", {"type": "FeatureCollection", "features": vic_f})
    print(f"wrote {len(sa_f)} SA and {len(vic_f)} VIC districts")


if __name__ == "__main__":
    # the display names come from the results files the other builders wrote
    sa_res = json.loads((DATA_DIR / "australia_sa_election_results.json").read_text(encoding="utf-8"))
    vic_res = json.loads((DATA_DIR / "australia_vic_election_results.json").read_text(encoding="utf-8"))
    sa_names = {d["name"].casefold(): d["name"] for d in sa_res["districts"].values()}
    vic_names = {n["name"].casefold(): n["name"] for n in vic_res["districtList"]}
    build(Path(sys.argv[1]), Path(sys.argv[2]), sa_names, vic_names)
