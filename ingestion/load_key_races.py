"""Flag an Office as a "key race" — one of the cycle's marquee, heavily
watched contests — for the national map's highlight.

This is editorial curation, not a sourced fact like a vote count or a
candidate list, so there's no ResultsProvider/civicAPI equivalent for it —
just a small CSV you maintain and re-run this against as the cycle's list
of marquee races evolves.

CSV columns:
  state_abbr, office_type (SENATE|HOUSE|GOVERNOR|OTHER_STATEWIDE),
  district (House only — the district number, e.g. "13"; blank for every
  other office_type, which are single statewide offices), is_key (true/false),
  notes (why — free text, for future maintainers)

Always synced to the CSV on every run (both true -> false and false ->
true), so removing a race from "key" status is as simple as flipping the
column and re-running, the same live-update pattern as Candidate.withdrawn.

Usage:
  python -m ingestion.load_key_races ingestion/key_races.csv
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Office, OfficeType, State


def load_csv(db, csv_path: Path) -> tuple[int, int]:
    touched = 0
    changed = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"state_abbr", "office_type", "is_key"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        for row in reader:
            state = db.query(State).filter(State.abbr == row["state_abbr"].strip().upper()).first()
            if state is None:
                raise ValueError(f"Unknown state abbr {row['state_abbr']!r}")

            office_type = OfficeType(row["office_type"].strip().upper())
            district_raw = (row.get("district") or "").strip()

            q = db.query(Office).filter(Office.state_fips == state.fips, Office.type == office_type)
            if office_type == OfficeType.HOUSE:
                if not district_raw:
                    raise ValueError(
                        f"{row['state_abbr']} HOUSE row is missing a district number"
                    )
                # Office.district is stored zero-padded (Census CD119FP style,
                # e.g. "01") — normalize whatever width the CSV used to match.
                q = q.filter(Office.district == f"{int(district_raw):02d}")
            else:
                q = q.filter(Office.district.is_(None))
            office = q.first()
            if office is None:
                where = f"{row['state_abbr']} district {district_raw}" if office_type == OfficeType.HOUSE else row["state_abbr"]
                raise ValueError(
                    f"No {row['office_type']} office found for {where} — "
                    f"load its races first (python -m ingestion.load_races_candidates)"
                )

            is_key = row["is_key"].strip().lower() in {"true", "1", "yes"}
            touched += 1
            if office.is_key_race != is_key:
                office.is_key_race = is_key
                changed += 1

    db.commit()
    return touched, changed


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n_touched, n_changed = load_csv(db, Path(sys.argv[1]))
        print(f"Touched {n_touched} offices; {n_changed} changed is_key_race status.")
    finally:
        db.close()
