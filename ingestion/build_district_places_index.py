"""Pre-build the per-state House-district city index (app/geo/district_places_index.py) so the statewide House overview opens instantly.

Run: python -m ingestion.build_district_places_index [STATE_FIPS ...]
"""
import sys
import time

from app.db import SessionLocal
from app.geo import district_places_index
from app.geo.load_boundaries import MID_DECADE_REDISTRICTED_STATES
from app.models.election import State


def main() -> None:
    wanted = set(sys.argv[1:])
    db = SessionLocal()
    try:
        for state in db.query(State).order_by(State.fips):
            if wanted and state.fips not in wanted:
                continue
            for use_2024 in (False, True) if state.fips in MID_DECADE_REDISTRICTED_STATES else (False,):
                started = time.time()
                try:
                    index = district_places_index.district_index(db, state.fips, use_2024)
                except Exception as error:      # a state with no district boundaries has no overview
                    print(f"{state.abbr}{' 2024' if use_2024 else ''}: skipped ({error})", flush=True)
                    continue
                print(f"{state.abbr}{' 2024' if use_2024 else ''}: {len(index)} districts in {time.time() - started:.0f}s", flush=True)
    finally:
        db.close()


if __name__ == "__main__":
    main()
