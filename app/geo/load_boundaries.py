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
import json
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
from shapely import make_valid
from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union

from app.db import SessionLocal, init_db
from app.geo.state_timezones import STATE_TIMEZONES
from app.geo.display_geometry import simplify_coverage
from app.geo.land_only import without_water
from app.models.election import AlaskaHouseDistrict, County, District, District2024, State

# Force the fiona I/O backend instead of geopandas' default (pyogrio):
# pyogrio's bundled sqlite3 DLL gets blocked by Windows Smart App Control on
# this machine (unsigned binary, "did not meet the Enterprise signing level
# requirements" per Microsoft-Windows-CodeIntegrity/Operational) once Smart
# App Control has moved from evaluation to fully-on enforcement, which per
# Microsoft can only be reverted by reinstalling Windows -- not something to
# ask of a dev machine over a single dependency. fiona reads the exact same
# shapefiles/GeoJSON with no functional difference here.
gpd.options.io_engine = "fiona"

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
    gdf["geometry"] = simplify_coverage(gdf.geometry, SIMPLIFY_TOLERANCE_DEG)
    _STATES_CACHE = gdf.to_crs(epsg=4326)
    return _STATES_CACHE


CT_FIPS = "09"


def load_counties(state_fips: str | None = None) -> gpd.GeoDataFrame:
    shp_path = _download_and_cache("county")
    gdf = gpd.read_file(shp_path)
    if state_fips is not None:
        gdf = gdf[gdf["STATEFP"] == state_fips].copy()
    else:
        gdf = gdf[~gdf["STATEFP"].isin(EXCLUDED_FIPS)].copy()
    return gdf.to_crs(epsg=4326)


_AK_SLDL_FIPS = "02"


def _download_ak_sldl_shapefile() -> Path:
    """Alaska's real State House District cartographic boundary file --
    same Census cartographic-boundary product family as counties (500k
    generalized, already web-simplified), just state-scoped rather than
    nationwide (cb_{year}_02_sldl_500k.zip, not the cb_{year}_us_{kind}_500k
    pattern _download_and_cache uses for nationwide files), so this is its
    own small download helper rather than a parameter to that one."""
    extract_dir = DATA_DIR / "cb_02_sldl_500k"
    shp_candidates = list(extract_dir.glob("*.shp")) if extract_dir.exists() else []
    if shp_candidates:
        return shp_candidates[0]

    last_error: Exception | None = None
    for year in CENSUS_VINTAGES_TO_TRY:
        url = f"https://www2.census.gov/geo/tiger/GENZ{year}/shp/cb_{year}_{_AK_SLDL_FIPS}_sldl_500k.zip"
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

    raise RuntimeError(f"Could not download Alaska SLDL boundary file. Last error: {last_error}")


# Real, verified live 2026-08-19 against cb_2023_02_sldl_500k.shp: 40 rows,
# real columns STATEFP/SLDLST/GEOID/NAME/NAMELSAD/LSY (LSY=2022, confirming
# this is Alaska's real court-ordered post-redistricting-litigation map,
# current for the 2026 cycle) -- SLDLST is a real 3-digit zero-padded
# district number (e.g. "039"), re-padded to 2 digits here to match the
# real 2-digit district prefix Alaska's own precinct-CSV Pct_Id scheme uses
# (see alaska_client.py), so results join against this table's PK with no
# reformatting on either side.
_AK_HOUSE_DISTRICTS_CACHE: gpd.GeoDataFrame | None = None


def load_ak_house_districts() -> gpd.GeoDataFrame:
    global _AK_HOUSE_DISTRICTS_CACHE
    if _AK_HOUSE_DISTRICTS_CACHE is not None:
        return _AK_HOUSE_DISTRICTS_CACHE
    shp_path = _download_ak_sldl_shapefile()
    gdf = gpd.read_file(shp_path)
    gdf["geometry"] = simplify_coverage(gdf.geometry, SIMPLIFY_TOLERANCE_DEG)
    _AK_HOUSE_DISTRICTS_CACHE = gdf.to_crs(epsg=4326)
    return _AK_HOUSE_DISTRICTS_CACHE


