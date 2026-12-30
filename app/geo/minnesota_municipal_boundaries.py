"""Minnesota's municipal map is drawn from the areas the state reports by: the Secretary of State's voting precincts, added together by city, township or unorganized territory within each county.

Census county subdivisions cannot carry Minnesota's results as they stand: several unorganized territories and townships often vote in one precinct, a few cities sit inside a Census township,
and new incorporations post-date the file. The precinct outlines (Minnesota Geospatial Commons, "Voting Districts, Minnesota", the September 2026 version used for 3 November) place every
precinct exactly. A unit's key is state + county + the layer's MCD code, which is the Census GEOID wherever Census has that place. No vote is ever shared out between areas.

The build also writes ingestion/minnesota_precinct_units.json ("county id-precinct code" -> unit), which ingestion/load_minnesota_precinct_results.py adds the votes up with.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import geopandas as gpd
import requests

from app.geo import load_boundaries as lb

LAYER = "https://enterprise.gisdata.mn.gov/aghost/rest/services/us_mn_state_sos/bdry_votingdistricts/FeatureServer/0/query"
CACHE_NAME = "mn_votingdistricts_2026.geojson"
CROSSWALK = Path(__file__).resolve().parents[2] / "ingestion/minnesota_precinct_units.json"
PAGE = 500
# A few acres of a city that lie in a second county (one voter, or none): too small to draw, so drawn and counted with the rest of the same city.
ACROSS_THE_LINE = {"2701347068": "2710347068",          # North Mankato: its Blue Earth County piece -> Nicollet
                   "2703709730": "2704909730",          # Cannon Falls: Dakota -> Goodhue
                   "2703909154": "2710909154"}          # Byron: Dodge -> Olmsted
MIN_PIECE_AREA = 2e-6                                                            # square degrees: see municipal_service.MIN_PIECE_AREA


def precincts() -> gpd.GeoDataFrame:
    """Every voting precinct's outline, downloaded once and kept with the other boundary files."""
    path = lb.DATA_DIR / CACHE_NAME
    if not path.exists():
        features: list[dict] = []
        while True:
            response = requests.get(LAYER, timeout=180, headers={"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}, params={
                "where": "1=1", "outFields": "pctname,pctcode,mcdname,mcdfips,ctu_type,countycode,countyfips", "outSR": 4326, "f": "geojson", "geometryPrecision": 6,
                "orderByFields": "objectid", "resultOffset": len(features), "resultRecordCount": PAGE})
            response.raise_for_status()
            batch = response.json()["features"]
            features += batch
            if len(batch) < PAGE:
                break
        if len(features) < 4000:
            raise ValueError(f"Minnesota has about 4,100 precincts; the service sent {len(features)}")
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
        temporary.replace(path)
    return gpd.read_file(path).set_crs(epsg=4326, allow_override=True)


def _plain(name: str) -> str:
    """A precinct or unorganized-territory name without the county's own numbering and the words the unit's label adds back."""
    name = re.sub(r"^\d{3,4}\s*-\s*", "", name.strip())
    name = re.sub(r"(?i)\b(unorg(anized)?\.?(\s+terr\.?)?|prec(inct)?\.?)(?=\s|$)", " ", name)
    return " ".join(name.split()).strip(" -/")


