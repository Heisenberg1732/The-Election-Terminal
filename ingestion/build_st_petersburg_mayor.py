"""Builds ingestion/local_elections/st_petersburg_2026.json: the 2026 St. Petersburg (Florida) mayoral primary (18 August) and runoff (3 November), by precinct.

Official files of the Pinellas County Supervisor of Elections (results server enr.votepinellas.gov, "Official Results") and two map layers, saved into one folder (WORK) under these names:
  primary_detailxml.zip   https://enr.votepinellas.gov/FL/Pinellas/126780/378744/reports/detailxml.zip     (contest names, choices, county totals, registration and ballots per precinct)
  primary_all.json        https://enr.votepinellas.gov/FL/Pinellas/126780/378744/json/ALL.json              (each choice's total in each precinct)
  general_detailxml.zip   https://enr.votepinellas.gov/FL/Pinellas/127357/387120/reports/detailxml.zip
  general_all.json        https://enr.votepinellas.gov/FL/Pinellas/127357/387120/json/ALL.json
  precincts.geojson       Pinellas County GIS "Pinellas_VotingPrecinct" feature layer, as GeoJSON (outSR=4326)
  districts.geojson       City of St. Petersburg "City Council Districts" feature layer, as GeoJSON (outSR=4326): together they are the city's limits
  blocks.json             Pinellas County's 2020 Census blocks (fetched from TIGERweb by the first run): each area's residents, for the 3D map's heights

    python -m ingestion.build_st_petersburg_mayor WORK

The precincts, not the council districts, are the map's areas: some county precincts are split between two districts (the District 6 primary shows 129, 130 and 134 only partly voting in it), so a
district total for the mayor's race could only be estimated. The county hides the split by voting method in small precincts ("N/A"); each choice's total per precinct is published, and nothing is
written unless the precincts add up, candidate by candidate, to the county's totals. A precinct shape is cut to the city limits (only city voters are in this contest). A precinct with no vote in
either round is left out. Registration is recorded only for a precinct whose mayor vote shows it lies in the city (votes are at least WHOLE of its ballots cast).
"""

import gzip
import json
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import shapely
from shapely.geometry import shape

from ingestion.local_place_geometry import city_shapes, residents

OUT = Path(__file__).resolve().parent / "local_elections" / "st_petersburg_2026.json"
FIPS = "92"
CONTESTS = {"primary": "City of St. Petersburg - Mayor", "general": "City of St. Petersburg Mayor"}
WHOLE = 0.85                        # mayor votes over ballots cast; the city-wide median is 0.96 (the rest skipped the contest)
# The office is officially nonpartisan. A party is recorded only where a source states it (Wikipedia, "2026 St. Petersburg mayoral election"); "NP" otherwise.
PARTIES = {"Charlie Crist": "DEM", "Kenneth T. Welch": "DEM", "Jim Large": "REP", "Brandi Gabbard": "DEM"}


def read_json(path: Path) -> dict:
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return json.loads(raw.decode("utf-8-sig"))


def read_round(work: Path, stage: str) -> dict:
    with zipfile.ZipFile(work / f"{stage}_detailxml.zip") as archive:
        root = ET.fromstring(archive.read("detail.xml"))
    contest = next((c for c in root.findall("Contest") if c.get("text") == CONTESTS[stage]), None)
    if contest is None:
        raise SystemExit(f"{stage}: no contest named {CONTESTS[stage]!r}")
    names = [c.get("text") for c in contest.findall("Choice")]
    totals = {name: int(c.get("totalVotes")) for name, c in zip(names, contest.findall("Choice"))}
    precincts = {}
    for area in read_json(work / f"{stage}_all.json")["Contests"]:
        if area["A"].isdigit() and contest.get("key") in area["C"]:
            precincts[area["A"]] = dict(zip(names, area["V"][area["C"].index(contest.get("key"))]))
    for name, total in totals.items():
        summed = sum(votes[name] for votes in precincts.values())
        if summed != total:
            raise SystemExit(f"{stage}: {name} adds up to {summed:,} over the precincts, the county total is {total:,}")
    turnout = {p.get("name"): (int(p.get("totalVoters")), int(p.get("ballotsCast"))) for p in root.find("VoterTurnout/Precincts")}
    return {"totals": totals, "precincts": precincts, "turnout": turnout, "posted": root.findtext("Timestamp")}