def seed_ak_house_districts(db) -> int:
    gdf = load_ak_house_districts()
    count = 0
    for _, row in gdf.iterrows():
        district_number = str(int(row["SLDLST"])).zfill(2)
        geom_geojson = gpd.GeoSeries([row["geometry"]], crs=4326).to_json()
        existing = db.get(AlaskaHouseDistrict, district_number)
        if existing:
            existing.name = row["NAMELSAD"]
            existing.geometry_geojson = geom_geojson
        else:
            db.add(AlaskaHouseDistrict(
                district_number=district_number, name=row["NAMELSAD"], geometry_geojson=geom_geojson,
            ))
            count += 1
    db.commit()
    return count


def load_county_subdivisions(state_fips: str) -> gpd.GeoDataFrame:
    """County subdivisions (MCDs) — Census's term for the townships/towns that
    New England states, Maine included, actually report election results by,
    rather than by county. Same cartographic-boundary source (cb_*_cousub_500k)
    as counties for every state except Rhode Island (see TIGER_DETAIL_STATE_FIPS
    below), which uses full-resolution TIGER/Line instead — RI's real
    coastline (Narragansett Bay's many necks/bays, Aquidneck/Conanicut/Block
    Island) is visibly flattened at 500k's web-generalized resolution given
    how small and intricate the state's shoreline is relative to its overall
    size (confirmed live 2026-09-09 comparing both at the same zoom level).
    """
    if state_fips in TIGER_DETAIL_STATE_FIPS:
        shp_path = _download_tiger_cousub(state_fips)
        gdf = gpd.read_file(shp_path)
        # TIGER/Line's own convention for a coastal state's offshore water
        # not assigned to any real municipality: one placeholder row per
        # state, NAMELSAD "County subdivisions not defined", ALAND=0 --
        # confirmed live (Rhode Island: exactly 1 such row alongside its 39
        # real towns/cities). Not a real town -- dropped before use, same as
        # the 500k cartographic file (which never carries this row at all)
        # implicitly already excludes it for every other state here.
        gdf = gdf[gdf["ALAND"] > 0].copy()
    else:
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
# North Carolina, and Ohio; then the Supreme Court's April 29, 2026 ruling in
# Louisiana v. Callais (gutting VRA Section 2's majority-minority district
# requirement) triggered a second wave in Louisiana, Tennessee, Florida, and
# — after further litigation — Alabama. Census's cb_*_us_cd119_500k file —
# confirmed by comparing land-area figures for known-redrawn districts
# across the 2024 and 2025 vintages — has NOT been republished with any of
# these new lines, so for these states load_districts() fetches each
# state's own officially enacted map instead of the generic Census file.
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
# Missouri is the opposite case — a real override that was added, then
# deliberately REMOVED once the courts settled it, rather than one that
# stayed needed all cycle: Missouri's legislature passed its own mid-decade
# remap in Sept 2025 (Gov. Kehoe signed it), redrawing the 5th District
# (Kansas City, Rep. Emanuel Cleaver) to flip Missouri from a 6R-2D map
# toward 7R-1D. It was used for the Aug 2026 primary, but the Missouri
# Supreme Court ruled Sept 3, 2026 that a citizen veto-referendum petition
# against it was valid, blocking the new map for the November 2026 general
# and ordering the state's PREVIOUS (2022-drawn) map used instead, with the
# referendum itself (Missouri Proposition A) on the Nov 3, 2026 ballot. A
# federal district judge then ordered the opposite (use the new map,
# finding the old one unconstitutional) — but the U.S. Supreme Court
# stayed that federal order on Sept 10, 2026, without dissent, putting the
# 2022 map back in effect for 2026 and leaving it there "absent additional
# Supreme Court intervention" (the underlying Eighth Circuit appeal
# continues, but per that stay's own terms cannot change the 2026 map).
# That 2022 map is exactly what Census's own cd119 file already reflects
# (Missouri's 8 districts kept the same seat count and numbering either
# way — only the boundaries moved), so once the Supreme Court's stay
# settled which map actually governs 2026, the override here was removed
# entirely rather than pointed at a second real source: Missouri simply
# falls through to the generic Census file below like any other
# never-redistricted state, correctly reverting DISTRICT ROWS ALREADY
# SEEDED IN THE DB too, since seed_districts_for_state upserts by GEOID
# (unchanged across both maps) rather than only inserting once.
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


# Natural Earth's land polygon treats the Great Lakes as land, so the land clip alone leaves a district's legal
# extent over Lake Erie (and other lake/maritime areas) in place. The Census county boundary file is cut at the
# shoreline, so an override district (which comes from a state's own enacted-map file, not the Census file) is also
# held to the union of its state's counties: only land remains, never maritime borders.
_SHORELINE_BUFFER_DEG = 0.003  # tolerance for the two independently drawn coastlines


