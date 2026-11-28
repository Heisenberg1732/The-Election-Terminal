"""Repair November general races marked CALLED months ahead of their election without a recorded winner.

Bug this repairs: in September the sweep that calls a seat once only ONE candidate is on its ballot (race_calling_service.reconcile_status_from_sourced_results) ran while a
general race still carried a single derived nominee. More candidates were added afterwards, but the race stayed CALLED with no winner recorded, so it showed as decided while it was
not (and the seat bars counted it "unresolved").
  - A race that really has ONE active candidate: that candidate is the winner (the only name on the ballot); a winner snapshot is recorded, as finalize_uncontested_primaries does.
  - A race with SEVERAL active candidates: not decided -- put back to LIVE so the results feeds (and the networks' calls) decide it.

  python -m ingestion.repair_premature_general_calls [--dry-run]
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Race, RaceStatus, ResultSnapshot


def main(dry_run: bool) -> None:
    init_db()
    db = SessionLocal()
    reopened = recorded = 0
    try:
        races = db.query(Race).filter(Race.election_type == ElectionType.GENERAL, Race.election_date == datetime(2026, 11, 3).date(), Race.status == RaceStatus.CALLED).all()
        for race in races:
            if race.called_at is None or race.called_at.date() >= race.election_date:
                continue                                                  # called on or after election day: not this bug
            if db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.winner.is_(True)).first():
                continue
            active = db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.withdrawn.is_(False)).all()
            if len(active) == 1:
                existing = db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.candidate_id == active[0].id, ResultSnapshot.county_fips.is_(None)).order_by(ResultSnapshot.timestamp.desc()).first()
                recorded += 1
                if not dry_run:
                    if existing is not None:
                        existing.winner = True
                    else:
                        db.add(ResultSnapshot(race_id=race.id, county_fips=None, candidate_id=active[0].id, votes=None, vote_pct=None, pct_reporting=1.0,
                                              timestamp=datetime.now(timezone.utc), is_final=False, winner=True))
            elif len(active) > 1:
                reopened += 1
                if not dry_run:
                    race.status, race.call_basis, race.called_at = RaceStatus.LIVE, None, None
        if not dry_run:
            db.commit()
        print(f"uncontested winners recorded: {recorded}; contested races put back to LIVE: {reopened}{' (dry run)' if dry_run else ''}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    main(parser.parse_args().dry_run)
