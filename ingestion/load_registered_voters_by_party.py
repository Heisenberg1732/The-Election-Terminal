"""Populate RegisteredVotersByParty rows: real, sourced registered-voter
counts by party. Only meaningful for CLOSED/SEMI_CLOSED states (see
StatePrimaryType) — the ones that actually publish registration-by-party.
Used by app/services/turnout_service.py as a sanity cap on a projected
closed-primary turnout, never as the projection's basis by itself.

CSV columns:
  state_abbr, party (DEM|REP), registered_count, as_of_date (YYYY-MM-DD),
  source_url

Usage:
  python -m ingestion.load_registered_voters_by_party ingestion/registered_voters_by_party.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import RegisteredVotersByParty, State


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"state_abbr", "party", "registered_count", "as_of_date", "source_url"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        for row in reader:
            state = db.query(State).filter(State.abbr == row["state_abbr"].strip().upper()).first()
            if state is None:
                raise ValueError(
                    f"Unknown state abbr {row['state_abbr']!r} — load states first "
                    f"(python -m app.geo.load_boundaries)"
                )
            party = row["party"].strip().upper()
            as_of_date = date.fromisoformat(row["as_of_date"].strip())

            existing = (
                db.query(RegisteredVotersByParty)
                .filter(RegisteredVotersByParty.state_fips == state.fips, RegisteredVotersByParty.party == party)
                .first()
            )
            if existing:
                existing.registered_count = int(row["registered_count"].strip())
                existing.as_of_date = as_of_date
                existing.source_url = row["source_url"].strip()
            else:
                db.add(RegisteredVotersByParty(
                    state_fips=state.fips,
                    party=party,
                    registered_count=int(row["registered_count"].strip()),
                    as_of_date=as_of_date,
                    source_url=row["source_url"].strip(),
                ))
                count += 1
    db.commit()
    return count


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n = load_csv(db, Path(sys.argv[1]))
        print(f"Loaded/updated registered-voters-by-party data; {n} new rows.")
    finally:
        db.close()
