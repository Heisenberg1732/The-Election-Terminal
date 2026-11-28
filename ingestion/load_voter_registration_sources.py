"""Loads ingestion/voter_registration_sources.csv into
VoterRegistrationSource -- one row per state whose real board-of-elections
voter-registration source has been researched enough to know how often it
actually publishes an update (see that model's own docstring). Purely
reference data (a real, hand-researched cadence + source URL), never the
registration numbers themselves -- see ingestion/load_county_voter_registration.py
and the state-specific loaders (e.g. ingestion/load_nh_voter_registration.py)
for those.

Idempotent re-run, upsert keyed by state_fips (this table's own primary key)
-- last_checked_at/last_known_as_of are deliberately left untouched on an
existing row (they're written by app/services/voter_registration_updater.py
itself, not by this CSV), so re-running this after editing a state's cadence
or source URL never resets its real refresh history.

Usage:
  python -m ingestion.load_voter_registration_sources
"""
from __future__ import annotations

import csv
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import State, VoterRegistrationSource

CSV_PATH = Path(__file__).parent / "voter_registration_sources.csv"


def load_csv(db, csv_path: Path) -> tuple[int, int]:
    n_created, n_updated = 0, 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            abbr = row["state_abbr"].strip().upper()
            state = db.query(State).filter(State.abbr == abbr).first()
            if state is None:
                raise ValueError(f"Unknown state abbr {abbr!r} -- load states first")

            existing = db.get(VoterRegistrationSource, state.fips)
            if existing is None:
                db.add(VoterRegistrationSource(
                    state_fips=state.fips,
                    check_interval_days=int(row["check_interval_days"]),
                    source_url=row["source_url"].strip(),
                    notes=row["notes"].strip(),
                ))
                n_created += 1
            else:
                existing.check_interval_days = int(row["check_interval_days"])
                existing.source_url = row["source_url"].strip()
                existing.notes = row["notes"].strip()
                n_updated += 1
    db.commit()
    return n_created, n_updated


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        n_created, n_updated = load_csv(db, CSV_PATH)
        print(f"{n_created} new voter registration sources, {n_updated} updated.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
