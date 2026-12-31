"""Builds Nigeria's three map layers from one set of local government areas, so their borders agree:

  app/static/data/nigeria_states.geojson   the 36 states and the Federal Capital Territory (the presidential map)
  app/static/data/nigeria_senate.geojson   the 109 senatorial districts
  app/static/data/nigeria_house.geojson    the House of Representatives constituencies

Boundaries: geoBoundaries gbOpen NGA ADM2 (774 local government areas, source GRID3, CC BY 4.0), each placed in its state by ADM1. A House constituency is the areas its own
name lists (INEC's candidate lists, nigeria_candidates.json); a senatorial district is the areas in nigeria_senate_districts.json (INEC's district table), and no House
constituency may cross a district (Kaga/Gubio/Magumeri and Gezawa/Gabasawa do). Five local government areas elect two members each (Lagos Island, Mushin, Oshodi/Isolo, Surulere, Port Harcourt). No open file draws the line between the
two halves, so each is one shape carrying both seats -- never an invented line.

A build that does not use every area exactly once per chamber writes nothing.

Usage:  python -m ingestion.build_nigeria_geography --work DIR
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from pathlib import Path

import requests
import shapely
from shapely.geometry import mapping, shape
from shapely.geometry.polygon import orient

from ingestion import nigeria_common as ng
from ingestion.atomic_write import atomic_write_json

DATA = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
BOUNDARIES = "https://www.geoboundaries.org/api/current/gbOpen/NGA/{level}/"
DISTRICTS = Path(__file__).resolve().parent / "nigeria_senate_districts.json"
TOLERANCE = 0.008
CROSSING = {("BO", ("Gubio", "Kaga", "Magumeri")), ("KN", ("Gabasawa", "Gezawa"))}


def cached(work: Path, name: str, fetch) -> str:
    path = work / name
    if not path.exists():
        path.write_text(fetch(), encoding="utf-8")
    return path.read_text(encoding="utf-8")


def get_text(url: str) -> str:
    response = requests.get(url, headers=HEADERS, timeout=600)
    response.raise_for_status()
    return response.content.decode("utf-8")


def boundaries(work: Path, level: str) -> list[dict]:
    def fetch() -> str:
        return get_text(json.loads(get_text(BOUNDARIES.format(level=level)))["gjDownloadURL"])
    return json.loads(cached(work, f"{level.lower()}.geojson", fetch))["features"]


def areas_by_state(work: Path) -> tuple[dict[str, list[str]], dict[tuple[str, str], shapely.Geometry]]:
    states = [(ng.state_code("Federal Capital Territory" if "Capital" in f["properties"]["shapeName"] else f["properties"]["shapeName"]),
               shapely.make_valid(shape(f["geometry"]))) for f in boundaries(work, "ADM1")]
    features = boundaries(work, "ADM2")
    if len(states) != 37 or len(features) != 774:
        raise RuntimeError(f"{len(states)} states and {len(features)} areas")
    # simplified together, so neighbours keep the same border
    shapes = shapely.coverage_simplify([shapely.make_valid(shape(f["geometry"])) for f in features], TOLERANCE)
    names: dict[str, list[str]] = collections.defaultdict(list)
    geometry = {}
    for feature, simple in zip(features, shapes):
        name = feature["properties"]["shapeName"]
        point = shape(feature["geometry"]).representative_point()
        inside = [code for code, outline in states if outline.contains(point)]
        code = inside[0] if inside else min(states, key=lambda s: s[1].distance(point))[0]
        if name in names[code]:
            raise RuntimeError(f"two areas named {name} in {ng.STATES[code]}")
        names[code].append(name)
        geometry[(code, name)] = simple
    return dict(names), geometry


def district_key(code: str, name: str, names: dict[str, str]) -> str:
    """The id of INEC's district for a name Wikipedia gives it ("Adamawa South", "FCT"), matched on the compass words."""
    words = lambda text: frozenset(re.findall(r"north|south|east|west|central", text.lower()))
    here = {ident: words(label.replace(ng.STATES[code], "")) for ident, label in names.items() if ident.startswith(code + "-")}
    if len(here) == 1:
        return next(iter(here))
    wanted = words(re.sub(re.escape(ng.STATES[code]), "", name, flags=re.I))
    hits = [ident for ident, got in here.items() if got == wanted]
    if len(hits) != 1:
        raise RuntimeError(f"{ng.STATES[code]}: district {name!r} matches {hits} of {list(names.values())}")
    return hits[0]


