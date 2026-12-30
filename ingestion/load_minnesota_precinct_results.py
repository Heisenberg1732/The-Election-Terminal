"""Loads Minnesota's municipal results for 3 November 2026 from the Secretary of State's own precinct results file.

A city's, township's or unorganized territory's figure is the sum of the precincts the map places in it (ingestion/minnesota_precinct_units.json, written by the boundary build), within one county;
a district contest counts only that district's precincts. Nothing is stored unless the precincts add up to the state's own county totals and statewide / district totals for every contest, every
precinct with a vote has a place on the map, and every one of the app's Minnesota races is found in the file. Write-ins the app lists count as such; every share is of all votes cast in the contest.

    python -m ingestion.load_minnesota_precinct_results            # download the files and check them, write nothing
    python -m ingestion.load_minnesota_precinct_results --apply    # store the municipal rows (safe to re-run; run it on the server too)
    python -m ingestion.load_minnesota_precinct_results --primary [--apply]    # the 11 August party primaries, from the same office's files
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import requests
from sqlalchemy.orm import joinedload

from app.geo.minnesota_municipal_boundaries import CROSSWALK
from app.models.election import Office, OfficeType, Race, ResultSnapshot
from ingestion.load_municipal_results import load_rows

STATE = "27"
ELECTION_DATE = date(2026, 11, 3)
SOURCE_NAME = "Minnesota Secretary of State precinct results"
SOURCE_URL = "https://electionresultsfiles.sos.mn.gov/20261103/allracesbyprecinct.txt"
BASE = "https://electionresultsfiles.sos.mn.gov/20261103/"
PRECINCT_FILE = "allracesbyprecinct.txt"
COUNTY_FILE = "allracesbycounty.txt"
TOTAL_FILES = ("ussenate.txt", "governor.txt", "ushouse.txt", "stsenate.txt")          # statewide or districtwide totals
PRIMARY_DATE = date(2026, 8, 11)
PRIMARY_SOURCE_NAME = "Minnesota Secretary of State primary precinct results"
PRIMARY_BASE = "https://electionresultsfiles.sos.mn.gov/20260811/"
PRIMARY_CACHE = Path(__file__).resolve().parents[1] / "data/minnesota_results_primary"
PRIMARY_PARTIES = {"DFL": "DEM", "R": "REP"}
CACHE = Path(__file__).resolve().parents[1] / "data/minnesota_results"
FIXED = {"U.S. Senator": (OfficeType.SENATE, None), "Governor & Lt Governor": (OfficeType.GOVERNOR, None), "Secretary of State": (OfficeType.SECRETARY_OF_STATE, None),
         "Attorney General": (OfficeType.ATTORNEY_GENERAL, None), "State Auditor": (OfficeType.OTHER_STATEWIDE, "Minnesota State Auditor"),
         "CONSTITUTIONAL AMENDMENT 1": (OfficeType.BALLOT_MEASURE, "Amendment 1: Permanent School Fund Management and Distribution")}
JUDGES = ((re.compile(r"^Associate Justice - Supreme Court (\d+)$"), "Minnesota Supreme Court Associate Justice {}"),
          (re.compile(r"^Judge - Court of Appeals (\d+)$"), "Minnesota Court of Appeals Judge {}"))
DISTRICTS = ((re.compile(r"^U\.S\. Representative District (\d+)$"), OfficeType.HOUSE, 2),
             (re.compile(r"^State Senator District (\d+)$"), OfficeType.STATE_LEG_UPPER, 3),
             (re.compile(r"^State Representative District (\d+[AB])$"), OfficeType.STATE_LEG_LOWER, 3))
# Contests the app does not carry.
NOT_CARRIED = re.compile(r"^(Judge - \d+(st|nd|rd|th) District Court \d+|COUNTY QUESTION \d+|Special Election for .+|County .+|Soil and Water .+)$")


def parse(text: str, with_party: bool = False) -> list[tuple[str, str, str, str, str, int, int]]:
    """(county, precinct, office, district, candidate, votes, all votes in the contest there) for each line of a results file.

    A primary's two party contests share an office title, so there the candidate reads "name<TAB>party"."""
    rows = []
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        fields = line.rstrip("\r").split(";")
        if len(fields) != 16 or fields[0] != "MN":
            raise ValueError(f"line {number}: not a Minnesota results line")
        if fields[7].strip() == "ESTIMATED BLANKS":                 # the county file's own estimate for the amendment: not a counted choice, and not in the precinct file
            continue
        candidate = f"{fields[7].strip()}\t{fields[10].strip()}" if with_party else fields[7].strip()
        rows.append((fields[1], fields[2], fields[4].strip(), fields[5], candidate, int(fields[13]), int(fields[15])))
    return rows


