"""Mark old, already-decided primary results as final.

Bug this repairs: civicAPI ingestion (load_civicapi.py) sets is_final purely
from the reporting percentage at the moment of that specific pull
(percent_reporting >= 99.5) — a snapshot taken at, say, 71.8% reporting
stays is_final=False forever, even though the underlying election happened
months ago and is obviously long since decided/certified in the real world.
Since derive_general_candidates.py only ever promotes a winner/advanced
candidate from an is_final=True statewide snapshot, this silently left the
GENERAL ballot empty for every office whose ingestion snapshot happened to
land below that threshold — confirmed as the dominant cause of a 181-
district gap across House races (plus several Senate/Governor races) in a
2026-07-23 audit.

This does NOT invent or alter any vote count, winner, or advanced flag —
only flips is_final on rows the source itself already called (winner=True
or advanced=True), and only for races whose election_date is comfortably in
the past (default: 14+ days), on the reasoning that if no source has
surfaced a recount/overturn by then, the original call is safe to treat as
settled — the same real-world judgment AP/newsrooms already make calling a
race before 100% counting.

Usage:
  python -m ingestion.finalize_stale_primaries
  python -m ingestion.finalize_stale_primaries --dry-run
  python -m ingestion.finalize_stale_primaries --min-days-old 21
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta

from app.db import SessionLocal, init_db
from app.models.election import ElectionType, Race, ResultSnapshot

DEFAULT_MIN_DAYS_OLD = 14
TODAY = date(2026, 7, 23)


def finalize(db, min_days_old: int, dry_run: bool) -> int:
    cutoff = TODAY - timedelta(days=min_days_old)
    rows = (
        db.query(ResultSnapshot)
        .join(Race)
        .filter(
            ResultSnapshot.county_fips.is_(None),
            ResultSnapshot.is_final.is_(False),
            (ResultSnapshot.winner.is_(True)) | (ResultSnapshot.advanced.is_(True)),
            Race.election_date < cutoff,
        )
        .all()
    )
    by_race: dict[int, int] = {}
    for s in rows:
        by_race[s.race_id] = by_race.get(s.race_id, 0) + 1
        if not dry_run:
            s.is_final = True

    if not dry_run:
        db.commit()
    return len(by_race)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--min-days-old", type=int, default=DEFAULT_MIN_DAYS_OLD)
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        n = finalize(db, args.min_days_old, args.dry_run)
        print(f"{'Would finalize' if args.dry_run else 'Finalized'} winner/advanced snapshots across {n} race(s).")
    finally:
        db.close()
