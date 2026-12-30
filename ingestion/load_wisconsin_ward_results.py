"""Loads Wisconsin's municipal results for 3 November 2026, and the 11 August partisan primary, from the Elections Commission's certified "Ward by Ward Report" spreadsheets.

The Commission's site refuses automated downloads, so both files (the offices and the statewide referendum questions) are saved by hand in a browser from
https://elections.wi.gov/election-result/november-3-2026-general-election-results and passed in. Each sheet is one contest, one row per group of wards, naming the county and the
town, village or city. A municipality's figure is the sum of its own ward groups within that county (a House or legislative contest therefore counts only the wards in that
district). Nothing is stored unless, on every sheet, the wards add up to each county total and the counties to the office total, every ward group names exactly one municipality on
the map, and every contest matches exactly one race in the app. Write-ins and scattering the app does not list are part of each municipality's total. A race in which someone with 1% or more of
the vote is missing from the app is left out and reported; an app candidate the report does not have is ignored and reported.

    python -m ingestion.load_wisconsin_ward_results FILE FILE            # check the files, write nothing
    python -m ingestion.load_wisconsin_ward_results FILE FILE --apply    # store the municipal rows (safe to re-run; run it on the server too)
    python -m ingestion.load_wisconsin_ward_results FILE --primary       # the 11 August "Partisan Primary ... All State Contests" workbook

A primary sheet is one party's contest ("GOVERNOR - Republican"). Sheets for a party or office the app holds no primary for are counted and left out.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from datetime import date

import openpyxl
from sqlalchemy.orm import joinedload

from app.geo.municipal_boundaries import state_path
from app.models.election import Office, OfficeType, Race, ResultSnapshot
from ingestion.load_municipal_results import load_rows

STATE = "55"
ELECTION_DATE = date(2026, 11, 3)
PRIMARY_DATE = date(2026, 8, 11)
PRIMARY_SOURCE_NAME = "Wisconsin Elections Commission ward-by-ward report (August 11 primary)"
PRIMARY_SOURCE_URL = "https://elections.wi.gov/elections/election-results"
PRIMARY_TITLE = re.compile(r"^(?P<office>.+?) - (?P<party>Republican|Democratic|Libertarian|Constitution|Wisconsin Green)$")
PARTIES = {"Republican": "REP", "Democratic": "DEM"}
SOURCE_NAME = "Wisconsin Elections Commission ward-by-ward report"
SOURCE_URL = "https://elections.wi.gov/election-result/november-3-2026-general-election-results"
WARDS = re.compile(r"(?i)^(town|village|city) of (.+?)\s+wards?\s+[0-9A-Z ,&\-]+$")
# The report's short name -> the Census name.
SPELLINGS = {"fontana": "fontanaongenevalake"}
# A candidate as the app spells them -> as the certified report does (each is the same district, and the same votes).
CANDIDATE_SPELLINGS = {"Samuel Guerreo": "Sam Guerrero", "Dan J. Bukiewicz": "Daniel J. Bukiewicz", "Chris Able": "Christopher Able", "Robin Kreibich": "Rob Kreibich",
                       "John Donahue": "John Donohue"}
OFFICES = {"ATTORNEY GENERAL": OfficeType.ATTORNEY_GENERAL, "SECRETARY OF STATE": OfficeType.SECRETARY_OF_STATE,
           "GOVERNOR": OfficeType.GOVERNOR, "LIEUTENANT GOVERNOR": OfficeType.LIEUTENANT_GOVERNOR}        # the last two have sheets of their own only in a primary
DISTRICTS = (
    (re.compile(r"^REPRESENTATIVE IN CONGRESS DISTRICT (\d+)$"), OfficeType.HOUSE, 2),
    (re.compile(r"^STATE SENATOR DISTRICT (\d+)$"), OfficeType.STATE_LEG_UPPER, 3),
    (re.compile(r"^REPRESENTATIVE TO THE ASSEMBLY DISTRICT (\d+)$"), OfficeType.STATE_LEG_LOWER, 3),
)


def _key(name: str) -> str:
    name = re.sub(r"\bsaint\b|\bst\b\.?", "st", name.lower())
    name = re.sub(r"\bmt\b\.?", "mount", name)
    key = re.sub("[^a-z0-9]", "", name)
    return SPELLINGS.get(key, key)


def municipalities() -> dict[tuple[str, str, str], str]:
    """(county, town|village|city, name) -> GEOID, from the boundaries the map draws. The kind matters: a town and a village often share a name in one county."""
    found: dict[tuple[str, str, str], str] = {}
    for feature in json.loads(state_path(STATE).read_text(encoding="utf-8"))["features"]:
        props = feature["properties"]
        name, kind = props["name"].split(" (")[0], props["kind"]
        if name.lower().endswith(" " + kind):
            name = name[: -len(kind) - 1]
        key = (_key(props["county_name"]), kind, _key(name))
        if key in found:
            raise ValueError(f"two municipalities on the map are {key}")
        found[key] = props["fips"]
    return found


def contests(path: str) -> list[dict]:
    """Every contest in one workbook: {title, names: [column heading], rows: [(county, ward label, [total votes cast, votes per column])]}."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    listed = sum(1 for row in workbook["Document map"].iter_rows(values_only=True) if len(row) > 1 and row[1])
    found = []
    for sheet in workbook.sheetnames[1:]:
        table = list(workbook[sheet].iter_rows(values_only=True))
        head = next((i for i, row in enumerate(table) if len(row) > 2 and row[2] == "Total Votes Cast"), None)
        if head is None:
            continue
        title = [str(row[0]).strip() for row in table[:head] if row and row[0] and str(row[0]).strip()][-1]
        columns = [j for j in range(3, len(table[head + 1])) if table[head + 1][j] not in (None, "")]
        names = [str(table[head + 1][j]).strip() for j in columns]
        rows, county, county_totals, office_total = [], None, {}, None
        for row in table[head + 2:]:
            first = str(row[0]).strip() if row and row[0] else ""
            label = str(row[1]).strip() if len(row) > 1 and row[1] else ""
            if not first and not label:
                continue
            values = [row[2]] + [row[j] for j in columns]
            if not all(isinstance(v, int) and v >= 0 for v in values):
                raise ValueError(f"{title}: unreadable row {first!r} {label!r}")
            if first == "Office Totals:":
                office_total = values
                continue
            county = first or county
            if label == "County Totals:":
                county_totals[county] = values
            else:
                rows.append((county, label, values))
        summed: dict[str, list[int]] = {}
        for county, _label, values in rows:
            summed[county] = [a + b for a, b in zip(summed.get(county, [0] * len(values)), values)]
        if summed != county_totals or office_total != [sum(column) for column in zip(*county_totals.values())]:
            raise ValueError(f"{title}: the wards, county totals and office total do not agree")
        found.append({"title": title, "names": names, "rows": rows, "total": office_total})
    if len(found) != listed:
        raise ValueError(f"{path}: the contents page lists {listed} contests, {len(found)} were read")
    return found


