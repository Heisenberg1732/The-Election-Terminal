"""State legislative districts (boundaries + the 2026 coverage manifest).

Sources:
  - Boundaries: U.S. Census Bureau TIGERweb "Legislative" MapServer, layers 1 (2026 State
    Legislative Districts - Upper) and 2 (Lower):
    https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer
    Generalized server-side (maxAllowableOffset), clipped to the state's land outline (data/boundaries/cb_us_state_500k, so no water/maritime extents), re-wound for d3 and written one file per state + chamber to
    app/static/data/legislative/<state fips>_<upper|lower>.geojson. Feature ids are the official
    district codes (SLDU/SLDL, leading zeros kept; "ZZZ" = undefined/water placeholders are dropped).
    Nebraska has only an upper layer (its Legislature is unicameral); no lower chamber is invented.
  - Coverage manifest: NCSL, "2026 Legislative Races by State and Chamber" (updated June 25, 2026),
    https://www.ncsl.org/elections-and-campaigns/2026-legislative-races-by-state-and-chamber
    Entries are (seats up in 2026, total seats). This is a reference check; election dates and
    candidate rosters still come from the calendar/candidate ingestion, not from this file.

Usage: python -m ingestion.build_state_legislative [--manifest-only] [FIPS ...]
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import requests

from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "legislative"
BASE = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Legislative/MapServer"
LAYERS = {"upper": 1, "lower": 2}
NCSL_URL = "https://www.ncsl.org/elections-and-campaigns/2026-legislative-races-by-state-and-chamber"

# abbr: (state fips, name, upper (up, total), lower (up, total), upper name, lower name)
# Chamber names are each state's own: "Senate" everywhere upper; lower is House of Representatives
# except where the state uses another name.
_LOWER_NAMES = {
    "CA": "Assembly", "NV": "Assembly", "NY": "Assembly", "WI": "Assembly",
    "NJ": "General Assembly", "MD": "House of Delegates", "VA": "House of Delegates",
    "WV": "House of Delegates", "NH": "House of Representatives",
}
# (abbr, fips, name, senate_up, senate_total, house_up, house_total)
NCSL_2026 = [
    ("AL", "01", "Alabama", 35, 35, 105, 105), ("AK", "02", "Alaska", 10, 20, 40, 40),
    ("AZ", "04", "Arizona", 30, 30, 60, 60), ("AR", "05", "Arkansas", 17, 35, 100, 100),
    ("CA", "06", "California", 20, 40, 80, 80), ("CO", "08", "Colorado", 17, 35, 65, 65),
    ("CT", "09", "Connecticut", 36, 36, 151, 151), ("DE", "10", "Delaware", 11, 21, 41, 41),
    ("FL", "12", "Florida", 20, 40, 120, 120), ("GA", "13", "Georgia", 56, 56, 180, 180),
    ("HI", "15", "Hawaii", 13, 25, 51, 51), ("ID", "16", "Idaho", 35, 35, 70, 70),
    ("IL", "17", "Illinois", 39, 59, 118, 118), ("IN", "18", "Indiana", 25, 50, 100, 100),
    ("IA", "19", "Iowa", 25, 50, 100, 100), ("KS", "20", "Kansas", 0, 40, 125, 125),
    ("KY", "21", "Kentucky", 19, 38, 100, 100), ("LA", "22", "Louisiana", 0, 39, 0, 105),
    ("ME", "23", "Maine", 35, 35, 151, 151), ("MD", "24", "Maryland", 47, 47, 141, 141),
    ("MA", "25", "Massachusetts", 40, 40, 160, 160), ("MI", "26", "Michigan", 38, 38, 110, 110),
    ("MN", "27", "Minnesota", 67, 67, 134, 134), ("MS", "28", "Mississippi", 0, 52, 0, 122),
    ("MO", "29", "Missouri", 17, 34, 163, 163), ("MT", "30", "Montana", 25, 50, 100, 100),
    ("NE", "31", "Nebraska", 24, 49, None, None), ("NV", "32", "Nevada", 11, 21, 42, 42),
    ("NH", "33", "New Hampshire", 24, 24, 400, 400), ("NJ", "34", "New Jersey", 0, 40, 0, 80),
    ("NM", "35", "New Mexico", 0, 42, 70, 70), ("NY", "36", "New York", 63, 63, 150, 150),
    ("NC", "37", "North Carolina", 50, 50, 120, 120), ("ND", "38", "North Dakota", 24, 47, 48, 94),
    ("OH", "39", "Ohio", 17, 33, 99, 99), ("OK", "40", "Oklahoma", 24, 48, 101, 101),
    ("OR", "41", "Oregon", 15, 30, 60, 60), ("PA", "42", "Pennsylvania", 25, 50, 203, 203),
    ("RI", "44", "Rhode Island", 38, 38, 75, 75), ("SC", "45", "South Carolina", 0, 46, 124, 124),
    ("SD", "46", "South Dakota", 35, 35, 70, 70), ("TN", "47", "Tennessee", 17, 33, 99, 99),
    ("TX", "48", "Texas", 16, 31, 150, 150), ("UT", "49", "Utah", 15, 29, 75, 75),
    ("VT", "50", "Vermont", 30, 30, 150, 150), ("VA", "51", "Virginia", 0, 40, 0, 100),
    ("WA", "53", "Washington", 24, 49, 98, 98), ("WV", "54", "West Virginia", 17, 34, 100, 100),
    ("WI", "55", "Wisconsin", 17, 33, 99, 99), ("WY", "56", "Wyoming", 16, 31, 62, 62),
]


def build_manifest() -> dict:
    states = []
    for abbr, fips, name, su, st, hu, ht in NCSL_2026:
        chambers = []
        if hu is None:  # Nebraska: one chamber, nonpartisan
            chambers.append({"key": "legislature", "layer": "upper", "name": "Legislature", "descriptor": "unicameral, nonpartisan",
                             "seats_up": su, "seats_total": st})
        else:
            chambers.append({"key": "upper", "layer": "upper", "name": "Senate", "descriptor": "upper chamber",
                             "seats_up": su, "seats_total": st})
            chambers.append({"key": "lower", "layer": "lower", "name": _LOWER_NAMES.get(abbr, "House of Representatives"),
                             "descriptor": "lower chamber", "seats_up": hu, "seats_total": ht})
        states.append({"abbr": abbr, "fips": fips, "name": name, "chambers": chambers})
    return {
        "year": 2026, "source": NCSL_URL, "source_updated": "2026-06-25",
        "boundary_source": BASE, "boundary_version": "Census TIGERweb 2026 State Legislative Districts",
        "note": "Regularly scheduled elections only; special elections must be added from verified state sources.",
        "states": states,
    }


def finalize_geometry(geometry: dict) -> dict | None:
    """Snap to a 0.0001-degree grid (~11 m; keeps files small), which can leave zero-area sliver rings --
    set_precision drops those -- then re-orient every polygon for d3. None if nothing is left."""
    import shapely
    from shapely.geometry import mapping, shape

    geom = shapely.set_precision(shape(geometry).buffer(0), 0.0001)
    geom = _polygons_only(geom)
    if geom is None or geom.is_empty:
        return None
    return rewind_for_d3(mapping(geom))


def rewind_for_d3(geometry: dict) -> dict:
    """TIGERweb/Esri GeoJSON has clockwise exterior rings (counter-clockwise holes); d3 expects the
    opposite on a sphere and otherwise fills the whole globe. Re-orient every polygon for d3."""
    from shapely.geometry import mapping, shape
    from shapely.geometry.polygon import orient

    geom = shape(geometry)
    if geom.geom_type == "Polygon":
        return mapping(orient(geom, sign=-1.0))
    if geom.geom_type == "MultiPolygon":
        from shapely.geometry import MultiPolygon
        return mapping(MultiPolygon([orient(g, sign=-1.0) for g in geom.geoms]))
    return geometry


_LAND: dict[str, object] = {}
STATE_LAND_SHP = ROOT / "data" / "boundaries" / "cb_us_state_500k" / "cb_2024_us_state_500k.shp"


def state_land(fips: str):
    """The state's land outline from the Census cartographic boundary file the rest of the app uses
    (shoreline-clipped: Chesapeake Bay, Great Lakes and the ocean are water, not state). Slightly
    buffered so district edges along inland borders are never shaved by generalization differences."""
    if not _LAND:
        import geopandas as gpd

        gdf = gpd.read_file(STATE_LAND_SHP)
        for fp, geom in zip(gdf["STATEFP"], gdf.geometry):
            _LAND[fp] = geom.buffer(0.0015)
    return _LAND[fips]


def clip_to_land(geometry: dict, fips: str) -> dict | None:
    """District geometry clipped to the state's land (no maritime/water extents); None if nothing is left."""
    from shapely.geometry import mapping, shape

    clipped = shape(geometry).buffer(0).intersection(state_land(fips))
    # The cartographic coastline is far more detailed than the generalized districts: simplify it back
    # (~150 m) so the files stay web-sized.
    clipped = _polygons_only(clipped.simplify(0.0015, preserve_topology=True))
    return mapping(clipped) if clipped is not None and not clipped.is_empty else None


