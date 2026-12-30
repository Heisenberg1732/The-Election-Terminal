"""Sourced municipal treemap sizes from Census Vintage 2025 subcounty estimates.

Use the published free CSVs, not a paid API or estimates allocated from counties.
Only SUMLEV 061 rows match this application's county-subdivision boundaries;
place totals/parts are separate summary levels and must not be counted again.
"""

from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import zipfile

import requests

from app.geo.municipal_boundaries import state_path
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/municipal_population.json"
BASE = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/cities/totals/"
STATES = ("17", "20", "26", "27", "31", "34", "36", "42", "46", "55")
KANSAS_PL = "https://www2.census.gov/programs-surveys/decennial/2020/data/01-Redistricting_File--PL_94-171/Kansas/ks2020.pl.zip"
KANSAS_2020 = 2_937_880                                                           # the 2020 Census count for the state: the blocks must add up to it
TIGER_2020_BLOCKS = "https://tigerweb.geo.census.gov/arcgis/rest/services/Census2020/tigerWMS_Census2020/MapServer/10/query"
MINNESOTA_2020 = 5_706_494                                                        # the 2020 Census count for the state: the blocks must add up to it
TIGER_2020 = "https://tigerweb.geo.census.gov/arcgis/rest/services/Census2020/Places_CouSub_ConCity_SubMCD/MapServer/1/query"


def parse_population(text: str, state_fips: str) -> dict[str, dict]:
    rows = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    required = {"SUMLEV", "STATE", "COUNTY", "COUSUB", "NAME", "POPESTIMATE2025"}
    if not required.issubset(rows.fieldnames or []):
        raise ValueError("Census population columns missing")
    result = {}
    for row in rows:
        if row["SUMLEV"] != "061":
            continue
        state, county, unit = row["STATE"].zfill(2), row["COUNTY"].zfill(3), row["COUSUB"].zfill(5)
        if state != state_fips or not (state + county + unit).isdigit():
            raise ValueError("Unexpected state or invalid Census geographic code")
        geoid = state + county + unit
        population = int(row["POPESTIMATE2025"])
        if population < 0 or geoid in result:
            raise ValueError("Invalid or duplicate Census municipal population")
        result[geoid] = {"name": row["NAME"], "population": population, "year": 2025, "kind": "estimate"}
    if not result:
        raise ValueError("Census file has no county-subdivision population")
    return result


def place_parts(text, state_fips, features):
    """Exact place-in-county identities omitted from the MCD estimate rows.

    Philadelphia is a city/county. Each NYC borough is the county portion of
    New York city, and is the county's sole MCD. Do not apportion a county total.
    """
    parts = [r for r in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))) if r["SUMLEV"] == "157" and r["STATE"].zfill(2) == state_fips]
    county_units = {}
    for f in features:
        p = f["properties"]
        county_units[p["county_fips"]] = county_units.get(p["county_fips"], 0) + 1
    result = {}
    for f in features:
        p = f["properties"]
        county = p["county_fips"][-3:]
        name = p["name"].split(" (")[0].casefold()
        candidates = [
            r
            for r in parts
            if r["COUNTY"].zfill(3) == county
            and (
                r["PLACE"].zfill(5) == p["fips"][-5:]
                and r["NAME"].casefold() == name
                or state_fips == "36"
                and p["kind"] == "borough"
                and county_units[p["county_fips"]] == 1
                and r["NAME"] == "New York city (pt.)"
            )
        ]
        if len(candidates) == 1:
            r = candidates[0]
            value = int(r["POPESTIMATE2025"])
            if value < 0:
                raise ValueError("Invalid Census place-part population")
            result[p["fips"]] = {"name": r["NAME"], "population": value, "year": 2025, "kind": "estimate", "method": "exact place-in-county identity"}
    return result


def census_counts(data, state_fips):
    if data.get("error") or data.get("exceededTransferLimit") or "features" not in data:
        raise ValueError("Incomplete Census 2020 population response")
    result = {}
    for f in data["features"]:
        row = f["attributes"]
        geoid = row["GEOID"]
        value = int(row["POP100"])
        if not geoid.startswith(state_fips) or len(geoid) != 10 or value < 0 or geoid in result:
            raise ValueError("Invalid Census 2020 population identity/count")
        result[geoid] = {"name": row["NAME"], "population": value, "year": 2020, "kind": "census_count", "sourceUrl": TIGER_2020}
    return result


def block_counts(state_fips: str) -> list[tuple[float, float, int]]:
    """(longitude, latitude, 2020 Census residents) of every lived-in Census block of the state, at the block's internal point."""
    rows: list[tuple[float, float, int]] = []
    offset = 0
    while True:
        response = requests.get(TIGER_2020_BLOCKS, params={"where": f"STATE='{state_fips}' AND POP100>0", "outFields": "INTPTLON,INTPTLAT,POP100", "returnGeometry": "false",
                                                          "orderByFields": "OBJECTID", "resultOffset": offset, "resultRecordCount": 50000, "f": "json"}, timeout=(10, 240))
        response.raise_for_status()
        data = response.json()
        if data.get("error") or "features" not in data:
            raise ValueError("Incomplete Census 2020 block response")
        rows += [(float(f["attributes"]["INTPTLON"]), float(f["attributes"]["INTPTLAT"]), int(f["attributes"]["POP100"])) for f in data["features"]]
        offset += len(data["features"])
        if not data["features"] or not data.get("exceededTransferLimit"):
            return rows


