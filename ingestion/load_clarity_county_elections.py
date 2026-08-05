"""Populate ClarityCountyElection rows: per-county Clarity Elections config
for a state with no unified statewide feed (currently just Michigan — each
county runs its own independent account). See
app/services/results_provider.py's MichiganCountyResultsProvider.

site_code/election_id are per-cycle, undocumented, and per-county — each
must be found and verified live by hand (or a research pass), then
recorded here with its source_url. A county absent from this CSV is a
real, disclosed gap: MichiganCountyResultsProvider sums only the counties
configured here, never a guessed/interpolated statewide figure.

CSV columns:
  county_fips, site_code, election_id, last_verified (YYYY-MM-DD),
  source_url, notes (optional)

Usage:
  python -m ingestion.load_clarity_county_elections ingestion/clarity_county_elections.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import ClarityCountyElection, County


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"county_fips", "site_code", "election_id", "last_verified", "source_url"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        for row in reader:
            county_fips = row["county_fips"].strip()
            county = db.get(County, county_fips)
            if county is None:
                raise ValueError(
                    f"Unknown county_fips {county_fips!r} — load counties first "
                    f"(python -m app.geo.load_boundaries)"
                )
            last_verified = date.fromisoformat(row["last_verified"].strip())

            existing = db.get(ClarityCountyElection, county_fips)
            if existing:
                existing.site_code = row["site_code"].strip()
                existing.election_id = row["election_id"].strip()
                existing.last_verified = last_verified
                existing.source_url = row["source_url"].strip()
                existing.notes = row.get("notes") or None
            else:
                db.add(ClarityCountyElection(
                    county_fips=county_fips,
                    site_code=row["site_code"].strip(),
                    election_id=row["election_id"].strip(),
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
        print(f"Loaded/updated Clarity per-county election config; {n} new rows.")
    finally:
        db.close()
