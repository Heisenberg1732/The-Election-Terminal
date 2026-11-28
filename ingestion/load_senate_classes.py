"""Set each 2026 U.S. Senate seat's class, special-election flag and background
note from ingestion/senate_classes.csv (cited reference data, not generated).

Matches the existing SENATE Office row per state; a state in the CSV with no
Senate office in the database is reported, never created. Idempotent.

Usage:
  python -m ingestion.load_senate_classes [path/to/senate_classes.csv]
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Office, OfficeType, State

DEFAULT_CSV = Path(__file__).resolve().parent / "senate_classes.csv"


def main(csv_path: Path) -> None:
    init_db()
    db = SessionLocal()
    try:
        with open(csv_path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        state_by_abbr = {s.abbr: s for s in db.query(State).all()}
        updated, missing = 0, []
        for row in rows:
            st = state_by_abbr.get(row["state_abbr"].strip())
            office = (
                db.query(Office)
                .filter(Office.type == OfficeType.SENATE, Office.state_fips == st.fips)
                .first()
                if st else None
            )
            if office is None:
                missing.append(row["state_abbr"])
                continue
            office.senate_class = row["senate_class"].strip()
            office.is_special_election = row["is_special"].strip().lower() == "true"
            office.election_background = row["background"].strip() or None
            office.election_background_url = row["source_url"].strip() or None
            updated += 1
        db.commit()
        print(f"Updated {updated} Senate offices; no Senate office for: {missing or 'none'}")
    finally:
        db.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CSV)
