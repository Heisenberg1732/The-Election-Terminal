"""Iowa's 2026 primary and general results on the municipal map: the Secretary of State's precinct counts added up over each city / township area.

  * Every precinct line belongs to exactly one area (ingestion/iowa_municipal_areas.json, see ingestion/build_iowa_municipal_areas.py); nothing is split, apportioned or estimated.
  * A contest is loaded for a county only if, for every choice, the areas' sums (plus the disclosed lines that have no area) equal the county's own total exactly.
  * A contest becomes a race by its office, district and party; each choice must be one candidate of that race (write-ins go to the race's write-in row when it has one). A choice the app has no
    candidate for stays in the area's total, and an area where such a choice leads is left out rather than shown with the wrong winner.
  * Only contests whose race the app has are loaded; the rest are listed in the report.

    python -m ingestion.iowa_municipal                     # check everything, write nothing
    python -m ingestion.iowa_municipal --apply             # load municipal_snapshots (safe to re-run; run it on the server too)
    python -m ingestion.iowa_municipal --refresh --apply   # fetch the Secretary of State's files again first
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from datetime import date

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.geo.iowa_municipal_boundaries import AREAS
from app.models.election import Office, OfficeType, Race, ResultSnapshot
from ingestion import iowa_clarity
from ingestion import load_municipal_results as loader
from ingestion.clarity_municipal import is_write_in, norm, surname

ROOT = iowa_clarity.ROOT
REPORT = ROOT / "data" / "iowa_municipal_report.json"
SOURCE = "Iowa Secretary of State precinct results"
MAX_UNPLACED = 0.005
STATEWIDE = {"United States Senator": OfficeType.SENATE, "Governor and Lt. Governor": OfficeType.GOVERNOR, "Governor": OfficeType.GOVERNOR, "Secretary of State": OfficeType.SECRETARY_OF_STATE,
             "Attorney General": OfficeType.ATTORNEY_GENERAL}
DISTRICTED = {"United States Representative": (OfficeType.HOUSE, 2), "State Senator": (OfficeType.STATE_LEG_UPPER, 3), "State Representative": (OfficeType.STATE_LEG_LOWER, 3)}
TITLED = {"Auditor of State": "Iowa State Auditor", "Treasurer of State": "Iowa State Treasurer", "Secretary of Agriculture": "Iowa Secretary of Agriculture"}


def parse_title(title: str) -> tuple[OfficeType, str | None, str | None] | None:
    """(office type, district or office title, primary party) of a Secretary of State contest title, or None for an office the app does not carry."""
    party = None
    suffix = re.search(r"\s+-\s+(Rep|Dem)\.$", title)
    if suffix:
        party, title = suffix.group(1).upper(), title[:suffix.start()]
    if title in STATEWIDE:
        return STATEWIDE[title], None, party
    district = re.fullmatch(r"(United States Representative|State Senator|State Representative) District (\d+)", title)
    if district:
        office, width = DISTRICTED[district.group(1)]
        return office, district.group(2).zfill(width), party
    if title in TITLED:
        return OfficeType.OTHER_STATEWIDE, TITLED[title], party
    judge = re.fullmatch(r"Court of Appeals Judge - (.+)", title)
    if judge:
        return OfficeType.OTHER_STATEWIDE, f"Iowa Court of Appeals - {judge.group(1)} Retention", party
    amendment = re.fullmatch(r"Constitutional (Amendment \d+)", title)
    if amendment:
        return OfficeType.BALLOT_MEASURE, amendment.group(1), party
    return None


def race_for(races: list[Race], title: str, kind: str) -> Race | None:
    parsed = parse_title(title)
    if parsed is None:
        return None
    office, detail, party = parsed
    if (party is not None) != (kind == "PRIMARY"):
        return None
    found = []
    for race in races:
        if race.office.type != office or race.election_type.value != kind:
            continue
        if office == OfficeType.OTHER_STATEWIDE:
            if race.office.title != detail:
                continue
        elif detail is not None and race.office.district != detail:
            continue
        if party and (race.party or "").upper()[:3] != party:
            continue
        found.append(race)
    if len(found) > 1:
        raise ValueError(f"{title!r}: {len(found)} races fit")
    return found[0] if found else None


def candidates_for(race: Race, choices: list[str], rank) -> dict[int, object]:
    """choice index -> candidate. Among duplicate rows for one person, `rank` picks the one the county results use."""
    active = [c for c in race.candidates if not c.withdrawn or race.election_type.value == "PRIMARY"]
    mapping: dict[int, object] = {}
    for index, choice in enumerate(choices):
        if race.office.type == OfficeType.GOVERNOR:
            choice = re.split(r"\s+and\s+", choice)[0]                                       # "Governor and Lt. Governor" tickets are named for the candidate for governor
        if is_write_in(choice):
            hits = [c for c in active if is_write_in(c.name)]
        elif norm(choice) in {"yes", "no"}:
            hits = [c for c in active if norm(c.name) == norm(choice)]
        else:
            hits = [c for c in active if not is_write_in(c.name) and surname(c.name) == surname(choice)]
            if len({norm(c.name).split()[0] for c in hits}) > 1:                       # two people of one surname: the first name decides
                hits = [c for c in hits if norm(c.name).split()[0] == norm(choice).split()[0]]
        if hits:
            mapping[index] = max(hits, key=rank)
    if len({c.id for c in mapping.values()}) != len(mapping):
        raise ValueError(f"race {race.id}: two choices match one candidate ({choices})")
    return mapping


def contest_rows(contest: dict, areas: dict[str, str], unplaced: set[str]) -> tuple[dict[str, list[int]], list[int]]:
    """(area id -> votes per choice, votes per choice on the lines that have no area). Raises unless they add up to the county's totals."""
    sums: dict[str, list[int]] = collections.defaultdict(lambda: [0] * len(contest["totals"]))
    outside = [0] * len(contest["totals"])
    for label, votes in contest["precincts"]:
        if label in unplaced:
            target = outside
        elif label in areas:
            target = sums[areas[label]]
        else:
            raise ValueError(f"precinct line {label!r} belongs to no area; run python -m ingestion.build_iowa_municipal_areas")
        for index, value in enumerate(votes):
            target[index] += value
    total = [sum(s[i] for s in sums.values()) + outside[i] for i in range(len(outside))]
    if total != list(contest["totals"]):
        raise ValueError(f"precinct sums {total} do not equal the county totals {contest['totals']}")
    if sum(outside) > MAX_UNPLACED * max(1, sum(contest["totals"])):
        raise ValueError(f"{sum(outside)} votes have no area")
    return dict(sums), outside


