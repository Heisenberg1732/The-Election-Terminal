"""Populate county-level ResultSnapshot rows from curated, sourced official
county/state election-authority data — the same pattern as load_results.py,
but resolving a county name (or an explicit FIPS override for ambiguous
cases like Baltimore City vs. Baltimore County) to a County row.

CSV columns:
  state_abbr, office_type, district, election_type, party, election_date,
  is_runoff (true/false, blank=false), county_name, county_fips_override
  (blank unless the name is ambiguous), candidate_name, timestamp, votes,
  vote_pct, pct_reporting, is_final, winner (true/false, blank=unknown),
  advanced (true/false, blank=n/a), source_url

Usage:
  python -m ingestion.load_county_results path/to/county_results.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Candidate, County, ElectionType, Office, OfficeType, Race, ResultSnapshot, State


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
            f"{row['election_type']} {row.get('party')} is_runoff={is_runoff}"
        )
    return race, state


def _find_county(db, state: State, row: dict) -> County:
    if row.get("county_fips_override"):
        county = db.get(County, row["county_fips_override"].strip())
        if county is None:
            raise ValueError(f"No county with fips override {row['county_fips_override']!r}")
        return county

    name = row["county_name"].strip()
    county = (
        db.query(County)
        .filter(County.state_fips == state.fips, County.name.ilike(name))
        .first()
    )
    if county is None:
        raise ValueError(f"No county named {name!r} in {row['state_abbr']}")
    return county


def load_csv(db, csv_path: Path) -> int:
    count = 0
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {
            "state_abbr", "office_type", "election_type", "election_date", "county_name",
            "candidate_name", "timestamp", "pct_reporting", "is_final",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        for row in reader:
            race, state = _find_race(db, row)
            county = _find_county(db, state, row)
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
                    ResultSnapshot.county_fips == county.fips,
                    ResultSnapshot.timestamp == timestamp,
                )
                .first()
            )
            if existing is not None:
                continue

            db.add(ResultSnapshot(
                race_id=race.id,
                county_fips=county.fips,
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
        print(f"Loaded {n} new county-level result snapshots.")
    finally:
        db.close()
