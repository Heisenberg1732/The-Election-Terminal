"""Prints a compact worklist of this cycle's editorial "key races" (Office.
is_key_race — see ingestion/key_races.csv) and their currently active
(non-withdrawn) candidates, plus the exact races_candidates.csv row shapes
needed to record a withdrawal or a new nominee.

This is a read-only reporting script, not a loader — it exists so the daily
candidate-roster-monitoring job (see .claude scheduled task / CronCreate)
has one reliable, reusable source for "what to check" instead of
re-deriving the key-race list and CSV row format from scratch by hand on
every run. Nothing here writes to the database; the monitoring job still
does its own research and edits ingestion/races_candidates.csv itself,
then runs `python -m ingestion.load_races_candidates` to apply it.

Only covers races whose GENERAL election is still upcoming (nothing to
monitor once polls have closed) and whose office actually has a settled
candidate roster already (skips a still-contested PRIMARY with no winner
yet, since "did someone withdraw" doesn't apply until there's a nominee).

Usage:
  python -m ingestion.list_key_races_for_monitoring
"""
from __future__ import annotations

from datetime import date, timezone, datetime

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State

KEY_RACE_OFFICE_TYPES = (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR)


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        today = datetime.now(timezone.utc).date()
        offices = (
            db.query(Office)
            .filter(Office.is_key_race.is_(True), Office.type.in_(KEY_RACE_OFFICE_TYPES))
            .all()
        )
        states_by_fips = {s.fips: s for s in db.query(State).all()}

        print(f"# Key races as of {today.isoformat()} — {len(offices)} offices\n")
        print(
            "# For each race below: if you find a real, well-sourced report that an\n"
            "# active candidate has withdrawn/dropped out/been replaced, append a row to\n"
            "# ingestion/races_candidates.csv (columns: state_abbr,office_type,district,\n"
            "# election_type,party,election_date,is_runoff,candidate_name,candidate_party,\n"
            "# incumbent,withdrawn,source_url):\n"
            "#   <state>,<OFFICE>,<district-or-blank>,GENERAL,,<election_date>,false,"
            "<exact existing name>,<party>,<incumbent>,true,<source_url>\n"
            "# and, if a replacement nominee is named, a second new row for them with\n"
            "# withdrawn=false. Candidate name must match the existing DB spelling EXACTLY\n"
            "# (shown below) or the withdrawal won't be matched to the right row. After\n"
            "# editing the CSV, run: python -m ingestion.load_races_candidates ingestion/races_candidates.csv\n"
        )

        n_listed = 0
        for office in sorted(offices, key=lambda o: (states_by_fips[o.state_fips].abbr, o.type.value, o.district or "")):
            state = states_by_fips[office.state_fips]
            general = (
                db.query(Race)
                .filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL)
                .first()
            )
            if general is None or general.election_date < today:
                continue
            candidates = (
                db.query(Candidate)
                .filter(Candidate.race_id == general.id, Candidate.withdrawn.is_(False))
                .all()
            )
            if len(candidates) < 2:
                continue  # no settled multi-candidate roster yet — nothing to monitor

            n_listed += 1
            district = f" district {office.district}" if office.district else ""
            print(f"## {state.abbr} {office.type.value}{district} — general election {general.election_date.isoformat()}")
            for c in candidates:
                inc = " (incumbent)" if c.incumbent else ""
                print(f"  - {c.name} ({c.party}){inc}")
            print()

        print(f"# {n_listed} key races currently have a settled roster to monitor.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
