"""Municipal boundaries for the "Subdivision by: Municipality" map (NJ, PA, IL, NY, MI, AR, OH, WI, MN, KS, NE).

A municipality here is a Census county subdivision (cb_*_cousub_500k, the same source the New England town maps use): a township, city, town, borough or village that is its own governing unit
-- 564 in New Jersey, 2,572 in Pennsylvania, 1,694 in Illinois, 1,014 in New York, 1,540 in Michigan, 1,095 in Arkansas (where they are townships), 1,912 in Wisconsin (towns, villages and cities, from the 2025 file). Built once into compact GeoJSON files under
data/municipal_geo/ (one per state, plus one per congressional district, clipped to the district exactly as the county map's House view is):

Ohio uses Census city/county parts and independent villages, with the remaining
township reporting areas partitioned to avoid overlapping those municipalities.
Other Ohio villages remain inside their township when not reported separately.

Kansas draws the cities that have precincts of their own, each taken out of its township (app/geo/kansas_municipal_boundaries.py).

Nebraska draws the cities that have precincts of their own, along precinct lines in the four counties that publish them (app/geo/nebraska_municipal_boundaries.py).
South Dakota is drawn the same way, along precinct lines in the three counties that publish them.

Minnesota is drawn from the state's own voting precincts (app/geo/minnesota_municipal_boundaries.py).

    python -m app.geo.municipal_boundaries            # every subdivision-enabled state and its districts
    python -m app.geo.municipal_boundaries 34 42      # just these states

Each feature's properties: fips (the 10-digit GEOID, the key results are stored under), name (a name shared by two municipalities in a state gets its county appended), county_fips, county_name, kind.
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
from shapely.geometry import MultiPolygon
import requests

from app.geo import load_boundaries as lb
from app.geo.display_geometry import simplify_coverage

# fips -> (state name, what the app calls its municipalities in that state)
MUNICIPAL_STATES: dict[str, tuple[str, str]] = {
    "05": ("Arkansas", "township"),
    "17": ("Illinois", "township"),
    "20": ("Kansas", "city / township"),
    "26": ("Michigan", "township / city"),
    "27": ("Minnesota", "city / township"),
    "31": ("Nebraska", "city / township"),
    "34": ("New Jersey", "municipality"),
    "36": ("New York", "town / city"),
    "39": ("Ohio", "municipality / township"),
    "42": ("Pennsylvania", "municipality"),
    "46": ("South Dakota", "city / township"),
    "55": ("Wisconsin", "town / village / city"),
}
# Wisconsin's results are by the municipalities it has now: the Village of Greenleaf is only in the 2025 file, and the whole Town of Campbell became the Village of French Island on
# 21 May 2026 (Wisconsin DOA incorporation record), so that outline is renamed.
NEWER_VINTAGE = {"55": "2025"}
RENAMED = {"5506312300": ("French Island", "village")}
# The leftover Town of Harrison in Calumet County is Lake Winnebago water with no residents and no wards: drawn, it is a grey patch that never has results.
WATER_REMNANTS = {"5501532800"}
OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "municipal_geo"
SIMPLIFY_DEG = 0.0008          # about 80 m: municipalities are far smaller than counties (which use 0.005), so the county tolerance would erase the small ones
GRID = 1e-5                    # coordinate precision, about 1 m


def state_path(state_fips: str) -> Path:
    return OUT_DIR / f"{state_fips}.json"


def district_path(state_fips: str, district_geoid: str) -> Path:
    return OUT_DIR / f"{state_fips}_{district_geoid}.json"


def split_type(name: str, full: str) -> tuple[str, str | None]:
    """(kind, display name or None) of a Census subdivision. The Census writes most names "<name> <type>" ("Blairsville Precinct") but numbered ones "<type> <number>" ("Precinct 4", "Township 3"
    with NAME "4"): the type is then the part before the name, and the full label is the display name."""
    if full.startswith(name):
        return (full[len(name):].strip() or "municipality").lower(), None
    if full.endswith(name):
        return full[:-len(name)].strip().lower() or "municipality", full
    return "municipality", full


def display_name(name: str, kind: str, full: str | None) -> str:
    """The label of a subdivision in the map file: the Census's own words where it puts the type first, otherwise the name and the type. A repeated word is expected
    ("Rapid City City"): municipal_service.display_names trims the type when it serves the names."""
    if full:
        return full
    if not kind or kind == "municipality":
        return name
    return f"{name} {'Unorganized Territory' if kind == 'ut' else kind.title()}"


def _newer_subdivisions(state_fips: str, year: str) -> gpd.GeoDataFrame:
    """The state's own cartographic file of a later vintage than the national one the other maps use."""
    folder = lb.DATA_DIR / f"cb_{year}_{state_fips}_cousub_500k"
    if not list(folder.glob("*.shp")):
        response = requests.get(f"https://www2.census.gov/geo/tiger/GENZ{year}/shp/cb_{year}_{state_fips}_cousub_500k.zip", timeout=60)
        response.raise_for_status()
        folder.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            archive.extractall(folder)
    return gpd.read_file(next(folder.glob("*.shp"))).to_crs(epsg=4326)


