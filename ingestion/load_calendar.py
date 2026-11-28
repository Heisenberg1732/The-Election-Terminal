"""Populate PollClose rows from curated Secretary-of-State sourced data.

Per CLAUDE.md, poll-close times must be sourced per state (per timezone
region for split states) from each Secretary of State and reviewed for
accuracy — never assumed or hardcoded here. This script reads a CSV you
maintain (see election_calendar.template.csv) and upserts it into the DB.

CSV columns:
  state_abbr, election_date (YYYY-MM-DD), local_close_time (HH:MM, 24h),
  timezone (IANA id, e.g. America/New_York), region_label (optional, for
  split-timezone states), notes (source citation / caveats), source_url,
  reports_progressively (true/false — optional, defaults to false; only
  meaningful for a split-timezone state, see PollClose's own docstring for
  what this real, sourced-per-state fact means and why false is the safe
  default absent a citation)

Usage:
  python -m ingestion.load_calendar path/to/election_calendar.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date, datetime
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import PollClose, State


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"state_abbr", "election_date", "local_close_time", "timezone"}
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
            election_date = date.fromisoformat(row["election_date"].strip())
            close_time = datetime.strptime(row["local_close_time"].strip(), "%H:%M").time()
            reports_progressively = (row.get("reports_progressively") or "").strip().lower() == "true"

            existing = (
                db.query(PollClose)
                .filter(
                    PollClose.state_fips == state.fips,
                    PollClose.election_date == election_date,
                    PollClose.region_label == (row.get("region_label") or None),
                )
                .first()
            )
            if existing:
                existing.local_close_time = close_time
                existing.timezone = row["timezone"].strip()
                existing.notes = row.get("notes") or None
                existing.reports_progressively = reports_progressively
            else:
                db.add(PollClose(
                    state_fips=state.fips,
                    election_date=election_date,
                    local_close_time=close_time,
                    timezone=row["timezone"].strip(),
                    region_label=row.get("region_label") or None,
                    notes=row.get("notes") or None,
                    reports_progressively=reports_progressively,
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
        print(f"Loaded/updated poll-close data; {n} new rows.")
    finally:
        db.close()
