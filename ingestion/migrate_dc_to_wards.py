"""One-time migration: switch DC from a single whole-district County row
(11001, "District of Columbia") to its 8 real Wards — same move CT/VT/
Maine/Rhode Island made to town-level geography (see
app/geo/load_boundaries.py's TOWN_LEVEL_STATE_FIPS), just sourced from DC's
own GIS ward layer instead of a Census county-subdivision file (DC has none).

Ward 1 happens to share the real government GEOCODE "11001" with the old
whole-district row, so seed_dc_wards() converts that row in place; Wards
2-8 are new inserts (see app/geo/load_boundaries.py's seed_dc_wards).

Before reseeding, this deletes the handful of rows that were computed at
DC's old whole-district granularity and would otherwise be silently
misattributed to "Ward 1" once 11001's name flips from "District of
Columbia" to "Ward 1":

  - HistoricalCountyResult (2000-2016 presidential, county_fips=11001):
    real district-wide vote totals, not Ward 1's. Real per-ward historical
    presidential returns for DC are follow-up research, not yet done —
    same disclosed gap CT/VT left for their own pre-town-level history.
  - ResultSnapshot rows for the HYPOTHETICAL_MARGIN office with
    county_fips=11001 (the Margin Map's synthetic scenario rows, derived
    from the historical data above) — same reasoning, same gap.

CountyVoterRegistration's existing 11001 row doesn't need an explicit
delete here: re-running ingestion.load_county_voter_registration with the
updated (real, per-ward) county_voter_registration.csv overwrites it in
place, keyed on the same fips.

Usage:
  python -m ingestion.migrate_dc_to_wards
"""
from __future__ import annotations

from app.db import SessionLocal, init_db
from app.geo.load_boundaries import DC_FIPS, seed_dc_wards
from app.models.election import County, HistoricalCountyResult, Office, OfficeType, Race, ResultSnapshot


def migrate(db) -> None:
    old = db.get(County, "11001")
    if old is not None and old.name == "District of Columbia":
        hist_deleted = (
            db.query(HistoricalCountyResult)
            .filter(HistoricalCountyResult.county_fips == "11001", HistoricalCountyResult.state_fips == DC_FIPS)
            .delete()
        )

        margin_race_ids = [
            r.id
            for r in db.query(Race)
            .join(Office)
            .filter(Office.state_fips == DC_FIPS, Office.type == OfficeType.HYPOTHETICAL_MARGIN)
            .all()
        ]
        snapshots_deleted = (
            db.query(ResultSnapshot)
            .filter(ResultSnapshot.race_id.in_(margin_race_ids), ResultSnapshot.county_fips == "11001")
            .delete(synchronize_session=False)
        )

        db.commit()
        print(f"Deleted {hist_deleted} whole-district HistoricalCountyResult row(s).")
        print(f"Deleted {snapshots_deleted} whole-district HYPOTHETICAL_MARGIN ResultSnapshot row(s).")
    else:
        print("Old whole-district County(11001) row already migrated or absent — skipping cleanup.")

    n = seed_dc_wards(db)
    print(f"Seeded DC wards: {n} new County row(s) (Ward 1 updated in place, Wards 2-8 inserted).")


if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        migrate(db)
    finally:
        db.close()
