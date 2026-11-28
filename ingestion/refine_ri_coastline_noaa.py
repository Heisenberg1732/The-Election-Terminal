"""One-off geometry refinement: clips Rhode Island's town (County) polygons
down to their real dry land, at NOAA's own survey-grade shoreline precision
(the Continually Updated Shoreline Product, CUSP -- https://shoreline.noaa.gov/).

Real, confirmed bug this fixes (2026-09-09): Census's own COUSUB polygons --
what this app's RI town rows were already built from (see
app/geo/load_boundaries.py's TIGER_DETAIL_STATE_FIPS) -- are LEGAL
jurisdiction boundaries, not dry-land shapes. Rhode Island's coastal towns
claim jurisdiction over large stretches of adjacent bay/ocean, confirmed live
against the raw TIGER/Line shapefile's own ALAND/AWATER attributes: Jamestown
(Conanicut Island) is 73% water, New Shoreham (Block Island) is 92% water.
Two towns whose water claims meet in the middle of Narragansett Bay
therefore TOUCH in this app's stored geometry (confirmed live: Jamestown's
old polygon has ZERO distance to North Kingstown's, Newport's, and
Narragansett's, and Portsmouth/Aquidneck Island has ZERO distance to
Tiverton on the mainland) -- every real island renders as fused to whichever
shore its water jurisdiction happens to touch, which is what made the
Narragansett Bay area look like solid land with no bay at all.

Fixed in two layers:
  1. Real land vs. water, via Census's own TIGER/Line AREAWATER product
     (tl_{year}_44{county}_areawater.zip, one file per Rhode Island's 5
     counties -- the same real hydrography Census itself uses to compute
     each town's own ALAND/AWATER figures) -- confirmed live: subtracting
     it from Jamestown's old polygon correctly separates it from its
     neighbors by real, sensible water-gap distances (~1km/0.6mi across the
     real West Passage to North Kingstown, ~1km across the real East
     Passage to Newport) instead of touching them.
  2. NOAA CUSP for the actual shoreline's own precision on top of that --
     AREAWATER's own polygons are real, but CUSP is survey-grade and is
     what was actually asked for. Used here only to decide which
     AREAWATER-vs-CUSP disagreement at the water's edge to trust: CUSP
     lines are polygonized within a generous box around Rhode Island (using
     the box's own edge as a synthetic wall, so a shoreline segment exiting
     the box still closes into a valid region) and only kept as "land"
     where they substantially overlap the AREAWATER-clipped reference --
     resolving CUSP's own polygonize ambiguity (which of the resulting
     regions are land vs. open bay/ocean) against a source that's
     unambiguous about it, rather than a naive "overlaps the original town
     polygon" test (which is exactly the water-jurisdiction bug above, and
     would just reproduce it).

Once the true, combined land shape is built, each of Rhode Island's 39 real
towns keeps only its own real land: `old_town_polygon.intersection(real_land)`.
This is safe with no further inland-boundary bookkeeping needed -- a town's
old (admin) polygon already stops exactly at the real RI/CT, RI/MA state
line and at its real neighbors' own admin lines, water jurisdiction and all;
intersecting with the true land shape only ever removes water area that was
never really dry land within that same admin polygon in the first place, so
it can never reach into a neighboring town's own real land.

Usage:
  python -m ingestion.refine_ri_coastline_noaa [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import zipfile
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import mapbox_vector_tile
import mercantile
import requests
import shapely.geometry.base  # noqa: F401  (the string annotations below name shapely.geometry.base.BaseGeometry)
from shapely.geometry import GeometryCollection, box, shape
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree

from app.db import SessionLocal, init_db
from app.models.election import County

RI_FIPS = "44"
RI_COUNTY_FIPS = ["001", "003", "005", "007", "009"]

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "boundaries"
CUSPIDX_TILE_URL = "https://nsde.ngs.noaa.gov/cusp/cuspidx/{z}/{x}/{y}.pbf"
CUSP_DOWNLOAD_URL = "https://nsde.ngs.noaa.gov/downloads/{name}.zip"
AREAWATER_URL = "https://www2.census.gov/geo/tiger/TIGER2024/AREAWATER/tl_2024_44{county}_areawater.zip"
HEADERS = {"User-Agent": "2026-midterms-election-map/1.0 (local research tool; no public contact)"}

# Rhode Island's own real bounding box (see load_boundaries.py's town rows),
# expanded generously so a real shoreline segment exiting this box still
# closes into a valid polygon against the box's own edge, and so islands
# just outside RI's own strict bbox aren't clipped away.
RI_BBOX = box(-71.95, 41.00, -70.95, 42.10)


def _cusp_tile_name_for(lon: float, lat: float) -> str:
    """The real CUSP tile name (e.g. "N40W075") covering (lon, lat) --
    decoded live from NOAA's own public cuspidx vector-tile layer rather
    than guessed from the tile's own naming convention, in case that
    convention doesn't hold everywhere."""
    t = mercantile.tile(lon, lat, 6)
    url = CUSPIDX_TILE_URL.format(z=6, x=t.x, y=t.y)
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    data = mapbox_vector_tile.decode(resp.content)
    for feature in data["cuspidx"]["features"]:
        props = feature["properties"]
        west, south, east, north = (float(v) for v in props["bbox"].split())
        if west <= lon <= east and south <= lat <= north:
            return props["name"]
    raise RuntimeError(f"No real CUSP tile found covering ({lon}, {lat})")