def minnesota_units() -> dict[str, dict]:
    """Minnesota's map is drawn by reporting areas, not Census subdivisions, so each area's residents are the 2020 Census blocks inside its own precincts."""
    from shapely.geometry import Point
    from shapely.strtree import STRtree

    from app.geo.minnesota_municipal_boundaries import CROSSWALK, precincts

    layer = precincts()
    crosswalk = json.loads(CROSSWALK.read_text(encoding="utf-8"))
    shapes = list(layer.geometry.make_valid())
    units = [crosswalk[f"{int(c):02d}-{str(n).zfill(4)}"] for c, n in zip(layer["countycode"], layer["pctcode"])]
    tree = STRtree(shapes)
    totals = dict.fromkeys(units, 0)
    everyone = lost = 0
    for lon, lat, residents in block_counts("27"):
        point = Point(lon, lat)
        hits = tree.query(point, predicate="intersects")
        everyone += residents
        if len(hits):
            totals[units[int(hits[0])]] += residents
        else:
            lost += residents
    if everyone != MINNESOTA_2020 or lost > everyone * 0.0005:
        raise ValueError(f"Census blocks hold {everyone} residents, {lost} outside every precinct; expected {MINNESOTA_2020}")
    return {geoid: {"population": value, "year": 2020, "kind": "census_count", "sourceUrl": TIGER_2020_BLOCKS, "method": "2020 Census blocks inside the reporting area"}
            for geoid, value in totals.items()}


def kansas_blocks(text: str) -> list[tuple[str, str, str, int, float, float]]:
    """(county, county subdivision, place, 2020 residents, longitude, latitude) of every lived-in block in the Census PL 94-171 geography file."""
    rows = []
    for line in text.splitlines():
        f = line.split("|")
        if len(f) > 93 and f[2] == "750" and int(f[90]):
            rows.append((f[14], f[17], f[29], int(f[90]), float(f[93]), float(f[92])))
    return rows


def place_blocks(blocks, features) -> tuple[dict[str, list], int]:
    """geoid -> [[longitude, latitude, residents]] for each drawn Kansas city or township, and how many residents went by position.

    A block names its own city and township. A city with precincts of its own is drawn apart from its township (county + place code), so its blocks go to
    it and never to the township as well; every other block goes to its township. A township reorganised since 2020 is no longer on the map, so only its
    blocks are placed by where they stand.
    """
    from shapely.geometry import Point, shape
    from shapely.strtree import STRtree

    ids = [f["properties"]["fips"] for f in features]
    units: dict[str, list] = {geoid: [] for geoid in ids}
    tree = None
    by_position = 0
    for county, subdivision, place, residents, lon, lat in blocks:
        geoid = "20" + county + place
        if geoid not in units:
            geoid = "20" + county + subdivision
        if geoid not in units:
            tree = tree or STRtree([shape(f["geometry"]) for f in features])
            hits = tree.query(Point(lon, lat), predicate="intersects")
            if not len(hits):
                raise ValueError(f"A Census block at {lon}, {lat} is outside every Kansas city and township")
            geoid = ids[int(hits[0])]
            by_position += residents
        units[geoid].append([round(lon, 6), round(lat, 6), residents])
    return units, by_position


