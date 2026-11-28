"""One-time migration: switch New Hampshire from its 10 real (but
electorally nonfunctional) counties to its 259 real towns/cities (Census
county subdivisions) -- same move CT/VT/Maine/Rhode Island/Massachusetts
already made (see app/geo/load_boundaries.py's TOWN_LEVEL_STATE_FIPS).
NH's own SoS results workbooks turned out to carry genuine per-town/per-
ward data all along (see app/services/new_hampshire_client.py's module
docstring) -- an earlier pass here had only read the workbook's own "Sum"/
"summary" county-subtotal sheet and mistook that for the finest real
granularity available.

Before reseeding, this deletes the rows computed at NH's old whole-county
granularity that would otherwise be silently orphaned (their county_fips
values won't exist as County rows anymore) or, worse, misattributed once
a low-numbered fips gets reused by an unrelated real town:

  - ResultSnapshot (any race, county_fips in NH's old 10 county fips) --
    NH's 2026 primary hadn't posted yet as of this migration (Sept 8,
    2026), so this is expected to delete 0 real rows in practice; kept as
    a real safety net rather than assumed.
  - CountyVoterRegistration (NH's old 10 county rows) -- these were
    themselves aggregated up from a real per-town/per-ward source PDF
    ("NH Secretary of State - Party Registration History by Ward/
    District", see ingestion/county_voter_registration.csv's own notes
    column), which can't be un-aggregated from the county totals alone.
    Real per-town voter registration is a disclosed follow-up gap, not
    re-derived here.
  - HistoricalCountyResult (state_fips=33) -- none exist yet for NH (no
    historical_county_results_nh_*.csv has been built), so this is
    expected to delete 0 rows; kept for the same real-safety-net reason.

Usage:
  python -m ingestion.migrate_nh_to_towns
"""
from __future__ import annotations

from app.db import SessionLocal, init_db
from app.geo.load_boundaries import NEW_HAMPSHIRE_FIPS, seed_town_subdivisions_for_state
from app.models.election import County, CountyVoterRegistration, HistoricalCountyResult, ResultSnapshot

# NH's real 10 counties, standard Census county FIPS (odd-numbered) --
# confirmed against this app's own existing County rows before this
# migration.
_OLD_COUNTY_FIPS = [f"330{n:02d}" for n in range(1, 20, 2)]


def migrate(db) -> None:
    old_counties = db.query(County).filter(County.fips.in_(_OLD_COUNTY_FIPS)).all()
    if not old_counties:
        print("No old NH county rows found -- already migrated, skipping cleanup.")
    else:
        voterreg_deleted = (
            db.query(CountyVoterRegistration)
            .filter(CountyVoterRegistration.county_fips.in_(_OLD_COUNTY_FIPS))
            .delete(synchronize_session=False)
        )
        snapshots_deleted = (
            db.query(ResultSnapshot)
            .filter(ResultSnapshot.county_fips.in_(_OLD_COUNTY_FIPS))
            .delete(synchronize_session=False)
        )
        hist_deleted = (
            db.query(HistoricalCountyResult)
            .filter(HistoricalCountyResult.state_fips == NEW_HAMPSHIRE_FIPS)
            .delete(synchronize_session=False)
        )
        for county in old_counties:
            db.delete(county)
        db.commit()
        print(f"Deleted {len(old_counties)} old NH county row(s): {[c.name for c in old_counties]}")
        print(f"Deleted {voterreg_deleted} old county-level CountyVoterRegistration row(s).")
        print(f"Deleted {snapshots_deleted} old county-level ResultSnapshot row(s).")
        print(f"Deleted {hist_deleted} old county-level HistoricalCountyResult row(s).")

    n = seed_town_subdivisions_for_state(db, NEW_HAMPSHIRE_FIPS)
    print(f"Seeded NH towns/cities: {n} new County row(s).")


if __name__ == "__main__":
    init_db()
    db = SessionLocal()
    try:
        migrate(db)
    finally:
        db.close()
