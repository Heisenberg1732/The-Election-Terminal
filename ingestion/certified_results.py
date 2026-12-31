"""Stores a state's certified returns by hand -- the same reading, matching and writing the program does by itself (app/services/certified_results.py).

    python -m ingestion.certified_results --state NC                       # dry run for the last general election
    python -m ingestion.certified_results --state NC --apply
    python -m ingestion.certified_results --state WI --file ward-report.xlsx --apply    # a saved file (WI, NY, MO, OR, KY, NC, AL)
    python -m ingestion.certified_results --state CO --save co.zip                      # where the site refuses the server: read it here ...
    python -m ingestion.certified_results --state CO --from co.zip --apply              # ... and load that copy there

Safe to re-run: a figure already stored is not stored again. **Changes the database: run it again on the server** (the server does this by itself for
every state with an automatic reader, so that is normally only needed for --file).
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from app.db import SessionLocal
from app.services import certification, certified_results
from ingestion import certified_readers


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--state", required=True, choices=sorted(certified_readers.READERS))
    parser.add_argument("--date", type=date.fromisoformat, default=date(2026, 11, 3))
    parser.add_argument("--file", type=Path, help="a saved certified file, for a reader that takes one")
    parser.add_argument("--save", type=Path, help="keep every answer read from the state's site in this file")
    parser.add_argument("--from", dest="saved", type=Path, help="read a copy made with --save instead of the state's site")
    parser.add_argument("--apply", action="store_true")
    options = parser.parse_args()
    reader = certified_readers.READERS[options.state]
    if options.file:
        if not reader.single_file:
            parser.error(f"{options.state} is read from the state's site; it takes no --file")
        contests = reader.read_file(options.file.read_bytes(), options.date)
    else:
        fetcher = certified_readers.Replay(options.saved) if options.saved else certified_readers.Recording() if options.save else certified_readers.Fetcher()
        contests = reader.read(options.date, fetcher)
        if options.save:
            fetcher.save(options.save)
    offices = None
    if reader.needs_certification:                  # the same gate the hourly pass keeps: only what is recorded as certified is written
        certified = certification.us_certifications(certification.load_registry(), certification.load_status())
        key = (options.state, options.date.isoformat())
        if key not in certified and options.apply:
            parser.error(f"{options.state} is not recorded as certified for {options.date} (ingestion/certified_elections.json)")
        offices = certified.get(key)
    with SessionLocal() as db:
        result = certified_results.apply_state(db, options.state, options.date, contests, write=options.apply, offices=offices)
    print(f"{'applied' if options.apply else 'dry run'} | {len(result['done'])} races matched | {result['rowsAdded']} rows added")
    for line in result["changes"]:
        print("  change:", line)
    for line in result["waiting"]:
        print("  waiting:", line)


if __name__ == "__main__":
    main()
