"""Iowa's municipal map: "city / township areas" built from whole precincts.

Iowa counts votes by precinct, and most rural precincts hold a town together with several townships, so a single city's or township's own total often does not exist anywhere. The map's unit is
therefore the smallest group of whole precincts that also keeps cities and townships whole: one city where its precincts hold nobody else, otherwise the city or townships counted together,
named for all of them. Nothing is ever split or apportioned.

Shapes are the union of the official precinct polygons ("State of Iowa Precinct Boundaries", Iowa Legislative Services Agency, as of the 2022 reprecincting with later county changes). Which
precincts make up each area, and which result label of each election belongs to it, is ingestion/iowa_municipal_areas.json (written by python -m ingestion.build_iowa_municipal_areas).
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import httpx
import shapely

ROOT = Path(__file__).resolve().parents[2]
AREAS = ROOT / "ingestion" / "iowa_municipal_areas.json"
PRECINCTS = ROOT / "data" / "boundaries" / "ia_precincts_2022.geojson"
SERVICE = "https://services.arcgis.com/vPD5PVLI6sfkZ5E4/arcgis/rest/services/Iowa_Precincts/FeatureServer/0/query"


def download_precincts() -> Path:
    """The official precinct polygons, fetched once."""
    if PRECINCTS.exists():
        return PRECINCTS
    features: list[dict] = []
    with httpx.Client(timeout=180) as client:
        while True:
            response = client.get(SERVICE, params={"where": "1=1", "outFields": "OBJECTID,CoName,PctNameOfficial,Label,PCTID_TXT", "outSR": 4326, "f": "geojson",
                                                   "orderByFields": "OBJECTID", "resultOffset": len(features), "resultRecordCount": 400})
            response.raise_for_status()
            page = response.json()["features"]
            features += page
            if len(page) < 400:
                break
    if len(features) < 1600:
        raise ValueError(f"Only {len(features)} Iowa precincts were returned")
    PRECINCTS.parent.mkdir(parents=True, exist_ok=True)
    tmp = PRECINCTS.with_suffix(".tmp")
    tmp.write_text(json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")), encoding="utf-8")
    tmp.replace(PRECINCTS)
    return PRECINCTS


def precincts() -> gpd.GeoDataFrame:
    """One row per official precinct; `pid` is the state's precinct id, `name` its official name (a few rows only carry the map label)."""
    collection = json.loads(download_precincts().read_text(encoding="utf-8"))
    frame = gpd.GeoDataFrame.from_features(collection["features"], crs=4326)
    frame["pid"] = frame["PCTID_TXT"]
    frame["name"] = [official or label for official, label in zip(frame["PctNameOfficial"], frame["Label"])]
    if frame["pid"].duplicated().any() or frame["pid"].isna().any():
        raise ValueError("Iowa precinct ids are not unique")
    frame["geometry"] = shapely.make_valid(frame.geometry.values)
    return frame[["pid", "CoName", "name", "geometry"]]


def reporting_units() -> gpd.GeoDataFrame:
    """The map's areas: GEOID, name, county and kind, with each area's precincts merged into one shape."""
    data = json.loads(AREAS.read_text(encoding="utf-8"))
    frame = precincts().set_index("pid")
    rows = []
    for area in data["areas"]:
        shape = shapely.union_all(frame.loc[area["precincts"]].geometry.values, grid_size=1e-7)
        if shape.geom_type == "GeometryCollection":
            shape = shapely.union_all([g for g in shape.geoms if g.geom_type in {"Polygon", "MultiPolygon"}])
        rows.append({"STATEFP": "19", "GEOID": area["id"], "name": area["name"], "county_fips": area["county_fips"], "county_name": area["county_name"], "kind": "area", "geometry": shape})
    return gpd.GeoDataFrame(rows, crs=4326)
