"""The shared half of ingestion/build_city_mayors.py: reads map layers, checks that a city's areas add up to the official totals, and writes its election file (ingestion/local_elections/*.json).

A reader hands over two things:
  rounds  [{"type": "PRIMARY" | "GENERAL", "date", "certified", "winner", "advanced": [...], "official": {name: votes}, "areas": {key: {name: votes}}}]
  areas   {key: {"name": "District 1", "geometry": shapely geometry, "registered": int | None}}
"""

import json
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from pathlib import Path

import geopandas
import requests
import shapely
from shapely.geometry import shape

from app.services.local_places import CITY_CODES
from ingestion.local_place_geometry import city_shapes, residents

OUT_DIR = Path(__file__).resolve().parent / "local_elections"
AGENT = {"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}
PLACES_ZIP = "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_{state}_place_500k.zip"


def _get(url: str, **options):
    """One request, tried again when the network drops it (never to get past a refusal: a refused request is an error at once)."""
    for attempt in range(4):
        try:
            response = requests.get(url, headers=AGENT, timeout=(15, 600), **options)
        except requests.ConnectionError:
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))
            continue
        response.raise_for_status()
        return response


def fetch(url: str, path: Path) -> Path:
    """The file at `url`, downloaded once. A source that refuses the request is an error, never worked around."""
    if not path.exists():
        response = _get(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(path.suffix + ".part")
        part.write_bytes(response.content)
        part.replace(path)
    return path


def arcgis(layer_url: str, path: Path, where: str = "1=1") -> list[dict]:
    """Every feature of an ArcGIS layer as GeoJSON in longitude/latitude, asked a page at a time and kept in `path`."""
    if not path.exists():
        features: list[dict] = []
        while True:
            data = _get(f"{layer_url}/query", params={"where": where, "outFields": "*", "outSR": "4326", "f": "geojson", "resultOffset": len(features)}).json()
            if "features" not in data:
                raise SystemExit(f"{layer_url}: {str(data)[:300]}")
            features += data["features"]
            if not data["features"] or not (data.get("exceededTransferLimit") or data.get("properties", {}).get("exceededTransferLimit")):
                break
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
    return json.loads(path.read_text(encoding="utf-8"))["features"]


def shapes_by(features: list[dict], key) -> dict:
    """{key(properties): one shape}; features sharing a key are joined."""
    parts: dict = {}
    for feature in features:
        name = key(feature["properties"])
        if name is not None and feature.get("geometry"):
            parts.setdefault(name, []).append(shapely.make_valid(shape(feature["geometry"])))
    return {name: shapely.union_all(found) for name, found in parts.items()}


def place_outline(work: Path, geoid: str) -> shapely.Geometry:
    """The city's limits (Census 2024 cartographic boundary file)."""
    state = geoid[:2]
    path = fetch(PLACES_ZIP.format(state=state), work / f"places_{state}.zip")
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".shp"))
    frame = geopandas.read_file(f"zip://{path.as_posix()}!{name}").to_crs(4326)
    found = frame[frame["GEOID"] == geoid]
    if not len(found):
        raise SystemExit(f"no place {geoid} in the Census file")
    return shapely.make_valid(found.geometry.union_all())


def county_shapes(work: Path, state: str, counties: list[str]) -> dict:
    """{county code: outline} from the Census 2024 cartographic boundary file."""
    path = fetch("https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_county_500k.zip", work / "counties.zip")
    with zipfile.ZipFile(path) as archive:
        name = next(n for n in archive.namelist() if n.endswith(".shp"))
    frame = geopandas.read_file(f"zip://{path.as_posix()}!{name}").to_crs(4326)
    found = frame[(frame["STATEFP"] == state) & frame["COUNTYFP"].isin(counties)]
    return {row.COUNTYFP: shapely.make_valid(row.geometry) for row in found.itertuples()}


def land_inside(geometry: shapely.Geometry, limits: shapely.Geometry) -> shapely.Geometry:
    inside = shapely.make_valid(geometry.intersection(limits))
    return shapely.union_all([p for p in shapely.get_parts(inside) if p.geom_type in ("Polygon", "MultiPolygon")])