def reconcile(precinct_rows, county_rows, total_rows) -> None:
    """The precincts must add up to the state's county totals for every contest, and to its statewide / district totals."""
    by_county: dict[tuple, int] = defaultdict(int)
    overall: dict[tuple, int] = defaultdict(int)
    for county, _precinct, office, district, candidate, votes, _total in precinct_rows:
        by_county[(county, office, district, candidate)] += votes
        overall[(office, district, candidate)] += votes
    published = {(county, office, district, candidate): votes for county, _p, office, district, candidate, votes, _t in county_rows}
    if published != dict(by_county):
        wrong = [k for k in set(published) | set(by_county) if published.get(k) != by_county.get(k)]
        raise ValueError(f"precincts and county totals differ for {len(wrong)} lines, e.g. {sorted(wrong)[:3]}")
    for _county, _precinct, office, district, candidate, votes, _total in total_rows:
        if overall.get((office, district, candidate)) != votes:
            raise ValueError(f"{office} {district}: {candidate} has {votes} in the totals file, {overall.get((office, district, candidate))} in the precincts")


def race_key(office: str) -> tuple[OfficeType, str | None] | None:
    """(office type, district or title) of the app race a contest belongs to, or None for a contest the app does not carry."""
    if office in FIXED:
        return FIXED[office]
    for pattern, title in JUDGES:
        number = pattern.match(office)
        if number:
            return OfficeType.OTHER_STATEWIDE, title.format(number.group(1))
    for pattern, kind, width in DISTRICTS:
        number = pattern.match(office)
        if number:
            return kind, number.group(1).zfill(width)
    if NOT_CARRIED.match(office):
        return None
    raise ValueError(f"unknown contest {office!r}")


def _app_key(office: Office) -> tuple[OfficeType, str | None]:
    if office.type in (OfficeType.HOUSE, OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER):
        return office.type, office.district
    if office.type in (OfficeType.OTHER_STATEWIDE, OfficeType.BALLOT_MEASURE):
        return office.type, office.title
    return office.type, None


def _tokens(name: str) -> list[str]:
    words = name.lower().replace(".", " ").replace(",", " ").replace('"', " ").replace("-", " ").split()
    return [w for w in words if w not in {"jr", "sr", "ii", "iii", "iv"}]


def candidate_for(name: str, race: Race, held: dict[int, int]):
    """The app's candidate for a name in the file, or None. A ticket is matched on its first name; write-ins on the app's write-in line that carries the statewide figure."""
    active = [c for c in race.candidates if not c.withdrawn]
    if name == "WRITE-IN":
        hits = [c for c in active if c.name.lower() in {"write-in", "total write-ins"} and held.get(c.id)]
    else:
        wanted = _tokens(name.split(" and ")[0])
        hits = [c for c in active if wanted and {wanted[0], wanted[-1]} <= set(_tokens(c.name))]
    if len(hits) > 1:
        raise ValueError(f"race {race.id}: {name!r} matches {len(hits)} candidates")
    return hits[0] if hits else None


def _statewide(db, race_id: int) -> dict[int, int]:
    rows = (db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.is_(None))
            .order_by(ResultSnapshot.timestamp, ResultSnapshot.id).all())
    return {row.candidate_id: row.votes for row in rows if row.votes is not None}


