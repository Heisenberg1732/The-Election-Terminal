"""Fetches the real, CURRENT Scottish Parliament constituency and region
boundaries -- effective 7 May 2026, the date of the 2026 Scottish
Parliament election, following the Boundary Commission for Scotland's
Second Periodic Review -- from the ONS Open Geography Portal:
  - "Scottish Parliamentary Constituencies (May 2026) Boundaries SC BGC"
    (item acdfde9b42ae4462b5837c130d8f9456, 73 real features, codes
    S16000151-S16000223)
  - "Scottish Parliamentary Regions (May 2026) Boundaries SC BGC"
    (item df8297765dd04c469c33b0c34adac822, 8 real features, codes
    S17000021-S17000028)
found via the portal's own search API (hub.arcgis.com/api/search/v1/
collections/dataset/items?q=...), not by guessing an item id.

IMPORTANT, a real mistake this replaced (2026-09-03): an earlier version
of this script pulled from the Scottish Government's own live ArcGIS
service (maps.gov.scot/.../AdministrativeElectoral/MapServer) instead --
that service turned out to still be serving the OLD (pre-2026, 1999-2026)
boundary set despite being the "current" live government service (e.g. it
has "Airdrie and Shotts", not the real 2026 seat's actual name "Airdrie";
old GSS codes S16000074-150 / S17000011-020, not the real new
S16000151-223 / S17000021-028 ranges) -- confirmed wrong by cross-
checking a real, specific known rename (Airdrie and Shotts -> Airdrie)
against Wikipedia and the Boundary Commission's own Second Review
documentation. Government "live" services aren't automatically synced to
the newest legally-effective boundary set; the ONS Open Geography Portal's
own explicitly-dated "(May 2026)" dataset is the real, current, correctly-
labeled one and should be preferred by name/date over an assumed-current
live service whenever both exist.

Usage:
  python -m ingestion.build_scotland_parliament_boundaries
"""
from __future__ import annotations

import json

import geopandas as gpd
import httpx

SIMPLIFY_TOLERANCE_DEG = 0.003  # ~250m at Scotland's latitude -- web-map weight, not survey precision

_DOWNLOAD_URL = "https://open-geography-portalx-ons.hub.arcgis.com/api/download/v1/items/{item_id}/geojson?layers=0"


def _fetch(item_id: str) -> gpd.GeoDataFrame:
    resp = httpx.get(_DOWNLOAD_URL.format(item_id=item_id), timeout=60.0, follow_redirects=True)
    resp.raise_for_status()
    gdf = gpd.read_file(json.dumps(resp.json()))
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:27700")
    return gdf.to_crs("EPSG:4326")


def build(item_id: str, code_field: str, name_field: str, out_path: str) -> None:
    gdf = _fetch(item_id)
    gdf["geometry"] = gdf["geometry"].simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True).buffer(0)
    features = [
        {
            "type": "Feature",
            "id": row[code_field],
            "properties": {"name": row[name_field]},
            "geometry": row["geometry"].__geo_interface__,
        }
        for _, row in gdf.iterrows()
    ]
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": features}, f)
    print(f"Wrote {out_path} ({len(features)} features)")


if __name__ == "__main__":
    build(
        "acdfde9b42ae4462b5837c130d8f9456", "SPC26CD", "SPC26NM",
        "app/static/data/scotland_parliament_constituencies.geojson",
    )
    build(
        "df8297765dd04c469c33b0c34adac822", "SPR26CD", "SPR26NM",
        "app/static/data/scotland_parliament_regions.geojson",
    )