def kansas_units(features) -> dict[str, dict]:
    """Kansas's map cuts cities out of townships, which the annual township estimates do not, so each area's residents are its own 2020 Census blocks.

    Also writes the blocks themselves (data/municipal_blocks/20.json): a district view counts the ones inside each piece it cuts.
    """
    response = requests.get(KANSAS_PL, headers={"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}, timeout=(10, 240))
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        blocks = kansas_blocks(archive.read("ksgeo2020.pl").decode("latin-1"))
    units, by_position = place_blocks(blocks, features)
    everyone = sum(point[2] for points in units.values() for point in points)
    if everyone != KANSAS_2020 or by_position > everyone * 0.002:
        raise ValueError(f"Census blocks hold {everyone} residents, {by_position} placed by position; expected {KANSAS_2020}")
    atomic_write_json(OUT.parent / "municipal_blocks" / "20.json", {"year": 2020, "sourceUrl": KANSAS_PL, "units": units})
    return {geoid: {"population": sum(point[2] for point in points), "year": 2020, "kind": "census_count", "sourceUrl": KANSAS_PL,
                    "method": "2020 Census blocks of this city or township"} for geoid, points in units.items()}


def drawn_area_units(fips: str, features, source, expected: int) -> dict[str, dict]:
    """Nebraska's and South Dakota's maps draw cities apart from the areas around them, some along precinct lines, so each area's residents are the 2020 Census
    blocks standing inside its drawn outline. Also writes the blocks themselves (data/municipal_blocks/<fips>.json) for the district views."""
    from shapely.geometry import Point, shape
    from shapely.strtree import STRtree

    source.download()
    ids = [f["properties"]["fips"] for f in features]
    tree = STRtree([shape(f["geometry"]) for f in features])
    units: dict[str, list] = {geoid: [] for geoid in ids}
    everyone = strays = 0
    for lon, lat, residents in source.blocks():
        point = Point(lon, lat)
        hits = tree.query(point, predicate="intersects")
        if not len(hits):
            hits = [tree.nearest(point)]                                          # the outlines are simplified: a block on the state line can fall just outside
            strays += residents
        units[ids[int(hits[0])]].append([round(lon, 6), round(lat, 6), residents])
        everyone += residents
    if everyone != expected or strays > everyone * 0.001:
        raise ValueError(f"Census blocks hold {everyone} residents, {strays} outside every area; expected {expected}")
    atomic_write_json(OUT.parent / "municipal_blocks" / f"{fips}.json", {"year": 2020, "sourceUrl": source.BLOCKS, "units": units})
    return {geoid: {"population": sum(point[2] for point in points), "year": 2020, "kind": "census_count", "sourceUrl": source.BLOCKS,
                    "method": "2020 Census blocks inside this area"} for geoid, points in units.items()}


def fetch_state(fips: str) -> tuple[str, dict]:
    if fips in ("31", "46"):
        from ingestion import nebraska_sources, southdakota_sources
        source, expected = (nebraska_sources, nebraska_sources.NEBRASKA_2020) if fips == "31" else (southdakota_sources, southdakota_sources.SOUTH_DAKOTA_2020)
        features = json.loads(state_path(fips).read_text(encoding="utf-8"))["features"]
        return fips, {"sourceUrl": source.BLOCKS, "units": drawn_area_units(fips, features, source, expected), "geometryUnits": len(features),
                      "unmatchedGeometry": [], "unmatchedSource": []}
    if fips == "20":
        features = json.loads(state_path(fips).read_text(encoding="utf-8"))["features"]
        units = kansas_units(features)
        return fips, {"sourceUrl": KANSAS_PL, "units": units, "geometryUnits": len(features), "unmatchedGeometry": [], "unmatchedSource": []}
    if fips == "27":
        rows = minnesota_units()
        ids = {f["properties"]["fips"] for f in json.loads(state_path(fips).read_text(encoding="utf-8"))["features"]}
        return fips, {"sourceUrl": TIGER_2020_BLOCKS, "units": {g: rows[g] for g in sorted(ids & set(rows))}, "geometryUnits": len(ids),
                      "unmatchedGeometry": sorted(ids - set(rows)), "unmatchedSource": sorted(set(rows) - ids)}
    url = BASE + f"sub-est2025_{int(fips)}.csv"
    response = requests.get(url, timeout=(4, 20))
    response.raise_for_status()
    text = response.content.decode("utf-8-sig")
    rows = parse_population(text, fips)
    geometry = json.loads(state_path(fips).read_text(encoding="utf-8"))
    ids = {f["properties"]["fips"] for f in geometry["features"]}
    for geoid, row in place_parts(text, fips, geometry["features"]).items():
        rows.setdefault(geoid, row)
    if ids - set(rows):
        # Statistical precincts (notably Illinois) have no annual municipal
        # estimate. Keep their actual 2020 Census population and label its year.
        counts = requests.get(TIGER_2020, params={"where": f"STATE='{fips}'", "outFields": "GEOID,NAME,POP100", "returnGeometry": "false", "f": "json"}, timeout=(4, 20))
        counts.raise_for_status()
        for geoid, row in census_counts(counts.json(), fips).items():
            rows.setdefault(geoid, row)
    matched = {geoid: row for geoid, row in rows.items() if geoid in ids}
    return fips, {
        "sourceUrl": url,
        "units": matched,
        "geometryUnits": len(ids),
        "unmatchedGeometry": sorted(ids - set(matched)),
        "unmatchedSource": sorted(set(rows) - ids),
    }


def main(argv=None):
    """All states, or only the FIPS codes given (the others are kept as they are)."""
    wanted = list(argv if argv is not None else sys.argv[1:]) or list(STATES)
    unknown = sorted(set(wanted) - set(STATES))
    if unknown:
        raise SystemExit(f"No population source for {', '.join(unknown)}")
    kept = json.loads(OUT.read_text(encoding="utf-8")).get("states", {}) if set(wanted) != set(STATES) and OUT.exists() else {}
    # Fail without replacing last-good data if any requested state fails.
    with ThreadPoolExecutor(max_workers=3) as pool:
        fetched = dict(pool.map(fetch_state, wanted))
    states = dict(sorted({**kept, **fetched}.items()))
    atomic_write_json(
        OUT,
        {
            "year": 2025,
            "source": "U.S. Census Bureau, Vintage 2025 subcounty population estimates",
            "checkedAt": datetime.now(timezone.utc).isoformat(),
            "states": states,
        },
    )
    for fips, data in fetched.items():
        print(f"{fips}: {len(data['units'])}/{data['geometryUnits']} municipalities matched; {len(data['unmatchedGeometry'])} gaps")


if __name__ == "__main__":
    main()