def _download_cusp_shapefile(name: str) -> Path:
    extract_dir = DATA_DIR / f"noaa_cusp_{name}"
    existing = list(extract_dir.glob("*.shp")) if extract_dir.exists() else []
    if existing:
        return existing[0]

    url = CUSP_DOWNLOAD_URL.format(name=name)
    resp = requests.get(url, headers=HEADERS, timeout=300)
    resp.raise_for_status()
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(BytesIO(resp.content)) as zf:
        zf.extractall(extract_dir)
    shp = list(extract_dir.glob("*.shp"))
    if not shp:
        raise RuntimeError(f"No .shp found in real CUSP download {url}")
    return shp[0]


def _download_areawater(county: str) -> Path:
    extract_dir = DATA_DIR / f"tl_2024_44{county}_areawater"
    existing = list(extract_dir.glob("*.shp")) if extract_dir.exists() else []
    if existing:
        return existing[0]

    url = AREAWATER_URL.format(county=county)
    resp = requests.get(url, headers=HEADERS, timeout=120)
    resp.raise_for_status()
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(BytesIO(resp.content)) as zf:
        zf.extractall(extract_dir)
    shp = list(extract_dir.glob("*.shp"))
    if not shp:
        raise RuntimeError(f"No .shp found in real AREAWATER download {url}")
    return shp[0]


def _state_union(db, state_fips: str):
    rows = db.query(County).filter(County.state_fips == state_fips).all()
    geoms = [shape(json.loads(r.geometry_geojson)["features"][0]["geometry"]) for r in rows]
    return unary_union(geoms)


_RIVER_MTFCC = "H3010"  # Stream/River -- see build_areawater_clipped_land's own docstring


def _load_areawater(db) -> "gpd.GeoDataFrame":
    water_frames = []
    for county in RI_COUNTY_FIPS:
        shp_path = _download_areawater(county)
        water_frames.append(gpd.read_file(shp_path))
    return gpd.GeoDataFrame(
        __import__("pandas").concat(water_frames, ignore_index=True), crs=water_frames[0].crs
    ).to_crs(epsg=4326)