def _clip_to_shoreline(gdf: gpd.GeoDataFrame, state_fips: str) -> gpd.GeoDataFrame:
    counties = gpd.read_file(_download_and_cache("county"))
    counties = counties[counties["STATEFP"] == state_fips]
    if counties.empty:
        return gdf
    land = counties.to_crs(epsg=4326).geometry.union_all().buffer(_SHORELINE_BUFFER_DEG)
    out = gdf.copy()
    clipped = out.geometry.intersection(land)
    out["geometry"] = clipped.where(~clipped.is_empty, out.geometry)
    return out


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
    # Opening every district independently rounds shared corners inward,
    # leaving white wedges between districts at high zoom. A single shared
    # land mask already removes maritime extents without separating borders.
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
            gdf = _clip_to_shoreline(_load_district_override(state_fips), state_fips)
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


_DISTRICTS_2024_BY_STATE_CACHE: dict[str, gpd.GeoDataFrame] = {}


def load_districts_2024(state_fips: str) -> gpd.GeoDataFrame:
    """The districts as they existed for the November 2024 election —
    always the plain Census cd119 file, never a MID_DECADE_REDISTRICTED_STATES
    override, regardless of whether this state has since redrawn its map.
    Only meaningfully different from load_districts() for that ~10-state
    set (everywhere else, load_districts() already returns this same data,
    since Census's cd119 file never changed for a state that didn't
    redistrict) — used exclusively by the House (Special) map's district
    geometry, kept in a fully separate cache/table from the regular House
    map's District rows so the two can genuinely diverge per CLAUDE.md's
    no-fabrication rule (each showing its own real, sourced map, not one
    overwriting the other).
    """
    cached = _DISTRICTS_2024_BY_STATE_CACHE.get(state_fips)
    if cached is not None:
        return cached
    shp_path = _download_and_cache(CONGRESS_KIND)
    raw = gpd.read_file(shp_path)
    raw = raw[raw["STATEFP"] == state_fips].copy()
    gdf = raw.to_crs(epsg=4326)[_DISTRICT_SCHEMA_COLS]
    result = _clip_to_land(gdf)
    _DISTRICTS_2024_BY_STATE_CACHE[state_fips] = result
    return result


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
        # Land only (owner, 2026-12-22): the lakes, bays and sounds the Census boundaries run across are cut out (app/geo/land_only.py).
        geom_geojson = gpd.GeoSeries([without_water(state_fips, row["geometry"])], crs=4326).to_json()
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
VERMONT_FIPS = "50"
MASSACHUSETTS_FIPS = "25"
NEW_HAMPSHIRE_FIPS = "33"

# Which TOWN_LEVEL_STATE_FIPS states get their town/city geometry from full
# TIGER/Line (see load_county_subdivisions) instead of the standard
# cb_*_cousub_500k cartographic file every other state/office here uses.
# Rhode Island only, for now -- a real, requested exception, not a change to
# every New England state's own existing look. TIGER/Line has no nationwide
# COUSUB bundle (unlike cb_us_cousub_500k), so this is fetched per-state.
TIGER_DETAIL_STATE_FIPS = {RHODE_ISLAND_FIPS}


def _download_tiger_cousub(state_fips: str) -> Path:
    """Full-resolution (un-generalized) TIGER/Line county-subdivision
    shapefile for one state -- confirmed live 2026-09-09 for Rhode Island
    (tl_{year}_44_cousub.zip, ~400KB). Same download/cache/retry shape as
    _download_and_cache above, just state-scoped rather than nationwide."""
    extract_dir = DATA_DIR / f"tl_{state_fips}_cousub"
    shp_candidates = list(extract_dir.glob("*.shp")) if extract_dir.exists() else []
    if shp_candidates:
        return shp_candidates[0]

    last_error: Exception | None = None
    for year in CENSUS_VINTAGES_TO_TRY:
        url = f"https://www2.census.gov/geo/tiger/TIGER{year}/COUSUB/tl_{year}_{state_fips}_cousub.zip"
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
        f"Could not download TIGER/Line COUSUB file for state_fips={state_fips!r}. "
        f"Last error: {last_error}"
    )
