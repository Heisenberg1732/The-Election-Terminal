"""One-off: copy every table from the Neon Postgres DB into the local
SQLite fallback file (app/db.py's default when DATABASE_URL is unset),
so the local file matches what's actually in Neon instead of whatever
partial/stale data it picked up from past accidental fallback writes.

Usage:
    DATABASE_URL=<neon postgres url> python scripts/sync_neon_to_local.py

Reads from DATABASE_URL (must point at the real Neon Postgres instance —
this script refuses to run if it isn't a postgres:// URL, since running it
with DATABASE_URL unset would just copy the local file onto itself).
Writes to the same local SQLite path app/db.py falls back to.

Copies table-by-table in FK dependency order (Base.metadata.sorted_tables),
replacing each target table's contents wholesale (delete + bulk insert) so
it's safe to re-run. Nothing is written locally until the Neon connection
and every table read has already succeeded, so a mid-run failure (e.g. the
Neon quota kicking back in) can't leave the local file half-migrated.
"""
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

LOCAL_SQLITE_PATH = Path(__file__).resolve().parent.parent / "data" / "election.db"


def main() -> None:
    source_url = os.environ.get("DATABASE_URL")
    if not source_url or not source_url.startswith("postgres"):
        print(
            "DATABASE_URL must be set to the Neon Postgres URL to copy FROM "
            "(got: {!r}). Refusing to run without it.".format(source_url)
        )
        sys.exit(1)

    from app.db import Base
    from app.models import election  # noqa: F401  (registers models on Base)

    print(f"Connecting to source (Neon): {source_url.split('@')[-1]}")
    source_engine = create_engine(source_url)

    target_url = f"sqlite:///{LOCAL_SQLITE_PATH}"
    print(f"Target (local SQLite): {LOCAL_SQLITE_PATH}")
    target_engine = create_engine(target_url, connect_args={"check_same_thread": False})

    tables = Base.metadata.sorted_tables

    # Read everything from source FIRST -- if Neon drops the connection
    # partway through (quota re-triggered, network blip), fail here before
    # touching the local file at all.
    print("Reading all tables from Neon...")
    rows_by_table = {}
    with source_engine.connect() as src_conn:
        for table in tables:
            result = src_conn.execute(select(table))
            rows = [dict(row._mapping) for row in result]
            rows_by_table[table.name] = rows
            print(f"  {table.name}: {len(rows)} rows")
    source_engine.dispose()

    print("\nAll tables read successfully. Writing to local SQLite...")
    Base.metadata.create_all(bind=target_engine)

    with target_engine.begin() as dst_conn:
        dst_conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        # Delete in reverse dependency order so no FK ever points at an
        # already-cleared table; insert in forward order for the same reason.
        for table in reversed(tables):
            dst_conn.execute(table.delete())
        for table in tables:
            rows = rows_by_table[table.name]
            if rows:
                dst_conn.execute(table.insert(), rows)
            print(f"  wrote {table.name}: {len(rows)} rows")

    target_engine.dispose()
    print("\nDone. Local SQLite file now mirrors Neon.")


if __name__ == "__main__":
    main()
