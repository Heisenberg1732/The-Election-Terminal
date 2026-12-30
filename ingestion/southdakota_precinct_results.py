"""South Dakota cities and townships from the Secretary of State's 2026 general precinct exports (https://electionresults.sd.gov, "Precinct Level").

Every figure is a sum of whole precincts: a city or township is loaded only when ingestion/southdakota_municipal.py places all of its precincts
(ingestion/southdakota_municipal_geography.json) and the contest's candidates all match the race's candidates. The exports call themselves unofficial, so
each contest is compared county by county with the county results already held, candidate by candidate: a city or township in a county that differs is
left out of that contest. Nothing is shared out between areas; whatever cannot be proved has no data on the map.

    python -m ingestion.southdakota_precinct_results [--apply]

Dry run by default (report: output/audits/southdakota_precinct_results_*.json). The exports are read from data/cache/southdakota_precinct/
(`python -m ingestion.southdakota_sources` fetches them). Loads change the database: run it again on the server.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from datetime import date, datetime, timezone

from app.models.election import County, OfficeType, ResultSnapshot
from ingestion import southdakota_sources as ss
from ingestion.municipal_expansion import AUDIT, RaceMatcher, load_verified
from ingestion.nebraska_precinct_results import counted_record
from ingestion.southdakota_municipal import GEOGRAPHY

SOURCE = "South Dakota Secretary of State 2026 general election precinct-level results (unofficial)"
ELECTION = date(2026, 11, 3)
# export id -> (office, district, words the office title must carry)
CONTESTS = {
    "14412": (OfficeType.SENATE, None, None),
    "14869": (OfficeType.HOUSE, None, None),
    "14896": (OfficeType.GOVERNOR, None, None),
    "14441": (OfficeType.SECRETARY_OF_STATE, None, None),
    "14882": (OfficeType.ATTORNEY_GENERAL, None, None),
    "14462": (OfficeType.OTHER_STATEWIDE, None, "auditor"),
    "14463": (OfficeType.OTHER_STATEWIDE, None, "treasurer"),
    "14464": (OfficeType.OTHER_STATEWIDE, None, "school and public lands"),
    "14465": (OfficeType.OTHER_STATEWIDE, None, "public utilities"),
    "226": (OfficeType.BALLOT_MEASURE, "Amendment I", None),
    "227": (OfficeType.BALLOT_MEASURE, "Amendment J", None),
    "228": (OfficeType.BALLOT_MEASURE, "Amendment K", None),
    "229": (OfficeType.BALLOT_MEASURE, "Amendment L", None),
}


def known_as(name: str) -> str:
    """The state writes 'Nicole "Nikki" Gronli'; the race lists the name the candidate goes by."""
    return re.sub(r'^\S+ "([^"]+)"', r"\1", name)


def county_figures(db, race) -> dict[tuple[str, int], int]:
    """(county fips, candidate id) -> the latest county figure of the race."""
    latest: dict[tuple[str, int], int] = {}
    query = db.query(ResultSnapshot.county_fips, ResultSnapshot.candidate_id, ResultSnapshot.votes).filter(
        ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.isnot(None)).order_by(ResultSnapshot.timestamp, ResultSnapshot.id)
    for county, candidate, votes in query:
        latest[(county, candidate)] = votes
    return latest


def differing_counties(precincts: dict, names: list[str], mapping: dict, held: dict, county_fips: dict[str, str]) -> list[str]:
    """Counties whose precincts do not add up to the county result for some candidate."""
    sums: dict[str, list[int]] = collections.defaultdict(lambda: [0] * len(names))
    for (county, _precinct), votes in precincts.items():
        sums[county] = [a + b for a, b in zip(sums[county], votes)]
    return sorted(county for county, totals in sums.items()
                  if any(totals[i] != held.get((county_fips.get(county), mapping[name].id), 0) for i, name in enumerate(names)))


def rows_for(db, units: dict[str, list[tuple[str, str]]], report: dict) -> list[dict]:
    matcher = RaceMatcher(db, "46", ELECTION)
    published = ss.contests()
    county_fips = {name.removesuffix(" County"): fips for fips, name in db.query(County.fips, County.name).filter(County.state_fips == "46")}
    out: list[dict] = []
    for export, (office, district, title) in CONTESTS.items():
        names, precincts = ss.read_contest(export)
        entry = {"export": export, "title": published[export]["title"], "choices": names}
        saved = matcher.races
        matcher.races = [r for r in saved if title is None or title in (r.office.title or "").lower()]
        race, mapping = matcher.match(office, district, "GENERAL", None, {n: known_as(n) for n in names}, ticket=office == OfficeType.GOVERNOR)
        matcher.races = saved
        if race is None:
            report["unmatched"].append(dict(entry, status="no single race with exactly these candidates"))
            continue
        held = county_figures(db, race)
        totals = collections.Counter()
        for (_county, candidate), votes in held.items():
            totals[candidate] += votes
        mapping = {name: counted_record(race, candidate, totals) for name, candidate in mapping.items()}
        differs = differing_counties(precincts, names, mapping, held, county_fips)
        loaded = 0
        for geoid, members in sorted(units.items()):
            if any(county in differs for county, _p in members) or not all(m in precincts for m in members):
                continue
            votes = {name: sum(precincts[m][i] for m in members) for i, name in enumerate(names)}
            total = sum(votes.values())
            if not total:
                continue
            for name, candidate in mapping.items():
                out.append({"race_id": race.id, "candidate_id": candidate.id, "geoid": geoid, "votes": votes[name], "total_votes": total,
                            "pct_reporting": 1, "is_final": "true", "source_name": SOURCE, "source_url": published[export]["url"]})
            loaded += 1
        report["contests"].append(dict(entry, race_id=race.id, areas_loaded=loaded, counties_that_differ=differs, candidate_ids={n: c.id for n, c in mapping.items()}))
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
    report = {"dataset": "southdakota-precinct", "contests": [], "unmatched": [], "generated_at": datetime.now(timezone.utc).isoformat()}
    with SessionLocal() as db:
        rows = rows_for(db, placed_units(), report)
        report = load_verified(db, rows, report, args.apply)
    AUDIT.mkdir(parents=True, exist_ok=True)
    path = AUDIT / f"southdakota_precinct_{'applied' if args.apply else 'dry_run'}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("contests matched:", len(report["contests"]), "| unmatched:", len(report["unmatched"]), "|", report["loader"]["loaded"], "records,", len(report["loader"]["races"]), "races")
    print("areas per contest:", [(e["export"], e["areas_loaded"]) for e in report["contests"]])
    for e in report["contests"]:
        if e["counties_that_differ"]:
            print("  differs from county results:", e["title"][:40], e["counties_that_differ"])
    for e in report["unmatched"]:
        print("  unmatched:", e["title"], e["status"])
    print("Report:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