def river_polygons_union(db) -> "shapely.geometry.base.BaseGeometry":
    """Union of every real MTFCC "H3010" (Stream/River) AREAWATER polygon
    -- see build_areawater_clipped_land's own docstring for why these are
    excluded from "water" on this map at all (a real, user-directed choice:
    this app draws town boundaries, not hydrography, and NOAA CUSP's own
    linework traces these rivers as directly connected to the real bay
    regardless of Census's own MTFCC split, so excluding them from
    AREAWATER's own water tally isn't enough on its own -- see
    build_precise_ri_landmass's caller in main(), which unions this back
    into the final land shape to actually patch the gap CUSP reintroduces)."""
    all_water = _load_areawater(db)
    rivers = all_water[all_water["MTFCC"] == _RIVER_MTFCC]
    return unary_union(list(rivers.geometry)) if len(rivers) else GeometryCollection()


# Individual named AREAWATER features (by real Census FULLNAME) drawn as
# land rather than water on this map, on top of the blanket MTFCC-based
# river exclusion above -- user-directed (2026-09-11): "Slatersville
# Reservoirs" (MTFCC H2040, straddling the real Burrillville/North
# Smithfield town line at Slatersville village) is a real reservoir, not a
# river, so the general river exclusion doesn't cover it; called out by
# name here instead of broadening the MTFCC exclusion to every reservoir/
# pond statewide, which nobody asked for and would erase real, wanted
# detail (Scituate Reservoir, the state's largest, is a real, deliberately-
# kept map feature). Extend this set for any future one-off request in the
# same shape rather than guessing a broader rule from a single example.
_RECLAIMED_WATER_NAMES = {"Slatersville Reservoirs"}


def reclaimed_water_polygons_union(db) -> "shapely.geometry.base.BaseGeometry":
    """Union of every real AREAWATER polygon individually called out by
    name in _RECLAIMED_WATER_NAMES -- see that set's own comment. Same
    "patch back into land after CUSP/AREAWATER both treat it as water"
    role as river_polygons_union, just keyed by exact real name instead of
    MTFCC code."""
    all_water = _load_areawater(db)
    reclaimed = all_water[all_water["FULLNAME"].isin(_RECLAIMED_WATER_NAMES)]
    return unary_union(list(reclaimed.geometry)) if len(reclaimed) else GeometryCollection()


def build_areawater_clipped_land(db) -> "shapely.geometry.base.BaseGeometry":
    """Rhode Island's real dry land, per Census's own TIGER/Line AREAWATER
    hydrography -- the same real water-body polygons Census itself uses to
    compute each town's own ALAND/AWATER attributes (see module docstring).

    Excludes MTFCC "H3010" (Stream/River) rows from the water being cut
    out -- real, confirmed live 2026-09-11: subtracting every AREAWATER
    feature indiscriminately carved thin inland river channels (real
    features named "Providence Riv", "Blackstone Riv", "Pawtuxet Riv", ...)
    straight through several towns' own interiors, visible on the map as
    stray white cracks with no election-map purpose (this app draws town
    boundaries, not hydrography) -- user-directed fix. Real bay/strait
    water Rhode Island's own real geography actually needs the map to show
    is classified under a DIFFERENT MTFCC ("H2051", Bay/Estuary/Gulf/
    Sound) and is kept: confirmed live that code's own real rows include
    "Narragansett Bay" AND "Sakonnet Riv" -- despite its name, the Sakonnet
    is the real tidal strait that separates Aquidneck Island from the
    mainland, which is exactly the separation this app's own coastline
    precision work depends on, so only the STREAM/RIVER code is excluded,
    never Bay/Estuary regardless of what any one of its real rows happens
    to be named.

    Also excludes any AREAWATER row individually named in
    _RECLAIMED_WATER_NAMES (see that set's own comment) -- e.g.
    "Slatersville Reservoirs", straddling the real Burrillville/North
    Smithfield town line, user-directed (2026-09-11).
    """
    ri_union = _state_union(db, RI_FIPS)
    all_water = _load_areawater(db)
    all_water = all_water[
        (all_water["MTFCC"] != _RIVER_MTFCC) & (~all_water["FULLNAME"].isin(_RECLAIMED_WATER_NAMES))
    ]
    water_union = unary_union(list(all_water.geometry))
    land = ri_union.difference(water_union)
    if land.is_empty:
        raise RuntimeError("AREAWATER-clipped RI land came back empty -- aborting, not guessing")
    return land


