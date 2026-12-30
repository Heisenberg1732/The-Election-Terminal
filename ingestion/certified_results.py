"""Stores a state's certified returns by hand -- the same reading, matching and writing the program does by itself (app/services/certified_results.py).

    python -m ingestion.certified_results --state NC                       # dry run for the last general election
    python -m ingestion.certified_results --state NC --apply
    python -m ingestion.certified_results --state WI --file ward-report.xlsx --apply    # a saved file (WI, NY, MO, OR, KY, NC, AL)

Safe to re-run: a figure already stored is not stored again. **Changes the database: run it again on the server** (the server does this by itself for
every state with an automatic reader, so that is normally only needed for --file).
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from app.db import SessionLocal
from app.services import certified_results
from ingestion import certified_readers


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--state", required=True, choices=sorted(certified_readers.READERS))
    parser.add_argument("--date", type=date.fromisoformat, default=date(2026, 11, 3))
    parser.add_argument("--file", type=Path, help="a saved certified file, for a reader that takes one")
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    reader = certified_readers.READERS[options.state]
    if options.file:
        if not reader.single_file:
            parser.error(f"{options.state} is read from the state's site; it takes no --file")
        contests = reader.read_file(options.file.read_bytes(), options.date)
    else:
        contests = reader.read(options.date, certified_readers.Fetcher())
    with SessionLocal() as db:
        result = certified_results.apply_state(db, options.state, options.date, contests, write=options.apply)
    print(f"{'applied' if options.apply else 'dry run'} | {len(result['done'])} races matched | {result['rowsAdded']} rows added")
    for line in result["changes"]:
        print("  change:", line)
    for line in result["waiting"]:
        print("  waiting:", line)


if __name__ == "__main__":
    main()
