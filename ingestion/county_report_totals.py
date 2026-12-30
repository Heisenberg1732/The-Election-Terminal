"""Replace a county's stored race totals with the county election office's own precinct report (2026 general).

python -m ingestion.county_report_totals --county 39061 [--apply]

The report is the county's own count (county_precinct_reports.json, the same file the municipality maps use). Each contest is matched to its
race exactly as county_precinct_reports matches it, each candidate's county total is the sum of that candidate's precinct column, and a new
county row is written per candidate (the newest row wins, older ones stay as history). A contest is replaced only when
  * every candidate the report prints is matched to a candidate of that race,
  * the report's total is within 90%-115% of the county figure now held (so a wrong file or a wrong race is never stored), and
  * the figure actually differs from the held one.
Dry run by default; a report of what would change is printed and saved under output/audits/county_report_totals/.
Changes the database: run it again on the server after a publish.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from sqlalchemy import func

from app.models.election import ResultSnapshot
from ingestion import county_precinct_reports as cpr, municipal_expansion as expansion
from ingestion.municipal_county_import import candidate_columns

SOURCE_BASIS = "certified"      # the county's own canvass: the live updater then never writes a feed's figures over it (certified_results.is_certified)


def plan(db, source, contests):
    county = source["county_fips"]
    matcher = expansion.RaceMatcher(db, county[:2], cpr.ELECTION)
    changes, skipped = [], []
    for contest in contests:
        by_layout = {"clarity-detail": cpr.SCOPES.get(source["state"])}
        scope = by_layout.get(source["layout"], cpr.pennsylvania_scope)(contest["title"])
        spelled = [{**c, "name": source.get("names", {}).get(c["name"], c["name"])} for c in contest["choices"]]
        race, columns = candidate_columns(matcher, scope, "GENERAL", cpr.full_names(matcher.races, scope, spelled))
        if not race:
            skipped.append({"title": contest["title"], "why": "no matching race"})
            continue
        if len(columns) < len([c for c in spelled if c["name"] and not c["name"].lower().startswith("write-in")]):
            skipped.append({"title": contest["title"], "race_id": race.id, "why": "a printed candidate matched nobody"})
            continue
        new = {cid: sum(contest["totals"][i] for i in idx) for cid, idx in columns.items()}
        held = cpr.county_vote(db, race.id, county)
        theirs = sum(held.get(cid) or 0 for cid in new)
        ratio = sum(new.values()) / theirs if theirs else None
        if ratio is None or not 0.9 <= ratio <= 1.15:
            skipped.append({"title": contest["title"], "race_id": race.id, "why": "no comparable county figure", "ratio": ratio})
            continue
        if all(held.get(cid) == v for cid, v in new.items()) and set(held) <= set(new):
            continue
        # A candidate held for the county but not on the report keeps nothing: the report lists everyone on the ballot.
        changes.append({"title": contest["title"], "race_id": race.id, "held": {c: held.get(c) for c in new}, "report": new, "ratio": round(ratio, 4)})
    return changes, skipped


def write(db, source, changes):
    county = source["county_fips"]
    now = datetime.now(timezone.utc)
    name = f'{source["state"]} {source["county"]} County election office official precinct report'
    for change in changes:
        total = sum(change["report"].values()) or 1
        previous = {s.candidate_id: s for s in db.query(ResultSnapshot).filter(ResultSnapshot.id.in_(
            [r[0] for r in db.query(func.max(ResultSnapshot.id)).filter(ResultSnapshot.race_id == change["race_id"], ResultSnapshot.county_fips == county).group_by(ResultSnapshot.candidate_id)]))}
        for cid, votes in change["report"].items():
            db.add(ResultSnapshot(race_id=change["race_id"], county_fips=county, candidate_id=cid, votes=votes, vote_pct=votes / total, pct_reporting=1.0,
                                  timestamp=now, is_final=True, winner=previous[cid].winner if cid in previous else None,
                                  reporting_basis=SOURCE_BASIS, source_provider=name[:160]))
    db.commit()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--county", action="append", required=True)
    args = parser.parse_args(argv)
    from app.db import SessionLocal
    sources = [s for s in json.loads(cpr.SOURCES.read_text(encoding="utf-8")) if s["county_fips"] in args.county]
    if not sources:
        parser.error("No configured counties selected")
    out = []
    for source in sources:
        with SessionLocal() as db:
            changes, skipped = plan(db, source, cpr.parse(source, cpr.read_pages(source)))
            print(source["county"], len(changes), "contests would change,", len(skipped), "left alone", flush=True)
            for c in changes:
                print("  ", c["title"][:60], "x%.4f" % c["ratio"], sum(c["held"].values() or [0]) if False else "", flush=True)
            if args.apply and changes:
                write(db, source, changes)
                print("  stored", len(changes), "contests", flush=True)
        out.append({"county": source["county"], "changes": changes, "skipped": skipped})
    cpr.AUDIT.parent.joinpath("county_report_totals").mkdir(parents=True, exist_ok=True)
    path = cpr.AUDIT.parent / "county_report_totals" / f'{"-".join(args.county)}_{"applied" if args.apply else "dry_run"}.json'
    path.write_text(json.dumps({"checked_at": datetime.now(timezone.utc).isoformat(), "sources": out}, indent=1, default=str), encoding="utf-8")
    print("Report", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
