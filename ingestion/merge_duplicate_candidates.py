"""Fold a duplicate candidate row into the one it duplicates (the same person listed twice in one race).

Different feeds name a person differently ("Ed Markey" / "Edward J. Markey"), and a general-election roster built from the primary can add a second
row next to one the race already had. Each feed then writes to its own row, the newest feed's rows replace the others' in the race's current tally,
and a called race can lose its winner label or show one person twice in a chart. This moves every result row of the duplicate to the row that is kept,
optionally renames and re-photos it, moves poll responses and FEC mappings that pointed at the duplicate, and deletes the duplicate.

    python -m ingestion.merge_duplicate_candidates --keep 5591 --drop 16291 --rename "Edward J. Markey" --photo /static/images/portraits/Q1282411.png
    ... add --apply to write (without it nothing changes and the plan is printed)

Both rows must belong to the same race and the same party. A report of exactly what moved (row ids, the deleted row) is written to
output/candidate_merges/ so the merge can be undone by hand.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "election.db"
REPORTS = ROOT / "output" / "candidate_merges"


def plan(con: sqlite3.Connection, keep: int, drop: int) -> dict:
    rows = {r[0]: r for r in con.execute("select id, race_id, name, party, incumbent, photo_url, withdrawn from candidates where id in (?, ?)", (keep, drop))}
    if keep not in rows or drop not in rows:
        raise SystemExit("both candidate ids must exist")
    kept, dropped = rows[keep], rows[drop]
    if kept[1] != dropped[1]:
        raise SystemExit("the two candidates belong to different races")
    if (kept[3] or "").casefold() != (dropped[3] or "").casefold():
        raise SystemExit(f"different parties ({kept[3]!r} vs {dropped[3]!r}): not the same person on one ballot line")
    race_id = kept[1]
    moved = [r[0] for r in con.execute("select id from result_snapshots where race_id=? and candidate_id=?", (race_id, drop))]
    return {
        "race_id": race_id, "keep": kept, "drop": dropped, "snapshot_ids_moved": moved,
        "poll_responses": [r[0] for r in con.execute("select id from poll_responses where candidate_id=?", (drop,))],
        "fec_mappings": [list(r) for r in con.execute("select candidate_id, fec_candidate_id, matched_at from fec_candidate_mappings where candidate_id=?", (drop,))],
        "municipal_rows": con.execute("select count(*) from municipal_snapshots where race_id=? and candidate_id=?", (race_id, drop)).fetchone()[0],
        "precinct_rows": con.execute("select count(*) from precinct_snapshots where race_id=? and candidate_id=?", (race_id, drop)).fetchone()[0],
    }


def apply(con: sqlite3.Connection, keep: int, drop: int, rename: str | None, photo: str | None, summary: dict) -> None:
    race_id = summary["race_id"]
    con.execute("begin immediate")
    try:
        con.execute("update result_snapshots set candidate_id=? where race_id=? and candidate_id=?", (keep, race_id, drop))
        con.execute("update municipal_snapshots set candidate_id=? where race_id=? and candidate_id=?", (keep, race_id, drop))
        con.execute("update precinct_snapshots set candidate_id=? where race_id=? and candidate_id=?", (keep, race_id, drop))
        con.execute("update poll_responses set candidate_id=? where candidate_id=?", (keep, drop))
        # A mapping the kept row already has wins; the duplicate's own is dropped with it.
        if not con.execute("select 1 from fec_candidate_mappings where candidate_id=?", (keep,)).fetchone():
            con.execute("update fec_candidate_mappings set candidate_id=? where candidate_id=?", (keep, drop))
        else:
            con.execute("delete from fec_candidate_mappings where candidate_id=?", (drop,))
        con.execute("delete from candidates where id=?", (drop,))
        if rename:
            con.execute("update candidates set name=? where id=?", (rename, keep))
        if photo:
            from app.services.us_portrait_policy import sqlite_public_photo
            con.execute("update candidates set photo_url=? where id=?", (sqlite_public_photo(con, keep, photo), keep))
        left = con.execute("select count(*) from result_snapshots where race_id=? and candidate_id=?", (race_id, drop)).fetchone()[0]
        if left:
            raise RuntimeError("result rows still point at the duplicate")
        con.execute("commit")
    except BaseException:
        con.execute("rollback")
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--keep", type=int, required=True)
    parser.add_argument("--drop", type=int, required=True)
    parser.add_argument("--rename")
    parser.add_argument("--photo")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    con = sqlite3.connect(DB, timeout=120, isolation_level=None)
    con.execute("pragma busy_timeout=120000")
    summary = plan(con, args.keep, args.drop)
    print(f"race {summary['race_id']}: keep {summary['keep'][:4]} <- drop {summary['drop'][:4]}")
    print(f"  result rows to move: {len(summary['snapshot_ids_moved'])}; poll responses: {len(summary['poll_responses'])}; FEC mappings: {len(summary['fec_mappings'])}; "
          f"municipal: {summary['municipal_rows']}; precinct: {summary['precinct_rows']}")
    if not args.apply:
        print("Plan only; add --apply to write.")
        return 0
    REPORTS.mkdir(parents=True, exist_ok=True)
    report = REPORTS / f"merge_{args.keep}_{args.drop}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    report.write_text(json.dumps({**summary, "rename": args.rename, "photo": args.photo}, default=str), encoding="utf-8")
    for attempt in range(6):
        try:
            apply(con, args.keep, args.drop, args.rename, args.photo, summary)
            break
        except sqlite3.OperationalError as error:               # the running server was writing: try again shortly
            print(f"  database busy ({error}); retrying")
            time.sleep(5)
    else:
        print("Could not get the database; nothing changed.")
        return 1
    print(f"Merged. Report: {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