def _polygons_only(geom):
    from shapely.geometry import MultiPolygon

    if geom.geom_type == "Polygon":
        return geom
    if geom.geom_type == "MultiPolygon":
        return geom
    if hasattr(geom, "geoms"):
        polys = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")]
        parts = []
        for g in polys:
            parts.extend(g.geoms if g.geom_type == "MultiPolygon" else [g])
        return MultiPolygon(parts) if parts else None
    return None


def fetch_chamber(fips: str, layer: str) -> dict | None:
    params = {"where": f"STATE='{fips}'", "outFields": f"GEOID,BASENAME,NAME,{'SLDU' if layer == 'upper' else 'SLDL'},LSY", "returnGeometry": "true",
              "outSR": "4326", "maxAllowableOffset": "0.004", "geometryPrecision": "4", "f": "geojson"}
    for attempt in range(4):
        try:
            r = requests.get(f"{BASE}/{LAYERS[layer]}/query", params=params, timeout=120)
            r.raise_for_status()
            data = r.json()
            if "features" in data:
                break
        except (requests.RequestException, ValueError):
            time.sleep(2 * (attempt + 1))
    else:
        raise RuntimeError(f"TIGERweb fetch failed for {fips} {layer}")
    feats = []
    for f in data["features"]:
        p = f["properties"]
        code = p.get("SLDU") if layer == "upper" else p.get("SLDL")
        if not code or str(code).upper().startswith("Z") or not f.get("geometry"):
            continue  # "ZZZ" = areas not assigned to any district
        land = clip_to_land(f["geometry"], fips)
        if land is None:
            continue
        land = finalize_geometry(land)
        if land is None:
            continue
        feats.append({"type": "Feature", "id": code, "geometry": land,
                      "properties": {"id": code, "name": p.get("NAME"), "geoid": p.get("GEOID"), "lsy": p.get("LSY")}})
    feats.sort(key=lambda f: (len(f["id"]), f["id"]))
    return {"type": "FeatureCollection", "features": feats} if feats else None


def main() -> None:
    args = sys.argv[1:]
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest()
    atomic_write_json(OUT / "manifest.json", manifest)
    if "--manifest-only" in args:
        return
    only = {a for a in args if not a.startswith("--")}
    for s in manifest["states"]:
        if only and s["fips"] not in only:
            continue
        for ch in s["chambers"]:
            fc = fetch_chamber(s["fips"], ch["layer"])
            if fc is None:
                print(f"{s['abbr']} {ch['key']}: NO boundary features")
                continue
            atomic_write_json(OUT / f"{s['fips']}_{ch['key']}.geojson", fc)
            print(f"{s['abbr']} {ch['key']}: {len(fc['features'])} districts")


if __name__ == "__main__":
    main()