def read_shapes(path: Path, key: str) -> dict[str, shapely.Geometry]:
    parts: dict[str, list] = {}
    for feature in read_json(path)["features"]:
        parts.setdefault(str(feature["properties"][key]), []).append(shapely.make_valid(shape(feature["geometry"])))
    return {name: shapely.union_all(found) for name, found in parts.items()}


def main(work: Path) -> None:
    primary, general = read_round(work, "primary"), read_round(work, "general")
    if set(primary["precincts"]) != set(general["precincts"]):
        raise SystemExit("the two rounds do not list the same precincts")
    units = sorted(p for p in general["precincts"] if sum(general["precincts"][p].values()) + sum(primary["precincts"][p].values()) > 0)
    city = shapely.union_all(list(read_shapes(work / "districts.geojson", "DISTRICTID").values()))
    shapes = read_shapes(work / "precincts.geojson", "PRECINCTID")
    clipped = {}
    for precinct in units:
        if precinct not in shapes:
            raise SystemExit(f"precinct {precinct} has votes but no outline")
        inside = shapely.make_valid(shapes[precinct].intersection(city))
        clipped[precinct] = shapely.union_all([p for p in shapely.get_parts(inside) if p.geom_type in ("Polygon", "MultiPolygon")])
        if clipped[precinct].is_empty:
            raise SystemExit(f"precinct {precinct} has votes but no land inside the city limits")
    outlines = city_shapes(clipped)
    population = residents(work, "12", ["103"], clipped)

    districts = []
    for precinct in units:
        registered, ballots = general["turnout"][precinct]
        district = {"number": int(precinct), "fips": f"{FIPS}{int(precinct):03d}", "name": f"Precinct {precinct}", "population": population[precinct], "geometry": outlines[precinct]}
        if ballots and sum(general["precincts"][precinct].values()) / ballots >= WHOLE:
            district["registered_voters"] = registered
        districts.append(district)

    def race(stage: str, kind: str, day: str, certified: str, winner: str | None, advanced: list[str]) -> dict:
        found = primary if stage == "primary" else general
        return {"type": kind, "date": day, "certified": certified, "advanced": advanced, "winner": winner, "totals": found["totals"],
                "districts": {f"{FIPS}{int(p):03d}": found["precincts"][p] for p in units}}

    data = {
        "fips": FIPS, "name": "St. Petersburg", "abbr": "XS", "timezone": "America/New_York", "office": "GOVERNOR", "incumbents": ["Kenneth T. Welch"], "parties": PARTIES,
        "providers": {"citywide": "Pinellas County Supervisor of Elections (official)", "district": "Pinellas County Supervisor of Elections (official, by precinct)"},
        "close": "19:00", "close_note": "Florida's statutory poll-close time.",
        "registration": {"as_of": "2026-11-03", "note": "Registration at the 3 November 2026 election (county precinct report); only precincts that lie in the city."},
        "reporting_basis": "certified",
        "sources": {
            "results": "Pinellas County Supervisor of Elections, official results by precinct",
            "primary": "https://enr.votepinellas.gov/FL/Pinellas/126780/web.345435/",
            "general": "https://enr.votepinellas.gov/FL/Pinellas/127357/web.345435/",
            "boundaries": "Pinellas County GIS voting precincts, cut to the City of St. Petersburg's council districts",
            "population": "U.S. Census Bureau, 2020 Census blocks",
        },
        "districts": districts,
        # "certified" is the day of the county's official report (the file's own time stamp).
        "races": [race("primary", "PRIMARY", "2026-08-18", "2026-08-24", None, ["Charlie Crist", "Kenneth T. Welch"]),
                  race("general", "GENERAL", "2026-11-03", "2026-11-17", "Charlie Crist", [])],
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes): {len(districts)} precincts, {sum('registered_voters' in d for d in districts)} with registration, {sum(population.values()):,} residents")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
