"""RETIRED for storing (owner, 2026-12-30: only an election authority's figures are posted as final): a dry run still lists the differences.

Store the statewide figures of races whose stored votes are election-night counts that Wikipedia's result box (now final) shows higher.

python -m ingestion.apply_wikipedia_figures [--apply] [--state CO ...] [--office SENATE GOVERNOR HOUSE]

Reads output/wikipedia_audit/differences.json (python -m ingestion.wikipedia_audit) and stores only races the audit marked safe:
  * the box's votes add up to its printed total and every printed percentage matches its votes,
  * every candidate in the box is a candidate of this race in the app, and the app holds no candidate with votes that the box lacks,
  * the app holds FEWER votes than the box (an election-night count that kept growing), the same person leads, and the app holds some votes already.
A race where the app holds MORE than the box, or the leader would change, or a candidate is missing is left alone and stays on the audit's list
for a person to settle against the state's own abstract. One new final statewide row per candidate (reporting_basis "certified", so no feed writes
over it afterwards); older rows stay as history; county rows are not touched. The source named on every row says it is Wikipedia's box and what
the box itself cites. Changes the database: run it again on the server (the audit file is not published: copy it, or run the audit there).
"""
from __future__ import annotations

import argparse
import difflib
import json
import urllib.parse
from datetime import datetime, timezone

from sqlalchemy import select

from app.models.election import Candidate, Race, ResultSnapshot
from ingestion.wikipedia_audit import OUT


PARTY = {"democratic party": "DEM", "republican party": "REP", "libertarian party": "LIB", "green party": "GRN", "independent": "IND", "constitution party": "CON",
         "democratic": "DEM", "republican": "REP", "libertarian": "LIB", "green": "GRN", "nonpartisan": "NP", "no party affiliation": "IND"}


def source_name(record):
    cited = record.get("source_cited") or []
    host = urllib.parse.urlparse(cited[0]).netloc.removeprefix("www.") if cited else ""
    return f"Wikipedia result box ({'cites ' + host if host else 'no source cited'})"[:160]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--tag", default="", help="read differences<tag>.json")
    parser.add_argument("--add-candidates", action="store_true", help="also create the candidates the box lists and the app lacks")
    parser.add_argument("--state", nargs="+")
    parser.add_argument("--office", nargs="+")
    args = parser.parse_args(argv)
    if args.apply:
        parser.error("nothing is stored from Wikipedia any more: the final results posted are an election authority's own (owner, 2026-12-30). "
                     "Run without --apply to list the differences, then load the official figures (ingestion.certified_results).")
    from app.db import SessionLocal
    from app.services import certification, race_calling_service
    data = json.loads((OUT / f"differences{args.tag}.json").read_text(encoding="utf-8"))
    only_missing = lambda r: args.add_candidates and r["missing"] and r["box_ok"] == "a candidate in the box is not in the app"
    todo = [r for r in data["differences"] if (r["safe"] or only_missing(r)) and r["kind"] == "figures differ" and r["our_total"] < r["wiki_total"]
            and (not args.state or r["state"] in args.state) and (not args.office or r["office"] in args.office)]
    now = datetime.now(timezone.utc)
    done = rows = 0
    with SessionLocal() as db:
        for r in todo:
            race = db.get(Race, r["race_id"])
            if certification.has_official_figures(db, race.id):
                print("skipped (official figures held):", r["state"], r["office"], r["district"], r["type"], r["party"])
                continue
            held = race_calling_service.statewide_latest_snapshots(db, race.id)
            if sum(s.votes or 0 for s in held) != r["our_total"]:
                print("skipped (changed since the audit):", r["state"], r["office"], r["district"], r["type"], r["party"])
                continue
            for m in [m for m in r["missing"] if "write-in" not in m["party"].lower()]:                 # a person on the printed ballot the app never listed (names the app holds are never duplicated)
                if args.apply:
                    names = [c.name for c in db.query(Candidate).filter(Candidate.race_id == race.id)]
                    if any(difflib.SequenceMatcher(None, m["name"].lower(), n.lower()).ratio() > 0.8 for n in names):
                        continue
                    new = Candidate(race_id=race.id, name=m["name"], party=PARTY.get(m["party"].split(" (")[0].lower(), "OTHER"), incumbent=False,
                                    photo_url="/static/images/portraits/placeholder.svg")
                    db.add(new)
                    db.flush()
                    r["plan"].append([new.id, m["votes"]])
            total = r.get("box_total") or sum(v for _, v in r["plan"]) or 1
            previous = {s.candidate_id: s for s in held}
            for cid, votes in r["plan"]:
                if args.apply:
                    old = previous.get(cid)
                    db.add(ResultSnapshot(race_id=race.id, county_fips=None, candidate_id=cid, votes=votes, vote_pct=votes / total, pct_reporting=1.0, timestamp=now,
                                          is_final=True, winner=old.winner if old else None, advanced=old.advanced if old else None,
                                          reporting_basis="certified", source_provider=source_name(r)))
                rows += 1
            done += 1
        if args.apply:
            db.commit()
    print(("stored" if args.apply else "would store"), done, "races,", rows, "rows;", len(todo) - done, "skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
