"""Precinct boundaries for the "Subdivision by: County | Precinct" map.

Offered for every state that does NOT already have the municipal subdivision map (app/geo/municipal_boundaries.py: NJ, PA, IL, NY, MI, AR) or a town-level map of its own (CT, VT): there the municipality is
the same kind of small local unit, so a precinct layer would be redundant.

The geometry is the Census Bureau's 2020 voting districts (TIGER/Line 2020 PL "VTD" files -- the precinct layer every state submitted for the 2020 redistricting data, the only complete official
national precinct boundary set). They are 2020 precincts: a state that has since redrawn its precincts will have units that no longer match the current ones, and the map says so. California, Hawaii and
Oregon did not submit voting districts to the Census Bureau, so they have no precinct layer here (no boundary is invented).

    python -m app.geo.precinct_boundaries            # every precinct-enabled state
    python -m app.geo.precinct_boundaries 56 02      # just these states

Each feature's properties: fips (the 11- or 12-digit VTD GEOID, the key results are stored under), name, code (the state's own precinct code, VTDST20), county_fips, county_name, kind ("precinct").

Arkansas additionally offers a source-matched SOS boundary edition for 2026,
built by ingestion.build_arkansas_precinct_results. Its opaque identifiers use
county FIPS + AR + source object ID. Historical races keep the Census edition.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

import geopandas as gpd

from app.geo import load_boundaries as lb
from app.geo.display_geometry import simplify_coverage

VTD_URL = "https://www2.census.gov/geo/tiger/TIGER2020PL/LAYER/VTD/2020/tl_2020_{fips}_vtd20.zip"
# fips -> state name. Every state/DC with a Census VTD file, minus the municipal-map states and the town-map states -- except Arkansas, which the user asked to have precincts as well as its municipal map.
PRECINCT_STATES: dict[str, str] = {
    "01": "Alabama", "02": "Alaska", "05": "Arkansas", "04": "Arizona", "08": "Colorado", "10": "Delaware", "11": "District of Columbia", "12": "Florida", "13": "Georgia", "16": "Idaho", "18": "Indiana",
    "19": "Iowa", "20": "Kansas", "21": "Kentucky", "22": "Louisiana", "23": "Maine", "24": "Maryland", "25": "Massachusetts", "27": "Minnesota", "28": "Mississippi", "29": "Missouri",
    "30": "Montana", "31": "Nebraska", "32": "Nevada", "33": "New Hampshire", "35": "New Mexico", "37": "North Carolina", "38": "North Dakota", "39": "Ohio", "40": "Oklahoma",
    "44": "Rhode Island", "45": "South Carolina", "46": "South Dakota", "47": "Tennessee", "48": "Texas", "49": "Utah", "51": "Virginia", "53": "Washington", "54": "West Virginia",
    "55": "Wisconsin", "56": "Wyoming",
}
NO_PRECINCT_LAYER = {"06": "California", "15": "Hawaii", "41": "Oregon"}       # no Census voting-district file exists for these
OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "precinct_geo"
RAW_DIR = OUT_DIR / "raw"
SIMPLIFY_DEG = 0.0004          # about 40 m: precincts are smaller than municipalities (0.0008), so this keeps the small urban ones
GRID = 1e-5


def state_path(state_fips: str, election_year: int | None = None) -> Path:
    # A source-matched edition is separate from the historical Census layer.
    # Never replace 2020 polygons with 2026 geography for an older race.
    if state_fips == "05" and election_year in (None, 2026):
        official = OUT_DIR / "05_2026.json"
        if official.exists():
            return official
    return OUT_DIR / f"{state_fips}.json"


def _download(state_fips: str) -> Path:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"{state_fips}.zip"
    if not path.exists() or path.stat().st_size < 10_000:
        request = urllib.request.Request(VTD_URL.format(fips=state_fips), headers={"User-Agent": "ElectionTerminal/1.0 (public election data)"})
        with urllib.request.urlopen(request, timeout=300) as response:
            data = response.read()
        path.write_bytes(data)
    return path


def _clean_name(raw: str) -> str:
    """The Census NAME20 is the state's own precinct label; keep it, tidied (title case only when the source shouts)."""
    name = " ".join((raw or "").split())
    return name.title() if name.isupper() and len(name) > 3 else name


def _precincts(state_fips: str) -> gpd.GeoDataFrame:
    gdf = gpd.read_file(_download(state_fips)).to_crs(epsg=4326)
    gdf = gdf[gdf["geometry"].notna() & ~gdf["geometry"].is_empty].copy()
    gdf = gdf[gdf["ALAND20"] > 0].copy()                                           # water-only voting districts are not places a person votes in
    counties = lb.load_counties(state_fips=state_fips)
    county_names = dict(zip(counties["GEOID"], counties["NAME"]))
    gdf["county_fips"] = gdf["STATEFP20"] + gdf["COUNTYFP20"]
    gdf["county_name"] = gdf["county_fips"].map(county_names).fillna("")
    gdf["label"] = [_clean_name(n) for n in gdf["NAME20"]]
    shared = gdf.groupby(["county_fips", "label"])["GEOID20"].transform("count")
    gdf["name"] = [f"{label} ({code})" if count > 1 else label for label, code, count in zip(gdf["label"], gdf["VTDST20"], shared)]
    gdf["geometry"] = simplify_coverage(gdf.geometry, SIMPLIFY_DEG, grid=GRID)
    return gdf[~gdf.geometry.is_empty]


def _feature_collection(gdf: gpd.GeoDataFrame) -> dict:
    features = []
    for _, row in gdf.iterrows():
        features.append({
            "type": "Feature",
            "geometry": row["geometry"].__geo_interface__,
            "properties": {"fips": row["GEOID20"], "name": row["name"], "code": row["VTDST20"], "county_fips": row["county_fips"], "county_name": row["county_name"], "kind": "precinct"},
        })
    return {"type": "FeatureCollection", "features": features}


def build_state(state_fips: str) -> tuple[int, int]:
    """Writes the state's file. Returns (precincts, bytes)."""
    gdf = _precincts(state_fips)
    path = OUT_DIR / f"{state_fips}.json"  # rebuilding Census never overwrites a source-specific edition
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(_feature_collection(gdf), separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)                                                              # atomic: a request never reads half a file
    return len(gdf), path.stat().st_size


def main(argv: list[str] | None = None) -> int:
    wanted = (argv if argv is not None else sys.argv[1:]) or sorted(PRECINCT_STATES)
    for fips in wanted:
        if fips not in PRECINCT_STATES:
            print(f"{fips}: not a precinct-enabled state", file=sys.stderr)
            return 2
        try:
            count, size = build_state(fips)
        except Exception as error:                                                 # one state's missing/odd file must not stop the others
            print(f"{PRECINCT_STATES[fips]}: FAILED ({error})", flush=True)
            continue
        print(f"{PRECINCT_STATES[fips]}: {count} precincts, {size / 1e6:.2f} MB", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
