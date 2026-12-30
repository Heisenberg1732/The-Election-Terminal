"""Nebraska cities and townships from the Secretary of State's 2026 general precinct exports (https://electionresults.nebraska.gov, "Precinct Level").

Every figure is a sum of whole precincts: a city or township is loaded only when ingestion/nebraska_municipal.py places all of its precincts
(ingestion/nebraska_municipal_geography.json) and the contest's candidates all match the race's candidates. A contest is used only when its precincts add
up to the county results already held, candidate by candidate. A U.S. House figure is the sum of the city's precincts inside that district (no precinct
is in two). Nothing is shared out between areas; whatever cannot be proved has no data on the map. The site holds no primary precinct exports.

    python -m ingestion.nebraska_precinct_results [--apply]

Dry run by default (report: output/audits/nebraska_precinct_results_*.json). The exports are read from data/cache/nebraska_precinct/
(`python -m ingestion.nebraska_sources` fetches them). Loads change the database: run it again on the server.
"""
from __future__ import annotations

import argparse
import collections
import json
from datetime import date, datetime, timezone

from app.models.election import OfficeType, ResultSnapshot
from ingestion import nebraska_sources as ns
from ingestion.municipal_expansion import AUDIT, RaceMatcher, load_verified, person
from ingestion.nebraska_municipal import GEOGRAPHY

SOURCE = "Nebraska Secretary of State 2026 general election precinct-level results"
ELECTION = date(2026, 11, 3)
# export id -> (office, district, words the office title must carry)
CONTESTS = {
    "13224": (OfficeType.SENATE, None, None),
    "13508": (OfficeType.GOVERNOR, None, None),
    "13222": (OfficeType.SECRETARY_OF_STATE, None, None),
    "13223": (OfficeType.OTHER_STATEWIDE, None, "treasurer"),
    "13217": (OfficeType.ATTORNEY_GENERAL, None, None),
    "13218": (OfficeType.OTHER_STATEWIDE, None, "auditor"),
    "13165": (OfficeType.HOUSE, "01", None),
    "13166": (OfficeType.HOUSE, "02", None),
    "13167": (OfficeType.HOUSE, "03", None),
    "2624": (OfficeType.BALLOT_MEASURE, "Amendment No. 1", None),
    "2626": (OfficeType.BALLOT_MEASURE, "Measure 440", None),
    "2627": (OfficeType.BALLOT_MEASURE, "Measure 441", None),
    "2628": (OfficeType.BALLOT_MEASURE, "Measure 442", None),
}


def county_totals(db, race) -> collections.Counter:
    """candidate id -> the latest county figures of the race, added up."""
    latest = {}
    query = db.query(ResultSnapshot.county_fips, ResultSnapshot.candidate_id, ResultSnapshot.votes).filter(
        ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.isnot(None)).order_by(ResultSnapshot.timestamp, ResultSnapshot.id)
    for county, candidate, votes in query:
        latest[(county, candidate)] = votes
    totals = collections.Counter()
    for (_county, candidate), votes in latest.items():
        totals[candidate] += votes
    return totals


def counted_record(race, candidate, totals):
    """A person listed twice in one race ("Becky Stille", "Becky Kelly Stille"): the record the county results are on."""
    if totals[candidate.id]:
        return candidate
    key = person(candidate.name)
    twins = [c for c in race.candidates if not c.withdrawn and totals[c.id] and person(c.name)[0] == key[0] and person(c.name)[-1] == key[-1]]
    return twins[0] if len(twins) == 1 else candidate


def rows_for(db, units: dict[str, list[tuple[str, str]]], report: dict) -> list[dict]:
    matcher = RaceMatcher(db, "31", ELECTION)
    published = ns.contests()
    out: list[dict] = []
    for export, (office, district, title) in CONTESTS.items():
        names, precincts = ns.read_contest(export)
        entry = {"export": export, "title": published[export]["title"], "choices": names}
        saved = matcher.races
        matcher.races = [r for r in saved if title is None or title in (r.office.title or "").lower()]
        race, mapping = matcher.match(office, district, "GENERAL", None, {n: n for n in names}, ticket=office == OfficeType.GOVERNOR)
        matcher.races = saved
        if race is None:
            report["unmatched"].append(dict(entry, status="no single race with exactly these candidates"))
            continue
        totals = county_totals(db, race)
        mapping = {name: counted_record(race, candidate, totals) for name, candidate in mapping.items()}
        sums = {name: sum(v[i] for v in precincts.values()) for i, name in enumerate(names)}
        differs = {name: (sums[name], totals[mapping[name].id]) for name in names if sums[name] != totals[mapping[name].id]}
        if differs:
            report["unmatched"].append(dict(entry, status="precinct sums differ from the county results", differences=differs))
            continue
        loaded = 0
        for geoid, members in sorted(units.items()):
            if office == OfficeType.HOUSE:                       # an export lists whole counties: a precinct outside the district is a row of zeros
                members = [m for m in members if sum(precincts.get(m, []))]
            if not members or not all(m in precincts for m in members):
                continue
            votes = {name: sum(precincts[m][i] for m in members) for i, name in enumerate(names)}
            total = sum(votes.values())
            if not total:
                continue
            for name, candidate in mapping.items():
                out.append({"race_id": race.id, "candidate_id": candidate.id, "geoid": geoid, "votes": votes[name], "total_votes": total,
                            "pct_reporting": 1, "is_final": "true", "source_name": SOURCE, "source_url": published[export]["url"]})
            loaded += 1
        report["contests"].append(dict(entry, race_id=race.id, areas_loaded=loaded, candidate_ids={n: c.id for n, c in mapping.items()}))
    return out


def placed_units() -> dict[str, list[tuple[str, str]]]:
    units: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for key, geoid in json.loads(GEOGRAPHY.read_bytes())["precinct_units"].items():
        units[geoid].append(tuple(key.split("|", 1)))
    return units


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    from app.db import SessionLocal
    report = {"dataset": "nebraska-precinct", "contests": [], "unmatched": [], "generated_at": datetime.now(timezone.utc).isoformat()}
    with SessionLocal() as db:
        rows = rows_for(db, placed_units(), report)
        report = load_verified(db, rows, report, args.apply)
    AUDIT.mkdir(parents=True, exist_ok=True)
    path = AUDIT / f"nebraska_precinct_{'applied' if args.apply else 'dry_run'}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("contests matched:", len(report["contests"]), "| unmatched:", len(report["unmatched"]), "|", report["loader"]["loaded"], "records,", len(report["loader"]["races"]), "races")
    print("areas per contest:", [(e["export"], e["areas_loaded"]) for e in report["contests"]])
    for e in report["unmatched"]:
        print("  unmatched:", e["title"], e["status"], e.get("differences"))
    print("Report:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
