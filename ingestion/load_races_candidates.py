"""Populate Office/Race/Candidate rows from a curated reference source.

Per CLAUDE.md, race/candidate data must come from a maintained reference
source (Ballotpedia export, or hand-curated + periodically verified data),
not be hardcoded — these change up to and past filing deadlines. This script
reads a CSV you maintain (see races_candidates.template.csv) and upserts it.

CSV columns:
  state_abbr, office_type (SENATE|HOUSE|GOVERNOR|OTHER_STATEWIDE), district
  (blank unless HOUSE), election_type (PRIMARY|GENERAL), party (blank unless
  a closed primary), election_date (YYYY-MM-DD), is_runoff (true/false,
  blank=false), candidate_name, candidate_party, incumbent (true/false),
  withdrawn (true/false, blank=false), source_url, office_title (optional; the
  name of an OTHER_STATEWIDE office such as "Vermont State Treasurer"), is_special (true/false,
  blank=false -- a genuine special-election nomination process filling a
  mid-cycle vacancy, e.g. South Carolina's Aug 2026 Senate primary/runoff
  after its regular nominee died; see Race.is_special's own docstring)

A runoff is its own Race (matched/created by office+election_type+party+
is_runoff, not by date) — a first-round primary and its runoff never share a
row, so the app can list and select them separately.

A candidate row is only ever INSERTed once (matched by race+name); re-running
this script after editing a row does NOT update candidate_party/incumbent
on an existing candidate — except `withdrawn`, which is always synced to
the CSV on every run, so recording a dropout is as simple as flipping that
column to true and re-running (this also updates candidates the general
election derivation script created, not just ones this CSV originally
added).

Usage:
  python -m ingestion.load_races_candidates path/to/races_candidates.csv
"""
from __future__ import annotations

import csv
import sys
from datetime import date
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State


def _get_or_create_office(db, state: State, office_type: OfficeType, district: str | None, title: str | None = None) -> Office:
    query = db.query(Office).filter(Office.state_fips == state.fips, Office.type == office_type, Office.district == district)
    if title:
        query = query.filter(Office.title == title)      # a state has several OTHER_STATEWIDE offices (treasurer, auditor, ...): the title tells them apart
    office = query.first()
    if office is None:
        office = Office(state_fips=state.fips, type=office_type, district=district, title=title or None)
        db.add(office)
        db.flush()
    return office


def _get_or_create_race(
    db, office: Office, election_type: ElectionType, party: str | None, election_date: date, is_runoff: bool,
    is_special: bool = False,
) -> Race:
    # election_date is part of the match key (not just office+party+is_runoff)
    # so a wholly separate election for the same office+party — e.g. South
    # Carolina's special Senate primary after its regular nominee died —
    # doesn't collide with the original race. Safe here because these CSV
    # dates are typed directly as YYYY-MM-DD, no UTC-conversion ambiguity.
    race = (
        db.query(Race)
        .filter(
            Race.office_id == office.id,
            Race.election_type == election_type,
            Race.party == party,
            Race.is_runoff == is_runoff,
            Race.election_date == election_date,
        )
        .first()
    )
    if race is None:
        race = Race(
            office_id=office.id, election_type=election_type, party=party,
            election_date=election_date, is_runoff=is_runoff, is_special=is_special,
        )
        db.add(race)
        db.flush()
    return race


def load_csv(db, csv_path: Path) -> tuple[int, int, int]:
    offices_seen: set[int] = set()
    races_seen: set[int] = set()
    new_candidates = 0

    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {
            "state_abbr", "office_type", "election_type", "election_date",
            "candidate_name", "candidate_party",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")

        rows = list(reader)
        # app/db.py scopes every query to one election year (2026-and-earlier by default); a CSV of a later cycle's races (e.g. races_candidates_2027.csv)
        # must look its own year up, or re-running it would not find the races it created before and would create them again.
        years = {int(r["election_date"].strip()[:4]) for r in rows if (r.get("election_date") or "").strip()}
        if len(years) == 1 and min(years) >= 2027:
            db.info["election_year"] = min(years)

        for row in rows:
            state = db.query(State).filter(State.abbr == row["state_abbr"].strip().upper()).first()
            if state is None:
                raise ValueError(
                    f"Unknown state abbr {row['state_abbr']!r} — load states first "
                    f"(python -m app.geo.load_boundaries)"
                )

            office = _get_or_create_office(
                db, state, OfficeType(row["office_type"].strip().upper()), row.get("district") or None, (row.get("office_title") or "").strip() or None
            )
            offices_seen.add(office.id)

            race = _get_or_create_race(
                db, office,
                ElectionType(row["election_type"].strip().upper()),
                row.get("party") or None,
                date.fromisoformat(row["election_date"].strip()),
                row.get("is_runoff", "").strip().lower() in {"true", "1", "yes"},
                is_special=(row.get("is_special") or "").strip().lower() in {"true", "1", "yes"},
            )
            races_seen.add(race.id)

            if not (row["candidate_name"] or "").strip():
                continue        # a race row with no candidate yet (nobody has declared): the race exists, its candidate list is empty

            withdrawn = row.get("withdrawn", "").strip().lower() in {"true", "1", "yes"}

            existing_candidate = (
                db.query(Candidate)
                .filter(Candidate.race_id == race.id, Candidate.name == row["candidate_name"].strip())
                .first()
            )
            if existing_candidate is None:
                db.add(Candidate(
                    race_id=race.id,
                    name=row["candidate_name"].strip(),
                    party=row["candidate_party"].strip(),
                    incumbent=row.get("incumbent", "").strip().lower() in {"true", "1", "yes"},
                    withdrawn=withdrawn,
                ))
                new_candidates += 1
            elif existing_candidate.withdrawn != withdrawn:
                # The one field this script keeps live-syncing on every
                # re-run, even for a candidate it already created — see the
                # module docstring.
                existing_candidate.withdrawn = withdrawn

    db.commit()
    return len(offices_seen), len(races_seen), new_candidates


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n_offices, n_races, n_candidates = load_csv(db, Path(sys.argv[1]))
        print(f"Touched {n_offices} offices, {n_races} races; added {n_candidates} new candidates.")
    finally:
        db.close()
