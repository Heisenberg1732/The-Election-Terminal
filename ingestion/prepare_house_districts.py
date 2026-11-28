"""Seeds (and stamps) the U.S. House district geometry for every state ahead of time.

The House district list used to seed a state's districts inside its first GET after each server start
(loading the Census shapefile, clipping to land, writing every row) -- ~30 s cold for Texas. Run this once
after any boundary change (and the stamp it writes lets later server processes skip that work entirely).
Usage: python -m ingestion.prepare_house_districts [--states 48,06]
"""
from __future__ import annotations

import argparse
import time

from app.db import SessionLocal, init_db
from app.geo import load_boundaries as lb
from app.models.election import State


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--states", default="")
    args = ap.parse_args()
    only = {x for x in args.states.split(",") if x}
    init_db()
    db = SessionLocal()
    try:
        for st in db.query(State).order_by(State.fips).all():
            if only and st.fips not in only:
                continue
            t = time.time()
            stamp = lb._read_seed_stamp()  # drop this state's stamp so it is really re-seeded now
            for key in (st.fips, f"2024:{st.fips}"):
                stamp.pop(key, None)
            lb._DISTRICT_SEED_STAMP.write_text(__import__("json").dumps(stamp), encoding="utf-8")
            lb._SEEDED_DISTRICT_STATES.discard(st.fips)
            lb._SEEDED_DISTRICT_2024_STATES.discard(st.fips)
            if st.fips in lb.EXCLUDED_FIPS:
                continue
            lb.seed_districts_for_state(db, st.fips)
            if st.fips in lb.MID_DECADE_REDISTRICTED_STATES:
                lb.seed_2024_districts_for_state(db, st.fips)
            print(f"{st.abbr}: {time.time() - t:.1f}s")
    finally:
        db.close()


if __name__ == "__main__":
    main()
