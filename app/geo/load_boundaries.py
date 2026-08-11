"""Ingest US Census Bureau cartographic boundary files (state + county).

Downloads the generalized (already-simplified, web-friendly) 500k-resolution
shapefiles Census publishes for free — no API key needed — caches them
locally, and loads State/County rows (including cached simplified GeoJSON
geometry) into the DB.

State/county names, FIPS codes, and geometry come straight from Census, never
hardcoded. The one static reference table here (`app/geo/state_timezones.py`)
maps state -> IANA timezone id(s); that's permanent geographic fact (like the
boundaries themselves), not election data, so it's fine to keep in code.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
from shapely.geometry import MultiPolygon

# Force the fiona I/O backend instead of geopandas' default (pyogrio):
# pyogrio's bundled sqlite3 DLL gets blocked by Windows Smart App Control on
# this machine (unsigned binary, "did not meet the Enterprise signing level
# requirements" per Microsoft-Windows-CodeIntegrity/Operational) once Smart
# App Control has moved from evaluation to fully-on enforcement, which per
# Microsoft can only be reverted by reinstalling Windows -- not something to
# ask of a dev machine over a single dependency. fiona reads the exact same
# shapefiles/GeoJSON with no functional difference here.
gpd.options.io_engine = "fiona"

from app.db import SessionLocal, init_db
from app.geo.state_timezones import STATE_TIMEZONES
from app.models.election import County, District, State

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "boundaries"
DATA_DIR.mkdir(parents=True, exist_ok=True)

CENSUS_VINTAGES_TO_TRY = ["2024", "2023"]
SIMPLIFY_TOLERANCE_DEG = 0.005  # ~500m at these latitudes; keeps shapes recognizable but light

# Non-state territories/entities included in Census files that this app doesn't track races for.
EXCLUDED_FIPS = {"60", "66", "69", "72", "78"}  # AS, GU, MP, PR, VI


def _download_and_cache(kind: str) -> Path:
    """kind: 'state' or 'county'. Returns path to the extracted .shp file."""
    extract_dir = DATA_DIR / f"cb_us_{kind}_500k"
    shp_candidates = list(extract_dir.glob("*.shp")) if extract_dir.exists() else []
    if shp_candidates:
        return shp_candidates[0]

    last_error: Exception | None = None
    for year in CENSUS_VINTAGES_TO_TRY:
        url = f"https://www2.census.gov/geo/tiger/GENZ{year}/shp/cb_{year}_us_{kind}_500k.zip"
        try:
            resp = requests.get(url, timeout=60)
            if resp.status_code != 200:
                last_error = RuntimeError(f"{url} -> HTTP {resp.status_code}")
                continue
            extract_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                zf.extractall(extract_dir)
            shp = list(extract_dir.glob("*.shp"))
            if not shp:
                last_error = RuntimeError(f"no .shp found in {url}")
                continue
            return shp[0]
        except requests.RequestException as exc:
            last_error = exc
            continue

    raise RuntimeError(
        f"Could not download Census cartographic boundary file for kind={kind!r}. "
        f"Last error: {last_error}"
    )


# Unlike County/District, State has no geometry_geojson column to persist
# this in — states_geojson (the national map, hit on every page load and
# every Senate/House/Governor toggle) called this fresh every time, each
# call re-reading the shapefile and re-simplifying all 50 states' geometry
# (~0.7-1s). Cached for the life of the server process for the same reason
# and with the same freshness guarantee as _DISTRICTS_BY_STATE_CACHE below:
# state boundaries don't change mid-process, and a genuine source update is
# picked up on the next restart either way.
_STATES_CACHE: gpd.GeoDataFrame | None = None


def load_states() -> gpd.GeoDataFrame:
    global _STATES_CACHE
    if _STATES_CACHE is not None:
        return _STATES_CACHE
    shp_path = _download_and_cache("state")
    gdf = gpd.read_file(shp_path)
    gdf = gdf[~gdf["STATEFP"].isin(EXCLUDED_FIPS)].copy()
    gdf["geometry"] = gdf["geometry"].simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True)
    _STATES_CACHE = gdf.to_crs(epsg=4326)
    return _STATES_CACHE


CT_FIPS = "09"
# Connecticut eliminated county government in 2022 and Census's current
# cartographic vintages (see CENSUS_VINTAGES_TO_TRY) report its 9 post-2022
# planning regions as the county-equivalent geography instead of the 8
# traditional counties. Every real historical (and current) CT election
# result — county-level presidential/Senate/Governor returns going back to
# 2000, none of which were ever reported by planning region — is keyed to
# those 8 traditional counties, so this app deliberately keeps using them
# (matching the choice already made for real election data), sourced from
# the last Census vintage that still published them.
CT_LEGACY_COUNTY_VINTAGE = "2020"


def _load_legacy_ct_counties() -> gpd.GeoDataFrame:
    extract_dir = DATA_DIR / f"cb_{CT_LEGACY_COUNTY_VINTAGE}_us_county_500k_ct_legacy"
    shp_candidates = list(extract_dir.glob("*.shp")) if extract_dir.exists() else []
    if not shp_candidates:
        url = f"https://www2.census.gov/geo/tiger/GENZ{CT_LEGACY_COUNTY_VINTAGE}/shp/cb_{CT_LEGACY_COUNTY_VINTAGE}_us_county_500k.zip"
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            zf.extractall(extract_dir)
        shp_candidates = list(extract_dir.glob("*.shp"))
        if not shp_candidates:
            raise RuntimeError(f"No .shp found in {url}")
    gdf = gpd.read_file(shp_candidates[0])
    gdf = gdf[gdf["STATEFP"] == CT_FIPS].copy()
    return gdf.to_crs(epsg=4326)


def load_counties(state_fips: str | None = None) -> gpd.GeoDataFrame:
    if state_fips == CT_FIPS:
        return _load_legacy_ct_counties()
    shp_path = _download_and_cache("county")
    gdf = gpd.read_file(shp_path)
    if state_fips is not None:
        gdf = gdf[gdf["STATEFP"] == state_fips].copy()
    else:
        gdf = gdf[~gdf["STATEFP"].isin(EXCLUDED_FIPS)].copy()
    return gdf.to_crs(epsg=4326)


def load_county_subdivisions(state_fips: str) -> gpd.GeoDataFrame:
    """County subdivisions (MCDs) — Census's term for the townships/towns that
    New England states, Maine included, actually report election results by,
    rather than by county. Same cartographic-boundary source as counties.
    """
    shp_path = _download_and_cache("cousub")
    gdf = gpd.read_file(shp_path)
    gdf = gdf[gdf["STATEFP"] == state_fips].copy()
    return gdf.to_crs(epsg=4326)


# 119th Congress (2025-2027) — the district lines in effect for the 2026
# midterms, barring a state's own mid-decade redistricting.
CONGRESS_KIND = "cd119"

# A wave of states redrew their congressional maps outside the normal
# post-census cycle for the 2026 election: Texas's GOP-led remap in Aug 2025
# triggered California's Prop 50 counter-map plus separate changes in Utah,
# North Carolina, Missouri, and Ohio; then the Supreme Court's April 29, 2026
# ruling in Louisiana v. Callais (gutting VRA Section 2's majority-minority
# district requirement) triggered a second wave in Louisiana, Tennessee,
# Florida, and — after further litigation — Alabama. Census's
# cb_*_us_cd119_500k file — confirmed by comparing land-area figures for
# known-redrawn districts across the 2024 and 2025 vintages — has NOT been
# republished with any of these new lines, so for these states
# load_districts() fetches each state's own officially enacted map instead
# of the generic Census file.
#
# Alabama's case is the most tangled: it used a court-ordered "Special
# Master" map (2 majority-Black districts) for the 2024 election and the
# May 2026 primary. A May 11, 2026 SCOTUS order let Alabama revert to its
# 2023 legislature-drawn map (1 majority-Black district); a three-judge panel
# briefly blocked that reversion, but the Supreme Court overruled the panel
# on June 2, 2026 and reinstated the 2023 map for the rest of the cycle —
# with special primaries in the 4 affected districts moved to Aug 11, 2026.
# That 2023 map is genuinely different from the Special Master map Census's
# cd119 file reflects, so — unlike the earlier read on Alabama — it does
# need an override here.
#
# Static shapefile ZIP overrides: state FIPS -> (download URL, district-number column).
_ZIP_DISTRICT_OVERRIDES: dict[str, tuple[str, str]] = {
    # Alabama — the 2023 legislature-drawn plan, reinstated for the 2026
    # election by the Supreme Court's June 2, 2026 order. Source: Alabama
    # Secretary of State's official district maps page.
    "01": (
        "https://www.sos.alabama.gov/sites/default/files/06-03-2026/2023_CONGRESSIONAL_PLAN.zip",
        "DISTRICT",
    ),
    # Texas — PLANC2308, enacted by the Texas Legislature Aug 2025. Source:
    # Texas Legislative Council Capitol Data Portal.
    "48": (
        "https://data.capitol.texas.gov/dataset/6c8aed8d-c0e7-4520-b917-b10dcee44f67/"
        "resource/c25d964b-9230-49dd-b677-edf862ad37be/download/planc2308.zip",
        "District",
    ),
    # North Carolina — SL 2025-95 (Senate Bill 249), enacted Oct 22, 2025.
    # Source: NC General Assembly webservices.
    "37": (
        "https://webservices.ncleg.gov/ViewBillDocument/2025/7667/0/SL%202025-95%20-%20Shapefile",
        "DISTRICT",
    ),
    # Missouri — enacted 2025 remap. Source: American Redistricting Project
    # mirror of the state-enacted plan (MSDIS, Missouri's own GIS
    # clearinghouse, does not expose a stable direct-download URL).
    "29": (
        "https://thearp.org/documents/18733/MO_CD_MO_2025.zip",
        "DISTRICT",
    ),
    # Ohio — adopted by the Ohio Redistricting Commission Oct 31, 2025. The
    # Commission's own site only publishes a block-assignment file (no
    # ready-to-use geometry); source here is the American Redistricting
    # Project's shapefile derived from the same enacted plan.
    "39": (
        "https://thearp.org/documents/18960/OH_CD_10302025.zip",
        "DISTRICT",
    ),
    # Louisiana — Act 2 of the 2026 Regular Session, enacted May 2026 after
    # Louisiana v. Callais struck down the 2024 remedial map. Source:
    # Louisiana Legislature's official redistricting portal.
    "22": (
        "https://redist.legis.la.gov/2026_Files/Act2Congress/Shapefile/Shapefile - Act_2_(2026_RS).zip",
        "DISTRICT_I",
    ),
    # Tennessee — HB 7003, signed May 7, 2026. Source: Tennessee Comptroller
    # of the Treasury's Geographic Services (Office of the Comptroller
    # maintains the state's official redistricting maps).
    "47": (
        "https://comptroller.tn.gov/content/dam/cot/pa/documents/district-maps/congress-districts/NewCongressional26.zip",
        "DISTRICT",
    ),
    # Florida — signed by Gov. DeSantis May 4, 2026 (EOGPCRP2026), reworking
    # 21 of 28 districts. Source: Florida Senate's official redistricting page.
    "12": (
        "https://www.flsenate.gov/PublishedContent/Session/Congressional/EOGPCRP2026.zip",
        "DISTRICT",
    ),
}

# ArcGIS FeatureServer overrides: state FIPS -> (query URL, district-number column).
# Queried live as GeoJSON — Esri's REST API always returns WGS84 lon/lat for
# f=geojson regardless of the service's native CRS, so no reprojection needed.
_ARCGIS_DISTRICT_OVERRIDES: dict[str, tuple[str, str]] = {
    # California — AB 604, enacted via Proposition 50 (Nov 2025). Source:
    # California's official GIS open data hub (gis.data.ca.gov).
    "06": (
        "https://services3.arcgis.com/uknczv4rpevve42E/arcgis/rest/services/"
        "AB_604_-_California_Congressional_Districts_2027-2032_as_enacted_by_Proposition_50_view/"
        "FeatureServer/0/query",
        "DISTRICT",
    ),
    # Utah — court-ordered remedial map adopted Nov 10, 2025 after the
    # legislature's map was struck down for violating Prop 4's
    # anti-gerrymandering rules. Source: Utah's own state GIS portal (UGRC
    # SGID), which has already been updated to this map for 2026-2032.
    "49": (
        "https://services1.arcgis.com/99lidPhWCzftIe9K/arcgis/rest/services/"
        "political_us_congress_districts_2026_to_2032/FeatureServer/0/query",
        "DISTRICT",
    ),
}

MID_DECADE_REDISTRICTED_STATES: frozenset[str] = frozenset(
    _ZIP_DISTRICT_OVERRIDES.keys() | _ARCGIS_DISTRICT_OVERRIDES.keys()
)

_DISTRICT_SCHEMA_COLS = ["STATEFP", "CD119FP", "GEOID", "NAMELSAD", "geometry"]


def _normalize_district_override(gdf: gpd.GeoDataFrame, state_fips: str, district_col: str) -> gpd.GeoDataFrame:
    """Reshape a state-specific override GeoDataFrame into the same
    GEOID/CD119FP/NAMELSAD/STATEFP/geometry columns load_districts() otherwise
    gets from Census's cd119 file, so downstream code (seed_districts_for_state,
    counties_clipped_to_district) doesn't need to know which source a state's
    districts came from.
    """
    gdf = gdf.to_crs(epsg=4326)
    district_num = gdf[district_col].astype(int).astype(str).str.zfill(2)
    out = gpd.GeoDataFrame(
        {
            "STATEFP": state_fips,
            "CD119FP": district_num,
            "GEOID": state_fips + district_num,
            "NAMELSAD": "Congressional District " + district_num.astype(int).astype(str),
            "geometry": gdf.geometry.values,
        },
        crs=4326,
    )
    return out


def _download_zip_shapefile(url: str, cache_name: str) -> Path:
    # rglob, not glob: some sources (e.g. Texas's PLANC2308.zip) nest the
    # shapefile inside a subfolder rather than at the zip's top level.
    extract_dir = DATA_DIR / cache_name
    shp_candidates = list(extract_dir.rglob("*.shp")) if extract_dir.exists() else []
    if shp_candidates:
        return shp_candidates[0]

    try:
        resp = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"})
    except requests.exceptions.SSLError:
        # A couple of state .gov sites (Alabama's SoS, Ohio's redistricting
        # commission) serve a broken/incomplete cert chain — browsers paper
        # over it, but Python's verifier doesn't. Falling back to unverified
        # here only affects fetching a public, non-sensitive shapefile.
        resp = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0"}, verify=False)
    resp.raise_for_status()
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        zf.extractall(extract_dir)
    shp = list(extract_dir.rglob("*.shp"))
    if not shp:
        raise RuntimeError(f"No .shp found in {url}")
    return shp[0]


def _load_district_override(state_fips: str) -> gpd.GeoDataFrame:
    if state_fips in _ZIP_DISTRICT_OVERRIDES:
        url, district_col = _ZIP_DISTRICT_OVERRIDES[state_fips]
        shp_path = _download_zip_shapefile(url, f"cd_override_{state_fips}")
        gdf = gpd.read_file(shp_path)
        return _normalize_district_override(gdf, state_fips, district_col)

    if state_fips in _ARCGIS_DISTRICT_OVERRIDES:
        query_url, district_col = _ARCGIS_DISTRICT_OVERRIDES[state_fips]
        cache_path = DATA_DIR / f"cd_override_{state_fips}.geojson"
        if not cache_path.exists():
            resp = requests.get(
                query_url,
                params={"where": "1=1", "outFields": "*", "f": "geojson"},
                timeout=60,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            resp.raise_for_status()
            cache_path.write_bytes(resp.content)
        gdf = gpd.read_file(cache_path)
        return _normalize_district_override(gdf, state_fips, district_col)

    raise ValueError(f"No district override configured for state {state_fips!r}")


# Congressional districts legally extend across large inland sounds, bays,
# and estuaries (e.g. NC-1's jurisdiction over Pamlico/Albemarle Sound) — a
# real legal boundary, but Census's (and every override source's) cartographic
# polygon includes that open water as solid fill, which renders as a giant
# featureless blob rather than a coastline. Natural Earth's 10m physical land
# dataset is a standard, free, public-domain reference for exactly this kind
# of "clip a boundary to actual land" cartography problem — it's permanent
# physical geography, not election data, so (like state_timezones.py) it's
# fine as a fixed external reference rather than something sourced per-cycle.
NATURAL_EARTH_LAND_URL = "https://naciscdn.org/naturalearth/10m/physical/ne_10m_land.zip"


# Natural Earth's land polygons are continent-scale (e.g. all of mainland
# North America is a single, huge, tens-of-thousands-of-vertices polygon), so
# intersecting against the raw global dataset per-district is prohibitively
# slow. Pre-clip to a box covering all 50 states once (incl. AK, HI, PR) and
# reuse that much smaller, already-unioned polygon for every district.
_US_EXTENT_BBOX = (-180.0, 15.0, -64.0, 72.0)  # lon_min, lat_min, lon_max, lat_max


def _us_land_polygon():
    cache_dir = DATA_DIR / "ne_10m_land"
    shp_candidates = list(cache_dir.rglob("*.shp")) if cache_dir.exists() else []
    if not shp_candidates:
        resp = requests.get(NATURAL_EARTH_LAND_URL, timeout=90, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        cache_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            zf.extractall(cache_dir)
        shp_candidates = list(cache_dir.rglob("*.shp"))

    land = gpd.read_file(shp_candidates[0])
    land = gpd.clip(land, _US_EXTENT_BBOX)
    return land.geometry.union_all()


_US_LAND_POLYGON_CACHE = None

# A district's cartographic polygon and Natural Earth's coastline are two
# independently-drawn lines; along a complex coast they cross each other at
# slightly different points, and intersecting them leaves behind tiny
# leftover polygon crumbs and thin spikes — real land, but far too small/thin
# to mean anything at this map's resolution, and they render as stray dots.
# A plain area cutoff can't reliably tell those apart from a real small
# island (nationally, sliver-sized and legitimate-small-island areas turn out
# to span the same range) — but a morphological "opening" (erode by a small
# distance, then grow back by the same amount) does: a chunky island survives
# intact, while anything thinner than the erosion distance disappears,
# whatever its area. Uses the same distance as this module's existing
# simplification tolerance, so it doesn't add detail beyond what the rest of
# the map already renders at.
_OPENING_BUFFER_DEG = SIMPLIFY_TOLERANCE_DEG


def _remove_thin_artifacts(geom):
    opened = geom.buffer(-_OPENING_BUFFER_DEG).buffer(_OPENING_BUFFER_DEG)
    # If the opening erased the whole thing (a genuinely tiny/thin district
    # geometry, not just an artifact), keep the original rather than vanish it.
    return geom if opened.is_empty else opened


# A chunky-but-tiny islet (a few hundred meters across) survives the opening
# above intact — it's not a thin artifact — but at this map's scale it still
# renders as an indistinct speck rather than a recognizable landmass. For a
# simpler map, drop any polygon part under this absolute size regardless of
# shape (~10 km^2 at mid-latitudes — roughly a thirtieth of Rhode Island).
_MIN_ISLAND_AREA_DEG2 = 0.001


def _drop_slivers(geom):
    if geom.geom_type != "MultiPolygon":
        return geom
    kept = [p for p in geom.geoms if p.area >= _MIN_ISLAND_AREA_DEG2]
    if not kept:
        kept = [max(geom.geoms, key=lambda p: p.area)]
    return kept[0] if len(kept) == 1 else MultiPolygon(kept)


def _clip_to_land(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    global _US_LAND_POLYGON_CACHE
    if _US_LAND_POLYGON_CACHE is None:
        _US_LAND_POLYGON_CACHE = _us_land_polygon()
    land = _US_LAND_POLYGON_CACHE

    out = gdf.copy()
    clipped = out.geometry.intersection(land)
    # Fall back to the un-clipped geometry for the rare case a district's
    # intersection comes out empty (e.g. a topology edge case) rather than
    # silently dropping it from the map.
    clipped = clipped.where(~clipped.is_empty, out.geometry)
    clipped = clipped.apply(_remove_thin_artifacts)
    out["geometry"] = clipped.apply(_drop_slivers)
    return out


# load_districts(state_fips=...) result, cached for the life of the server
# process (module-level, not persisted) — the actual expensive part isn't
# the shapefile download (already disk-cached by _download_and_cache/
# _download_zip_shapefile) but the per-district land-clip in _clip_to_land
# (buffer + intersection against the whole-US land polygon), which measured
# at 14-19 seconds for a 52-district state recomputed from scratch. Callers
# that need this per request — state_districts_geojson (via
# seed_districts_for_state) and counties_clipped_to_district — were doing
# exactly that recompute on every single page load. A process-lifetime
# cache still recomputes on the next server restart, so a genuine source
# change (a new redistricting map) is picked up the same way a code change
# would be — restarting the server — same freshness guarantee as before,
# just not re-paid on every request within one run.
_DISTRICTS_BY_STATE_CACHE: dict[str, gpd.GeoDataFrame] = {}


def load_districts(state_fips: str | None = None) -> gpd.GeoDataFrame:
    if state_fips is not None:
        cached = _DISTRICTS_BY_STATE_CACHE.get(state_fips)
        if cached is not None:
            return cached
        if state_fips in MID_DECADE_REDISTRICTED_STATES:
            gdf = _load_district_override(state_fips)
        else:
            shp_path = _download_and_cache(CONGRESS_KIND)
            raw = gpd.read_file(shp_path)
            raw = raw[raw["STATEFP"] == state_fips].copy()
            gdf = raw.to_crs(epsg=4326)[_DISTRICT_SCHEMA_COLS]
        result = _clip_to_land(gdf)
        _DISTRICTS_BY_STATE_CACHE[state_fips] = result
        return result

    shp_path = _download_and_cache(CONGRESS_KIND)
    raw = gpd.read_file(shp_path)
    raw = raw[~raw["STATEFP"].isin(EXCLUDED_FIPS | MID_DECADE_REDISTRICTED_STATES)].copy()
    raw = raw.to_crs(epsg=4326)[_DISTRICT_SCHEMA_COLS]

    overrides = [_load_district_override(fips) for fips in sorted(MID_DECADE_REDISTRICTED_STATES)]
    gdf = gpd.GeoDataFrame(pd.concat([raw] + overrides, ignore_index=True), crs=4326)
    return _clip_to_land(gdf)


def seed_states(db) -> int:
    gdf = load_states()
    count = 0
    for _, row in gdf.iterrows():
        fips = row["STATEFP"]
        abbr = row["STUSPS"]
        existing = db.get(State, fips)
        tz_ids = STATE_TIMEZONES.get(abbr, [])
        if not tz_ids:
            raise RuntimeError(f"No timezone mapping for state {abbr!r} — add it to state_timezones.py")
        if existing:
            existing.name = row["NAME"]
            existing.abbr = abbr
            existing.timezone_ids = ",".join(tz_ids)
        else:
            db.add(State(fips=fips, name=row["NAME"], abbr=abbr, timezone_ids=",".join(tz_ids)))
            count += 1
    db.commit()
    return count


# Census LSAD '25' = independent city (not part of any county) — 40 of them
# nationwide: 38 in Virginia, plus Baltimore (MD) and St. Louis (MO). Six of
# these share their bare NAME with an unrelated same-state county (Baltimore,
# St. Louis, and VA's Fairfax/Franklin/Richmond/Roanoke each have both a
# county and an independent city of the same name) — e.g. Baltimore County
# (24005) and Baltimore city (24510) would otherwise both just be "Baltimore"
# on the map. Only those get a "City" suffix (e.g. "Baltimore City"); the
# other 34 independent cities are unambiguous as their plain name and get no
# suffix. Collisions are detected per-state from the actual NAME values
# (not a hardcoded list), so this holds even if that set of 6 ever changes.
INDEPENDENT_CITY_LSAD = "25"


def _county_display_names(gdf: gpd.GeoDataFrame) -> "pd.Series":
    """The "City"-suffix-on-collision display name (see comment above) for
    every row in a counties (or county-subdivision) GeoDataFrame, keyed by
    row index — shared by every code path that renders a county name
    (DB-backed seeding, and the on-the-fly district-clip view that never
    touches the County table), so the fix applies everywhere a county name
    shows up, not just the seeded rows. A no-op for GeoDataFrames with no
    LSAD column or no '25' rows (e.g. Maine's townships), since the
    collision check only ever matches independent cities.
    """
    name_counts = gdf["NAME"].value_counts()
    if "LSAD" not in gdf.columns:
        return gdf["NAME"]
    return gdf.apply(
        lambda row: f"{row['NAME']} City"
        if row["LSAD"] == INDEPENDENT_CITY_LSAD and name_counts.get(row["NAME"], 0) > 1
        else row["NAME"],
        axis=1,
    )


def seed_counties_for_state(db, state_fips: str) -> int:
    gdf = load_counties(state_fips=state_fips)
    gdf["DISPLAY_NAME"] = _county_display_names(gdf)
    count = 0
    for _, row in gdf.iterrows():
        fips = row["GEOID"]
        name = row["DISPLAY_NAME"]
        geom_geojson = gpd.GeoSeries([row["geometry"]], crs=4326).to_json()
        existing = db.get(County, fips)
        if existing:
            existing.name = name
            existing.geometry_geojson = geom_geojson
        else:
            db.add(County(fips=fips, state_fips=state_fips, name=name, geometry_geojson=geom_geojson))
            count += 1
    db.commit()
    return count


MAINE_FIPS = "23"
RHODE_ISLAND_FIPS = "44"
# States whose real election/registration reporting unit is the city/town
# (Census county subdivision), not the county — Maine's 16 counties and
# Rhode Island's 5 counties both exist only as historical/judicial
# geography with no election-administration role; each state's Secretary of
# State/Board of Elections reports by city/town instead.
TOWN_LEVEL_STATE_FIPS = {MAINE_FIPS, RHODE_ISLAND_FIPS}


def seed_town_subdivisions_for_state(db, state_fips: str) -> int:
    """Populate the County table with a TOWN_LEVEL_STATE_FIPS state's towns/
    cities (Census county subdivisions) instead of its (real but
    non-functional, for election purposes) counties — see
    load_civicapi.py's docstring for Maine's case; Rhode Island's is
    identical (5 counties with no governmental role; the Secretary of
    State's own registration data and RI Board of Elections results are
    both reported by city/town).
    """
    gdf = load_county_subdivisions(state_fips)
    count = 0
    for _, row in gdf.iterrows():
        fips = row["GEOID"]
        geom_geojson = gpd.GeoSeries([row["geometry"]], crs=4326).to_json()
        existing = db.get(County, fips)
        if existing:
            existing.name = row["NAME"]
            existing.geometry_geojson = geom_geojson
        else:
            db.add(County(fips=fips, state_fips=state_fips, name=row["NAME"], geometry_geojson=geom_geojson))
            count += 1
    db.commit()
    return count


# Once a state's districts have been written to the DB from a given
# process's (now process-cached, see _DISTRICTS_BY_STATE_CACHE) source
# geometry, doing it again in the same process is provably a no-op — same
# source in, same rows out — so skip it. Before this, every House
# district-list page view re-ran ~52 GeoJSON serializations plus a DB
# round-trip per district (measured at ~1.7-2.2s for California) even
# though nothing had changed since the last request.
_SEEDED_DISTRICT_STATES: set[str] = set()


def seed_districts_for_state(db, state_fips: str) -> int:
    if state_fips in _SEEDED_DISTRICT_STATES:
        return 0
    gdf = load_districts(state_fips=state_fips)
    count = 0
    for _, row in gdf.iterrows():
        fips = row["GEOID"]
        district_number = row["CD119FP"]
        is_at_large = district_number in ("00", "0")
        geom_geojson = gpd.GeoSeries([row["geometry"]], crs=4326).to_json()
        existing = db.get(District, fips)
        if existing:
            existing.district_number = district_number
            existing.name = row["NAMELSAD"]
            existing.is_at_large = is_at_large
            existing.geometry_geojson = geom_geojson
        else:
            db.add(District(
                fips=fips, state_fips=state_fips, district_number=district_number,
                name=row["NAMELSAD"], is_at_large=is_at_large, geometry_geojson=geom_geojson,
            ))
            count += 1
    db.commit()
    _SEEDED_DISTRICT_STATES.add(state_fips)
    return count


def counties_clipped_to_district(state_fips: str, district_fips: str) -> gpd.GeoDataFrame:
    """County (or, for Maine, township) geometries clipped to a single
    district's boundary — a district often only partially overlaps a county,
    so this cuts each county polygon down to just the piece inside the
    district rather than showing whole counties that spill outside it.
    Computed fresh from the (locally cached, no re-download needed)
    boundary shapefiles rather than persisted, since it's cheap on already-
    simplified 500k-resolution geometry.
    """
    districts_gdf = load_districts(state_fips=state_fips)
    match = districts_gdf[districts_gdf["GEOID"] == district_fips]
    if match.empty:
        raise ValueError(f"No district {district_fips!r} found in state {state_fips!r}")
    district_geom = match.iloc[0]["geometry"]

    counties_gdf = load_county_subdivisions(state_fips) if state_fips in TOWN_LEVEL_STATE_FIPS else load_counties(state_fips=state_fips)
    # Collision detection (see _county_display_names) needs the whole state's
    # names, so this runs before clipping down to just the district's slice.
    counties_gdf = counties_gdf.copy()
    counties_gdf["DISPLAY_NAME"] = _county_display_names(counties_gdf)
    clipped = gpd.clip(counties_gdf, district_geom)
    return clipped[~clipped.geometry.is_empty]


if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        n = seed_states(db)
        print(f"Seeded/updated states; {n} new rows.")
    finally:
        db.close()