def counted_share(contest: dict, kind: str) -> float:
    """How much of a county contest is counted. The files' "precincts reporting" figure stays short in some counties after the count is complete (Dickinson reads 0 of 12 with every precinct counted), so
    it is used only for a November contest that still has a precinct line without votes; the June primary was canvassed that month."""
    if kind == "PRIMARY" or not contest["of"] or all(sum(votes) for _, votes in contest["precincts"]):
        return 1.0
    return min(1.0, contest["reported"] / contest["of"])


def county_rows(races: list[Race], kind: str, county: str, data: dict, areas: dict, rank, report: dict) -> list[dict]:
    labels = areas["labels"][kind][county]
    unplaced = set(areas["unplaced"].get(kind, {}).get(county, []))
    rows: list[dict] = []
    for contest in iowa_clarity.contests(data):
        if parse_title(contest["title"]) is None:
            continue
        race = race_for(races, contest["title"], kind)
        if race is None:
            report["no_race"][contest["title"]] += 1
            continue
        mapping = candidates_for(race, contest["choices"], rank)
        if not mapping:
            report["rejected"].append(f"{county} {contest['title']}: no choice is a candidate of race {race.id}")
            continue
        try:
            sums, outside = contest_rows(contest, labels, unplaced)
        except ValueError as error:
            report["rejected"].append(f"{county} {contest['title']}: {error}")
            continue
        unmatched = [contest["choices"][i] for i in range(len(contest["choices"])) if i not in mapping and not is_write_in(contest["choices"][i])]
        if unmatched:
            report["unmatched_choices"][f"race {race.id} {contest['title']}"] = unmatched
        for index, candidate in mapping.items():
            report["county_totals"][(race.id, county, candidate.id)] = contest["totals"][index]
        pct = counted_share(contest, kind)
        name = f"{SOURCE}, {county.replace('_', ' ')} County"
        if sum(outside):
            name += f" (without {sum(outside)} votes on lines with no precinct area)"
        for area, votes in sums.items():
            if not any(votes[i] for i in mapping):
                continue
            named = max(votes[i] for i in mapping)
            if any(votes[i] > named for i in range(len(votes)) if i not in mapping and not is_write_in(contest["choices"][i])):
                report["left_out"].append(f"{county} {contest['title']} {area}")
                continue
            for index, candidate in mapping.items():
                rows.append({"race_id": race.id, "geoid": area, "candidate_id": candidate.id, "votes": votes[index], "total_votes": sum(votes), "pct_reporting": f"{pct:.4f}",
                             "is_final": "false", "source_name": name, "source_url": data["url"]})
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the rows (otherwise only check)")
    parser.add_argument("--refresh", action="store_true", help="fetch the Secretary of State's files again")
    args = parser.parse_args(argv)
    from app.db import SessionLocal, init_db

    init_db()
    areas = json.loads(AREAS.read_text(encoding="utf-8"))
    db = SessionLocal()
    try:
        races = (db.query(Race).options(joinedload(Race.candidates), joinedload(Race.office)).join(Office)
                 .filter(Office.state_fips == "19", Race.election_date >= date(2026, 1, 1), Race.election_date < date(2027, 1, 1)).all())
        counted = dict(db.query(ResultSnapshot.candidate_id, func.count(ResultSnapshot.id)).filter(ResultSnapshot.race_id.in_([r.id for r in races])).group_by(ResultSnapshot.candidate_id).all())

        def rank(candidate):
            return (counted.get(candidate.id, 0), -candidate.id)

        full: dict = {}
        for kind in ("PRIMARY", "GENERAL"):
            report = {"no_race": collections.Counter(), "rejected": [], "unmatched_choices": {}, "left_out": [], "county_totals": {}}
            rows: list[dict] = []
            for county, data in iowa_clarity.load(kind, refresh=args.refresh).items():
                rows += county_rows(races, kind, county, data, areas, rank, report)
            result = loader.load_rows(db, rows, dry_run=not args.apply)
            report.pop("county_totals")
            report.update(rows=result["loaded"], area_races=result["municipalities"], races=result["races"], importer_rejected=result["rejected"][:40])
            full[kind] = report
            print(f"{kind}: {'loaded' if args.apply else 'would load'} {result['loaded']} rows, {result['municipalities']} area results in {len(result['races'])} races; "
                  f"{len(report['rejected'])} county contests rejected, {len(report['left_out'])} areas left out, importer rejected {len(result['rejected'])}")
            for line in (report["rejected"] + result["rejected"])[:15]:
                print("   ", line)
            for key, names in list(report["unmatched_choices"].items())[:20]:
                print("    no candidate for", names, "in", key)
        REPORT.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    finally:
        db.close()
    return 1 if any(full[k]["rejected"] or full[k]["importer_rejected"] for k in full) else 0


if __name__ == "__main__":
    raise SystemExit(main())