def clarity(path: Path, contest: str, names: dict) -> tuple[dict, dict, dict]:
    """A county's "detail XML" results (Clarity): ({precinct: {name: votes}}, {name: official total}, {precinct: registered voters}).

    `names` turns the county's spelling into the name shown; a choice it does not list is an error, so nobody is silently dropped."""
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read(archive.namelist()[0]))
    found = [c for c in root.findall("Contest") if c.get("text") == contest]
    if len(found) != 1:
        raise SystemExit(f"{path}: {len(found)} contests called {contest!r}")
    precincts: dict = defaultdict(dict)
    official: dict = {}
    for choice in found[0].findall("Choice"):
        name = names[choice.get("text")]
        official[name] = official.get(name, 0) + int(choice.get("totalVotes"))
        for kind in choice.findall("VoteType"):
            for precinct in kind.findall("Precinct"):
                key = precinct.get("name")
                precincts[key][name] = precincts[key].get(name, 0) + int(precinct.get("votes"))
    registered = {p.get("name"): int(p.get("totalVoters")) for p in root.findall("VoterTurnout/Precincts/Precinct") if p.get("totalVoters")}
    return {k: v for k, v in precincts.items() if sum(v.values())}, official, registered


def assign(votes: dict, precinct_shapes: dict, district_shapes: dict, people=None, stray: float = 0.02) -> dict:
    """{precinct: district} for precincts with votes. A precinct must lie in one district; where the outlines overlap a second one, `people` (pieces -> 2020 residents) has
    to show that practically everybody in it lives in one. Otherwise nothing is built."""
    out, doubtful, problems = {}, {}, []
    for key in votes:
        precinct = precinct_shapes.get(key)
        if precinct is None:
            problems.append(f"{key}: no outline")
            continue
        shares = sorted(((precinct.intersection(d).area / precinct.area, k) for k, d in district_shapes.items() if precinct.intersects(d)), key=lambda x: -x[0])
        shares = [s for s in shares if s[0] > 0.001]
        if not shares:
            problems.append(f"{key}: in no district")
        elif len(shares) > 1 and shares[1][0] > stray:
            doubtful[key] = [k for _, k in shares]
        else:
            out[key] = shares[0][1]
    if doubtful and people is not None:
        pieces = {(key, k): precinct_shapes[key].intersection(district_shapes[k]) for key, found in doubtful.items() for k in found}
        living = people(pieces)
        for key, found in list(doubtful.items()):
            counts = sorted(((living[(key, k)], k) for k in found), key=lambda x: -x[0])
            total = sum(n for n, _ in counts)
            area = precinct_shapes[key].intersection(district_shapes[found[0]]).area / precinct_shapes[key].area
            if not total and area >= 0.95:                             # no block centred in either piece: the district holding practically all its land
                out[key] = found[0]
                del doubtful[key]
            elif total and counts[0][0] / total >= 1 - stray:
                out[key] = counts[0][1]
                del doubtful[key]
            else:
                problems.append(f"{key}: residents in several districts {[(k, n) for n, k in counts[:3]]}")
    else:
        problems += [f"{key}: reaches into districts {found}" for key, found in doubtful.items()]
    if problems:
        raise SystemExit("precincts that cannot be placed in one district: " + "; ".join(problems[:15]))
    return out


def grouped(votes: dict, group: dict) -> dict:
    """Precinct votes added up by `group[precinct]`."""
    out: dict = {}
    for key, found in votes.items():
        into = out.setdefault(group[key], {})
        for name, count in found.items():
            into[name] = into.get(name, 0) + count
    return out


def number_of(key) -> int | None:
    found = re.fullmatch(r"(?:District |Ward |Precinct )?0*(\d{1,3})", str(key))
    return int(found.group(1)) if found and int(found.group(1)) else None