def rings(geometry: shapely.Geometry) -> dict:
    """GeoJSON wound the way d3 draws it (exteriors clockwise), coordinates rounded."""
    parts = [geometry] if geometry.geom_type == "Polygon" else list(geometry.geoms)
    parts = [orient(p, sign=-1.0) for p in parts if p.geom_type == "Polygon" and p.area > 1e-5]
    shaped = parts[0] if len(parts) == 1 else shapely.MultiPolygon(parts)
    out = mapping(shaped)
    round_all = lambda c: [round(c[0], 4), round(c[1], 4)] if isinstance(c[0], float) else [round_all(x) for x in c]
    return {"type": out["type"], "coordinates": round_all(out["coordinates"])}


def collection(rows: list[tuple[str, dict, shapely.Geometry]]) -> dict:
    return {"type": "FeatureCollection", "features": [{"type": "Feature", "id": ident, "properties": props, "geometry": rings(geom)} for ident, props, geom in sorted(rows, key=lambda r: r[0])]}


def merged(geometry: dict, code: str, areas: list[str]) -> shapely.Geometry:
    return shapely.make_valid(shapely.union_all([geometry[(code, a)] for a in areas]))


def build(work: Path) -> dict[str, dict]:
    work.mkdir(parents=True, exist_ok=True)
    candidates = json.loads((DATA / "nigeria_candidates.json").read_text(encoding="utf-8"))
    names, geometry = areas_by_state(work)

    states = collection([(ng.state_id(code), {"name": name, "code": code}, merged(geometry, code, names[code])) for code, name in ng.STATES.items()])

    # House: one shape for each set of areas; two seats share one where the set is half of one area.
    shapes: dict[tuple[str, tuple[str, ...]], list[tuple[str, str]]] = collections.defaultdict(list)
    for ident, seat in candidates["house"].items():
        code = seat["state"][3:]
        areas = tuple(sorted(ng.lgas_of(code, seat["name"], names[code])))
        shapes[(code, areas)].append((ident, seat["name"]))
    used = collections.Counter((code, area) for (code, areas) in shapes for area in areas)
    spare = [(ng.STATES[c], a) for c in ng.STATES for a in names[c] if used[(c, a)] != 1]
    if spare:
        raise RuntimeError(f"House: areas not used exactly once: {[(s, a, used[(ng.state_code(s), a)]) for s, a in spare]}")
    house_rows = []
    for (code, areas), members in shapes.items():
        members.sort(key=lambda m: m[0])
        if len(members) > 1:
            if len(areas) != 1 or len(members) != 2:
                raise RuntimeError(f"seats share areas: {members}")
            label, ident = ng.split_seat(members[0][1])[0], members[0][0].rsplit("-", 1)[0]
        else:
            ident, label = members[0]
        house_rows.append((ident, {"name": label, "state": ng.state_id(code), "seats": [m[0] for m in members]}, merged(geometry, code, list(areas))))

    # Senate
    senate_names = {ident: seat["name"] for ident, seat in candidates["senate"].items()}
    districts = json.loads(DISTRICTS.read_text(encoding="utf-8"))["districts"]
    if set(districts) != set(senate_names):
        raise RuntimeError(f"districts that differ from INEC's lists: {sorted(set(districts) ^ set(senate_names))}")
    district_of: dict[tuple[str, str], str] = {}
    for ident, district in districts.items():
        for area in district["areas"]:
            if (ident[:2], area) in district_of or area not in names[ident[:2]]:
                raise RuntimeError(f"{ident}: {area} is unknown or already in another district")
            district_of[(ident[:2], area)] = ident
    lost = [(ng.STATES[c], a) for c in ng.STATES for a in names[c] if (c, a) not in district_of]
    if lost:
        raise RuntimeError(f"Senate: areas with no district: {lost}")
    # an independent check of the two sources against each other: a House constituency stays inside one senatorial district, save the two INEC's own table splits
    crossing = [(ng.STATES[code], areas) for code, areas in shapes if len({district_of[(code, a)] for a in areas}) != 1 and (code, areas) not in CROSSING]
    if crossing:
        raise RuntimeError(f"House constituencies in two senatorial districts: {crossing}")
    senate_rows = [(ident, {"name": senate_names[ident], "state": ng.state_id(ident[:2]), "seats": [ident]}, merged(geometry, ident[:2], district["areas"]))
                   for ident, district in districts.items()]
    return {"nigeria_states.geojson": states, "nigeria_senate.geojson": collection(senate_rows), "nigeria_house.geojson": collection(house_rows)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, required=True)
    for name, data in build(parser.parse_args().work).items():
        atomic_write_json(DATA / name, data)
        print(f"{name}: {len(data['features'])} shapes, {(DATA / name).stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