# States whose real election/registration reporting unit is the city/town
# (Census county subdivision), not the county — Maine's 16 counties and
# Rhode Island's 5 counties both exist only as historical/judicial
# geography with no election-administration role, and Connecticut
# eliminated county government outright in 2022 (Census's current
# cartographic vintages report 9 post-2022 planning regions as its
# county-equivalent geography instead, which this app doesn't use either —
# see load_civicapi.py, which confirmed civicAPI itself reports CT results
# by town). Vermont's counties are likewise judicial/administrative
# districts only, with no role in running elections. Massachusetts is the
# same story: its 14 counties have no election-administration role either
# (city/town clerks run and report elections directly, confirmed live
# 2026-08-20 -- no unified statewide results feed exists at all; each of
# the state's 351 real cities/towns reports independently). New Hampshire
# is a real, subtler case: its own official per-office results workbooks
# (sos.nh.gov -- see app/services/new_hampshire_client.py) DO carry a
# "Sum {Office}" county-subtotal sheet, which is what an earlier pass here
# mistakenly treated as the finest real granularity available -- but the
# SAME workbook (confirmed live 2026-09-04, re-checking both the 2024
# primary AND general election files) also carries one real additional
# sheet per county with a genuine per-town/per-ward row for every one of
# NH's 234 real towns/cities (a congressional district's own workbook,
# which doesn't align to whole counties, skips the county layer entirely
# and gives real per-town rows directly on its one sheet). NH's counties
# have no election-administration role of their own, same as the other
# four states here -- the county subtotal sheet is just a rollup NH's own
# system additionally publishes, not the real reporting unit. Each of
# these five states' Secretary of State/Board of Elections reports real
# results and registration by city/town instead.
TOWN_LEVEL_STATE_FIPS = {MAINE_FIPS, RHODE_ISLAND_FIPS, CT_FIPS, VERMONT_FIPS, MASSACHUSETTS_FIPS, NEW_HAMPSHIRE_FIPS}


def seed_town_subdivisions_for_state(db, state_fips: str) -> int:
    """Populate the County table with a TOWN_LEVEL_STATE_FIPS state's towns/
    cities (Census county subdivisions) instead of its (real but
    non-functional, for election purposes) counties — see
    load_civicapi.py's docstring for Maine's case; Rhode Island,
    Connecticut, and Vermont are the same story (see TOWN_LEVEL_STATE_FIPS
    above).

    Vermont (and Maine) each have a handful of genuinely separate
    municipalities that share a bare name — e.g. Vermont's "Barre city" and
    "Barre town" are two real, adjacent, independently-elected places, not a
    data error — but Census's plain NAME column collapses both to "Barre",
    which silently produced two County rows with an identical, ambiguous
    name (confirmed live: Barre/Newport/Rutland/St. Albans in Vermont, each
    city+town pair). Falls back to NAMELSAD (Census's own disambiguated
    "Barre city"/"Barre town" form, title-cased for consistency with other
    states' "X City" naming) only for names that actually collide within
    this state, so the ~250 Vermont towns with no collision keep their
    plain, unsuffixed name.
    """
    gdf = load_county_subdivisions(state_fips)
    name_counts = gdf["NAME"].value_counts()
    count = 0
    for _, row in gdf.iterrows():
        fips = row["GEOID"]
        name = row["NAME"] if name_counts[row["NAME"]] == 1 else row["NAMELSAD"].title()
        geom_geojson = gpd.GeoSeries([without_water(state_fips, row["geometry"])], crs=4326).to_json()   # land only, as for counties
        existing = db.get(County, fips)
        if existing:
            existing.name = name
            existing.geometry_geojson = geom_geojson
        else:
            db.add(County(fips=fips, state_fips=state_fips, name=name, geometry_geojson=geom_geojson))
            count += 1
    db.commit()
    return count


