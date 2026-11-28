"""Fetches the real, current Senedd Cymru (Welsh Parliament) constituency
boundaries -- effective for the 2026 Senedd election, the first held
under the Senedd Cymru (Members of the Senedd) Act 2024's reform: 96
members elected from just 16 real six-member constituencies via closed-
list D'Hondt PR, replacing the old 40-constituency + 5-region Additional
Member System used 1999-2021. There is deliberately only ONE real
geometry here (unlike Scotland's own two-real-layer AMS build) -- Wales's
reform abolished the separate regional tier entirely, so a single
16-constituency map is the complete real picture, not a simplification.

Source: ONS Open Geography Portal's own explicitly-dated "Senedd Cymru
Constituencies (May 2026) Boundaries WA BGC" dataset (item
de9eae7b7f674e83875573e85bef7e0c), found via the portal's own search API
-- same real lesson Scotland's own boundary build learned the hard way
(see build_scotland_parliament_boundaries.py's own docstring): prefer an
explicitly-dated portal dataset by name over any government service that
merely looks "live," since a live service isn't automatically synced to
the newest legally-effective boundary set.

Usage:
  python -m ingestion.build_senedd_boundaries
"""
from __future__ import annotations

import json

import geopandas as gpd
import httpx

SIMPLIFY_TOLERANCE_DEG = 0.003  # ~250m -- web-map weight, not survey precision, same as Scotland's own
DOWNLOAD_URL = "https://open-geography-portalx-ons.hub.arcgis.com/api/download/v1/items/de9eae7b7f674e83875573e85bef7e0c/geojson?layers=0"
OUT_PATH = "app/static/data/senedd_constituencies.geojson"


def build() -> None:
    resp = httpx.get(DOWNLOAD_URL, timeout=60.0, follow_redirects=True)
    resp.raise_for_status()
    gdf = gpd.read_file(json.dumps(resp.json()))
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:27700")
    gdf = gdf.to_crs("EPSG:4326")
    gdf["geometry"] = gdf["geometry"].simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True).buffer(0)
    features = [
        {
            "type": "Feature",
            "id": row["SENC26CD"],
            "properties": {"name": row["SENC26NM"]},
            "geometry": row["geometry"].__geo_interface__,
        }
        for _, row in gdf.iterrows()
    ]
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": features}, f, ensure_ascii=False)
    print(f"Wrote {OUT_PATH} ({len(features)} features)")


if __name__ == "__main__":
    build()