def _subdivisions(state_fips: str) -> gpd.GeoDataFrame:
    """The state's municipalities with display names, county names and simplified geometry."""
    if state_fips == "27":
        from app.geo.minnesota_municipal_boundaries import reporting_units as minnesota_units
        gdf = minnesota_units()
        gdf["geometry"] = simplify_coverage(gdf.geometry, SIMPLIFY_DEG, grid=GRID)
        return gdf[~gdf.geometry.is_empty]
    year = NEWER_VINTAGE.get(state_fips)
    gdf = _newer_subdivisions(state_fips, year) if year else lb.load_county_subdivisions(state_fips)
    for geoid, (name, kind) in RENAMED.items():
        gdf.loc[gdf["GEOID"] == geoid, ["NAME", "NAMELSAD"]] = [name, f"{name} {kind}"]
    gdf = gdf[(gdf["ALAND"] > 0) & (gdf["COUSUBFP"] != "00000") & ~gdf["GEOID"].isin(WATER_REMNANTS)].copy()          # water-only and "county subdivisions not defined" rows are not places
    counties = lb.load_counties(state_fips=state_fips)
    if state_fips=='39':
        from app.geo.ohio_municipal_boundaries import reporting_units
        places=gpd.read_file(lb._download_and_cache('place')).to_crs(epsg=4326)
        reviewed=Path(__file__).resolve().parents[2]/'ingestion/ohio_municipal_geography.json'
        gdf=reporting_units(gdf,places,counties,json.loads(reviewed.read_bytes())['separate_village_county_parts'])
    if state_fips == "20":
        from app.geo.kansas_municipal_boundaries import reporting_units as kansas_units
        places = gpd.read_file(lb._download_and_cache("place")).to_crs(epsg=4326)
        reviewed = Path(__file__).resolve().parents[2] / "ingestion" / "kansas_municipal_geography.json"
        gdf = kansas_units(gdf, places, counties, json.loads(reviewed.read_bytes())["separate_city_geoids"])
    if state_fips == "31":
        from app.geo.nebraska_municipal_boundaries import reporting_units as nebraska_units
        places = gpd.read_file(lb._download_and_cache("place")).to_crs(epsg=4326)
        reviewed = Path(__file__).resolve().parents[2] / "ingestion" / "nebraska_municipal_geography.json"
        gdf = nebraska_units(gdf, places, json.loads(reviewed.read_bytes()))
    if state_fips == "46":
        from app.geo.nebraska_municipal_boundaries import reporting_units as precinct_city_units
        places = gpd.read_file(lb._download_and_cache("place")).to_crs(epsg=4326)
        reviewed = Path(__file__).resolve().parents[2] / "ingestion" / "southdakota_municipal_geography.json"
        gdf = precinct_city_units(gdf, places, json.loads(reviewed.read_bytes()), state="46", place_types=("25", "43", "47"))
    county_names = dict(zip(counties["GEOID"], counties["NAME"]))
    gdf["county_fips"] = gdf["STATEFP"] + gdf["COUNTYFP"]
    gdf["county_name"] = gdf["county_fips"].map(county_names).fillna("")
    split = [split_type(n, f) for n, f in zip(gdf["NAME"], gdf["NAMELSAD"])]
    gdf["kind"] = [k for k, _ in split]
    gdf["display"] = [display_name(n, k, full) for (k, full), n in zip(split, gdf["NAME"])]
    shared = gdf["display"].value_counts()
    gdf["name"] = [f"{d} ({c} County)" if shared[d] > 1 and c else d for d, c in zip(gdf["display"], gdf["county_name"])]
    gdf["geometry"] = simplify_coverage(gdf.geometry, SIMPLIFY_DEG, grid=GRID)
    return gdf[~gdf.geometry.is_empty]


