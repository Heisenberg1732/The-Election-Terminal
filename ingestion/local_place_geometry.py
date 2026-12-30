"""Outlines for a city's election map (ingestion/build_*_mayor.py): neighbours keep one shared border, and rings are wound the way D3 reads them."""

import json
import time
from pathlib import Path

import shapely
from shapely.geometry import MultiPolygon, Polygon, mapping
from shapely.geometry.polygon import orient
from shapely.strtree import STRtree

SIMPLIFY_DEGREES = 0.0001          # about 10 m: a city is drawn far closer than a state
MIN_PART_AREA = 1e-7               # square degrees (about 1,000 m2): smaller pieces are slivers left by clipping


def polygons(geometry) -> list[Polygon]:
    return [p for p in shapely.get_parts(geometry) if isinstance(p, Polygon)]


def county_blocks(state_fips: str, counties: list[str]) -> list[tuple[float, float, int]]:
    """(longitude, latitude, 2020 Census residents) of every lived-in block of those counties, at the block's internal point. Asked a few thousand at a time:
    the server drops a whole state's worth in one answer."""
    import requests

    from ingestion.load_municipal_population import TIGER_2020_BLOCKS

    wanted = ",".join(f"'{c}'" for c in counties)
    rows: list[tuple[float, float, int]] = []
    offset = 0
    while True:
        for attempt in range(4):
            try:
                response = requests.get(TIGER_2020_BLOCKS, params={"where": f"STATE='{state_fips}' AND COUNTY IN ({wanted}) AND POP100>0", "outFields": "INTPTLON,INTPTLAT,POP100",
                                                                   "returnGeometry": "false", "orderByFields": "OBJECTID", "resultOffset": offset, "resultRecordCount": 5000, "f": "json"},
                                        headers={"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}, timeout=(10, 240))
                break
            except requests.ConnectionError:           # the server drops a long download now and then
                if attempt == 3:
                    raise
                time.sleep(10 * (attempt + 1))
        response.raise_for_status()
        data = response.json()
        if data.get("error") or "features" not in data:
            raise ValueError("Incomplete Census 2020 block response")
        rows += [(float(f["attributes"]["INTPTLON"]), float(f["attributes"]["INTPTLAT"]), int(f["attributes"]["POP100"])) for f in data["features"]]
        offset += len(data["features"])
        if not data["features"] or not data.get("exceededTransferLimit"):
            return rows


def residents(work: Path, state_fips: str, counties: list[str], geometries: dict[str, shapely.Geometry]) -> dict[str, int]:
    """{key: 2020 Census residents of the blocks whose internal point lies in that area} -- the figures behind the 3D map's heights. The blocks of the city's counties
    are fetched from TIGERweb once and kept in WORK/blocks.json."""
    saved = work / "blocks.json"
    if not saved.exists():
        saved.write_text(json.dumps(county_blocks(state_fips, counties)), encoding="utf-8")
    rows = json.loads(saved.read_text(encoding="utf-8"))
    keys = list(geometries)
    inside = STRtree([geometries[k] for k in keys]).query([shapely.Point(lon, lat) for lon, lat, _ in rows], predicate="intersects")
    totals, counted = dict.fromkeys(keys, 0), set()
    for block, area in zip(*inside):
        if block not in counted:                       # a point on a shared border is counted once
            counted.add(block)
            totals[keys[area]] += rows[block][2]
    return totals


def city_shapes(geometries: dict[str, shapely.Geometry], minimum: float = MIN_PART_AREA) -> dict[str, dict]:
    """{key: GeoJSON geometry}. Simplified together, so no gap or overlap opens between neighbours."""
    keys = list(geometries)
    simplified = shapely.coverage_simplify([geometries[k] for k in keys], SIMPLIFY_DEGREES)
    out = {}
    for key, geometry in zip(keys, simplified):
        parts = polygons(shapely.set_precision(shapely.make_valid(geometry), 1e-5))
        kept = [p for p in parts if p.area >= minimum] or sorted(parts, key=lambda p: p.area)[-1:]
        if not kept:
            raise SystemExit(f"{key}: no outline left")
        wound = [orient(p, sign=-1.0) for p in kept]                      # d3 wants exterior rings clockwise
        out[key] = mapping(wound[0] if len(wound) == 1 else MultiPolygon(wound))
    return out
