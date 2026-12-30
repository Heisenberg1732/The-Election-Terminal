"""Kansas cities and townships from the Secretary of State's official 2026 precinct-level workbooks (https://sos.ks.gov/elections/election-results.html).

Every figure is a sum of whole precincts: a city or township is loaded only when ingestion/kansas_municipal.py proves all of its precincts (by the name each precinct carries and, where the
Census 2020 voting-district outline is known, by that outline), when every one of those precincts has a count for every candidate of the contest (a "REDACTED" cell is not a count), and when the
contest's candidates all match the race's candidates. Nothing is shared out between areas; whatever cannot be proved has no data on the map.

    python -m ingestion.kansas_precinct_results [--stage GENERAL|PRIMARY|both] [--apply]

Dry run by default (report: output/audits/kansas_precinct_results_*.json). Put the workbooks in data/cache/kansas_precinct/ first (the file names on the Secretary of State's page,
2026-<General|Primary>-Election-<Contest>-Precinct-Level-Results.xlsx; `--download` fetches them).
Loads change the database: run it again on the server.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
from datetime import date, datetime, timezone

import httpx

from app.models.election import OfficeType
from ingestion import kansas_municipal as km
from ingestion.municipal_expansion import AUDIT, RaceMatcher, load_verified

BASE = "https://sos.ks.gov/elections/26elec/"
CONTESTS = ("Governor", "United-States-Senate", "United-States-House-of-Representatives", "Secretary-of-State", "Attorney-General", "State-Treasurer", "Commissioner-of-Insurance")
STAGES = {"GENERAL": ("General", date(2026, 11, 3)), "PRIMARY": ("Primary", date(2026, 8, 4))}
OFFICES = {"GOV": (OfficeType.GOVERNOR, None), "SEN": (OfficeType.SENATE, None), "HOUSE": (OfficeType.HOUSE, None), "AG": (OfficeType.ATTORNEY_GENERAL, None),
           "SOS": (OfficeType.SECRETARY_OF_STATE, None), "TREAS": (OfficeType.OTHER_STATEWIDE, "treasurer"), "INS": (OfficeType.OTHER_STATEWIDE, "insurance")}
WRITE_IN = re.compile(r"write.?in|scattering|over ?votes?|under ?votes?", re.I)


def workbook_name(stage: str, contest: str) -> str:
    return f"{STAGES[stage][0]}-Election-{contest}"


def download() -> None:
    km.CACHE.mkdir(parents=True, exist_ok=True)
    for stage in STAGES:
        for contest in CONTESTS:
            name = f"2026-{workbook_name(stage, contest)}-Precinct-Level-Results.xlsx"
            path = km.CACHE / name
            if path.exists():
                continue
            r = httpx.get(BASE + name, headers={"User-Agent": "Mozilla/5.0 ElectionTerminal/1.0"}, follow_redirects=True, timeout=120)
            if r.status_code == 200:
                path.write_bytes(r.content)
                (km.CACHE / (name + ".url")).write_text(BASE + name)
            else:
                print("not available:", name, r.status_code)


def stage_rows(db, stage: str, names: km.Names, separate: set[str], report: dict):
    label, when = STAGES[stage]
    placed, blocked, shapes = km.evaluate(names, km.read_workbooks(workbook_name(stage, "Governor")), separate)
    # every precinct of a unit, from the Governor workbook (the whole state's precincts); a contest must carry all of them
    members: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for precinct, (_kind, geoid) in placed.items():
        members[geoid].append(precinct)
    publishable = {g for g in members if g not in blocked}
    report["stages"][stage] = {"units_placed": len(members), "units_blocked": len([g for g in members if g in blocked]),
                               "blocked_reasons": dict(collections.Counter(re.sub(r"^.*?: |^'.*?' ", "", why)[:60] for g, why in blocked.items() if g in members).most_common(6))}
    matcher = RaceMatcher(db, "20", when)
    out = []
    for contest in CONTESTS:
        path = km.CACHE / f"2026-{workbook_name(stage, contest)}-Precinct-Level-Results.xlsx"
        if not path.exists():
            report["missing_files"].append(path.name)
            continue
        contests, _vtd = km.read_workbook(workbook_name(stage, contest))
        url = (km.CACHE / (path.name + ".url")).read_text().strip() if (km.CACHE / (path.name + ".url")).exists() else BASE + path.name
        for (code, district, party), c in sorted(contests.items(), key=lambda kv: tuple(str(x) for x in kv[0])):
            office, title = OFFICES[code]
            choices = {n: n for n in c["choices"] if not WRITE_IN.search(n)}
            saved = matcher.races
            matcher.races = [r for r in saved if title is None or title in (r.office.title or "").lower()]
            race, mapping = matcher.match(office, district, stage, party, choices, ticket=(code == "GOV"))
            matcher.races = saved
            entry = {"workbook": path.name, "contest": code, "district": district, "party": party, "choices": list(choices)}
            if race is None:
                entry["status"] = "no single race with exactly these candidates"
                report["unmatched"].append(entry)
                continue
            source = f"Kansas Secretary of State official 2026 {label.lower()} election precinct-level results"
            sums = skipped = 0
            for geoid in sorted(publishable):
                precincts = members[geoid]
                if not all(p in c["rows"] and all(c["rows"][p].get(n) is not None for n in choices) for p in precincts):
                    skipped += 1
                    continue
                votes = {n: sum(c["rows"][p][n] for p in precincts) for n in choices}
                total = sum(votes.values())
                for n, candidate in mapping.items():
                    out.append({"race_id": race.id, "candidate_id": candidate.id, "geoid": geoid, "votes": votes[n], "total_votes": total,
                                "pct_reporting": 1, "is_final": "true", "source_name": source, "source_url": url})
                sums += 1
            entry.update(race_id=race.id, areas_loaded=sums, areas_not_carried_by_this_contest=skipped, status="matched")
            report["contests"].append(entry)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", choices=["GENERAL", "PRIMARY", "both"], default="both")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--download", action="store_true", help="fetch the workbooks first")
    args = parser.parse_args(argv)
    if args.download:
        download()
    from app.db import SessionLocal
    names = km.Names()
    separate = set(json.loads(km.GEOGRAPHY.read_bytes())["separate_city_geoids"])
    report = {"dataset": "kansas-precinct", "stages": {}, "contests": [], "unmatched": [], "missing_files": [], "generated_at": datetime.now(timezone.utc).isoformat()}
    rows = []
    with SessionLocal() as db:
        for stage in (STAGES if args.stage == "both" else [args.stage]):
            rows += stage_rows(db, stage, names, separate, report)
        report = load_verified(db, rows, report, args.apply)
    AUDIT.mkdir(parents=True, exist_ok=True)
    path = AUDIT / f"kansas_precinct_{'applied' if args.apply else 'dry_run'}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("contests matched:", len(report["contests"]), "| unmatched:", len(report["unmatched"]), "|", report["loader"]["loaded"], "records,", len(report["loader"]["races"]), "races")
    for e in report["unmatched"]:
        print("  unmatched:", e["workbook"][5:45], e["district"], e["party"], e["choices"][:4])
    print("Report:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