def _tokens(name: str) -> list[str]:
    words = re.sub(r"\(write-in\)", " ", name, flags=re.I).lower().replace(".", " ").replace(",", " ").replace("-", " ").split()
    return [w for w in words if w not in {"jr", "sr", "ii", "iii", "iv"}]


def column_for(candidate: str, names: list[str]) -> int | None:
    """The one column whose heading holds the candidate's first and last name, or None when the report has no such person."""
    wanted = _tokens(CANDIDATE_SPELLINGS.get(candidate, candidate))
    hits = [i for i, name in enumerate(names) if wanted and {wanted[0], wanted[-1]} <= set(_tokens(name))]
    if len(hits) > 1:
        raise ValueError(f"{candidate!r} matches {len(hits)} of the columns {names}")
    return hits[0] if hits else None


def _statewide(db, race_id: int) -> dict[int, int]:
    """candidate id -> the newest statewide (or districtwide) votes the app holds."""
    rows = (db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race_id, ResultSnapshot.county_fips.is_(None))
            .order_by(ResultSnapshot.timestamp, ResultSnapshot.id).all())
    return {row.candidate_id: row.votes for row in rows if row.votes is not None}


def races_for(db, contest: dict, races: list[Race]) -> list[tuple[Race, list[str]]]:
    """The app's race or races for a sheet, each with the column headings as that race should read them."""
    title, names = contest["title"], contest["names"]
    if title == "GOVERNOR / LIEUTENANT GOVERNOR":                  # one ticket, two races: the first line of a heading is the governor, the second the running mate
        wanted = [(OfficeType.GOVERNOR, [n.split("\n")[0] for n in names]), (OfficeType.LIEUTENANT_GOVERNOR, [n.split("\n")[-1] for n in names])]
        found = [([r for r in races if r.office.type == kind], headings) for kind, headings in wanted]
    elif title in OFFICES:
        found = [([r for r in races if r.office.type == OFFICES[title]], names)]
    elif title == "STATE TREASURER":
        found = [([r for r in races if r.office.type == OfficeType.OTHER_STATEWIDE and r.office.title == "Wisconsin State Treasurer"], names)]
    elif "Referendum - QUESTION" in title:
        # Matched by its vote totals, not its number: the app's statewide figures must be within 0.5% of the certified ones.
        columns = {name.upper(): i + 1 for i, name in enumerate(names)}
        matches = []
        for race in (r for r in races if r.office.type == OfficeType.BALLOT_MEASURE):
            held = _statewide(db, race.id)
            sides = {c.name.upper(): held.get(c.id) for c in race.candidates}
            if set(sides) == set(columns) and all(sides[s] is not None and abs(sides[s] - contest["total"][columns[s]]) <= 0.005 * contest["total"][columns[s]] for s in sides):
                matches.append(race)
        found = [(matches, [n.title() for n in names])]
    else:
        for pattern, kind, width in DISTRICTS:
            number = pattern.match(title)
            if number:
                district = number.group(1).zfill(width)
                found = [([r for r in races if r.office.type == kind and r.office.district == district], names)]
                break
        else:
            raise ValueError(f"unknown contest {title!r}")
    for matches, _headings in found:
        if len(matches) != 1:
            raise ValueError(f"{title}: {len(matches)} races in the app")
    return [(matches[0], headings) for matches, headings in found]


