"""The 90 Landtag constituencies of Niedersachsen for 2027, put together from the units the election law names (germany_niedersachsen_wahlkreise_2027.json).

No boundary file for the new division has been published (checked 2026-12-08), so each constituency is the union of what the law lists:
  * municipalities, Samtgemeinden and unincorporated areas -- the Federal Agency for Cartography's VG250 boundaries (© GeoBasis-DE / BKG, dl-de/by-2-0);
  * Oldenburg's two constituencies -- the city's own "Wahlen" layer (Stadt Oldenburg, dl-zero-de/2.0), which draws 62 and 63 themselves (the law's text for
    them names halves of districts no open district file separates);
  * the city districts of the six other towns the law splits -- OpenStreetMap (© OpenStreetMap contributors, ODbL).
City parts are clipped to the VG250 town boundary, and what a town's districts leave over goes to the constituency it borders longest.
Every municipality of the state must be used exactly once and every named unit must be found, or nothing is built.
"""
from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import LineString, MultiPolygon, Polygon, shape
from shapely.ops import linemerge, polygonize, unary_union

TABLE = Path(__file__).with_name("germany_niedersachsen_wahlkreise_2027.json")
UA = {"User-Agent": "election-map-builder/1.0"}
VG250_URL = "https://daten.gdz.bkg.bund.de/produkte/vg/vg250_ebenen_0101/aktuell/vg250_01-01.utm32s.gpkg.ebenen.zip"
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OLDENBURG_URL = ("https://services5.arcgis.com/kqBnwL0FsBhsJf2P/arcgis/rest/services/Wahlen/FeatureServer/2/query"
                 "?where=1%3D1&outFields=WahlkreisNr&outSR=4326&f=geojson")
# town -> its municipality key (AGS)
TOWNS = {"Braunschweig": "03101000", "Salzgitter": "03102000", "Wolfsburg": "03103000", "Göttingen": "03159016", "Hannover": "03241001",
         "Delmenhorst": "03401000", "Emden": "03402000", "Oldenburg": "03403000", "Osnabrück": "03404000", "Wilhelmshaven": "03405000"}


# how the law writes a name -> how VG250 does
SPELLINGS = {"Hann. Münden": "Hann.Münden", "Solling": "Solling (Landkreis Northeim)", "Hude (Oldenburg)": "Hude (Oldb)"}


def vg250(work: Path) -> Path:
    target = work / "vg250" / "vg250_ebenen_0101" / "DE_VG250.gpkg"
    if not target.exists():
        archive = work / "vg250" / "vg250.zip"
        if not archive.exists():
            archive.parent.mkdir(parents=True, exist_ok=True)
            response = requests.get(VG250_URL, headers=UA, timeout=600)
            response.raise_for_status()
            archive.write_bytes(response.content)
        with zipfile.ZipFile(archive) as zipped:
            zipped.extract("vg250_ebenen_0101/DE_VG250.gpkg", work / "vg250")
    return target


def _layer(path: Path, layer: str) -> gpd.GeoDataFrame:
    frame = gpd.read_file(path, layer=layer, where="SN_L='03'")
    return frame[frame["GF"] == 4].to_crs(25832)                       # land only: GF 2 is coastal water


