"""Seeds real Office/Race/Candidate rows for Alaska's real 40 State House
Districts (OfficeType.STATE_HOUSE) directly from Alaska's own official
2026 Election Night Reporting feed (elections.alaska.gov/enr26/ -- see
app/services/alaska_client.py's own module docstring for the feed shape
and state_house_contests, which this reuses unchanged).

Unlike every candidate-seeding script elsewhere in this app (Ballotpedia-
sourced CSVs via load_races_candidates.py), this one has no such CSV to
read: no real reference source has ever modeled these 40 real seats in
this app before. Alaska's own official ENR feed IS itself an authoritative
real source for "who real candidates were on this real, already-certified
primary ballot, under which real party" -- at least as authoritative as
Ballotpedia for this specific real fact -- so candidates are seeded
directly from it (real names/parties, reformatted to this app's own
existing display convention via alaska_client.format_candidate_name/
format_candidate_party) rather than left unseeded.

Only the PRIMARY race's candidates are seeded here (the real, already-
certified 2026-08-18 election this feed actually describes). The GENERAL
race (2026-11-03) is created with NO candidates -- app/services/
general_candidate_derivation.py's own existing "blanket-primary top-N"
logic (already shared with live_updater.py) derives its real candidate
list automatically once this app's own results pipeline polls real
PRIMARY results for these new races, exactly the same real mechanism
Alaska's own Senate/House/Governor GENERAL races already rely on -- see
that module's own docstring. Running `python -m
ingestion.derive_general_candidates` once after this script populates
that GENERAL roster immediately rather than waiting for the next live
poll.

Idempotent re-run by design: get_or_create throughout, matching
ingestion/load_races_candidates.py's own convention.

Usage:
  python -m ingestion.load_ak_state_house_races
"""
from __future__ import annotations

import asyncio
from datetime import date

import httpx

from app.db import SessionLocal, init_db
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, State
from app.services import alaska_client

STATE_FIPS = "02"
PRIMARY_DATE = date(2026, 8, 18)
GENERAL_DATE = date(2026, 11, 3)


def _get_or_create_office(db, state: State, district: str) -> Office:
    office = (
        db.query(Office)
        .filter(Office.state_fips == state.fips, Office.type == OfficeType.STATE_HOUSE, Office.district == district)
        .first()
    )
    if office is None:
        office = Office(state_fips=state.fips, type=OfficeType.STATE_HOUSE, district=district)
        db.add(office)
        db.flush()
    return office


def _get_or_create_race(db, office: Office, election_type: ElectionType, election_date: date) -> Race:
    race = (
        db.query(Race)
        .filter(Race.office_id == office.id, Race.election_type == election_type, Race.election_date == election_date)
        .first()
    )
    if race is None:
        race = Race(
            office_id=office.id, election_type=election_type, party=None, election_date=election_date,
            is_runoff=False, status=RaceStatus.UPCOMING,
        )
        db.add(race)
        db.flush()
    return race


def _get_or_create_candidate(db, race: Race, name: str, party: str) -> tuple[Candidate, bool]:
    """Matched by name (this app's own reformatted real name), not the raw
    ENR string -- so re-running this script after a formatting tweak
    updates the same real row instead of duplicating it. Returns
    (candidate, created)."""
    candidate = db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == name).first()
    if candidate is None:
        candidate = Candidate(race_id=race.id, name=name, party=party, incumbent=False, withdrawn=False)
        db.add(candidate)
        db.flush()
        return candidate, True
    candidate.party = party
    return candidate, False


async def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        state = db.query(State).filter(State.fips == STATE_FIPS).first()
        if state is None:
            raise RuntimeError("Alaska (fips 02) not found in states table -- run app/geo seeding first")

        async with httpx.AsyncClient(timeout=20.0) as client:
            data = await alaska_client.fetch_statewide(client)
        contests = alaska_client.state_house_contests(data)
        if len(contests) != 40:
            raise RuntimeError(
                f"Expected all real 40 Alaska House District contests, found {len(contests)} -- "
                "aborting rather than seeding a real, incomplete-looking set of districts"
            )

        districts_touched = 0
        candidates_added = 0
        candidates_updated = 0

        for district_number in sorted(contests):
            contest = contests[district_number]
            office = _get_or_create_office(db, state, district_number)
            primary_race = _get_or_create_race(db, office, ElectionType.PRIMARY, PRIMARY_DATE)
            _get_or_create_race(db, office, ElectionType.GENERAL, GENERAL_DATE)

            for choice in contest.choices:
                name = alaska_client.format_candidate_name(choice.raw_name)
                party = alaska_client.format_candidate_party(choice.raw_name) or "IND"
                _candidate, created = _get_or_create_candidate(db, primary_race, name, party)
                if created:
                    candidates_added += 1
                else:
                    candidates_updated += 1
            districts_touched += 1

        db.commit()
        print(
            f"Seeded/updated {districts_touched} real Alaska State House districts "
            f"({candidates_added} candidates added, {candidates_updated} already present)."
        )
        print(
            "Run `python -m ingestion.derive_general_candidates` next to populate each district's "
            "real GENERAL race roster from these real PRIMARY results."
        )
    finally:
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
