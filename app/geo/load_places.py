"""Ingest US Census Bureau place data for the map's "city pins" feature.

Stores EVERY real incorporated place nationally (SUMLEV == "162"), not just
each state's top 10 -- the state-level map only ever shows the top 10 (plus
capital), but a House district's own top 5 (plus capital, see
select_top_places) needs to be computed from that district's own real
candidate pool, which isn't necessarily a subset of the state's top 10 (a
mid-sized city can easily be its district's biggest place while ranking far
outside the state's overall top 10). See app/api/routes_map.py's
state_places/district_places for where select_top_places is actually used.

Two real Census sources, joined by GEOID (2-digit state FIPS + 5-digit
place code), downloaded once and cached under data/places/ -- no API key
needed for either, re-run is a no-op once cached:
  - Gazetteer Files: name + lat/lon
    https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip
  - Population Estimates Program, sub-county totals: population, filtered
    to SUMLEV == "162" (the whole-place total; other SUMLEV values in this
    file are partial/county-split rows that would otherwise corrupt a
    split city's population if naively summed or last-write-wins'd)
    https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/cities/totals/sub-est2024.csv

State capitals are permanent geographic fact (see app/geo/state_timezones.py
for the same reasoning), not election data -- kept as a static reference
table (STATE_CAPITALS) matched against the real place roster below, never
fabricated as a standalone row with made-up coordinates/population.

Usage:
  python -m app.geo.load_places
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path

import requests

from app.db import SessionLocal, init_db
from app.models.election import Place, State

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "places"
DATA_DIR.mkdir(parents=True, exist_ok=True)

GAZETTEER_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip"
POPULATION_URL = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/cities/totals/sub-est2024.csv"
STATEWIDE_TOP_N = 10
DISTRICT_TOP_N = 5

EXCLUDED_FIPS = {"60", "66", "69", "72", "78"}  # AS, GU, MP, PR, VI -- matches app/geo/load_boundaries.py

STATE_CAPITALS = {
    "AL": "Montgomery", "AK": "Juneau", "AZ": "Phoenix", "AR": "Little Rock",
    "CA": "Sacramento", "CO": "Denver", "CT": "Hartford", "DE": "Dover",
    "FL": "Tallahassee", "GA": "Atlanta", "HI": "Honolulu", "ID": "Boise",
    "IL": "Springfield", "IN": "Indianapolis", "IA": "Des Moines", "KS": "Topeka",
    "KY": "Frankfort", "LA": "Baton Rouge", "ME": "Augusta", "MD": "Annapolis",
    "MA": "Boston", "MI": "Lansing", "MN": "St. Paul", "MS": "Jackson",
    "MO": "Jefferson City", "MT": "Helena", "NE": "Lincoln", "NV": "Carson City",
    "NH": "Concord", "NJ": "Trenton", "NM": "Santa Fe", "NY": "Albany",
    "NC": "Raleigh", "ND": "Bismarck", "OH": "Columbus", "OK": "Oklahoma City",
    "OR": "Salem", "PA": "Harrisburg", "RI": "Providence", "SC": "Columbia",
    "SD": "Pierre", "TN": "Nashville", "TX": "Austin", "UT": "Salt Lake City",
    "VT": "Montpelier", "VA": "Richmond", "WA": "Olympia", "WV": "Charleston",
    "WI": "Madison", "WY": "Cheyenne",
}

# Census always appends its own place-type word in lowercase ("Abbeville
# city", "Addison town", "Abanda CDP") -- deliberately NOT case-insensitive,
# so a real place name that happens to end in a capitalized type word
# (Carson City, Boise City, Jefferson City, Oklahoma City, Kansas City)
# survives untouched. "city and borough" (Alaska's own consolidated-
# government type, e.g. "Juneau city and borough", "Sitka city and
# borough", "Wrangell city and borough") must be listed before the plain
# "borough" alternative -- Python's re tries alternatives in order, not by
# longest match, so without this ordering only the trailing "borough" gets
# stripped, leaving "Juneau city and" behind (confirmed as a real bug in
# this app's own data).
_PLACE_TYPE_SUFFIX_RE = re.compile(r"\s+(city and borough|city|town|village|borough|municipality|CDP)$")
_BALANCE_SUFFIX_RE = re.compile(r"\s*\(balance\)\s*$")
# A consolidated city-county government's Census name spells out both the
# core city and the county/former-city it absorbed, joined by a hyphen,
# slash, or comma (e.g. "Augusta-Richmond County consolidated government
# (balance)", "Louisville/Jefferson County metro government (balance)",
# "Lynchburg, Moore County metropolitan government") -- only the first
# (the actual city) is the name people know it by. This trailing phrase
# isn't always present, though (real, confirmed cases: "Macon-Bibb
# County", "Anaconda-Deer Lodge County", "Hartsville/Trousdale County",
# "Lexington-Fayette urban county" -- Kentucky's own wording), so it's
# stripped when found but never required -- see the split-and-check below,
# which is what actually decides whether to cut a joined name down.
_CONSOLIDATED_GOV_SUFFIX_RE = re.compile(
    r"\s+(consolidated government|unified government|metro government|metropolitan government)$"
)
_NAME_SPLIT_RE = re.compile(r"\s*[-/,]\s*")
# Guards the split below: only ever cuts a joined name down to its first
# part when the SECOND part is itself a county reference ("Bibb County",
# "Fayette urban county", "Moore County") -- a real hyphenated city name
# that isn't a consolidated government (Winston-Salem, Wilkes-Barre,
# Cut and Shoot) never has a second part ending in "county", so it's
# never touched by this and falls through to the plain suffix strip below.
_COUNTY_TAIL_RE = re.compile(r"county$", re.IGNORECASE)


def clean_place_name(raw_name: str) -> str:
    name = _BALANCE_SUFFIX_RE.sub("", raw_name).strip()
    # Tracked separately from the substitution below: a trailing "...
    # metropolitan government"-style phrase is itself confirmation this is
    # a consolidated city-county government, even when the county half of
    # the name doesn't literally contain the word "county" (Nashville-
    # Davidson: Davidson COUNTY, but Census's own name never spells that
    # out) -- so it's an alternative trigger for the split below, not a
    # replacement for the "ends in county" one (which is what catches the
    # opposite case: a joined name with no such trailing phrase at all,
    # e.g. "Macon-Bibb County", "Hartsville/Trousdale County").
    had_gov_suffix = bool(_CONSOLIDATED_GOV_SUFFIX_RE.search(name))
    name = _CONSOLIDATED_GOV_SUFFIX_RE.sub("", name).strip()

    parts = [p for p in _NAME_SPLIT_RE.split(name) if p]
    if len(parts) > 1 and (had_gov_suffix or _COUNTY_TAIL_RE.search(parts[-1])):
        return parts[0]

    cleaned = _PLACE_TYPE_SUFFIX_RE.sub("", name).strip()
    return DISPLAY_NAME_OVERRIDES.get(cleaned, cleaned)


# The Census's own name for a place that is simply known by another name: its "Urban Honolulu" CDP is the city of Honolulu (the state capital).
DISPLAY_NAME_OVERRIDES = {"Urban Honolulu": "Honolulu"}


def _normalize(name: str) -> str:
    return re.sub(r"[.,]", "", name).strip().lower()


def _download_gazetteer() -> Path:
    cache_path = DATA_DIR / "2024_Gaz_place_national.txt"
    if cache_path.exists():
        return cache_path
    resp = requests.get(GAZETTEER_URL, timeout=60)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        member = zf.namelist()[0]
        cache_path.write_bytes(zf.read(member))
    return cache_path


def _download_population() -> Path:
    cache_path = DATA_DIR / "sub-est2024.csv"
    if cache_path.exists():
        return cache_path
    resp = requests.get(POPULATION_URL, timeout=60)
    resp.raise_for_status()
    cache_path.write_bytes(resp.content)
    return cache_path


# Census's Gazetteer INTPTLAT/INTPTLONG is an "internal point" of the
# place's FULL official boundary, not a picked city-center landmark -- for
# almost every place that's a fine visual stand-in, but a handful of
# places have legal jurisdictions that extend far beyond the built-up city
# itself, pulling the computed internal point somewhere confusing to show
# a pin at. Confirmed for San Francisco: its official city/county limits
# include the Farallon Islands, ~48 miles offshore, and the Gazetteer's
# internal point for that combined land+water shape lands only ~4km from
# the Farallones and ~54km from downtown SF -- out in the Pacific, nowhere
# near the actual city. Overridden here with SF's real, well-known
# downtown coordinate (San Francisco City Hall) -- permanent geographic
# fact, same class of static reference as STATE_CAPITALS above, not
# fabricated. Add further entries only when a specific place is confirmed
# to have this same "internal point lands somewhere misleading" problem.
PLACE_COORDINATE_OVERRIDES = {
    "0667000": (37.7793, -122.4193),  # San Francisco city, CA
    # Census's internal point for Portland, ME (43.633, -70.185) falls in Casco Bay: the city's
    # boundary includes its islands and harbor water, so the pin drew in the water. Downtown
    # Portland (the Old Port / City Hall area on the peninsula) is the real, on-land location.
    "2360545": (43.6591, -70.2568),  # Portland city, ME
    # Alaska's consolidated city-boroughs: Census's internal point is the centre of the whole municipality, not the town.
    # Anchorage's (61.174, -149.284) falls ~30 km east of the city in the Chugach Mountains (the municipality includes Eagle River
    # and Chugiak); Juneau's lands on the Gastineau Channel/icefield side and Sitka's in the sound. These are each town's downtown.
    "0203000": (61.2181, -149.9003),  # Anchorage municipality, AK (downtown)
    "0236400": (58.3019, -134.4197),  # Juneau city and borough, AK (downtown / state capitol)
    "0270540": (57.0531, -135.3300),  # Sitka city and borough, AK (downtown)
    "2148006": (38.2542, -85.7594),   # Louisville/Jefferson County metro government (balance), KY: Census's point is ~14 km off, and its "balance" polygon does not contain downtown, so the audit's boundary check cannot vouch for it
}


# Further corrections found by ingestion/audit_city_locations.py: a place whose Census point is more than 2 km from OpenStreetMap's centre for it, where OSM's point lies inside the place's own
# Census boundary. {GEOID: [lat, lon, name]}; the hand-checked entries above win over this file.
def _audited_overrides() -> dict[str, tuple[float, float]]:
    import json

    path = Path(__file__).resolve().parent.parent.parent / "ingestion" / "place_coordinate_overrides.json"
    try:
        return {geoid: (float(v[0]), float(v[1])) for geoid, v in json.loads(path.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError, TypeError, IndexError):
        return {}


PLACE_COORDINATE_OVERRIDES = {**_audited_overrides(), **PLACE_COORDINATE_OVERRIDES}

# Census's own published sub-est2024.csv has a literal 0x1a (SUB/Ctrl-Z)
# control byte embedded mid-word in this one row -- "Utqiag\x1avik city"
# instead of "Utqiagvik city" -- confirmed by inspecting the raw downloaded
# file directly (hex dump), not introduced by this app's own download/
# caching. Corrected to the real, well-documented Alaska city name (Barrow
# was formally renamed Utqiagvik in 2016), same "known real name, garbled
# source byte" reasoning as PLACE_COORDINATE_OVERRIDES above -- not a
# fabrication, a fix to a real place's real name.
PLACE_NAME_OVERRIDES = {
    "0281920": "Utqiagvik city",  # Utqiagvik, AK
    # Census's own place name is bare "Washington" (SUMLEV 162 place GEOID
    # 1150000, coextensive with the whole District) -- correct per Census,
    # but reads as ambiguous with Washington State on a map pin with no
    # other context. "Washington, D.C." is the real, universally used
    # short form for the same real place, not a fabrication.
    "1150000": "Washington, D.C.",
}


def _load_gazetteer_coords() -> dict[str, tuple[float, float]]:
    """GEOID -> (lat, lon)."""
    path = _download_gazetteer()
    out: dict[str, tuple[float, float]] = {}
    with open(path, encoding="latin-1") as f:
        reader = csv.DictReader(f, delimiter="\t")
        reader.fieldnames = [name.strip() for name in reader.fieldnames]  # Gazetteer pads its last header ("INTPTLONG") with trailing spaces
        for row in reader:
            geoid = row["GEOID"].strip()
            try:
                lat = float(row["INTPTLAT"].strip())
                lon = float(row["INTPTLONG"].strip())
            except (KeyError, ValueError):
                continue
            out[geoid] = PLACE_COORDINATE_OVERRIDES.get(geoid, (lat, lon))
    return out


def _load_population_rows() -> list[dict]:
    """One dict per real incorporated place (SUMLEV == '162' only -- see
    module docstring), keyed loosely; lat/lon/clean_name filled in by the
    caller once joined against the Gazetteer file."""
    path = _download_population()
    out = []
    with open(path, encoding="latin-1") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row["SUMLEV"] != "162" or row["STATE"] in EXCLUDED_FIPS:
                continue
            try:
                population = int(row["POPESTIMATE2024"])
            except (KeyError, ValueError):
                continue
            geoid = f"{row['STATE']}{row['PLACE']}"
            out.append({
                "geoid": geoid,
                "state_fips": row["STATE"],
                "raw_name": PLACE_NAME_OVERRIDES.get(geoid, row["NAME"]),
                "population": population,
            })
    return out


def _find_capital(rows: list[dict], capital_name: str) -> dict | None:
    """Exact match first (case/punctuation-normalized); only falls back to
    substring containment -- preferring the SHORTEST matching name -- when
    no exact match exists. Exact-first avoids a real bug found in an
    earlier version of this loader: "Little Rock" (AR's capital) matching
    "North Little Rock" (a real, different place) under naive substring
    matching; St. Paul, MN has the same shape of false-positive risk
    (North/South/West St. Paul, St. Paul Park all contain "St. Paul").
    """
    target = _normalize(capital_name)
    exact = [r for r in rows if _normalize(r["clean_name"]) == target]
    if exact:
        return exact[0]
    contains = [r for r in rows if target in _normalize(r["clean_name"])]
    if contains:
        return min(contains, key=lambda r: len(r["clean_name"]))
    return None


def select_top_places(places: list["Place"], top_n: int) -> list["Place"]:
    """Top `top_n` Place rows by population, plus the capital if it's
    present in `places` but didn't already crack the top N -- shared by
    both the state-level map (top 10 + capital, see state_places in
    app/api/routes_map.py) and a single House district's own map (top 5 +
    capital, see district_places), the district version just called with
    `places` already point-in-polygon-filtered to that one district and
    `top_n=5` instead of the whole state's roster and `top_n=10`.
    """
    ranked = sorted(places, key=lambda p: p.population, reverse=True)
    top = ranked[:top_n]
    if any(p.is_capital for p in top):
        return top
    capital = next((p for p in places if p.is_capital), None)
    return top + [capital] if capital else top


# ---- district membership ----------------------------------------------------------------------------------------------------------------------------------------------
# A Gazetteer internal point is ONE point, so a city split across several districts (Dallas, Denver, Philadelphia) was listed only in whichever district held that
# point, and the other districts showed fewer than five places. Membership now uses each place's real Census boundary (cb_*_us_place_500k, the same cartographic
# vintage as the district/county files): a place belongs to every district it substantially overlaps, and its pin sits at a real point of the city inside that district.
MIN_PLACE_SHARE_IN_DISTRICT = 0.10     # a place counts for a district when at least this share of its own area lies in it (or its internal point does) ...
MIN_DISTRICT_SHARE_IN_PLACE = 0.25     # ... or when the place covers at least this share of the district (a district wholly inside a huge city, e.g. Los Angeles)
_FOOTPRINTS_BY_STATE: dict[str, dict] = {}


def place_footprints(state_fips: str) -> dict:
    """{place GEOID: shapely geometry (EPSG:4326)} for one state, read once per process from the Census cartographic place file."""
    if len(state_fips) != 2 or not state_fips.isascii() or not state_fips.isdigit():
        raise ValueError("Expected a two-digit state FIPS code")
    cached = _FOOTPRINTS_BY_STATE.get(state_fips)
    if cached is not None:
        return cached
    import geopandas as gpd

    from app.geo.load_boundaries import _download_and_cache

    # Filter in GDAL before decoding geometry; reading the entire national
    # place file for every cold state needlessly stalls district city pins.
    gdf = gpd.read_file(_download_and_cache("place"),
                        where=f"STATEFP = '{state_fips}'", columns=["STATEFP", "GEOID"])
    gdf = gdf[gdf["STATEFP"] == state_fips].to_crs(epsg=4326)
    out = {row["GEOID"]: row["geometry"] for _, row in gdf.iterrows() if row["geometry"] is not None and not row["geometry"].is_empty}
    _FOOTPRINTS_BY_STATE[state_fips] = out
    return out


def places_in_district(places: list, district_geom, state_fips: str) -> list[tuple]:
    """[(Place, lat, lon)] for the places belonging to a district: the internal point lies in it, or at least MIN_PLACE_SHARE_IN_DISTRICT of the place's own boundary does, or the place covers at least MIN_DISTRICT_SHARE_IN_PLACE of the district.
    (lat, lon) is the place's own point when it is inside the district, otherwise a real point of the place's boundary that lies inside the district."""
    from shapely.geometry import Point
    from shapely.prepared import prep

    footprints = place_footprints(state_fips)
    prepared = prep(district_geom)
    out = []
    for place in places:
        if prepared.contains(Point(place.lon, place.lat)):
            out.append((place, place.lat, place.lon))
            continue
        footprint = footprints.get(place.fips)
        if footprint is None or not prepared.intersects(footprint):
            continue
        inside = footprint.intersection(district_geom)
        if inside.is_empty or footprint.area <= 0:
            continue
        if inside.area / footprint.area < MIN_PLACE_SHARE_IN_DISTRICT and inside.area / district_geom.area < MIN_DISTRICT_SHARE_IN_PLACE:
            continue
        point = inside.representative_point()
        out.append((place, point.y, point.x))
    return out


def load_places(db) -> int:
    coords = _load_gazetteer_coords()
    pop_rows = _load_population_rows()

    by_state: dict[str, list[dict]] = {}
    for row in pop_rows:
        latlon = coords.get(row["geoid"])
        if latlon is None:
            continue  # no Gazetteer coordinate for this GEOID -- skip rather than guess a location
        row["lat"], row["lon"] = latlon
        row["clean_name"] = clean_place_name(row["raw_name"])
        by_state.setdefault(row["state_fips"], []).append(row)

    count = 0
    for state in db.query(State).all():
        rows = by_state.get(state.fips)
        if not rows:
            continue
        capital_name = STATE_CAPITALS.get(state.abbr)
        capital = _find_capital(rows, capital_name) if capital_name else None
        capital_geoid = capital["geoid"] if capital else None

        kept_fips = set()
        for r in rows:
            kept_fips.add(r["geoid"])
            is_capital = r["geoid"] == capital_geoid
            existing = db.get(Place, r["geoid"])
            if existing:
                existing.name = r["clean_name"]
                existing.lat = r["lat"]
                existing.lon = r["lon"]
                existing.population = r["population"]
                existing.is_capital = is_capital
            else:
                db.add(Place(
                    fips=r["geoid"],
                    state_fips=state.fips,
                    name=r["clean_name"],
                    lat=r["lat"],
                    lon=r["lon"],
                    population=r["population"],
                    is_capital=is_capital,
                ))
                count += 1
        # Drop any previously-loaded place for this state that no longer
        # appears in this run's real roster at all (renamed/dissolved
        # place, or one the source data dropped) -- keeps the table
        # matching a fresh pull exactly, rather than accumulating rows a
        # later Census update quietly retired.
        stale = (
            db.query(Place)
            .filter(Place.state_fips == state.fips, Place.fips.notin_(kept_fips))
            .all()
        )
        for p in stale:
            db.delete(p)
    db.commit()
    return count


if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        n = load_places(db)
        print(f"Loaded/updated places; {n} new rows.")
    finally:
        db.close()