def municipal_rows(db, precinct_rows, crosswalk: dict[str, str], on_map: set[str]) -> tuple[list[dict], list[str]]:
    """Rows for load_rows, and notes: app candidates or names without a partner, and totals that differ from the figure the app shows."""
    races = (db.query(Race).options(joinedload(Race.office), joinedload(Race.candidates)).join(Office)
             .filter(Office.state_fips == STATE, Race.election_date == ELECTION_DATE).all())
    by_key: dict[tuple, Race] = {}
    for race in races:
        key = _app_key(race.office)
        if key in by_key:
            raise ValueError(f"two app races are {key}")
        by_key[key] = race

    contests: dict[tuple, dict] = {}
    for county, precinct, office, _district, candidate, votes, total in precinct_rows:
        key = race_key(office)
        if key is None:
            continue
        contest = contests.setdefault(key, {"office": office, "places": defaultdict(lambda: defaultdict(int)), "totals": {}, "names": defaultdict(int)})
        geoid = crosswalk.get(f"{county}-{precinct}")
        if geoid is None:
            raise ValueError(f"precinct {county}-{precinct} is not in the crosswalk (rebuild the boundaries)")
        if geoid not in on_map:
            raise ValueError(f"precinct {county}-{precinct}: its place {geoid} is not on the map (rebuild the boundaries)")
        contest["places"][geoid][candidate] += votes
        contest["totals"][(county, precinct)] = (geoid, total)
        contest["names"][candidate] += votes

    missing = [race.id for key, race in by_key.items() if key not in contests]
    if missing:
        raise ValueError(f"app races with no contest in the file: {missing}")

    out, notes = [], []
    for key, contest in contests.items():
        race = by_key.get(key)
        if race is None:
            notes.append(f"{contest['office']}: no race in the app")
            continue
        held = _statewide(db, race.id)
        matched = {name: candidate_for(name, race, held) for name in contest["names"]}
        ids = {name: c.id for name, c in matched.items() if c is not None}
        if len(set(ids.values())) != len(ids):
            raise ValueError(f"race {race.id}: two names in the file are the same app candidate")
        cast = sum(contest["names"].values())
        absent = [name for name, c in matched.items() if c is None and name != "WRITE-IN" and contest["names"][name] >= 0.01 * cast]
        if absent:
            notes.append(f"race {race.id} ({contest['office']}): LEFT OUT, the app does not have {', '.join(absent)}")
            continue
        for name, candidate_id in ids.items():
            certified = contest["names"][name]
            if held.get(candidate_id) is not None and abs(held[candidate_id] - certified) > 0.02 * max(certified, 1):
                notes.append(f"race {race.id} ({contest['office']}): {name} is {certified:,} in the file, the app shows {held[candidate_id]:,}")
        everyone: dict[str, int] = defaultdict(int)
        for geoid, total in contest["totals"].values():
            everyone[geoid] += total
        for geoid, votes in contest["places"].items():
            for name, candidate_id in ids.items():
                out.append({"race_id": str(race.id), "geoid": geoid, "candidate_id": str(candidate_id), "votes": str(votes.get(name, 0)), "total_votes": str(everyone[geoid]),
                            "pct_reporting": "1", "is_final": "true", "source_name": SOURCE_NAME, "source_url": SOURCE_URL})
    return out, notes


def primary_rows(db, precinct_rows, crosswalk: dict[str, str], on_map: set[str]) -> tuple[list[dict], list[str]]:
    """Rows for load_rows from the party primaries (precinct_rows parsed with_party), and notes."""
    races = (db.query(Race).options(joinedload(Race.office), joinedload(Race.candidates)).join(Office)
             .filter(Office.state_fips == STATE, Race.election_date == PRIMARY_DATE).all())
    contests: dict[tuple, dict] = {}                       # (office key, party) -> places, totals, names
    for county, precinct, office, _district, labelled, votes, total in precinct_rows:
        key = race_key(office)
        if key is None:
            continue
        name, party = labelled.split("\t")
        party = PRIMARY_PARTIES.get(party, party)
        contest = contests.setdefault((key, party), {"office": office, "places": defaultdict(lambda: defaultdict(int)), "totals": {}, "names": defaultdict(int)})
        geoid = crosswalk.get(f"{county}-{precinct}")
        if geoid is None or geoid not in on_map:
            raise ValueError(f"precinct {county}-{precinct} has no place on the map (rebuild the boundaries)")
        contest["places"][geoid][name] += votes
        contest["totals"][(county, precinct)] = (geoid, total)
        contest["names"][name] += votes

    out, notes, used = [], [], {}
    for race in races:
        office_key, held = _app_key(race.office), _statewide(db, race.id)
        choices = [(party, contest) for (key, party), contest in contests.items() if key == office_key and race.party in (None, party)]
        # A race the app files without a party is the party's whose ballot carries its candidates.
        found = [(party, contest, {n: candidate_for(n, _one_of_twins(race, held, n), held) for n in contest["names"]}) for party, contest in choices]
        found = [item for item in found if any(item[2].values())]
        if len(found) != 1:
            notes.append(f"race {race.id}: LEFT OUT, {len(found)} party contests in the file carry its candidates")
            continue
        party, contest, matched = found[0]
        if (office_key, party) in used:
            raise ValueError(f"races {used[(office_key, party)]} and {race.id} are both {office_key} {party}")
        used[(office_key, party)] = race.id
        ids = {name: c.id for name, c in matched.items() if c is not None}
        cast = sum(contest["names"].values())
        absent = [name for name, c in matched.items() if c is None and name != "WRITE-IN" and contest["names"][name] >= 0.01 * cast]
        if absent:
            notes.append(f"race {race.id} ({contest['office']}): LEFT OUT, the app does not have {', '.join(absent)}")
            continue
        for name, candidate_id in ids.items():
            certified = contest["names"][name]
            if held.get(candidate_id) is not None and abs(held[candidate_id] - certified) > 0.02 * max(certified, 1):
                notes.append(f"race {race.id} ({contest['office']}): {name} is {certified:,} in the file, the app shows {held[candidate_id]:,}")
        everyone: dict[str, int] = defaultdict(int)
        for geoid, total in contest["totals"].values():
            everyone[geoid] += total
        for geoid, votes in contest["places"].items():
            if not everyone[geoid]:
                continue
            for name, candidate_id in ids.items():
                out.append({"race_id": str(race.id), "geoid": geoid, "candidate_id": str(candidate_id), "votes": str(votes.get(name, 0)), "total_votes": str(everyone[geoid]),
                            "pct_reporting": "1", "is_final": "true", "source_name": PRIMARY_SOURCE_NAME, "source_url": PRIMARY_BASE + PRECINCT_FILE})
    return out, notes