def assign_units(table: dict, municipalities: gpd.GeoDataFrame, joint: gpd.GeoDataFrame, districts: gpd.GeoDataFrame) -> dict[int, list[int]]:
    """constituency number -> the municipality rows it takes whole. Raises when a name is not found or a municipality is used twice or not at all."""
    counties = {row.GEN: row.ARS[:5] for row in districts.itertuples() if row.BEZ != "Kreisfreie Stadt"}
    taken: dict[int, int] = {}
    problems: list[str] = []

    def take(rows, nr: int, what: str) -> None:
        for index in rows:
            if taken.get(index, nr) != nr:
                problems.append(f"{what} in both {taken[index]} and {nr}")
            taken[index] = nr

    split = {municipalities.index[municipalities["AGS"] == TOWNS[town]][0]
             for c in table["constituencies"] for town, parts in c.get("towns", {}).items() if parts != "*"}
    for constituency in table["constituencies"]:
        nr = constituency["nr"]
        for town, parts in constituency.get("towns", {}).items():
            if parts == "*":
                take(municipalities.index[municipalities["AGS"] == TOWNS[town]], nr, town)
        for county, units in constituency.get("districts", {}).items():
            if county not in counties:
                problems.append(f"unknown county {county}")
                continue
            inside = municipalities[municipalities["ARS"].str.startswith(counties[county])]
            if units == "*":
                take(inside.index, nr, county)
                continue
            for name in units:
                name = SPELLINGS.get(name, name)
                group = joint[(joint["GEN"] == name) & (joint["BEZ"] == "Samtgemeinde") & joint["ARS"].str.startswith(counties[county])]
                rows = inside[inside["ARS"].str.startswith(group["ARS"].iloc[0][:9])] if len(group) else inside[inside["GEN"] == name]
                if rows.empty:
                    problems.append(f"{nr}: {name} not found in {county}")
                take([i for i in rows.index if i not in split], nr, name)
    unused = [f"{row.GEN} ({row.ARS})" for row in municipalities.itertuples() if row.Index not in taken and row.Index not in split]
    if unused:
        problems.append(f"{len(unused)} not used: {unused[:40]}")
    if problems:
        raise SystemExit("Niedersachsen constituency table does not fit the boundaries:\n  " + "\n  ".join(problems))
    result: dict[int, list[int]] = {}
    for index, nr in taken.items():
        result.setdefault(nr, []).append(index)
    return result


def _overpass(query: str) -> dict:
    for attempt in range(5):
        response = requests.post(OVERPASS_URL, data={"data": query}, headers=UA, timeout=300)
        if response.status_code == 200:
            return response.json()
        if response.status_code not in (429, 502, 503, 504) or attempt == 4:
            response.raise_for_status()
        time.sleep(30 * (attempt + 1))
    raise AssertionError("unreachable")


def town_boundaries(work: Path, town: str) -> dict:
    """Every named boundary relation inside the town, with geometry (cached)."""
    path = work / "osm" / f"{TOWNS[town]}.json"
    if not path.exists():
        query = (f'[out:json][timeout:240];area["de:amtlicher_gemeindeschluessel"="{TOWNS[town]}"]->.c;'
                 f'rel(area.c)["boundary"~"administrative|statistical|political"]["name"];out geom;')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_overpass(query), ensure_ascii=False), encoding="utf-8")
        time.sleep(5)
    return json.loads(path.read_text(encoding="utf-8"))


def relation_geometry(relation: dict):
    """An OpenStreetMap boundary relation (Overpass "out geom") as longitude/latitude polygons, inner rings cut out."""
    rings: dict[str, list] = {"outer": [], "inner": []}
    for member in relation.get("members", []):
        if member.get("type") == "way" and member.get("geometry"):
            role = "inner" if member.get("role") == "inner" else "outer"
            rings[role].append(LineString([(p["lon"], p["lat"]) for p in member["geometry"]]))

    def areas(lines):
        if not lines:
            return []
        merged = linemerge(lines) if len(lines) > 1 else lines[0]
        return list(polygonize(merged))

    outer, inner = areas(rings["outer"]), areas(rings["inner"])
    if not outer:
        raise SystemExit(f"{relation.get('tags', {}).get('name')}: the boundary does not close")
    result = unary_union(outer)
    return result.difference(unary_union(inner)) if inner else result


def district_shapes(boundaries: dict, names: list[str]) -> dict:
    """name -> geometry. Where a name is used at two levels (Hannover's "Mitte" is a borough and a quarter) the smaller unit is the one the law means."""
    found: dict[str, dict] = {}
    for element in boundaries["elements"]:
        name = element.get("tags", {}).get("name")
        level = int(element["tags"].get("admin_level") or 0)
        if name in names and level >= 8 and (name not in found or level > int(found[name]["tags"].get("admin_level") or 0)):
            found[name] = element
    missing = sorted(set(names) - set(found))
    if missing:
        raise SystemExit(f"city districts not found: {missing}")
    return {name: relation_geometry(element) for name, element in found.items()}


def _polygons(geometry) -> list[Polygon]:
    if isinstance(geometry, Polygon):
        return [] if geometry.is_empty else [geometry]
    return [p for part in getattr(geometry, "geoms", []) for p in _polygons(part)]


