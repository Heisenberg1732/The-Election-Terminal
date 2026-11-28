"""Populate AlaskaHouseDistrictHistoricalResult rows — real, sourced
per-State-House-District President/Senate/Governor vote totals — from
ingestion/historical_county_results_ak_district.csv (built by
ingestion/ak_raw/build_district_historical.py from Alaska's own real
per-precinct election results; see that script's own module docstring for
sourcing and why only 2022/2024 are ever loaded here).

Mirrors ingestion/load_historical_county_results.py's own shape (idempotent
upsert on a natural key), just against AlaskaHouseDistrict.district_number
instead of County.fips.

Usage:
  python -m ingestion.load_ak_district_historical_results
"""
from __future__ import annotations

import csv
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import AlaskaHouseDistrict, AlaskaHouseDistrictHistoricalResult, HistoricalOfficeType

CSV_PATH = Path(__file__).parent / "historical_county_results_ak_district.csv"


def load_csv(db, csv_path: Path) -> tuple[int, list[str]]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    districts = {d.district_number for d in db.query(AlaskaHouseDistrict).all()}
    n_loaded = 0
    unmatched: list[str] = []

    for row in rows:
        district_number = row["district_number"].strip()
        if district_number not in districts:
            unmatched.append(f"district {district_number!r}: no matching AlaskaHouseDistrict row")
            continue

        office_type = HistoricalOfficeType(row["office_type"].strip().upper())
        year = int(row["year"])
        race_label = (row.get("race_label") or "").strip()

        existing = (
            db.query(AlaskaHouseDistrictHistoricalResult)
            .filter(
                AlaskaHouseDistrictHistoricalResult.district_number == district_number,
                AlaskaHouseDistrictHistoricalResult.office_type == office_type,
                AlaskaHouseDistrictHistoricalResult.year == year,
                AlaskaHouseDistrictHistoricalResult.race_label == race_label,
            )
            .first()
        )
        if existing is None:
            existing = AlaskaHouseDistrictHistoricalResult(
                district_number=district_number,
                office_type=office_type,
                year=year,
                race_label=race_label,
            )
            db.add(existing)

        existing.rep_votes = int(row["rep_votes"])
        existing.dem_votes = int(row["dem_votes"])
        existing.other_votes = int(row["other_votes"])
        existing.source_url = row["source_url"].strip()
        n_loaded += 1

    db.commit()
    return n_loaded, unmatched


if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        n, unmatched = load_csv(db, CSV_PATH)
        print(f"Loaded/updated {n} Alaska House District historical result rows.")
        if unmatched:
            print(f"{len(unmatched)} unmatched:")
            for line in unmatched:
                print(" ", line)
    finally:
        db.close()