def primary_races(db, contest: dict, races: list[Race]) -> list[tuple[Race, list[str]]]:
    """The one race a party's primary sheet belongs to, or nothing when the app holds no primary for that party and office."""
    title = PRIMARY_TITLE.match(contest["title"])
    if not title:
        raise ValueError(f"unknown primary contest {contest['title']!r}")
    party = PARTIES.get(title.group("party"))
    of_party = [r for r in races if r.party == party] if party else []
    if not of_party:
        return []
    try:
        return races_for(db, {**contest, "title": title.group("office")}, of_party)
    except ValueError as error:
        if str(error).endswith(": 0 races in the app"):
            return []
        raise


def municipal_rows(db, parsed: list[dict], primary: bool = False) -> tuple[list[dict], list[str]]:
    """Rows for load_rows, and notes: races left out, app candidates the report does not have, and certified totals more than 2% from the figure the app already shows."""
    lookup = municipalities()
    races = (db.query(Race).options(joinedload(Race.office), joinedload(Race.candidates)).join(Office)
             .filter(Office.state_fips == STATE, Race.election_date == (PRIMARY_DATE if primary else ELECTION_DATE)).all())
    out, notes, used, unheld = [], [], set(), 0
    for contest in parsed:
        places: dict[str, list[int]] = {}
        for county, label, values in contest["rows"]:
            wards = WARDS.match(label)
            geoid = lookup.get((_key(county), wards.group(1).lower(), _key(wards.group(2)))) if wards else None
            if geoid is None:
                raise ValueError(f"{contest['title']}: no municipality on the map for {label!r} in {county} County")
            places[geoid] = [a + b for a, b in zip(places.get(geoid, [0] * len(values)), values)]
        matched_races = primary_races(db, contest, races) if primary else races_for(db, contest, races)
        unheld += not matched_races
        for race, headings in matched_races:
            if race.id in used:
                raise ValueError(f"race {race.id} matches two sheets")
            used.add(race.id)
            held = _statewide(db, race.id)
            matched = {c: column_for(c.name, headings) for c in race.candidates if not c.withdrawn}
            for index in set(matched.values()) - {None}:           # the same person entered twice: the entry holding the votes is the one the map shows
                twins = [c for c, i in matched.items() if i == index]
                voted = [c for c in twins if held.get(c.id)]
                if len(twins) > 1 and len(voted) == 1:
                    for c in twins:
                        if c is not voted[0]:
                            del matched[c]
                            notes.append(f"race {race.id} ({contest['title']}): {c.name!r} is a second, empty entry for {voted[0].name!r}")
            columns = {c.id: i + 1 for c, i in matched.items() if i is not None}
            if len(set(columns.values())) != len(columns):
                raise ValueError(f"race {race.id}: two of the app's candidates are the same person in the report")
            missing = [h.strip() for i, h in enumerate(headings) if i + 1 not in columns.values() and h.upper() != "SCATTERING" and contest["total"][i + 1] >= 0.01 * contest["total"][0]]
            if missing:
                notes.append(f"race {race.id} ({contest['title']}): LEFT OUT, the app does not have {', '.join(missing)}")
                continue
            extra = [c.name for c, i in matched.items() if i is None]
            if extra:
                notes.append(f"race {race.id} ({contest['title']}): not in the report, ignored: {', '.join(extra)}")
            for candidate in race.candidates:
                if candidate.id in columns and held.get(candidate.id):
                    certified = contest["total"][columns[candidate.id]]
                    if abs(held[candidate.id] - certified) > 0.02 * max(certified, 1):
                        notes.append(f"race {race.id} ({contest['title']}): {candidate.name} certified {certified:,}, the app shows {held[candidate.id]:,}")
            for geoid, values in places.items():
                for candidate_id, column in columns.items():
                    out.append({"race_id": str(race.id), "geoid": geoid, "candidate_id": str(candidate_id), "votes": str(values[column]), "total_votes": str(values[0]),
                                "pct_reporting": "1", "is_final": "true", "source_name": PRIMARY_SOURCE_NAME if primary else SOURCE_NAME,
                                "source_url": PRIMARY_SOURCE_URL if primary else SOURCE_URL})
    if unheld:
        notes.append(f"{unheld} sheets are for a party or office the app holds no race for")
    if primary:
        missing = [r.id for r in races if r.id not in used]
        if missing:
            notes.append(f"app races with no sheet: {missing}")
    return out, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", help="the downloaded Ward by Ward Report spreadsheets")
    parser.add_argument("--apply", action="store_true", help="store the rows (otherwise only check)")
    parser.add_argument("--primary", action="store_true", help="the files are the 11 August partisan primary report")
    args = parser.parse_args(argv)
    parsed = [contest for path in args.files for contest in contests(path)]
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        rows, notes = municipal_rows(db, parsed, args.primary)
        result = load_rows(db, rows, dry_run=not args.apply)
    finally:
        db.close()
    print(f"{len(parsed)} contests: {'stored' if args.apply else 'would store'} {result['loaded']} rows for {len(result['races'])} races")
    for note in notes:
        print("  note:", note)
    for reason in result["rejected"][:20]:
        print("  rejected:", reason)
    return 1 if result["rejected"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
