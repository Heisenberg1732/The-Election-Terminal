"""Populate District.cook_pvi from a curated reference source.

Per CLAUDE.md, this must come from a real, cited source rather than being
computed or guessed by this app — Cook Political Report's Partisan Voting
Index (Cook PVI) is exactly that: how many points more Republican/Democratic
a district voted than the nation as a whole, blending 2020+2024 presidential
results. This script reads ingestion/cook_pvi.csv (see
scratchpad/gen_cook_pvi_csv.py for how it was generated and cited) and
upserts it onto the District rows seeded from app/geo/load_boundaries.py.

CSV columns: state_abbr, district_number (zero-padded, "00"=at-large),
cook_pvi (blank when unavailable), source_note.

A blank cook_pvi is left as District.cook_pvi = None, not skipped — a
district whose current map is too newly redrawn for a reliable recalculated
PVI to exist yet is a genuine, disclosed data gap (per CLAUDE.md: show
"data unavailable" rather than inventing a number), not something to leave
holding a stale prior value.

Usage:
  python -m ingestion.load_cook_pvi
"""
from __future__ import annotations

import csv
from pathlib import Path

from app.db import SessionLocal, init_db
from app.geo.load_boundaries import seed_districts_for_state
from app.models.election import District, State

CSV_PATH = Path(__file__).resolve().parent / "cook_pvi.csv"


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        with open(CSV_PATH, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))

        state_fips_by_abbr = {s.abbr: s.fips for s in db.query(State).all()}

        updated = 0
        missing = []
        for abbr in sorted({row["state_abbr"] for row in rows}):
            state_fips = state_fips_by_abbr.get(abbr)
            if state_fips is None:
                missing.append(f"{abbr}: no such state")
                continue
            # Districts are otherwise only seeded on demand (first request
            # for that state) -- seed every state up front here so cook_pvi
            # lands on a real row even for a state nobody's clicked into yet.
            seed_districts_for_state(db, state_fips)

        districts_by_fips = {d.fips: d for d in db.query(District).all()}

        for row in rows:
            state_fips = state_fips_by_abbr.get(row["state_abbr"])
            if state_fips is None:
                continue
            district_fips = state_fips + row["district_number"]
            district = districts_by_fips.get(district_fips)
            if district is None:
                missing.append(f"{row['state_abbr']}-{row['district_number']}: no District row (fips {district_fips})")
                continue
            district.cook_pvi = row["cook_pvi"] or None
            updated += 1

        db.commit()
        print(f"Updated {updated} districts.")
        blanks = sum(1 for row in rows if not row["cook_pvi"])
        print(f"{blanks} districts have no PVI on file (disclosed gap, not fabricated).")
        if missing:
            print(f"{len(missing)} rows couldn't be matched to a District row:")
            for m in missing:
                print(" ", m)
    finally:
        db.close()


if __name__ == "__main__":
    main()