def _feature_collection(gdf: gpd.GeoDataFrame) -> dict:
    features = []
    for _, row in gdf.iterrows():
        features.append({
            "type": "Feature",
            "geometry": row["geometry"].__geo_interface__,
            "properties": {"fips": row["GEOID"], "name": row["name"], "county_fips": row["county_fips"], "county_name": row["county_name"], "kind": row["kind"]},
        })
    return {"type": "FeatureCollection", "features": features}


def _write(path: Path, collection: dict) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(collection, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)                                                              # atomic: a request never reads half a file
    return path.stat().st_size


# A clip along a district line leaves hairline strips where the two boundary files disagree; anything this wide (degrees, about 100 m each side) is real ground.
SLIVER_HALF_WIDTH = 0.001


def _polygons(geometry):
    """The polygons of a clip result, which can be a mixed collection (stray lines and points along the district line included)."""
    for part in getattr(geometry, "geoms", [geometry]):
        if hasattr(part, "geoms"):
            yield from _polygons(part)
        elif part.geom_type == "Polygon" and not part.is_empty:
            yield part


def _real_parts(clipped, whole):
    """Every part of a municipality's piece that is real ground, or None. Kansas, Nebraska and South Dakota only: a city cut out of its township leaves towns and townships in several
    parts, so keeping just the largest one took lived-in ground off the district maps (30,495 residents)."""
    if clipped.is_empty:
        return None
    parts = list(_polygons(clipped))
    if clipped.area < 0.99 * whole.area:                                         # a cut piece; a municipality wholly in the district has nothing to clean
        parts = [p for p in parts if not p.buffer(-SLIVER_HALF_WIDTH).is_empty]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else MultiPolygon(parts)


def build_state(state_fips: str) -> tuple[int, int, list[str]]:
    """Writes the state's file and one per district. Returns (municipalities, bytes, district geoids)."""
    gdf = _subdivisions(state_fips)
    size = _write(state_path(state_fips), _feature_collection(gdf))
    districts = lb.load_districts(state_fips=state_fips)
    done = []
    for district_geoid, district_geom in zip(districts["GEOID"], districts["geometry"]):
        clipped = gpd.clip(gdf, district_geom)
        clipped = clipped[~clipped.geometry.is_empty].copy()
        if state_fips in ("20", "31", "46"):
            clipped["geometry"] = [_real_parts(piece, gdf.geometry.loc[i]) for i, piece in clipped["geometry"].items()]
            clipped = clipped[clipped["geometry"].notna()]
        else:
            clipped["geometry"] = clipped["geometry"].apply(lb._largest_polygon)     # same sliver cleanup as the county map's district view
            clipped = lb._drop_clip_sliver_rows(clipped)
        if clipped.empty:
            continue
        _write(district_path(state_fips, district_geoid), _feature_collection(clipped))
        done.append(district_geoid)
    return len(gdf), size, done


def main(argv: list[str] | None = None) -> int:
    wanted = (argv if argv is not None else sys.argv[1:]) or sorted(MUNICIPAL_STATES)
    for fips in wanted:
        if fips not in MUNICIPAL_STATES:
            print(f"{fips}: not a subdivision-enabled state", file=sys.stderr)
            return 2
        count, size, districts = build_state(fips)
        print(f"{MUNICIPAL_STATES[fips][0]}: {count} municipalities, {size / 1e6:.2f} MB, {len(districts)} district files", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
