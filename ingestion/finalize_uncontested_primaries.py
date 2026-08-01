"""Mark a sole primary candidate as the winner when the source never flagged one.

Bug this repairs: distinct from finalize_stale_primaries.py — this handles
races where civicAPI's own data never set winner=True on ANYONE (not just a
stale is_final flag), because its polling apparently stopped before a
winner was ever computed. For a genuinely uncontested primary (exactly one
non-withdrawn candidate), that candidate winning is a logical certainty, not
a guess — being the only name on the ballot is what "winner" means — so this
is not fabricating an outcome, only recording the one it already implies.
Only touches races with exactly one candidate; a real multi-candidate race
with no sourced winner is left alone (needs real per-race research, not a
mechanical rule).

Usage:
  python -m ingestion.finalize_uncontested_primaries
  python -m ingestion.finalize_uncontested_primaries --dry-run
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Race, ResultSnapshot

TODAY = date(2026, 7, 23)


def finalize(db, dry_run: bool) -> int:
    races = db.query(Race).filter(Race.election_type == ElectionType.PRIMARY, Race.election_date < TODAY).all()
    fixed = 0
    for r in races:
        cands = db.query(Candidate).filter(Candidate.race_id == r.id, Candidate.withdrawn.is_(False)).all()
        if len(cands) != 1:
            continue
        candidate = cands[0]
        existing = (
            db.query(ResultSnapshot)
            .filter(ResultSnapshot.race_id == r.id, ResultSnapshot.candidate_id == candidate.id, ResultSnapshot.county_fips.is_(None))
            .order_by(ResultSnapshot.timestamp.desc())
            .first()
        )
        if existing is not None and existing.winner:
            continue  # already correctly flagged
        print(f"  race {r.id} ({candidate.name}): {'has a non-winner snapshot to update' if existing else 'has no statewide snapshot at all'}")
        if dry_run:
            fixed += 1
            continue
        if existing is not None:
            existing.winner = True
            existing.is_final = True
        else:
            db.add(ResultSnapshot(
                race_id=r.id, county_fips=None, candidate_id=candidate.id,
                votes=None, vote_pct=None, pct_reporting=1.0,
                timestamp=datetime.now(timezone.utc), is_final=True, winner=True,
            ))
        fixed += 1

    if not dry_run:
        db.commit()
    return fixed


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        n = finalize(db, args.dry_run)
        print(f"{'Would fix' if args.dry_run else 'Fixed'} {n} uncontested race(s).")
    finally:
        db.close()