def build_precise_ri_landmass(db, areawater_land) -> "shapely.geometry.base.BaseGeometry":
    """Rhode Island's real land shape (mainland + every real island) at
    NOAA CUSP precision.

    CUSP's own real linework doesn't close into clean polygons on its own
    within a bounded area -- confirmed live: even polygonizing the ENTIRE
    97,194-line tile (no bounding box at all) still leaves Rhode Island's
    own mainland coastline as part of one open, unclosed chain (real gaps
    in the real digitization, e.g. at river mouths where CUSP hands off to
    a separate, non-shoreline hydrography source not included in this
    download). Fixed by also feeding in `areawater_land`'s own real exterior
    rings (only its "big" -- area > 1e-6 -- pieces: the real mainland and
    islands, not every tiny farm pond/wetland AREAWATER also subtracted) as
    additional real lines for polygonize() to use as "walls" -- CUSP's own
    lines still win wherever they actually close cleanly (contributing real
    extra precision there), while AREAWATER's boundary silently closes off
    whatever CUSP leaves open elsewhere. A resulting region is kept as real
    land only when AREAWATER land accounts for most of its own area (a
    source that's unambiguous about land vs. water), never the original,
    water-jurisdiction-inflated town polygons (see module docstring for why
    that naive check doesn't work). Small (area <= 1e-7, ~30m x 30m) result
    fragments are discarded before the overlap test purely for speed --
    polygonize() on this combined network produces roughly 19,000 pieces,
    the overwhelming majority sub-pixel noise at the two sources' own
    differing precision, and testing overlap against a spatial index is
    still the dominant cost even after this filter.
    """
    areawater_polys = list(areawater_land.geoms) if areawater_land.geom_type == "MultiPolygon" else [areawater_land]
    big_areawater_polys = [p for p in areawater_polys if p.area > 1e-6]

    ri_union = _state_union(db, RI_FIPS)
    tile_name = _cusp_tile_name_for(*ri_union.centroid.coords[0])
    shp_path = _download_cusp_shapefile(tile_name)
    cusp = gpd.read_file(shp_path).to_crs(epsg=4326)
    cusp_ri = gpd.clip(cusp, RI_BBOX)

    lines = list(cusp_ri.geometry) + [p.exterior for p in big_areawater_polys]
    noded = unary_union(lines)
    polygons = [p for p in polygonize(noded) if p.area > 1e-7]
    if not polygons:
        raise RuntimeError("NOAA CUSP + AREAWATER lines didn't polygonize into any real region -- aborting, not guessing")

    tree = STRtree(big_areawater_polys)
    land_candidates = []
    for p in polygons:
        idxs = tree.query(p)
        if len(idxs) == 0:
            continue
        overlap = sum(p.intersection(big_areawater_polys[i]).area for i in idxs)
        if overlap > 0.5 * p.area:
            land_candidates.append(p)
    if not land_candidates:
        raise RuntimeError("No CUSP-polygonized region matched the real AREAWATER land -- aborting, not guessing")
    noaa_land = unary_union(land_candidates)
    if not (0.9 <= noaa_land.area / areawater_land.area <= 1.1):
        raise RuntimeError(
            f"NOAA-precise land area ({noaa_land.area}) too far from AREAWATER's own ({areawater_land.area}) "
            "-- aborting, not guessing"
        )
    # NOAA CUSP's own linework traces a real tidal river (e.g. the
    # Seekonk/Providence/Blackstone) as directly, continuously connected to
    # the real bay it flows into, with no line of its own separating the
    # two -- so the whole connected water body (correctly excluded above,
    # being mostly real bay/ocean) still carries the river's own footprint
    # along with it, regardless of AREAWATER's own H3010 exclusion (that
    # exclusion only affects the areawater_land REFERENCE used to judge
    # CUSP polygons above, not CUSP's own traced connectivity). Patched by
    # explicitly unioning the real river polygons (and any individually
    # named reclaimed water body, e.g. Slatersville Reservoirs) back in as
    # land here, after CUSP's own precision has already been applied
    # everywhere else.
    return unary_union([noaa_land, river_polygons_union(db), reclaimed_water_polygons_union(db)])