def _one_of_twins(race: Race, held: dict[int, int], name: str):
    """The race as candidate_for should see it: where one person is entered twice for this name, only the entry holding votes."""
    wanted = _tokens(name.split(" and ")[0])
    twins = [c for c in race.candidates if not c.withdrawn and wanted and {wanted[0], wanted[-1]} <= set(_tokens(c.name))]
    voted = [c for c in twins if held.get(c.id)]
    if len(twins) > 1 and len(voted) == 1:
        return SimpleNamespace(id=race.id, candidates=[c for c in race.candidates if c not in twins or c is voted[0]])
    return race


def download(folder: Path, base: str = BASE) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in (PRECINCT_FILE, COUNTY_FILE, *TOTAL_FILES):
        response = requests.get(base + name, timeout=180, headers={"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"})
        response.raise_for_status()
        if not response.content.startswith(b"MN;"):
            raise ValueError(f"{name}: not a results file")
        temporary = folder / (name + ".tmp")
        temporary.write_bytes(response.content)
        temporary.replace(folder / name)


def read(folder: Path, name: str) -> list:
    return parse((folder / name).read_bytes().decode("latin-1"))


def main(argv: list[str] | None = None) -> int:
    from app.geo.municipal_boundaries import state_path

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", type=Path, help="use files already saved here instead of downloading them")
    parser.add_argument("--apply", action="store_true", help="store the rows (otherwise only check)")
    parser.add_argument("--primary", action="store_true", help="the 11 August party primaries instead of the general election")
    args = parser.parse_args(argv)
    folder = args.folder or (PRIMARY_CACHE if args.primary else CACHE)
    if not args.folder:
        download(folder, PRIMARY_BASE if args.primary else BASE)

    def rows_of(name):
        return parse((folder / name).read_bytes().decode("latin-1"), with_party=args.primary)

    precinct_rows = rows_of(PRECINCT_FILE)
    reconcile(precinct_rows, rows_of(COUNTY_FILE), [row for name in TOTAL_FILES for row in rows_of(name)])
    crosswalk = json.loads(CROSSWALK.read_text(encoding="utf-8"))
    on_map = {f["properties"]["fips"] for f in json.loads(state_path(STATE).read_text(encoding="utf-8"))["features"]}

    from app.db import SessionLocal

    db = SessionLocal()
    try:
        rows, notes = (primary_rows if args.primary else municipal_rows)(db, precinct_rows, crosswalk, on_map)
        result = load_rows(db, rows, dry_run=not args.apply)
    finally:
        db.close()
    print(f"{'stored' if args.apply else 'would store'} {result['loaded']} rows for {result['municipalities']} municipality-races in {len(result['races'])} races")
    for note in notes:
        print("  note:", note)
    for reason in result["rejected"][:20]:
        print("  rejected:", reason)
    return 1 if result["rejected"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