DC_FIPS = "11"
# DC's real County-equivalent geography is a single county-level FIPS
# (11001, "District of Columbia") with no Census county subdivisions at
# all -- unlike the TOWN_LEVEL_STATE_FIPS states above, there's no
# nationwide Census layer to fall back on for a finer breakdown. DC's own
# real election/administration unit below the whole-district level is the
# Ward (8 of them, last redrawn in 2022 following the 2020 Census) --
# real, Census-recognized geography (SUMLEV 610, its own GEOID scheme
# "610U600US1100{N}"), sourced directly from DC's own GIS open-data
# ArcGIS feature service (opendata.dc.gov "Wards from 2022"; the same
# FeatureServer DC's own Office of Planning publishes for real, confirmed
# by cross-checking the returned per-ward area/population fields against
# DC's own published 2022 redistricting summary). Reuses the government's
# own real per-ward GEOCODE field ("11001".."11008") as County.fips --
# not a synthetic scheme -- since the old single 11001 "District of
# Columbia" row this replaces is being fully retired anyway (see
# ingestion/migrate_dc_to_wards.py), the same one-time full swap CT/VT/
# Maine/RI did when they moved to town-level geography.
DC_WARDS_QUERY_URL = (
    "https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/"
    "Administrative_Other_Boundaries_WebMercator/MapServer/53/query"
    "?where=1%3D1&outFields=*&outSR=4326&f=geojson"
)
# DC's wards are small (the whole district is ~10mi across) but the
# source geometry is very high-resolution (thousands of vertices per
# ward, likely traced at property-line precision) -- a much finer
# tolerance than SIMPLIFY_TOLERANCE_DEG (tuned for whole-country/state
# scale) keeps the shapes crisp at DC's actual on-screen size while still
# cutting well-redundant vertices for web performance.
DC_WARD_SIMPLIFY_TOLERANCE_DEG = 0.00008  # ~8m at DC's latitude


def load_dc_wards() -> gpd.GeoDataFrame:
    """Fetches (and locally caches) DC's real 2022 Ward boundaries."""
    cache_path = DATA_DIR / "dc_wards_2022.geojson"
    if not cache_path.exists():
        resp = requests.get(DC_WARDS_QUERY_URL, timeout=60)
        resp.raise_for_status()
        cache_path.write_bytes(resp.content)
    gdf = gpd.read_file(cache_path)
    gdf["geometry"] = simplify_coverage(gdf.geometry, DC_WARD_SIMPLIFY_TOLERANCE_DEG)
    return gdf.to_crs(epsg=4326) if gdf.crs is not None and gdf.crs.to_epsg() != 4326 else gdf


def seed_dc_wards(db) -> int:
    """Populates the County table with DC's 8 real Wards in place of the
    single whole-district 11001 row -- see DC_FIPS's docstring above."""
    gdf = load_dc_wards()
    count = 0
    for _, row in gdf.iterrows():
        fips = str(row["GEOCODE"])
        name = row["NAME"]  # DC GIS's own "Ward N" label
        geom_geojson = gpd.GeoSeries([row["geometry"]], crs=4326).to_json()
        existing = db.get(County, fips)
        if existing:
            existing.name = name
            existing.geometry_geojson = geom_geojson
        else:
            db.add(County(fips=fips, state_fips=DC_FIPS, name=name, geometry_geojson=geom_geojson))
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


DISTRICT_SEED_CODE_VERSION = "seed-v4-shared-borders"  # v4: keep district corners edge-matched when clipping to land


def _snap_for_web(geom):
    """District boundary snapped to a 0.00001-degree grid (~1 m) before it is stored: the unsnapped ~14-digit
    coordinates made a Texas district list ~16 MB of JSON to parse, round and send on every cold request."""
    import shapely

    snapped = shapely.set_precision(geom, 0.00001)
    return snapped if not snapped.is_empty else geom
_DISTRICT_SEED_STAMP = Path(__file__).resolve().parent.parent.parent / "data" / "boundaries" / ".district_seed_stamp.json"


def _district_seed_signature(state_fips: str) -> str:
    """Fingerprint of everything a state's seeded district geometry is derived from (the Census district file,
    this state's mid-decade override, the land/water clip sources) plus the seeding code version. Unchanged
    fingerprint + rows already in the table = the stored geometry is current, no shapefile work needed."""
    import os

    root = _DISTRICT_SEED_STAMP.parent
    newest = 0.0
    for name in ("cb_us_cd119_500k", f"cd_override_{state_fips}", f"cd_override_{state_fips}.geojson", "ne_10m_land",
                 "noaa_cusp_N40W075", "ri_areawater_combined.gpkg"):
        path = root / name
        if path.is_dir():
            for entry in os.scandir(path):
                newest = max(newest, entry.stat().st_mtime)
        elif path.exists():
            newest = max(newest, path.stat().st_mtime)
    return f"{DISTRICT_SEED_CODE_VERSION}|{newest:.0f}"


