"""Deletes redundant repeats from the result history: a source that sent the same figures again and again left millions of identical rows (the writer no longer adds them).

In each series -- one race, place, candidate, RCV round and source, in time order -- a run of rows with identical figures (votes, share, % reporting, final, winner, advanced, reporting basis) keeps
its FIRST and LAST row; only the repeats between them go. So the figure the site shows, when each figure first appeared, when it was last confirmed and every change in between are all still there.
Each race's shown figures are compared before and after, and the run stops at the first difference.

    python -m ingestion.compact_result_history                     # count, change nothing
    python -m ingestion.compact_result_history --apply             # delete, in small batches (back the database up first)
    python -m ingestion.compact_result_history --vacuum            # then give the space back (writes wait meanwhile; without a write-ahead log, stop the site first)
"""
from __future__ import annotations

import argparse
import sqlite3
import time

from sqlalchemy import select

from app.db import SessionLocal, engine
from app.models.election import ResultSnapshot
from app.services import race_calling_service

TABLE = ResultSnapshot.__table__
SERIES = ("county_fips", "candidate_id", "round_number", "source_provider")
FIGURES = ("votes", "vote_pct", "pct_reporting", "is_final", "winner", "advanced", "reporting_basis")
SHOWN = FIGURES + ("source_provider", "timestamp")
BATCH = 4000
PAUSE = 0.05                                          # between batches, so the website's own reads and writes get a turn


def repeats(rows) -> list[int]:
    """Ids of the rows to delete. `rows` are mappings with id, timestamp, the SERIES and the FIGURES columns, in any order."""
    runs: dict[tuple, list] = {}                      # series -> [figures, first row, last row]
    spare: list[int] = []
    for row in sorted(rows, key=lambda r: (str(r["timestamp"]), r["id"])):
        series = tuple(row[name] for name in SERIES)
        figures = tuple(row[name] for name in FIGURES)
        run = runs.get(series)
        if run is None or run[0] != figures:
            runs[series] = [figures, row, row]
            continue
        _, first, last = run
        if last is not first:
            spare.append(last["id"])                  # no longer the run's last row
        if str(first["timestamp"]) == str(row["timestamp"]):
            spare.append(first["id"])                 # two copies of one moment: the later row stands for both
            run[1] = row
        run[2] = row
    return spare


def shown(db, race_id: int) -> dict:
    db.expire_all()
    figures = {key: tuple(getattr(row, name) for name in SHOWN) for key, row in race_calling_service.latest_snapshot_map(db, race_id).items()}
    db.rollback()                                     # hold no read lock between steps
    return figures


def compact(apply: bool) -> int:
    columns = [TABLE.c.id, TABLE.c.timestamp, *(TABLE.c[name] for name in SERIES), *(TABLE.c[name] for name in FIGURES)]
    db = SessionLocal()
    try:
        races = [r for (r,) in db.execute(select(TABLE.c.race_id).distinct().order_by(TABLE.c.race_id))]
        db.rollback()
        total = spare_total = changed = 0
        for number, race_id in enumerate(races, 1):
            rows = db.execute(select(*columns).where(TABLE.c.race_id == race_id)).mappings().all()
            db.rollback()
            spare = repeats(rows)
            total += len(rows)
            spare_total += len(spare)
            if spare and apply:
                changed += 1
                before = shown(db, race_id)
                for start in range(0, len(spare), BATCH):
                    db.execute(TABLE.delete().where(TABLE.c.id.in_(spare[start:start + BATCH])))
                    db.commit()
                    time.sleep(PAUSE)
                after = shown(db, race_id)
                if after != before:
                    differing = [key for key in set(before) | set(after) if before.get(key) != after.get(key)]
                    raise SystemExit(f"race {race_id}: shown figures changed for {len(differing)} entries, e.g. {differing[:3]} -- stopped; restore from the backup")
            if number % 500 == 0 or number == len(races):
                print(f"{number}/{len(races)} races: {total:,} rows, {spare_total:,} repeats", flush=True)
        print(f"{'deleted' if apply else 'would delete'} {spare_total:,} of {total:,} rows" + (f"; shown figures identical in all {changed} changed races" if apply else ""))
        return spare_total
    finally:
        db.close()


def vacuum() -> None:
    path = engine.url.database
    engine.dispose()
    con = sqlite3.connect(path, timeout=120, isolation_level=None)
    try:
        con.execute("VACUUM")
        # No ANALYZE / PRAGMA optimize here or anywhere on this database: with query statistics SQLite picks plans that made the national map's queries 80 times slower.
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")      # a write-ahead log (the server) holds the rewritten file until this
        print("integrity:", con.execute("PRAGMA quick_check").fetchone()[0])
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="delete the repeats (otherwise only count them)")
    parser.add_argument("--vacuum", action="store_true", help="rewrite the database file without the freed space")
    args = parser.parse_args(argv)
    if args.vacuum:
        vacuum()
    else:
        compact(args.apply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
