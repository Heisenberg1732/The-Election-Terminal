"""Fetches the real British Columbia provincial electoral district (riding)
boundaries -- the 2023 Redistribution map, in effect for the real 2024
general election (see build_bc_election_results.py's own real per-riding
results, joined to this same real map).

Source: Represent Civic Information API (represent.opennorth.ca), a public
mirror of real Elections BC boundary data -- confirmed live 2026-10-06:
boundary-set "british-columbia-electoral-districts-2023-redistribution"
(authority "Her Majesty the Queen in Right of British Columbia", source
https://catalogue.data.gov.bc.ca/dataset/provincial-electoral-districts-electoral-boundaries-redistribution-2023,
last_updated 2023-03-29), exactly 93 real ridings -- the real number of BC
seats in both the 2024 general election and the current Legislative
Assembly.

Two real calls, joined by each riding's own real name (the bulk
`simple_shape` endpoint below returns real, web-simplified geometry keyed
only by name, not by the real 3-letter abbreviation code this app needs to
join against build_bc_election_results.py's own real ED_ABBREVIATION column
-- the per-boundary listing endpoint has that code but not the geometry, so
both are fetched and joined rather than guessing one from the other):
  - /boundaries/<set>/simple_shape -- real, pre-simplified geometry for
    all 93 ridings in one response (web-map weight, not survey precision,
    same convention as every other boundary builder in this app).
  - /boundaries/<set>/?limit=200 -- real {name, external_id} pairs (the
    external_id is each riding's own real Elections BC abbreviation, e.g.
    "ABM" for Abbotsford-Mission).

Each riding is then clipped to BC's own real dry-land shape (see
clip_to_real_land's own docstring) -- real, confirmed bug (2026-10-07):
Represent's own ridings are real LEGAL jurisdiction boundaries, not
dry-land shapes, the same real class of issue Rhode Island's own towns
had (see refine_ri_coastline_noaa.py's module docstring) -- confirmed
live by measuring the real ridings' own combined area against BC's own
real land outline (canada_provinces.geojson): ~9% of the ridings' own
combined area fell outside real BC land entirely, i.e. real coastal
ridings claiming real adjacent strait/channel water out past the real
shoreline. Not NOAA-CUSP precision (Canada isn't in NOAA's own coverage)
-- canada_provinces.geojson's own real land outline (44 real distinct
land pieces: the mainland plus every real named island, Vancouver
Island/Haida Gwaii/the Gulf Islands all present) is real, already-fetched
land data, reused here rather than a second, BC-specific hydrography
fetch.

Usage:
  python -m ingestion.build_bc_boundaries
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import shape as shapely_shape
from shapely.ops import unary_union

BOUNDARY_SET = "british-columbia-electoral-districts-2023-redistribution"
BASE_URL = "https://represent.opennorth.ca"
STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC_DATA_DIR / "bc_ridings.geojson"
CANADA_PROVINCES_PATH = STATIC_DATA_DIR / "canada_provinces.geojson"
EXPECTED_RIDING_COUNT = 93
# A clipped riding losing more than this fraction of its own original real
# area would mean the land mask and the riding data disagree about where
# BC actually is (a real bug to investigate, not something to silently
# accept) -- every real BC riding's own true land share is well under this
# even for the most water-heavy real coastal ones (confirmed live).
MAX_AREA_LOSS_FRACTION = 0.95


def fetch_shapes() -> dict[str, dict]:
    """Real {name: simple_shape geometry} for all 93 ridings in one call."""
    resp = requests.get(f"{BASE_URL}/boundaries/{BOUNDARY_SET}/simple_shape", timeout=120.0)
    resp.raise_for_status()
    objects = resp.json()["objects"]
    return {obj["name"]: obj["simple_shape"] for obj in objects}


def fetch_external_ids() -> dict[str, str]:
    """Real {name: external_id} for all 93 ridings (external_id is each
    riding's own real Elections BC 3-letter abbreviation)."""
    resp = requests.get(f"{BASE_URL}/boundaries/{BOUNDARY_SET}/", params={"limit": 200}, timeout=60.0)
    resp.raise_for_status()
    return {obj["name"]: obj["external_id"] for obj in resp.json()["objects"]}


def load_bc_land_union():
    """BC's own real dry-land shape (mainland + every real island), from
    canada_provinces.geojson's own "british_columbia" feature -- see
    module docstring for why this (not a fresh NOAA/hydrography fetch) is
    the real land reference used to clip each riding."""
    with open(CANADA_PROVINCES_PATH, encoding="utf-8") as f:
        provinces = json.load(f)
    bc_feature = next((f for f in provinces["features"] if f["id"] == "british_columbia"), None)
    if bc_feature is None:
        raise RuntimeError(f"No 'british_columbia' feature found in {CANADA_PROVINCES_PATH} -- aborting, not guessing")
    return shapely_shape(bc_feature["geometry"])


def clip_to_real_land(name: str, geometry: dict, land_union) -> dict:
    """One riding's own real geometry, clipped to BC's own real land (see
    module docstring) -- same `old_geom.intersection(real_land)` approach
    as refine_ri_coastline_noaa.py's own town-level fix, safe for the same
    reason: a riding's own original polygon already stops exactly at its
    real neighbors' lines and the real BC/Alberta/Yukon/NWT/Washington
    State border, water jurisdiction or not, so intersecting with real
    land only ever removes area that was never real dry land within that
    same riding to begin with -- it can never reach into a neighboring
    riding's own real land.
    """
    original = shapely_shape(geometry)
    clipped = original.intersection(land_union)
    if clipped.geom_type == "GeometryCollection":
        # A degenerate intersection (shapes barely touching) can return a
        # mix of dimensions -- only the real polygonal part is real land.
        clipped = unary_union([g for g in clipped.geoms if g.geom_type in ("Polygon", "MultiPolygon")])
    if clipped.is_empty:
        raise RuntimeError(f"{name}: clipped to real BC land came back empty -- aborting, not guessing")
    area_loss_fraction = 1 - (clipped.area / original.area)
    if area_loss_fraction > MAX_AREA_LOSS_FRACTION:
        raise RuntimeError(
            f"{name}: lost {area_loss_fraction:.0%} of its own real area after clipping to real BC "
            f"land -- land mask and riding data disagree about where BC actually is; aborting, not guessing"
        )
    return json.loads(gpd.GeoSeries([clipped], crs=4326).to_json())["features"][0]["geometry"]


def build_and_write_all() -> None:
    shapes_by_name = fetch_shapes()
    external_ids_by_name = fetch_external_ids()

    if len(shapes_by_name) != EXPECTED_RIDING_COUNT or len(external_ids_by_name) != EXPECTED_RIDING_COUNT:
        raise RuntimeError(
            f"Expected the real {EXPECTED_RIDING_COUNT} BC ridings from both real "
            f"Represent endpoints, got {len(shapes_by_name)} shapes / "
            f"{len(external_ids_by_name)} external_ids -- aborting rather than "
            f"writing an incomplete map silently"
        )
    if shapes_by_name.keys() != external_ids_by_name.keys():
        missing = shapes_by_name.keys() ^ external_ids_by_name.keys()
        raise RuntimeError(f"Riding name mismatch between the two real endpoints: {missing}")

    land_union = load_bc_land_union()

    features = []
    for name, geometry in shapes_by_name.items():
        external_id = external_ids_by_name[name]
        clipped_geometry = clip_to_real_land(name, geometry, land_union)
        features.append({
            "type": "Feature",
            "id": external_id,
            "properties": {"id": external_id, "name": name},
            "geometry": clipped_geometry,
        })

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": features}, f, ensure_ascii=False)
    print(f"Wrote {OUT_PATH} ({len(features)} ridings, clipped to real BC land)")


if __name__ == "__main__":
    build_and_write_all()
