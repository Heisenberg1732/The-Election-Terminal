"""The only bodies of water the U.S. state maps show: those the size of Lake Okeechobee or larger (owner, 2026-12-23) -- Great Salt Lake, Lake Pontchartrain and Lake Okeechobee. Everything
smaller stays county land.

The 1:500,000 county boundaries run straight across all three, so a county or parish map paints them in a party colour. Source: the Census Bureau's own TIGER/Line Area Hydrography
(AREAWATER) for each county the lake touches -- the polygons named for the lake (not canals), joined across county lines, plus (Okeechobee) the lake's own unnamed water polygons that touch them,
its open water being split into unnamed pieces by county. Small separate pieces and holes under 0.3 square kilometres are dropped; the rest is simplified for the web.

Written to app/static/data/state_lakes.geojson (one feature per lake: name, state_fips). static/js/state_lakes.js paints it the colour of the map's own water, app/geo/land_only.py cuts it out of the
county shapes, and the 3D Population Map leaves it at ground level. To add a lake, add a row to LAKES with the counties it touches.

Run: python -m ingestion.build_state_lakes [--work DIR]    (downloads the Census files into DIR, default data/boundaries/census_areawater)
then python -m ingestion.apply_county_water --apply       (a lake added later: the county shapes already held; on the server too)
"""
from __future__ import annotations

import argparse
import urllib.request
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
VINTAGE = "2024"
CLIENT = "Mozilla/5.0 ElectionTerminal/1.0"

# name, state FIPS, the text the Census gives the lake (FULLNAME), the counties its water lies in, a box around it (west, south, east, north), whether to take unnamed water touching it,
# and the smallest separate piece kept (square kilometres: Great Salt Lake's name is also on ponds around its shore)
LAKES = [
    ("Lake Pontchartrain", "22", "Pontchartrain", ["22103", "22071", "22051", "22089", "22095", "22105"], (-90.6, 29.9, -89.6, 30.5), False, 1.0),
    ("Lake Okeechobee", "12", "Okeechobee", ["12099", "12093", "12043", "12051", "12085"], (-81.2, 26.6, -80.5, 27.3), True, 1.0),
    ("Great Salt Lake", "49", "Great Salt Lk", ["49003", "49011", "49035", "49045", "49057"], (-113.2, 40.6, -111.9, 41.8), False, 100.0),
]
MIN_HOLE_KM2 = 0.3
SIMPLIFY = 0.0006      # degrees, about 65 m


def fetch(county: str, work: Path) -> Path:
    target = work / f"tl_{VINTAGE}_{county}_areawater.zip"
    if not target.exists():
        request = urllib.request.Request(f"https://www2.census.gov/geo/tiger/TIGER{VINTAGE}/AREAWATER/{target.name}", headers={"User-Agent": CLIENT})
        with urllib.request.urlopen(request, timeout=120) as response:
            target.write_bytes(response.read())
    return target


def build(work: Path) -> dict:
    import geopandas as gpd
    import pandas as pd
    from shapely import set_precision
    from shapely.geometry import MultiPolygon, Polygon, box
    from shapely.ops import unary_union

    def km2(geometry) -> float:
        return float(gpd.GeoSeries([geometry], crs=4269).to_crs(5070).area.iloc[0]) / 1e6

    features = []
    for name, state, text, counties, bbox, with_unnamed, min_part in LAKES:
        frame = pd.concat([gpd.read_file(fetch(county, work)) for county in counties])
        frame = frame[frame.geometry.intersects(box(*bbox))]
        named = frame[frame["FULLNAME"].fillna("").str.contains(text) & (frame["MTFCC"] != "H3020")]      # not the canals and evaporation ponds that carry the lake's name
        assert len(named), f"no Census water polygon is named {text}"
        lake = unary_union(list(named.geometry.values))
        if with_unnamed:
            pool = frame[frame["FULLNAME"].isna() & frame["MTFCC"].isin(["H2030", "H3010"])]
            for _ in range(4):
                touching = pool[pool.geometry.intersects(lake.buffer(0.0003))]
                lake = unary_union([lake] + list(touching.geometry.values))
        parts = []
        for part in (lake.geoms if isinstance(lake, MultiPolygon) else [lake]):
            if not isinstance(part, Polygon) or km2(part) < min_part:
                continue
            holes = [ring for ring in part.interiors if km2(Polygon(ring)) >= MIN_HOLE_KM2]
            part = Polygon(part.exterior, holes).simplify(SIMPLIFY, preserve_topology=True)
            if not part.is_empty:
                parts.append(part)
        shape = set_precision(unary_union(parts).buffer(0), 0.0001)      # to the four decimals written, and still a sound outline (the county cut and the 3D map need one)
        assert 1000 < km2(shape) < 5000, f"{name}: {km2(shape):.0f} sq km is not a plausible lake"
        geometry = shape.__geo_interface__

        def rounded(value):
            return [rounded(item) for item in value] if isinstance(value, (list, tuple)) else round(value, 4)

        geometry = {"type": geometry["type"], "coordinates": rounded(geometry["coordinates"])}
        features.append({"type": "Feature", "properties": {"name": name, "state_fips": state, "area_km2": round(km2(shape))}, "geometry": geometry})
    return {"type": "FeatureCollection", "features": features}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", default=str(ROOT / "data" / "boundaries" / "census_areawater"))
    args = parser.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    data = build(work)
    atomic_write_json(ROOT / "app" / "static" / "data" / "state_lakes.geojson", data)
    for feature in data["features"]:
        print(feature["properties"])


if __name__ == "__main__":
    main()