def main(dry_run: bool) -> None:
    init_db()
    db = SessionLocal()
    try:
        areawater_land = build_areawater_clipped_land(db)
        precise_land = build_precise_ri_landmass(db, areawater_land)
        towns = db.query(County).filter(County.state_fips == RI_FIPS).all()
        print(f"Refining {len(towns)} real Rhode Island towns to their real dry land at NOAA CUSP precision...")

        new_geoms: dict[int, "shapely.geometry.base.BaseGeometry"] = {}
        old_geoms: dict[int, "shapely.geometry.base.BaseGeometry"] = {}
        for county in towns:
            old_geom = shape(json.loads(county.geometry_geojson)["features"][0]["geometry"])
            new_geom = old_geom.intersection(precise_land)
            if new_geom.geom_type == "GeometryCollection":
                # A degenerate intersection (two shapes barely touching at a
                # point/line) can return a mix of dimensions -- only the
                # real polygonal part represents actual land.
                new_geom = unary_union([g for g in new_geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")])
            old_geoms[county.fips] = old_geom
            new_geoms[county.fips] = new_geom

        # River channels patched back into precise_land (see
        # build_precise_ri_landmass) can fall in a real gap no town's own
        # OLD polygon ever covered at all -- confirmed live: Census's own
        # town polygons simply never claimed a stretch of the Seekonk/
        # Providence River between Providence/East Providence/Pawtucket/
        # Central Falls, water-inclusive jurisdiction or not. Per-town
        # intersection above can never recover area that was never in any
        # town's own polygon to begin with, so any such leftover piece of
        # precise_land is assigned here to whichever town is geographically
        # closest to it -- same real-world convention as a river forming an
        # ordinary town-to-town boundary, split down its own middle.
        claimed = unary_union([g for g in new_geoms.values() if not g.is_empty])
        unclaimed = precise_land.difference(claimed)
        if not unclaimed.is_empty:
            pieces = list(unclaimed.geoms) if unclaimed.geom_type == "MultiPolygon" else [unclaimed]
            for piece in pieces:
                if piece.area < 1e-10:
                    continue  # sub-pixel sliver, not a real reassignable area
                nearest_id = min(old_geoms, key=lambda cid: piece.distance(old_geoms[cid]))
                new_geoms[nearest_id] = unary_union([new_geoms[nearest_id], piece])

        updates = []
        for county in towns:
            old_geom = old_geoms[county.fips]
            new_geom = new_geoms[county.fips]
            if new_geom.is_empty:
                raise RuntimeError(f"{county.name}: refined shape came back empty -- aborting, not guessing")
            old_vertices = sum(len(p.exterior.coords) for p in (old_geom.geoms if old_geom.geom_type == "MultiPolygon" else [old_geom]))
            new_vertices = sum(len(p.exterior.coords) for p in (new_geom.geoms if new_geom.geom_type == "MultiPolygon" else [new_geom]))
            area_change_pct = 100 * (new_geom.area - old_geom.area) / old_geom.area
            print(f"  {county.name}: {old_vertices} -> {new_vertices} vertices, area change {area_change_pct:+.1f}%")
            updates.append((county, new_geom))

        if dry_run:
            print("Dry run -- no changes written. Re-run without --dry-run to commit.")
            return

        for county, new_geom in updates:
            county.geometry_geojson = gpd.GeoSeries([new_geom], crs=4326).to_json()
        db.commit()
        print(f"Committed NOAA-precision dry-land coastline for {len(updates)} Rhode Island towns.")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    main(dry_run=args.dry_run)