def finish(work: Path, city: dict, rounds: list[dict], areas: dict) -> Path:
    """Checks every round area by area against the official totals and writes the city's file."""
    for spec in rounds:
        unknown = sorted(set(spec["areas"]) - set(areas), key=str)
        if unknown:
            raise SystemExit(f"{city['name']} {spec['type']}: results for areas with no outline: {unknown[:12]}")
        unplaced = spec.get("unplaced") or {}          # counted citywide but in no area (ballots a county pools for privacy); a handful, and recorded as such
        if sum(unplaced.values()) > 0.005 * sum(spec["official"].values()):
            raise SystemExit(f"{city['name']} {spec['type']}: {sum(unplaced.values()):,} votes are in no area, too many to leave unplaced")
        for name in sorted({n for votes in spec["areas"].values() for n in votes} | set(spec["official"])):
            summed = sum(votes.get(name, 0) for votes in spec["areas"].values()) + unplaced.get(name, 0)
            if summed != spec["official"].get(name, 0):
                raise SystemExit(f"{city['name']} {spec['type']}: {name} adds up to {summed:,} over the areas, the official total is {spec['official'].get(name, 0):,}")
        if spec["winner"] and max(spec["official"], key=spec["official"].get) != spec["winner"]:
            raise SystemExit(f"{city['name']} {spec['type']}: {spec['winner']} is named the winner but did not get the most votes")
    voted = [k for k in areas if any(sum(spec["areas"].get(k, {}).values()) for spec in rounds)]
    order = sorted(voted, key=lambda k: (number_of(k) is None, number_of(k) or 0, str(k)))
    numbers = [number_of(k) for k in order]
    if None in numbers or len(set(numbers)) != len(numbers):           # precinct names that are not small numbers are numbered in order
        numbers = list(range(1, len(order) + 1))
    if len(order) > 999:
        raise SystemExit(f"{city['name']}: {len(order)} areas do not fit three digits")
    fips = city["fips"]
    code = {key: f"{fips}{number:03d}" for key, number in zip(order, numbers)}
    geometries = {code[k]: areas[k]["geometry"] for k in order}
    for key in order:
        if areas[key]["geometry"].is_empty:
            raise SystemExit(f"{city['name']}: {areas[key]['name']} has votes but no land inside the city")
    outlines = city_shapes(geometries)
    population = residents(work, city["geoid"][:2], city["counties"], geometries)

    districts = []
    for key, number in zip(order, numbers):
        area = {"number": number, "fips": code[key], "name": areas[key]["name"], "population": population[code[key]], "geometry": outlines[code[key]]}
        if areas[key].get("registered") is not None and city.get("registration"):
            area["registered_voters"] = areas[key]["registered"]
        districts.append(area)
    data = {
        "fips": fips, "name": city["name"], "abbr": CITY_CODES[fips], "timezone": city["timezone"], "office": "GOVERNOR", "incumbents": city["incumbents"], "parties": city["parties"],
        **({"previous_party": city["previous_party"]} if city.get("previous_party") else {}),
        "providers": city["providers"], "close": city["close"], "close_note": city["close_note"],
        **({"registration": city["registration"]} if city.get("registration") else {}),
        "reporting_basis": city.get("reporting_basis", "certified"),
        "sources": {**city["sources"], "population": "U.S. Census Bureau, 2020 Census blocks"},
        "districts": districts,
        "races": [{"type": s["type"], "date": s["date"], "certified": s["certified"], "advanced": s["advanced"], "winner": s["winner"], "totals": s["official"],
                   "districts": {code[k]: s["areas"][k] for k in order if k in s["areas"]}, **({"unplaced": s["unplaced"]} if s.get("unplaced") else {})} for s in rounds],
    }
    out = OUT_DIR / f"{city['key']}_2026.json"
    OUT_DIR.mkdir(exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    lead = ", ".join(f"{n} {v:,}" for n, v in sorted(rounds[-1]["official"].items(), key=lambda x: -x[1])[:2])
    print(f"wrote {out.name} ({out.stat().st_size:,} bytes): {len(districts)} areas, {sum(population.values()):,} residents; {lead}")
    return out
