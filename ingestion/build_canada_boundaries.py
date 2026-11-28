"""Fetches real Canadian province/territory boundaries for a plain
"click into Canada, see its 13 real provinces and territories"
geography shell -- explicitly no election data of any kind (no
parties, dates, seats, or results), per the request this was built
from.

Source: click_that_hood's own public "canada.geojson" (a community-
maintained mirror of public CartoDB-hosted boundary data) --
https://raw.githubusercontent.com/codeforgermany/click_that_hood/main/public/data/canada.geojson
confirmed live 2026-10-05: exactly 13 real features, one per real
province/territory, no more, no fewer, each with a real, correct name.
Same "public, pre-converted GeoJSON mirror" convention this app
already uses for Senedd's own ONS-sourced boundaries (see
build_senedd_boundaries.py's own docstring). Statistics Canada's own
official 2021 Census boundary-file page is real but sits behind a
Cloudflare bot challenge that blocked every direct fetch attempt from
this app's own network (2026-10-05, confirmed by direct request, not
assumed) -- this community mirror is used instead for this geography-
only shell; revisit with StatCan's own official file if/when real
Canadian election data is ever added here.

No separate country-outline file is built -- Canada (id "CAN") already
exists in app/static/data/world_countries_detailed.geojson, reused
directly the same way NZ's own world-map entry reuses its own real NZL
feature rather than building a redundant nz_country.geojson.

Usage:
  python -m ingestion.build_canada_boundaries
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import geopandas as gpd
import requests
import topojson as tp
from shapely.geometry import MultiPolygon
from shapely.geometry.polygon import orient

SOURCE_URL = "https://raw.githubusercontent.com/codeforgermany/click_that_hood/main/public/data/canada.geojson"
# Web-map weight, not survey precision -- coarser than Spain's/Senedd's
# own SIMPLIFY_TOLERANCE_DEG since Canada's own real landmass/coastline
# is vastly larger and this shell carries no result data to need
# precision for.
SIMPLIFY_TOLERANCE_DEG = 0.01
STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
EXPECTED_UNIT_COUNT = 13

# Yukon dropped "Territory" from its own real official name in 2003 --
# the source dataset's own "Yukon Territory" label predates that; only
# the display name is corrected here, the real geometry is untouched.
NAME_CORRECTIONS = {"Yukon Territory": "Yukon"}


def _slug(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")


def _rewind_for_d3(geom):
    """Same real fix as build_sweden_results.py's own _rewind_for_d3/
    build_quebec_boundaries.py's own identical copy -- see either one's
    own docstring for the real bug this corrects. Confirmed live here
    too (2026-10-07): Nunavut's own feature still had the real
    whole-globe d3.geoBounds() bug even after the topology-preserving
    simplify above -- topojson's own arc-sharing fixes neighboring
    provinces drifting apart at a shared border, but says nothing about
    which SPHERICAL direction each ring winds, so this is still needed
    as its own separate step, applied to every real province here (not
    just Nunavut) since buffer(0) can itself flip a ring's winding."""
    if geom.geom_type == "Polygon":
        return orient(geom, sign=-1.0)
    if geom.geom_type == "MultiPolygon":
        return MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])
    return geom


def fetch_raw_geojson() -> dict:
    resp = requests.get(SOURCE_URL, timeout=60.0)
    resp.raise_for_status()
    # Decoded explicitly as UTF-8 rather than resp.json() -- same real
    # charset-guessing gotcha confirmed against IGN's own feed while
    # building Spain's boundaries (see build_spain_boundaries.py's own
    # fetch_provincia_level_features docstring); applied here too as a
    # defensive default even though this source's own names are all
    # plain ASCII.
    return json.loads(resp.content.decode("utf-8"))


def build_and_write_all() -> None:
    raw_geojson = fetch_raw_geojson()
    features = raw_geojson.get("features", [])
    if len(features) != EXPECTED_UNIT_COUNT:
        raise RuntimeError(
            f"Expected the real {EXPECTED_UNIT_COUNT} Canadian provinces/territories, "
            f"got {len(features)} -- aborting rather than writing an incomplete or "
            f"unexpected map silently"
        )

    gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    # Real, confirmed bug (2026-10-07, user-reported "giant gap between
    # Northwest Territories and Alberta"): gdf.geometry.simplify() runs
    # PER FEATURE, independently -- it has no idea Alberta's own northern
    # edge and NWT's own southern edge are real, SHARED border, so each
    # one gets simplified to a slightly different line, opening a real
    # (if thin) gap right along that real shared border once rendered.
    # Fixed by building a real Topology first (topojson's own "arcs" are
    # each shared border's own single, real line, referenced by both
    # neighboring real provinces) and simplifying THAT instead -- a
    # shared arc only ever gets simplified once, so neighboring real
    # provinces can never drift apart at their own real shared edge.
    topo = tp.Topology(gdf, prequantize=False, toposimplify=SIMPLIFY_TOLERANCE_DEG, prevent_oversimplify=True)
    simplified_gdf = topo.to_gdf()
    simplified_gdf["geometry"] = simplified_gdf.geometry.buffer(0).apply(_rewind_for_d3)

    out_features = []
    for _, row in simplified_gdf.iterrows():
        name = NAME_CORRECTIONS.get(row["name"], row["name"])
        unit_id = _slug(name)
        out_features.append({
            "type": "Feature",
            "id": unit_id,
            "properties": {"id": unit_id, "name": name},
            "geometry": row.geometry.__geo_interface__,
        })

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    provinces_geojson = {"type": "FeatureCollection", "features": out_features}
    out_path = STATIC_DATA_DIR / "canada_provinces.geojson"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(provinces_geojson, f, ensure_ascii=False)
    print(f"Wrote canada_provinces.geojson ({len(out_features)} provinces/territories)")


if __name__ == "__main__":
    build_and_write_all()
