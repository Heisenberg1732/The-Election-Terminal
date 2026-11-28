"""Load Maine's 2nd Congressional District ranked-choice tabulation (2026 general) onto the November race.

Maine's Secretary of State completed the tabulation on 2026-11-12 (release "Ranked choice voting tabulation results announced for Maine Congressional District 2"; the maine.gov page refuses
automated fetches, so the round-by-round figures in ingestion/maine_cd2_rcv_2026.csv are the ones FairVote reproduced from it on 2026-11-13: https://fairvote.org/ranked-choice-voting-confirms-lepage-win-in-maine-2nd-district/).

Writes one statewide ResultSnapshot per candidate per round (round_number set; shares use that round's own ballot total, as the state prints them), marks Race.is_rcv, and calls the race for the final
round's leader. Later rounds get later timestamps so the map and every "current standing" lookup read the FINAL round. The call is the state's tabulation (unofficial until certified to the governor,
so is_final stays False). A name that is not exactly one candidate of the race stops the load.

    python -m ingestion.load_maine_cd2_rcv [--dry-run] [--csv FILE --state AK --district 00 --source TEXT]     (the same loader serves any single-district ranked-choice general)
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import CallBasis, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot, State
from app.services.results_provider import REPORTING_BASIS_UNKNOWN

CSV_PATH = Path(__file__).with_name("maine_cd2_rcv_2026.csv")
SOURCE = "Maine Secretary of State ranked-choice tabulation, 2026-11-12 (round figures as published by FairVote)"
PUBLISHED = datetime(2026, 11, 12, 21, 0, tzinfo=timezone.utc)


def find_race(db, state="ME", district="02"):
    return (db.query(Race).join(Office, Race.office_id == Office.id).join(State, Office.state_fips == State.fips)
            .filter(State.abbr == state, Office.type == OfficeType.HOUSE, Office.district == district, Race.election_type == ElectionType.GENERAL,
                    Race.election_date == date(2026, 11, 3), Race.is_runoff.is_(False)).first())


def match(race, name):
    low = name.lower()
    hits = [c for c in race.candidates if not c.withdrawn and c.name.lower() == low]
    if len(hits) != 1:
        raise ValueError(f"{name!r} is not exactly one active candidate of race {race.id}: {[c.name for c in hits]}")
    return hits[0]


def load(db, rows, dry_run=False, state="ME", district="02", source=None, published=None):
    race = find_race(db, state, district)
    if race is None:
        raise ValueError(f"{state}-{district} general race is not in the database")
    rounds = {}
    for row in rows:
        rounds.setdefault(int(row["round_number"]), []).append(row)
    final_round = max(rounds)
    final = max(rounds[final_round], key=lambda r: int(r["votes"]))
    winner = match(race, final["candidate"])
    base = datetime.now(timezone.utc).replace(microsecond=0)
    snapshots = []
    for number, lines in sorted(rounds.items()):
        for line in lines:
            votes, total = int(line["votes"]), int(line["round_total"])
            snapshots.append(ResultSnapshot(
                race_id=race.id, county_fips=None, candidate_id=match(race, line["candidate"]).id, votes=votes, vote_pct=votes / total, pct_reporting=1.0,
                timestamp=(base + timedelta(seconds=number)).replace(tzinfo=None), is_final=False, winner=(number == final_round and match(race, line["candidate"]).id == winner.id) or None,
                round_number=number, reporting_basis=REPORTING_BASIS_UNKNOWN, source_published_at=(published or PUBLISHED).replace(tzinfo=None), source_provider=source or SOURCE))
    if not dry_run:
        db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)).delete(synchronize_session=False)
        db.add_all(snapshots)
        race.is_rcv = True
        race.status = RaceStatus.CALLED
        race.call_basis = CallBasis.PROVIDER_FINAL
        race.called_at = race.called_at or base.replace(tzinfo=None)
        db.commit()
    return {"race_id": race.id, "rounds": len(rounds), "snapshots": len(snapshots), "winner": winner.name, "dry_run": dry_run}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split(chr(10))[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--csv", type=Path, default=CSV_PATH, help="round file (default: Maine's 2nd)")
    parser.add_argument("--state", default="ME")
    parser.add_argument("--district", default="02")
    parser.add_argument("--source", default=None, help="source_provider text stored on every row")
    args = parser.parse_args()
    init_db()
    with args.csv.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    db = SessionLocal()
    try:
        print(load(db, rows, args.dry_run, args.state, args.district, args.source))
    finally:
        db.close()


if __name__ == "__main__":
    main()
