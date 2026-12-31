"""Populate CountyVoterRegistration rows — real, sourced total registered
voters per county (regardless of party), from each state's own Secretary
of State / elections division voter registration statistics. Backs the
Voter Registration Map.

CSV columns:
  state_abbr, county_fips, county_name, registered_voters, as_of_date
  (YYYY-MM-DD), source_url, notes (optional), dem_registered_voters
  (optional), rep_registered_voters (optional)

dem_registered_voters/rep_registered_voters back the Republican/
Democratic Voter Registration Map modes — left blank for any county whose
source only published a party-agnostic total (the common case), never
guessed as a split of registered_voters.

Every row's county_fips is validated against the *live* County table
(scoped by the resolved state) rather than trusted as-is — a mismatch is
printed in the run summary, never silently dropped or mis-joined to the
wrong county (same convention as load_historical_county_results.py).

Idempotent re-run: matched by county_fips, so re-running after
fixing/extending the CSV updates rows in place rather than duplicating.

Usage:
  python -m ingestion.load_county_voter_registration path/to/csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import County, CountyVoterRegistration, State


def load_csv(db, csv_path: Path) -> tuple[int, list[str]]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    states_by_abbr = {s.abbr: s for s in db.query(State).all()}
    n_loaded = 0
    unmatched: list[str] = []

    for row in rows:
        abbr = row["state_abbr"].strip().upper()
        state = states_by_abbr.get(abbr)
        if state is None:
            unmatched.append(f"{abbr}: unknown state abbr, row skipped entirely")
            continue

        raw_county_fips = row["county_fips"].strip()
        county = (
            db.query(County)
            .filter(County.state_fips == state.fips, County.fips == raw_county_fips)
            .first()
            if raw_county_fips
            else None
        )
        if county is None:
            unmatched.append(
                f"{abbr} {row.get('county_name', '')!r} (fips {raw_county_fips!r}): "
                f"no matching live County row — row skipped, no fabricated FK"
            )
            continue

        registered_voters = int(row["registered_voters"].strip())
        as_of_date = date.fromisoformat(row["as_of_date"].strip())
        source_url = row["source_url"].strip()
        notes = row.get("notes") or None
        dem_raw = (row.get("dem_registered_voters") or "").strip()
        rep_raw = (row.get("rep_registered_voters") or "").strip()
        dem_registered_voters = int(dem_raw) if dem_raw else None
        rep_registered_voters = int(rep_raw) if rep_raw else None

        existing = db.get(CountyVoterRegistration, county.fips)
        if existing and existing.as_of_date and existing.as_of_date > as_of_date:
            continue          # a newer report is already held (app/services/registration_updater.py reads them as they appear)
        if existing:
            existing.registered_voters = registered_voters
            existing.dem_registered_voters = dem_registered_voters
            existing.rep_registered_voters = rep_registered_voters
            existing.as_of_date = as_of_date
            existing.source_url = source_url
            existing.notes = notes
        else:
            db.add(CountyVoterRegistration(
                county_fips=county.fips,
                registered_voters=registered_voters,
                dem_registered_voters=dem_registered_voters,
                rep_registered_voters=rep_registered_voters,
                as_of_date=as_of_date,
                source_url=source_url,
                notes=notes,
            ))
            n_loaded += 1

    db.commit()
    return n_loaded, unmatched


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n, unmatched = load_csv(db, Path(sys.argv[1]))
        print(f"Loaded/updated county voter registration; {n} new rows.")
        if unmatched:
            print(f"{len(unmatched)} unmatched row(s):")
            for line in unmatched:
                print(f"  - {line}")
    finally:
        db.close()
