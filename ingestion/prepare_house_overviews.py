"""Prebuild derived House display caches using stored boundaries, read-only.

python -m ingestion.prepare_house_overviews
Caches invalidate by source content; no election or boundary DB row is edited.
"""
import sqlite3

from app.services.district_overview import geometry_texts
from ingestion.refresh_senate_key_races import ROOT


def main():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.services.district_timezones import zones_for_state

    with sqlite3.connect(f"file:{(ROOT / 'data/election.db').as_posix()}?mode=ro", uri=True) as db:
        for table, old in (("districts", False), ("districts_2024", True)):
            if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            for state, in db.execute(f"SELECT DISTINCT state_fips FROM {table} ORDER BY state_fips").fetchall():
                rows = db.execute(f"SELECT fips,geometry_geojson FROM {table} WHERE state_fips=? AND geometry_geojson IS NOT NULL", (state,)).fetchall()
                result = geometry_texts(state, old, rows)
                print(state, "2024" if old else "current", len(result), flush=True)
    # Prepare exact timezone membership too, so close-time calculations do
    # not introduce a second cold-load delay after geometry is available.
    engine = create_engine(f"sqlite:///file:{(ROOT / 'data/election.db').as_posix()}?mode=ro&uri=true")
    with Session(engine) as db:
        for table, old in (("districts", False), ("districts_2024", True)):
            rows = db.connection().exec_driver_sql(f"SELECT state_fips,fips FROM {table}").fetchall()
            states = sorted({r[0] for r in rows})
            for state in states:
                result = zones_for_state(db, state, [r[1] for r in rows if r[0] == state], old)
                print(state, "timezone", "2024" if old else "current", len(result), flush=True)


if __name__ == "__main__":
    main()
