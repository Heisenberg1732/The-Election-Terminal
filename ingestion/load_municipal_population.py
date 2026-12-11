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

import requests

from app.geo.municipal_boundaries import state_path
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/municipal_population.json"
BASE = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/cities/totals/"
STATES = ("17", "26", "34", "36", "42", "55")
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


def fetch_state(fips: str) -> tuple[str, dict]:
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


def main():
    # Fail without replacing last-good data if any requested state fails.
    with ThreadPoolExecutor(max_workers=3) as pool:
        states = dict(pool.map(fetch_state, STATES))
    atomic_write_json(
        OUT,
        {
            "year": 2025,
            "source": "U.S. Census Bureau, Vintage 2025 subcounty population estimates",
            "checkedAt": datetime.now(timezone.utc).isoformat(),
            "states": states,
        },
    )
    for fips, data in states.items():
        print(f"{fips}: {len(data['units'])}/{data['geometryUnits']} municipalities matched; {len(data['unmatchedGeometry'])} gaps")


if __name__ == "__main__":
    main()