def share_town(town_area, parts: dict[int, object]) -> tuple[dict[int, object], float]:
    """Cuts the town into its constituencies: every part clipped to the town, overlaps given to the lower number, and each leftover piece to the
    constituency it borders longest. Returns the pieces and the share of the town no district covered."""
    result, used = {}, Polygon()
    for number in sorted(parts):
        result[number] = parts[number].intersection(town_area).difference(used)
        used = used.union(result[number])
    left = _polygons(town_area.difference(used))
    for piece in left:
        near = piece.buffer(2)
        best = max(result, key=lambda n: near.intersection(result[n].boundary).length)
        result[best] = result[best].union(piece.buffer(0.5).intersection(town_area))
    return result, sum(p.area for p in left) / town_area.area


def oldenburg_parts(work: Path) -> dict[int, object]:
    path = work / "oldenburg" / "wahlkreise.geojson"
    if not path.exists():
        response = requests.get(OLDENBURG_URL, headers=UA, timeout=120)
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
    features = json.loads(path.read_text(encoding="utf-8"))["features"]
    parts = {int(f["properties"]["WahlkreisNr"]): shape(f["geometry"]) for f in features}
    if sorted(parts) != [62, 63]:
        raise SystemExit(f"Oldenburg's layer holds constituencies {sorted(parts)}, not 62 and 63")
    return parts


def constituencies(work: Path) -> gpd.GeoDataFrame:
    """number, name, geometry (EPSG:25832) for all 90."""
    table = json.loads(TABLE.read_text(encoding="utf-8"))
    source = vg250(work)
    municipalities = _layer(source, "vg250_gem").reset_index(drop=True)
    whole = assign_units(table, municipalities, _layer(source, "vg250_vwg"), _layer(source, "vg250_krs"))
    pieces: dict[int, list] = {c["nr"]: [municipalities.geometry[i] for i in whole.get(c["nr"], [])] for c in table["constituencies"]}

    split: dict[str, dict[int, object]] = {}
    for constituency in table["constituencies"]:
        for town, parts in constituency.get("towns", {}).items():
            if parts != "*":
                split.setdefault(town, {})[constituency["nr"]] = parts
    for town, wanted in split.items():
        town_area = municipalities.geometry[municipalities["AGS"] == TOWNS[town]].union_all()
        if town == "Oldenburg":
            drawn = oldenburg_parts(work)
        else:
            named = [name for parts in wanted.values() if parts != "rest" for name in parts]
            shapes = district_shapes(town_boundaries(work, town), named)
            drawn = {nr: unary_union([shapes[n] for n in parts]) for nr, parts in wanted.items() if parts != "rest"}
        if sorted(drawn) != sorted(nr for nr, parts in wanted.items() if parts != "rest"):
            raise SystemExit(f"{town}: boundaries for {sorted(drawn)}, the law splits it into {sorted(wanted)}")
        drawn = {nr: gpd.GeoSeries([g], crs=4326).to_crs(25832).make_valid().iloc[0] for nr, g in drawn.items()}
        rest = [nr for nr, parts in wanted.items() if parts == "rest"]
        if rest:
            drawn[rest[0]] = town_area.difference(unary_union(list(drawn.values())))
        shared, uncovered = share_town(town_area, drawn)
        # Göttingen's city forest (Göttinger Wald, about 7 km2) is part of the town but of no district the law names.
        if uncovered > (0.08 if town == "Göttingen" else 0.04):
            raise SystemExit(f"{town}: {uncovered:.1%} of the town lies in no named district")
        print(f"  {town}: {len(shared)} constituencies, {uncovered:.2%} filled from the neighbours")
        for number, geometry in shared.items():
            pieces[number].append(geometry)

    rows = []
    for constituency in table["constituencies"]:
        # the 1 m close joins units whose shared border differs by rounding between the sources
        joined = unary_union(pieces[constituency["nr"]]).buffer(1).buffer(-1)
        parts = [p for p in _polygons(joined) if p.area > 5000]
        if not parts:
            raise SystemExit(f"constituency {constituency['nr']} came out empty")
        rows.append({"number": constituency["nr"], "name": constituency["name"], "geometry": MultiPolygon(parts)})
    return gpd.GeoDataFrame(rows, crs=25832)
