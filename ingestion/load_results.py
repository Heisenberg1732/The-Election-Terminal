"""Populate statewide ResultSnapshot rows from curated, sourced historical results.

For races that have already happened, CLAUDE.md's live ResultsProvider
(AP Elections API) has nothing to poll — that interface is for in-progress
races. Certified/historical results are a separate concern (CLAUDE.md points
to a project like OpenElections for this). This script fills that gap with a
CSV you maintain and cite sources for, the same pattern as load_calendar.py
and load_races_candidates.py.

CSV columns:
  state_abbr, office_type, district, election_type, party, election_date,
  is_runoff (true/false, blank=false — must match how the race was loaded in
  races_candidates.csv), candidate_name, timestamp (ISO 8601 with UTC
  offset), votes (optional — leave blank if you don't have a certified
  count), vote_pct (0-1, optional), pct_reporting (0-1), is_final
  (true/false), winner (true/false, blank=unknown), advanced (true/false,
  blank=n/a — only meaningful on a non-final result that triggered a
  runoff), source_url

Leaving votes/vote_pct blank is preferred over guessing — the UI shows
"not sourced" rather than a fabricated number.

Usage:
  python -m ingestion.load_results path/to/primary_results.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot, State


def _find_race(db, row: dict) -> Race:
    state = db.query(State).filter(State.abbr == row["state_abbr"].strip().upper()).first()
    if state is None:
        raise ValueError(f"Unknown state abbr {row['state_abbr']!r}")

    office = (
        db.query(Office)
        .filter(
            Office.state_fips == state.fips,
            Office.type == OfficeType(row["office_type"].strip().upper()),
            Office.district == (row.get("district") or None),
        )
        .first()
    )
    if office is None:
        raise ValueError(f"No office found for {row['state_abbr']} {row['office_type']}")

    is_runoff = row.get("is_runoff", "").strip().lower() in {"true", "1", "yes"}
    race = (
        db.query(Race)
        .filter(
            Race.office_id == office.id,
            Race.election_type == ElectionType(row["election_type"].strip().upper()),
            Race.party == (row.get("party") or None),
            Race.is_runoff == is_runoff,
            Race.election_date == datetime.fromisoformat(row["election_date"]).date(),
        )
        .first()
    )
    if race is None:
        raise ValueError(
            f"No race found for {row['state_abbr']} {row['office_type']} "
            f"{row['election_type']} {row.get('party')} is_runoff={is_runoff} — "
            f"load it via ingestion.load_races_candidates first."
        )
    return race


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {
            "state_abbr", "office_type", "election_type", "election_date",
            "candidate_name", "timestamp", "pct_reporting", "is_final",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        for row in reader:
            race = _find_race(db, row)
            candidate = (
                db.query(Candidate)
                .filter(Candidate.race_id == race.id, Candidate.name == row["candidate_name"].strip())
                .first()
            )
            if candidate is None:
                raise ValueError(
                    f"No candidate {row['candidate_name']!r} found in race {race.id} — "
                    f"load it via ingestion.load_races_candidates first."
                )

            timestamp = datetime.fromisoformat(row["timestamp"])

            existing = (
                db.query(ResultSnapshot)
                .filter(
                    ResultSnapshot.race_id == race.id,
                    ResultSnapshot.candidate_id == candidate.id,
                    ResultSnapshot.county_fips.is_(None),
                    ResultSnapshot.timestamp == timestamp,
                )
                .first()
            )
            if existing is not None:
                continue  # already loaded this snapshot; CSV re-runs are idempotent

            db.add(ResultSnapshot(
                race_id=race.id,
                county_fips=None,
                candidate_id=candidate.id,
                votes=int(row["votes"]) if row.get("votes") else None,
                vote_pct=float(row["vote_pct"]) if row.get("vote_pct") else None,
                pct_reporting=float(row["pct_reporting"]),
                timestamp=timestamp,
                is_final=row["is_final"].strip().lower() in {"true", "1", "yes"},
                winner=(row["winner"].strip().lower() in {"true", "1", "yes"}) if row.get("winner") else None,
                advanced=(row["advanced"].strip().lower() in {"true", "1", "yes"}) if row.get("advanced") else None,
            ))
            count += 1
    db.commit()
    return count


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n = load_csv(db, Path(sys.argv[1]))
        print(f"Loaded {n} new result snapshots.")
    finally:
        db.close()
