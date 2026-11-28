"""Builds the Australia map boundaries from the AEC's federal electoral
division GIS data:

  app/static/data/australia_divisions.geojson   150 divisions, as at the 2025 federal election
  app/static/data/australia_states.geojson      8 states/territories (unions of their divisions)

Source: https://www.aec.gov.au/Electorates/gis/gis_datadownload.htm -> "National",
ESRI shapefile "AUS-March-2025-esri.zip" (GDA94, EPSG:4283). The AEC marks that
file "Superseded" because redistributions in South Australia and the ACT take
effect at the next election; it is the dataset in force at the 2025 election
(May 3, 2025), which is why it is used with the 2025 results -- never the newer
state files, whose divisions differ.

The shapefile has no division id; its names are unique nationally and differ from
the results only in letter case ("Mcmahon" / "McMahon"), so each division is joined
to the results' own DivisionID by case-insensitive name, requiring an exact
one-to-one match of 150 names each way, plus a state plausibility check
(every division must lie in the state the results give it). A state is derived
as the union of its divisions' shapes.

Offshore parts (Christmas Island and the Cocos (Keeling) Islands in Lingiari,
Norfolk Island in Bean, Lord Howe Island) are kept as separate shapes and flagged
`offshore: true` so the map can leave them out of its fit.

Usage: python -m ingestion.build_australia_boundaries <path to unzipped AUS_ELB_region.shp>
"""
from __future__ import annotations

import sys
from pathlib import Path

import geopandas as gpd
from shapely.geometry import MultiPolygon, Polygon, mapping
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from app.services import australia_client as aec
from ingestion.atomic_write import atomic_write_json

DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
EVENT_ID = "31496"
SOURCE_URL = "https://www.aec.gov.au/Electorates/gis/gis_datadownload.htm"
SOURCE_FILE = "AUS-March-2025-esri.zip (AUS_ELB_region.shp)"

# Mainland and Tasmania live inside this box; anything beyond it is offshore.
MAINLAND_BBOX = (112.0, -44.0, 154.5, -9.0)

# Rough plausibility boxes per state (lon_min, lat_min, lon_max, lat_max) for the
# main body of every division; a division outside its state's box is a join error.
STATE_BOXES = {
    "ACT": (148.7, -36.0, 149.5, -35.0),
    "TAS": (143.5, -44.0, 148.6, -39.0),
    "NT": (128.9, -26.1, 138.1, -10.0),
    "VIC": (140.9, -39.3, 150.1, -33.9),
    "NSW": (140.9, -37.6, 154.0, -28.1),
    "QLD": (137.9, -29.2, 154.0, -9.0),
    "SA": (129.0, -38.2, 141.1, -25.9),
    "WA": (112.9, -35.2, 129.1, -13.6),
}


def _clockwise(geom):
    """d3 treats counter-clockwise exterior rings as the whole globe."""
    if isinstance(geom, Polygon):
        return orient(geom, sign=-1.0)
    return MultiPolygon([orient(p, sign=-1.0) for p in geom.geoms])


def _simplify(geom, tolerance):
    simple = geom.simplify(tolerance, preserve_topology=True)
    return simple if not simple.is_empty else geom


def _round(geom, nd=4):
    from shapely import set_precision
    return set_precision(geom, 10 ** -nd)


def _parts(geom):
    return list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]


def _main_body_inside(geom, box):
    """True when the division's largest polygon lies within the state's box."""
    biggest = max(_parts(geom), key=lambda p: p.area)
    x0, y0, x1, y1 = biggest.bounds
    return x0 >= box[0] and x1 <= box[2] and y0 >= box[1] and y1 <= box[3]


def build(shp_path: Path) -> None:
    results = aec.parse_candidate_rows(aec.fetch_table(EVENT_ID, aec.HOUSE_FIRST_PREFS))
    by_name = {}
    for r in results:
        by_name[r.division.casefold()] = (r.division_id, r.division, r.state)
    gdf = gpd.read_file(shp_path)
    if gdf.crs is None or gdf.crs.to_epsg() != 4283:
        raise SystemExit(f"unexpected CRS {gdf.crs}")
    gdf = gdf.to_crs(4326)  # GDA94 and WGS84 agree to ~1 m: no shift needed for a web map
    if len(gdf) != 150 or len(by_name) != 150:
        raise SystemExit(f"expected 150 divisions, got {len(gdf)} shapes / {len(by_name)} results")
    shape_names = {n.casefold() for n in gdf["Elect_div"]}
    if shape_names != set(by_name):
        raise SystemExit(f"unmatched: shapes-only {shape_names - set(by_name)}, results-only {set(by_name) - shape_names}")

    division_features, by_state = [], {}
    for _, row in gdf.iterrows():
        div_id, name, state = by_name[row["Elect_div"].casefold()]
        geom = row.geometry.buffer(0)
        if not _main_body_inside(geom, STATE_BOXES[state]):
            raise SystemExit(f"{name} is not inside {state}")
        by_state.setdefault(state, []).append(geom)
        area = geom.area
        tolerance = 0.0004 if area < 0.01 else 0.002 if area < 1 else 0.006 if area < 20 else 0.02
        simple = _round(_simplify(geom, tolerance))
        division_features.append({
            "type": "Feature",
            "id": div_id,
            "properties": {"id": div_id, "name": name, "state": state, "areaKm2": float(row["Area_SqKm"])},
            "geometry": mapping(_clockwise(simple)),
        })
    division_features.sort(key=lambda f: int(f["id"]))

    state_features = []
    for state in aec.STATES:
        union = unary_union(by_state[state]).buffer(0)
        x0, y0, x1, y1 = MAINLAND_BBOX
        parts = _parts(union)
        # offshore pieces become their own features so they never stretch a fit
        main = [p for p in parts if x0 <= p.centroid.x <= x1 and y0 <= p.centroid.y <= y1]
        off = [p for p in parts if p not in main]
        for geoms, offshore in ((main, False), (off, True)):
            if not geoms:
                continue
            g = MultiPolygon(geoms) if len(geoms) > 1 else geoms[0]
            tolerance = 0.03
            state_features.append({
                "type": "Feature",
                "id": f"{state}-offshore" if offshore else state,
                "properties": {"id": state, "name": aec.STATE_NAMES[state], "offshore": offshore},
                "geometry": mapping(_clockwise(_round(_simplify(g, tolerance)))),
            })
    meta = {"source": SOURCE_URL, "file": SOURCE_FILE, "boundariesAsAt": "2025 federal election (AEC national dataset, March 2025)", "crs": "EPSG:4283 (GDA94), used as WGS84"}
    atomic_write_json(DATA_DIR / "australia_divisions.geojson", {"type": "FeatureCollection", "meta": meta, "features": division_features})
    atomic_write_json(DATA_DIR / "australia_states.geojson", {"type": "FeatureCollection", "meta": meta, "features": state_features})
    print(f"wrote {len(division_features)} divisions and {len(state_features)} state shapes")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
