"""Populate HistoricalTurnout rows: real, sourced total ballots cast in a
past state election, for app/services/turnout_service.py's pre-election
"expected votes left" projection on races with zero votes counted yet.

Prefer sourcing General Senate/Governor turnout from the existing, already-
sourced ingestion/historical_county_results_*.csv (HistoricalCountyResult) —
turnout_service sums that first and only falls back to a row here. This
file is mainly for primaries (never sourced anywhere else in this app) and
House/other-statewide generals.

CSV columns:
  state_abbr, election_type (PRIMARY|GENERAL), year, party (DEM|REP, blank
  for a GENERAL total or a genuine combined blanket-primary total),
  turnout_votes, source_url, notes (optional)

Usage:
  python -m ingestion.load_historical_turnout ingestion/historical_turnout.csv
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import ElectionType, HistoricalTurnout, State


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"state_abbr", "election_type", "year", "turnout_votes", "source_url"}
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
            election_type = ElectionType(row["election_type"].strip().upper())
            year = int(row["year"].strip())
            party = (row.get("party") or "").strip().upper() or None

            existing = (
                db.query(HistoricalTurnout)
                .filter(
                    HistoricalTurnout.state_fips == state.fips,
                    HistoricalTurnout.election_type == election_type,
                    HistoricalTurnout.year == year,
                    HistoricalTurnout.party == party,
                )
                .first()
            )
            if existing:
                existing.turnout_votes = int(row["turnout_votes"].strip())
                existing.source_url = row["source_url"].strip()
                existing.notes = row.get("notes") or None
            else:
                db.add(HistoricalTurnout(
                    state_fips=state.fips,
                    election_type=election_type,
                    year=year,
                    party=party,
                    turnout_votes=int(row["turnout_votes"].strip()),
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
        print(f"Loaded/updated historical turnout data; {n} new rows.")
    finally:
        db.close()
