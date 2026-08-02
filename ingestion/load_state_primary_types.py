"""Populate StatePrimaryType rows: how each state administers its primaries
(open/closed/semi-closed/blanket), for app/services/turnout_service.py's
turnout-projection cap logic.

Source per state from NCSL's "State Primary Election Types" reference (or
each state's own election code/SoS page) — never assumed. A state absent
from this CSV is treated as "unknown" by turnout_service, not "open."

CSV columns:
  state_abbr, primary_type (OPEN|CLOSED|SEMI_CLOSED|BLANKET),
  last_verified (YYYY-MM-DD), source_url, notes (optional)

Usage:
  python -m ingestion.load_state_primary_types ingestion/state_primary_types.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import PrimaryType, StatePrimaryType, State


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"state_abbr", "primary_type", "last_verified", "source_url"}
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
            primary_type = PrimaryType(row["primary_type"].strip().upper())
            last_verified = date.fromisoformat(row["last_verified"].strip())

            existing = db.query(StatePrimaryType).filter(StatePrimaryType.state_fips == state.fips).first()
            if existing:
                existing.primary_type = primary_type
                existing.last_verified = last_verified
                existing.source_url = row["source_url"].strip()
                existing.notes = row.get("notes") or None
            else:
                db.add(StatePrimaryType(
                    state_fips=state.fips,
                    primary_type=primary_type,
                    last_verified=last_verified,
                    source_url=row["source_url"].strip(),
                    notes=row.get("notes") or None,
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
        print(f"Loaded/updated state primary types; {n} new rows.")
    finally:
        db.close()
