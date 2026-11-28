"""Populate AlaskaHouseDistrictVoterRegistration rows -- real, sourced
registered voters per Alaska State House District, from the Alaska
Division of Elections' own already-computed "VOTER COUNT IN HOUSE
DISTRICT" subtotal rows (see that model's docstring for why Alaska gets
its own table rather than reusing CountyVoterRegistration). Backs the
Voter Registration Map for Alaska specifically.

CSV columns:
  district_number, district_name, registered_voters, as_of_date
  (YYYY-MM-DD), source_url, notes, dem_registered_voters,
  rep_registered_voters

Every row's district_number is validated against the *live*
AlaskaHouseDistrict table rather than trusted as-is -- a mismatch is
printed in the run summary, never silently dropped or mis-joined (same
convention as load_county_voter_registration.py).

Idempotent re-run: matched by district_number, so re-running after
fixing/extending the CSV updates rows in place rather than duplicating.

Usage:
  python -m ingestion.load_ak_house_district_voter_registration path/to/csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import AlaskaHouseDistrict, AlaskaHouseDistrictVoterRegistration


def load_csv(db, csv_path: Path) -> tuple[int, list[str]]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    districts_by_number = {d.district_number: d for d in db.query(AlaskaHouseDistrict).all()}
    n_loaded = 0
    unmatched: list[str] = []

    for row in rows:
        district_number = row["district_number"].strip()
        district = districts_by_number.get(district_number)
        if district is None:
            unmatched.append(
                f"district {district_number!r} ({row.get('district_name', '')!r}): "
                f"no matching live AlaskaHouseDistrict row -- row skipped, no fabricated FK"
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

        existing = db.get(AlaskaHouseDistrictVoterRegistration, district.district_number)
        if existing:
            existing.registered_voters = registered_voters
            existing.dem_registered_voters = dem_registered_voters
            existing.rep_registered_voters = rep_registered_voters
            existing.as_of_date = as_of_date
            existing.source_url = source_url
            existing.notes = notes
        else:
            db.add(AlaskaHouseDistrictVoterRegistration(
                district_number=district.district_number,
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
        print(f"Loaded/updated Alaska house district voter registration; {n} new rows.")
        if unmatched:
            print(f"{len(unmatched)} unmatched row(s):")
            for line in unmatched:
                print(f"  - {line}")
    finally:
        db.close()
