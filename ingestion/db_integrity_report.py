"""Read-only foreign-key triage for the SQLite database (CODEBASE_AUDIT.md A05).

Runs PRAGMA foreign_key_check on a READ-ONLY connection and classifies every violation by cause, without changing anything:

  alaska_district_key        result_snapshots / margin_scenario_county_detail rows whose county_fips holds an Alaska House district number ("01".."40") or the
                             federal-only carve-out key ("99") instead of a county FIPS. This is by design (the model comment on ResultSnapshot.county_fips); the
                             violation comes from a stale FOREIGN KEY left in the already-created table.
  orphan_poll_response       poll_responses whose poll_id and/or candidate_id no longer exists (the parent rows were deleted).
  orphan_fec_mapping         fec_candidate_mappings whose candidate was deleted.
  unclassified               anything else -- never assumed benign.

Nothing is deleted, rewritten or "repaired": the output is the evidence for the owner's treatment decision (see STAGE4_DB_TRIAGE.md).

Usage: python -m ingestion.db_integrity_report [path/to/election.db]
"""
from __future__ import annotations

import collections
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "election.db"


def connect_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)


def _alaska_district_numbers(db: sqlite3.Connection) -> set[str]:
    if not db.execute("select 1 from sqlite_master where name='alaska_house_districts'").fetchone():
        return set()
    return {str(r[0]).zfill(2) for r in db.execute("select district_number from alaska_house_districts")}


def classify(db: sqlite3.Connection) -> dict:
    """{'total': n, 'by_class': {class: n}, 'details': {class: [...]}} for every foreign-key violation in the database."""
    district_keys = _alaska_district_numbers(db) | {"99"}
    by_class: collections.Counter = collections.Counter()
    details: dict[str, list] = collections.defaultdict(list)
    violations = db.execute("pragma foreign_key_check").fetchall()          # (table, rowid, parent table, fk index)
    for table, rowid, parent, _fkid in violations:
        if table in ("result_snapshots", "margin_scenario_county_detail") and parent == "counties":
            key = db.execute(f"select county_fips from {table} where rowid=?", (rowid,)).fetchone()[0]
            cls = "alaska_district_key" if key in district_keys else "unclassified"
            by_class[cls] += 1
            if len(details[cls]) < 5 and key not in [d[1] for d in details[cls]]:
                details[cls].append((table, key))
        elif table == "poll_responses":
            by_class["orphan_poll_response"] += 1
        elif table == "fec_candidate_mappings":
            by_class["orphan_fec_mapping"] += 1
        else:
            by_class["unclassified"] += 1
            if len(details["unclassified"]) < 5:
                details["unclassified"].append((table, rowid, parent))
    return {"total": len(violations), "by_class": dict(by_class), "details": dict(details)}


def orphan_poll_summary(db: sqlite3.Connection) -> dict:
    """Distinct missing parents behind the poll_responses violations (for the owner's review)."""
    return {
        "missing_poll_ids": [r[0] for r in db.execute("select distinct poll_id from poll_responses p where not exists (select 1 from polls x where x.id=p.poll_id) order by 1")],
        "missing_candidate_ids": [r[0] for r in db.execute("select distinct candidate_id from poll_responses p where not exists (select 1 from candidates x where x.id=p.candidate_id) order by 1")],
        "rows_missing_poll": db.execute("select count(*) from poll_responses p where not exists (select 1 from polls x where x.id=p.poll_id)").fetchone()[0],
        "rows_missing_candidate": db.execute("select count(*) from poll_responses p where not exists (select 1 from candidates x where x.id=p.candidate_id)").fetchone()[0],
    }


def main(path: Path = DEFAULT_DB) -> None:
    db = connect_read_only(path)
    try:
        print(f"journal_mode={db.execute('pragma journal_mode').fetchone()[0]} foreign_keys={db.execute('pragma foreign_keys').fetchone()[0]}")
        result = classify(db)
        print(f"foreign-key violations: {result['total']}")
        for cls, n in sorted(result["by_class"].items()):
            print(f"  {cls}: {n}  e.g. {result['details'].get(cls, [])[:3]}")
        print("poll_responses parents:", orphan_poll_summary(db))
    finally:
        db.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DB)