def _read_seed_stamp() -> dict:
    try:
        return json.loads(_DISTRICT_SEED_STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_seed_stamp(key: str, signature: str) -> None:
    stamp = _read_seed_stamp()
    stamp[key] = signature
    try:
        tmp = _DISTRICT_SEED_STAMP.with_suffix(".tmp")
        tmp.write_text(json.dumps(stamp), encoding="utf-8")
        tmp.replace(_DISTRICT_SEED_STAMP)
    except OSError:
        pass  # without a stamp the next process simply re-seeds


def seed_districts_for_state(db, state_fips: str) -> int:
    if state_fips in _SEEDED_DISTRICT_STATES:
        return 0
    signature = _district_seed_signature(state_fips)
    if _read_seed_stamp().get(state_fips) == signature and db.query(District).filter(District.state_fips == state_fips).first():
        _SEEDED_DISTRICT_STATES.add(state_fips)  # already prepared by an earlier process: no request-path seeding
        return 0
    gdf = load_districts(state_fips=state_fips)
    count = 0
    for _, row in gdf.iterrows():
        fips = row["GEOID"]
        district_number = row["CD119FP"]
        is_at_large = district_number in ("00", "0")
        geom_geojson = gpd.GeoSeries([_snap_for_web(row["geometry"])], crs=4326).to_json()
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
    _write_seed_stamp(state_fips, signature)
    return count


_SEEDED_DISTRICT_2024_STATES: set[str] = set()


def seed_2024_districts_for_state(db, state_fips: str) -> int:
    """Populates District2024 — only meaningful for
    MID_DECADE_REDISTRICTED_STATES (see load_districts_2024's docstring),
    but safe to call for any state, mirroring seed_districts_for_state's
    shape/behavior exactly, just against the 2024-boundary source and table."""
    if state_fips in _SEEDED_DISTRICT_2024_STATES:
        return 0
    signature = _district_seed_signature(state_fips)
    if _read_seed_stamp().get(f"2024:{state_fips}") == signature and db.query(District2024).filter(District2024.state_fips == state_fips).first():
        _SEEDED_DISTRICT_2024_STATES.add(state_fips)
        return 0
    gdf = load_districts_2024(state_fips)
    count = 0
    for _, row in gdf.iterrows():
        fips = row["GEOID"]
        district_number = row["CD119FP"]
        is_at_large = district_number in ("00", "0")
        geom_geojson = gpd.GeoSeries([_snap_for_web(row["geometry"])], crs=4326).to_json()
        existing = db.get(District2024, fips)
        if existing:
            existing.district_number = district_number
            existing.name = row["NAMELSAD"]
            existing.is_at_large = is_at_large
            existing.geometry_geojson = geom_geojson
        else:
            db.add(District2024(
                fips=fips, state_fips=state_fips, district_number=district_number,
                name=row["NAMELSAD"], is_at_large=is_at_large, geometry_geojson=geom_geojson,
            ))
            count += 1
    db.commit()
    _SEEDED_DISTRICT_2024_STATES.add(state_fips)
    _write_seed_stamp(f"2024:{state_fips}", signature)
    return count


_CLIPPED_COUNTIES_CACHE: dict[tuple[str, str, bool], gpd.GeoDataFrame] = {}


def counties_clipped_to_district(state_fips: str, district_fips: str, use_2024_boundaries: bool = False) -> gpd.GeoDataFrame:
    """County (or, for a TOWN_LEVEL_STATE_FIPS state, town) geometries
    clipped to a single district's boundary — a district often only
    partially overlaps a county,
    so this cuts each county polygon down to just the piece inside the
    district rather than showing whole counties that spill outside it.
    use_2024_boundaries switches to the pre-redistricting district shape
    (see load_districts_2024) for the House (Special) map — the same
    district_fips GEOID scheme either way, just a different source
    geometry for the ~10 redrawn states.

    Exact intersections are cached in memory and on disk. A prepared disk
    file avoids first-request shapefile reads and clipping after restart;
    its source/code fingerprint rejects obsolete geometry. Run
    ingestion.prepare_district_clips after updating boundary inputs.
    """
    cache_key = (state_fips, district_fips, use_2024_boundaries)
    cached = _CLIPPED_COUNTIES_CACHE.get(cache_key)
    if cached is not None:
        return cached

    from app.geo.district_clip_cache import load_or_build
    result = load_or_build(state_fips, district_fips, use_2024_boundaries, DATA_DIR,
        lambda: _compute_district_counties_clip(state_fips, district_fips, use_2024_boundaries))
    _CLIPPED_COUNTIES_CACHE[cache_key] = result
    return result


def _compute_district_counties_clip(state_fips: str, district_fips: str, use_2024_boundaries: bool) -> gpd.GeoDataFrame:
    districts_gdf = load_districts_2024(state_fips) if use_2024_boundaries else load_districts(state_fips=state_fips)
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
    clipped = clipped[~clipped.geometry.is_empty]
    clipped["geometry"] = clipped["geometry"].apply(_largest_polygon)
    result = _drop_clip_sliver_rows(clipped)
    if state_fips in TOWN_LEVEL_STATE_FIPS:
        return result
    return _restore_islands(result, counties_gdf, state_fips, district_fips, use_2024_boundaries)


# Islands. The clip above keeps one piece per county, against a district shape already trimmed to a coarse world coastline that loses small islands: Florida's
# 28th district was drawn without any of the Keys (owner, 2026-12-24). So membership is asked of the district AS ENACTED (the source file, before any trimming,
# whose lines run through the water around islands), and a county that lies inside it is drawn with its own whole outline, exactly as on the statewide county map.
_WHOLE_COUNTY_SHARE = 0.99
# Checked by hand. Counties a district line splits whose detached islands lie on this district's side (FL-28: Miami-Dade's Elliott Key group, uninhabited, in
# Biscayne National Park), and counties the clip brushes that are no part of the district (FL-28: a strip of Collier along the shared border).
_SPLIT_COUNTY_ISLANDS = {("1228", "12086")}
_NOT_IN_DISTRICT = {("1228", "12021")}
_ENACTED_DISTRICTS_CACHE: dict[tuple[str, bool], gpd.GeoDataFrame] = {}


def _enacted_district(state_fips: str, district_fips: str, use_2024_boundaries: bool):
    """The district's shape straight from its source file (None when the file has no such district)."""
    key = (state_fips, use_2024_boundaries)
    gdf = _ENACTED_DISTRICTS_CACHE.get(key)
    if gdf is None:
        if not use_2024_boundaries and state_fips in MID_DECADE_REDISTRICTED_STATES:
            gdf = _load_district_override(state_fips)
        else:
            raw = gpd.read_file(_download_and_cache(CONGRESS_KIND))
            gdf = raw[raw["STATEFP"] == state_fips]
        gdf = _ENACTED_DISTRICTS_CACHE[key] = gdf.to_crs(epsg=4326)
    match = gdf[gdf["GEOID"] == district_fips]
    return None if match.empty else make_valid(match.geometry.union_all())


def _restore_islands(clipped: gpd.GeoDataFrame, counties: gpd.GeoDataFrame, state_fips: str, district_fips: str, use_2024_boundaries: bool) -> gpd.GeoDataFrame:
    """Give the clipped county rows back the land the clip lost. `counties` is the frame `clipped` was cut from (same index)."""
    enacted = _enacted_district(state_fips, district_fips, use_2024_boundaries)
    if enacted is None:
        return clipped
    clipped = clipped.copy()
    for index in list(clipped.index):
        geoid, county = clipped.at[index, "GEOID"], counties.at[index, "geometry"]
        if not use_2024_boundaries and (district_fips, geoid) in _NOT_IN_DISTRICT:
            clipped = clipped.drop(index)
        elif county.intersection(enacted).area >= _WHOLE_COUNTY_SHARE * county.area:
            clipped.at[index, "geometry"] = county
        elif not use_2024_boundaries and (district_fips, geoid) in _SPLIT_COUNTY_ISLANDS:
            piece = clipped.at[index, "geometry"]
            islands = [part for part in getattr(county, "geoms", []) if not part.intersects(piece) and part.intersection(enacted).area >= _WHOLE_COUNTY_SHARE * part.area]
            if islands:
                clipped.at[index, "geometry"] = unary_union([piece, *islands])
    return clipped


# County/town and district geometry are simplified independently (each
# call's own .simplify()), so their shared borders never line up exactly.
# gpd.clip()ping a county (or, for Maine/Rhode Island/Connecticut/Vermont, a
# town) to a district boundary therefore doesn't just cut cleanly along the
# real edge -- along nearly the whole length of any border the two
# boundaries roughly follow, the mismatch generates dozens to hundreds of
# spurious sliver polygons (confirmed empirically: some rows clipped to a
# single district came back with 200+ fragments). Rendered on the map these
# read as stray "island" dots that were never real geography.
#
# Fix is purely post-clip cleanup, in two steps. First, within each row's
# clipped MultiPolygon, keep only the single largest piece -- a real
# congressional-district/county-or-town overlap is essentially always one
# contiguous shape, so every smaller piece in the same row is noise.
#
# Second, some rows are noise *in their entirety* -- a county/town that only
# ever brushed the district's edge, with no real overlap at all, so even its
# largest fragment is still tiny. Dropping those needs a size floor, but a
# single fixed constant doesn't work: real overlaps span >6 orders of
# magnitude across this app's geometry (a whole rural county vs. a sliver of
# a small New England town along a district line), while noise fragments
# stay consistently tiny regardless of feature type -- both counties and
# towns are simplified at the same SIMPLIFY_TOLERANCE_DEG, so clip-mismatch
# noise is bounded by that tolerance either way, not by how big the real
# feature is. So instead of a fixed threshold, look for the gap: sort this
# call's own surviving row areas descending and find the biggest
# proportional drop between consecutive values. Real rows cluster together
# orders of magnitude above the noise cluster, so that gap reliably falls
# between them (confirmed against CA/UT counties and CT towns during
# investigation). Only treat a gap as real/noise split once it's at least
# two orders of magnitude -- smaller gaps mean every row here is genuinely
# similar-sized (e.g. a district covering only whole, real, comparably-sized
# towns) and nothing should be dropped.
_SLIVER_GAP_RATIO_THRESHOLD = 100.0


def _largest_polygon(geom):
    """Keep the principal area from a clip, including mixed collections."""
    if geom.geom_type == "Polygon":
        return geom
    if geom.geom_type in ("MultiPolygon", "GeometryCollection"):
        return max((_largest_polygon(part) for part in geom.geoms),
                   key=lambda polygon: polygon.area, default=Polygon())
    # Border-only contacts can accompany a real polygon in a collection.
    # An empty area lets the existing sliver filter discard pure contacts.
    return Polygon()


# Equal-area CRS used only to MEASURE pieces for the sliver rule below (the geometry itself is never reprojected or altered). Square degrees are not a physical area
# -- a degree of longitude shrinks with latitude -- and geopandas warns about them; on the real 119th-Congress districts the degree-based ratios also let a few
# sub-1,000 m2 clip artefacts survive (AR-3: 4, MS-3: 12, ME-2: 29 pieces) that an equal-area measure removes, while every real piece (smallest 0.386 km2) is kept.
_SLIVER_MEASURE_CRS = "EPSG:6933"


def _piece_areas(clipped: gpd.GeoDataFrame):
    """Areas in square metres of each clipped piece. A frame with no CRS (hand-built geometry) is measured as given."""
    if clipped.crs is None:
        return clipped.geometry.apply(lambda geom: geom.area)
    return clipped.geometry.to_crs(_SLIVER_MEASURE_CRS).area


def _drop_clip_sliver_rows(clipped: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    areas = _piece_areas(clipped)
    # Exact shared borders intersect as lines/points. They carry no land or
    # votes and must not become additional county/township map features.
    clipped = clipped.loc[areas > 0]
    areas = areas.loc[clipped.index]
    if len(clipped) <= 1:
        return clipped
    order = areas.sort_values(ascending=False).index
    sorted_areas = areas.loc[order].tolist()

    cut = len(sorted_areas)
    biggest_ratio = 1.0
    for i in range(len(sorted_areas) - 1):
        if sorted_areas[i + 1] <= 0:
            continue
        ratio = sorted_areas[i] / sorted_areas[i + 1]
        if ratio > biggest_ratio:
            biggest_ratio = ratio
            cut = i + 1
    if biggest_ratio < _SLIVER_GAP_RATIO_THRESHOLD:
        return clipped
    keep_index = order[:cut]
    if clipped.crs is not None:
        # A proportional jump alone can classify a real small overlap as
        # noise. Keep every piece above the established 0.05 km2 artifact
        # ceiling even when its neighbor is thousands of times larger.
        keep_index = keep_index.union(areas[areas >= 50_000].index, sort=False)
    return clipped.loc[keep_index]


if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        n = seed_states(db)
        print(f"Seeded/updated states; {n} new rows.")
    finally:
        db.close()
