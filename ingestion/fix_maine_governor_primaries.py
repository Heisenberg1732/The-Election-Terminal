"""One-off repair of Maine's two 2026 governor primaries. Each candidate was on the roster twice ("Hannah Pingree" and "Hannah M Pingree"), so the
town results sat on one row and the final totals on the other, and the Democratic primary showed neither its winner nor its rounds. This folds each
pair into the row that holds the town results, then reloads the Secretary of State's ranked-choice rounds from ingestion/rcv_rounds.csv. Safe to run
again.

    python -m ingestion.fix_maine_governor_primaries            # show what would change
    python -m ingestion.fix_maine_governor_primaries --apply
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
import tempfile
from pathlib import Path

from app.db import SessionLocal
from ingestion import merge_duplicate_candidates as merging
from ingestion.load_rcv_rounds import load_csv

ROUNDS = Path(__file__).resolve().parent / "rcv_rounds.csv"
PARTIES = {"DEM": "DEM", "DEMOCRATIC": "DEM", "REP": "REP", "REPUBLICAN": "REP"}
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def surname(name: str) -> str:
    words = [w for w in name.lower().replace(".", "").replace(",", "").split() if w not in SUFFIXES]
    return words[-1]


def official_rows() -> list[dict]:
    with open(ROUNDS, newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle) if row["state_abbr"] == "ME" and row["office_type"] == "GOVERNOR"]


def race_id(con: sqlite3.Connection, party: str, election_date: str) -> int:
    found = con.execute(
        "select r.id from races r join offices o on o.id=r.office_id join states s on s.fips=o.state_fips "
        "where s.abbr='ME' and o.type='GOVERNOR' and r.election_type='PRIMARY' and r.party=? and r.election_date=?",
        (party, election_date)).fetchall()
    if len(found) != 1:
        raise SystemExit(f"expected one Maine {party} governor primary, found {len(found)}")
    return found[0][0]


def main(apply: bool) -> None:
    rows = official_rows()
    con = sqlite3.connect(merging.DB, timeout=120, isolation_level=None)
    con.execute("pragma busy_timeout=120000")
    for party, election_date in sorted({(row["party"], row["election_date"]) for row in rows}):
        race = race_id(con, party, election_date)
        names = {surname(row["candidate_name"]): row["candidate_name"] for row in rows if row["party"] == party}
        roster = con.execute(
            "select c.id, c.name, c.party, (select count(*) from result_snapshots s where s.candidate_id=c.id and s.county_fips is not null) "
            "from candidates c where c.race_id=?", (race,)).fetchall()
        for key, display in sorted(names.items()):
            same = sorted((c for c in roster if surname(c[1]) == key and PARTIES.get(c[2].upper()) == party), key=lambda c: (-c[3], c[0]))
            if not same:
                continue
            keep, others = same[0], same[1:]
            if others or keep[1] != display or keep[2] != party:
                print(f"race {race}: {display}: keep row {keep[0]} ({keep[3]} town rows), fold in {[c[0] for c in others]}")
            if not apply:
                continue
            con.executemany("update candidates set party=? where id=?", [(party, c[0]) for c in same])
            for other in others:
                summary = merging.plan(con, keep[0], other[0])
                merging.REPORTS.mkdir(parents=True, exist_ok=True)
                (merging.REPORTS / f"merge_{keep[0]}_{other[0]}.json").write_text(__import__("json").dumps(summary, default=str), encoding="utf-8")
                merging.apply(con, keep[0], other[0], None, None, summary)
            con.execute("update candidates set name=? where id=?", (display, keep[0]))
    con.close()
    if not apply:
        print("Plan only; add --apply to write.")
        return
    with tempfile.TemporaryDirectory() as folder:
        subset = Path(folder) / "maine_governor_rounds.csv"
        with open(subset, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        db = SessionLocal()
        try:
            races, written = load_csv(db, subset)
        finally:
            db.close()
    print(f"reloaded {races} races, {written} round rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    main(parser.parse_args().apply)
