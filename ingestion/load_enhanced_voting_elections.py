"""Populate EnhancedVotingElection rows: which Enhanced Voting
(app.enhancedvoting.com-family, e.g. enr.elections.virginia.gov,
results.votewa.gov) election(s) currently back a state's live results, for
app/services/enhanced_voting_client.py.

The election_id (a human-readable slug or a plain date, depending on the
state) is per-cycle and undocumented — it must be found and verified by
hand (or a research pass) close to each election, then recorded here with
its source_url. A state simply absent from this CSV is treated as "not
covered yet" by EnhancedVotingResultsProvider — never guess an election_id.
A state can have more than one row (concurrent partisan primaries each get
their own Enhanced Voting election); leave `party` blank for a
non-partisan/blanket election.

CSV columns:
  state_abbr, base_url, election_id, party (DEM/REP, optional),
  last_verified (YYYY-MM-DD), source_url, notes (optional)

Usage:
  python -m ingestion.load_enhanced_voting_elections ingestion/enhanced_voting_elections.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import EnhancedVotingElection, State


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"state_abbr", "base_url", "election_id", "last_verified", "source_url"}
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
            last_verified = date.fromisoformat(row["last_verified"].strip())
            party = (row.get("party") or "").strip().upper() or None
            election_id = row["election_id"].strip()

            existing = (
                db.query(EnhancedVotingElection)
                .filter(
                    EnhancedVotingElection.state_fips == state.fips,
                    EnhancedVotingElection.election_id == election_id,
                )
                .first()
            )
            if existing:
                existing.base_url = row["base_url"].strip()
                existing.party = party
                existing.last_verified = last_verified
                existing.source_url = row["source_url"].strip()
                existing.notes = row.get("notes") or None
            else:
                db.add(EnhancedVotingElection(
                    state_fips=state.fips,
                    base_url=row["base_url"].strip(),
                    election_id=election_id,
                    party=party,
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
        print(f"Loaded/updated Enhanced Voting election config; {n} new rows.")
    finally:
        db.close()
