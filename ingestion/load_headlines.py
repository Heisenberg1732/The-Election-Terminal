"""Populate Headline rows for the site-wide ticker.

Editorial curation, not a live news feed — there's no news API wired into
this app, so these are hand-added from real reporting (candidate drop-outs,
entries, controversies, etc.), each with its own source_url, the same
"curated CSV" pattern as ingestion/key_races.csv (see Headline's docstring
in app/models/election.py).

CSV columns: headline, published_at (YYYY-MM-DD), source_name, source_url,
country (blank defaults to "United States" -- every row before this column
existed was a US headline; a real international headline for the World
Map's own ticker sets its real country name here, e.g. "Sweden"),
state_abbr (blank for a national-level headline; only meaningful for
country == "United States"), office_type
(SENATE|HOUSE|GOVERNOR|ATTORNEY_GENERAL|SECRETARY_OF_STATE|OTHER_STATEWIDE,
blank if not tied to one office type).

Additive, keyed by source_url: a row whose source_url is already loaded is
skipped (a headline's text doesn't need retroactive editing once published,
unlike key_races.csv's flip-a-column-and-resync model), so the usual
workflow is to append new rows to the CSV over time and re-run — already-
loaded rows are always a no-op.

Usage:
  python -m ingestion.load_headlines ingestion/headlines.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Headline, OfficeType


def load_csv(db, csv_path: Path) -> tuple[int, int]:
    seen = 0
    inserted = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"headline", "published_at", "source_name", "source_url"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        for row in reader:
            seen += 1
            source_url = row["source_url"].strip()
            if not source_url:
                raise ValueError(f"Row {seen} is missing a source_url")

            if db.query(Headline).filter(Headline.source_url == source_url).first() is not None:
                continue  # already loaded — additive, not a resync

            country = (row.get("country") or "").strip() or "United States"
            state_abbr = (row.get("state_abbr") or "").strip().upper() or None
            office_type_raw = (row.get("office_type") or "").strip().upper()
            office_type = OfficeType(office_type_raw) if office_type_raw else None

            db.add(Headline(
                headline=row["headline"].strip(),
                published_at=date.fromisoformat(row["published_at"].strip()),
                source_name=row["source_name"].strip(),
                source_url=source_url,
                country=country,
                state_abbr=state_abbr,
                office_type=office_type,
            ))
            inserted += 1

    db.commit()
    return seen, inserted


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n_seen, n_inserted = load_csv(db, Path(sys.argv[1]))
        print(f"Read {n_seen} rows; inserted {n_inserted} new headlines ({n_seen - n_inserted} already loaded).")
    finally:
        db.close()