def unit_labels(units: dict[str, dict]) -> dict[str, tuple[str, str]]:
    """geoid -> (kind, label). ``units``: geoid -> {county, kind, names (the layer's), precincts (their names)}."""
    shared: dict[tuple[str, str], int] = {}
    for unit in units.values():
        for name in unit["names"]:
            shared[(unit["county"], name)] = shared.get((unit["county"], name), 0) + 1
    out = {}
    for geoid, unit in units.items():
        names = sorted(unit["names"])
        kind = unit["kind"]
        if kind == "township":
            out[geoid] = kind, re.sub(r"(?i)\s+(twp\.?|township)$", "", names[0]) + " Township"
        elif kind == "city":
            out[geoid] = kind, names[0] + " City"                               # the map drops the added "City" again (municipal_service.display_names)
        else:
            # One name per unit where the county has it once; otherwise the precincts inside say which part this is.
            parts = names if all(shared[(unit["county"], n)] == 1 for n in names) else sorted(unit["precincts"])
            plain = list(dict.fromkeys(filter(None, (_plain(p) for p in parts)))) or [names[0]]
            label = " / ".join(plain) if len(plain) <= 3 else f"{plain[0]} and {len(plain) - 1} more"
            out[geoid] = kind, f"{label} Unorganized Territory"
    return out


def reporting_units() -> gpd.GeoDataFrame:
    """The map's units with the columns app/geo/municipal_boundaries reads, and the crosswalk file the results loader reads."""
    layer = precincts()
    layer["geometry"] = layer.geometry.make_valid()
    layer["GEOID"] = "27" + layer["countyfips"].astype(str).str.zfill(3) + layer["mcdfips"].astype(str).str.zfill(5)
    if not set(ACROSS_THE_LINE.values()) <= set(layer["GEOID"]):
        raise ValueError("a city the fragments join is not in the precinct layer")
    layer["GEOID"] = layer["GEOID"].replace(ACROSS_THE_LINE)
    keys = [f"{int(c):02d}-{str(p).zfill(4)}" for c, p in zip(layer["countycode"], layer["pctcode"])]
    if len(set(keys)) != len(keys):
        raise ValueError("two precincts share a county and precinct code")

    units: dict[str, dict] = {}
    for row in layer.itertuples():
        unit = units.setdefault(row.GEOID, {"county": row.GEOID[:5], "kind": row.ctu_type, "names": set(), "precincts": []})
        if unit["kind"] != row.ctu_type:
            raise ValueError(f"{row.GEOID}: two kinds of place")
        unit["names"].add(str(row.mcdname).strip())
        unit["precincts"].append(str(row.pctname))
    labels = unit_labels(units)

    gdf = layer[["GEOID", "geometry"]].dissolve("GEOID").reset_index()
    gdf = lb._clip_to_shoreline(gdf, "27")                                      # precinct lines run out into Lake Superior; the other maps stop at the shore
    gdf["geometry"] = gdf.geometry.apply(_drop_specks)
    counties = lb.load_counties(state_fips="27")
    county_names = dict(zip(counties["GEOID"], counties["NAME"]))
    gdf["STATEFP"] = "27"
    gdf["county_fips"] = gdf["GEOID"].str[:5]
    if set(gdf["county_fips"]) != set(county_names):
        raise ValueError("the precinct layer's counties do not match the Census counties")
    gdf["county_name"] = gdf["county_fips"].map(county_names)
    gdf["kind"] = [labels[g][0] for g in gdf["GEOID"]]
    gdf["display"] = [labels[g][1] for g in gdf["GEOID"]]
    seen = gdf["display"].value_counts()
    gdf["name"] = [f"{d} ({c} County)" if seen[d] > 1 else d for d, c in zip(gdf["display"], gdf["county_name"])]

    from ingestion.atomic_write import atomic_write_json
    atomic_write_json(CROSSWALK, {key: geoid for key, geoid in sorted(zip(keys, layer["GEOID"]))})
    return gdf


def _drop_specks(geometry):
    """Without the hairline pieces the shoreline cut leaves behind (the largest piece is always kept)."""
    if geometry.geom_type == "Polygon":
        return geometry
    parts = [g for g in getattr(geometry, "geoms", []) if g.geom_type == "Polygon"]
    kept = [g for g in parts if g.area >= MIN_PIECE_AREA] or [max(parts, key=lambda g: g.area)]
    from shapely.geometry import MultiPolygon
    return kept[0] if len(kept) == 1 else MultiPolygon(kept)
