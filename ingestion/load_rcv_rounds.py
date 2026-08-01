"""Load official round-by-round ranked-choice tabulation results.

For a race that requires RCV (in this app's data: Maine primaries where no
candidate wins a first-choice majority), a single "vote share" number can't
represent the outcome — votes shift between rounds as last-place candidates
are eliminated and their ballots reallocated. This loads the actual
round-by-round tallies from a state election authority's own RCV summary
report, one row per candidate per round they were still active in.

CSV columns:
  state_abbr, office_type, district (blank unless HOUSE), party, election_date,
  round_number (1-indexed), candidate_name, candidate_party, incumbent
  (true/false), votes, source_url

A candidate's absence from round N+1 after appearing in round N means they
were eliminated after round N — that's derived at read time (see
routes_map.py), not stored as a separate flag. vote_pct is computed here as
votes / (sum of all still-active candidates' votes that round) — i.e. share
of the non-exhausted vote in that round, not the full original electorate.

Marks the touched Race as is_rcv=True, and replaces (rather than appends
to) any existing statewide (county-level unaffected) ResultSnapshot rows
for that race, since this is the authoritative, complete replacement for
whatever partial/placeholder data existed before.

Usage:
  python -m ingestion.load_rcv_rounds path/to/rcv_rounds.csv
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot, State


def _get_or_create_office(db, state: State, office_type: OfficeType, district: str | None) -> Office:
    office = (
        db.query(Office)
        .filter(Office.state_fips == state.fips, Office.type == office_type, Office.district == district)
        .first()
    )
    if office is None:
        office = Office(state_fips=state.fips, type=office_type, district=district)
        db.add(office)
        db.flush()
    return office


def _get_or_create_race(db, office: Office, party: str, election_date: date) -> Race:
    race = (
        db.query(Race)
        .filter(
            Race.office_id == office.id,
            Race.election_type == ElectionType.PRIMARY,
            Race.party == party,
            Race.is_runoff.is_(False),
            Race.election_date == election_date,
        )
        .first()
    )
    if race is None:
        race = Race(
            office_id=office.id, election_type=ElectionType.PRIMARY, party=party,
            election_date=election_date, is_runoff=False, is_rcv=True,
        )
        db.add(race)
        db.flush()
    else:
        race.is_rcv = True
    return race


def _get_or_create_candidate(db, race: Race, name: str, party: str, incumbent: bool) -> Candidate:
    candidate = db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == name).first()
    if candidate is None:
        candidate = Candidate(race_id=race.id, name=name, party=party, incumbent=incumbent)
        db.add(candidate)
        db.flush()
    return candidate


def load_csv(db, csv_path: Path) -> tuple[int, int]:
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {
            "state_abbr", "office_type", "party", "election_date", "round_number",
            "candidate_name", "candidate_party", "votes", "source_url",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV missing required columns: {missing}")
        rows = list(reader)

    # Group rows by race so we can (a) clear old statewide snapshots for a
    # race exactly once, and (b) compute each round's active-vote total.
    by_race_key: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        key = (
            row["state_abbr"].strip().upper(), row["office_type"].strip().upper(),
            (row.get("district") or "").strip() or None,
            row["party"].strip().upper(), row["election_date"].strip(),
        )
        by_race_key[key].append(row)

    races_touched = 0
    snapshots_written = 0

    for (state_abbr, office_type, district, party, election_date_str), race_rows in by_race_key.items():
        state = db.query(State).filter(State.abbr == state_abbr).first()
        if state is None:
            raise ValueError(f"Unknown state abbr {state_abbr!r}")
        office = _get_or_create_office(db, state, OfficeType(office_type), district)
        race = _get_or_create_race(db, office, party, date.fromisoformat(election_date_str))
        races_touched += 1

        # This file is the authoritative full replacement for this race's
        # statewide results — clear whatever partial/placeholder data (e.g.
        # an earlier first-choice-only snapshot) existed before. County-level
        # rows are untouched; they come from a different source (first-choice
        # township data) that this file doesn't cover.
        db.query(ResultSnapshot).filter(
            ResultSnapshot.race_id == race.id, ResultSnapshot.county_fips.is_(None)
        ).delete()

        rounds: dict[int, list[dict]] = defaultdict(list)
        for row in race_rows:
            rounds[int(row["round_number"])].append(row)
        max_round = max(rounds)
        winner_name = max(rounds[max_round], key=lambda r: int(r["votes"]))["candidate_name"].strip()

        timestamp = datetime.combine(date.fromisoformat(election_date_str), datetime.min.time(), tzinfo=timezone.utc)

        for round_number, round_rows in rounds.items():
            round_total = sum(int(r["votes"]) for r in round_rows)
            is_final_round = round_number == max_round
            for row in round_rows:
                candidate = _get_or_create_candidate(
                    db, race, row["candidate_name"].strip(), row["candidate_party"].strip(),
                    row.get("incumbent", "").strip().lower() in {"true", "1", "yes"},
                )
                votes = int(row["votes"])
                is_winner = is_final_round and row["candidate_name"].strip() == winner_name
                db.add(ResultSnapshot(
                    race_id=race.id,
                    county_fips=None,
                    candidate_id=candidate.id,
                    votes=votes,
                    vote_pct=votes / round_total if round_total else None,
                    pct_reporting=1.0,
                    timestamp=timestamp,
                    is_final=is_final_round,
                    winner=is_winner if is_final_round else None,
                    round_number=round_number,
                ))
                snapshots_written += 1

    db.commit()
    return races_touched, snapshots_written


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    init_db()
    db = SessionLocal()
    try:
        n_races, n_snapshots = load_csv(db, Path(sys.argv[1]))
        print(f"Touched {n_races} RCV races; wrote {n_snapshots} round-level result snapshots.")
    finally:
        db.close()
