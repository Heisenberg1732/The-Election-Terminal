"""Loads a city's election (ingestion/local_elections/*.json) into the database: the city as a `State` row, its areas (council districts, precincts or county parts) as `County` rows, the Mayor as
its GOVERNOR office, each round with results citywide and by area. A file says where its figures come from and how final they are ("providers", "reporting_basis"), when polls closed and whether
registration is known; a file without those keys is Los Angeles's.

    python -m ingestion.load_local_election ingestion/local_elections/los_angeles_2026.json [--apply]

Dry run by default. Safe to run again: rows are matched and updated, and the result rows this loader wrote are replaced. **It changes the database: run it again on the server.**

A file of an election still to come (ingestion/build_upcoming_cities.py) marks its rounds "upcoming": the city, its areas, offices, rounds and poll-close times are written, and nothing else --
who is running belongs to the declared-candidates updater and the count to the results provider, so a re-run never touches a candidate, a vote, a call or a round's status.
"""

import json
import sys
from datetime import date, datetime, time
from pathlib import Path

from app.db import SessionLocal
from app.models.election import (
    Candidate,
    County,
    CountyVoterRegistration,
    ElectionType,
    Office,
    OfficeType,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
    State,
)
from app.services import city_elections, race_calling_service
from app.services.local_places import LOCAL_PLACE_FIPS
from ingestion import portrait_manifest

LOS_ANGELES = {
    "providers": {"citywide": "Los Angeles City Clerk (certified)", "district": "Los Angeles County Registrar-Recorder (certified, by council district)"},
    "close": "20:00", "close_note": "California's statutory poll-close time (Los Angeles city elections are held with the statewide ones).",
    "registration": {"as_of": "2026-11-03", "note": "Registration at the 3 November 2026 election (county council-district bulletin)."},
    "reporting_basis": "certified",
}


def _row(db, model, **keys):
    row = db.query(model).filter_by(**keys).first()
    if row is None:
        row = model(**keys)
        db.add(row)
    return row


CANDIDATE_PARTIES = Path(__file__).with_name("city_candidate_parties.json")


def with_confirmed_parties(data: dict) -> dict:
    """The city's file with the sourced affiliations of its candidates added (city_candidate_parties.json). Kept apart from the files so rebuilding a city cannot drop them."""
    confirmed = json.loads(CANDIDATE_PARTIES.read_text(encoding="utf-8"))["cities"].get(data["fips"], {})
    on_ballot = {name for race in data["races"] for name in race.get("totals", {})}
    unknown = sorted(set(confirmed) - on_ballot)
    # A city with an election still to come may name people on that ballot, which no file holds: nothing to check them against.
    files = (json.loads(path.read_text(encoding="utf-8")) for path in Path(__file__).with_name("local_elections").glob("*.json"))
    ahead = any(race.get("upcoming") for race in data["races"]) or any(f["fips"] == data["fips"] and f.get("upcoming") for f in files)
    if unknown and on_ballot and not ahead:
        raise SystemExit(f"{data['name']}: {CANDIDATE_PARTIES.name} names people who are not on its ballots: {', '.join(unknown)}")
    built = data.get("parties") or {}
    clash = sorted(name for name, row in confirmed.items() if built.get(name, row["party"]) != row["party"])
    if clash:
        raise SystemExit(f"{data['name']}: {CANDIDATE_PARTIES.name} disagrees with the city's file about {', '.join(clash)}")
    return {**data, "parties": {**built, **{name: row["party"] for name, row in confirmed.items()}}}


def load(db, data: dict) -> dict:
    data = with_confirmed_parties(data)
    fips = data["fips"]
    if fips not in LOCAL_PLACE_FIPS:
        raise SystemExit(f"{fips} is not listed in app/services/local_places.py")
    taken = db.query(State).filter(State.abbr == data["abbr"], State.fips != fips).first()
    if taken is not None:
        raise SystemExit(f"abbreviation {data['abbr']} already belongs to {taken.name}")
    said = {key: data.get(key, LOS_ANGELES[key] if fips == "91" else None) for key in LOS_ANGELES}
    missing = [key for key in ("providers", "close", "close_note", "reporting_basis") if not said[key]]
    if missing:
        raise SystemExit(f"{data['name']}: the file does not say {', '.join(missing)}")
    citywide_provider, district_provider = said["providers"]["citywide"], said["providers"]["district"]
    close_time = time.fromisoformat(said["close"])

    state = _row(db, State, fips=fips)
    state.name, state.abbr, state.timezone_ids = data["name"], data["abbr"], data["timezone"]
    db.flush()

    for district in data["districts"]:
        county = _row(db, County, fips=district["fips"])
        county.state_fips, county.name = fips, district["name"]
        county.geometry_geojson = json.dumps({"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {}, "geometry": district["geometry"]}]}, separators=(",", ":"))
        db.flush()
        if district.get("registered_voters") is None:           # not published for this area: none is shown
            db.query(CountyVoterRegistration).filter_by(county_fips=district["fips"]).delete(synchronize_session=False)
            continue
        registration = _row(db, CountyVoterRegistration, county_fips=district["fips"])
        registration.registered_voters = district["registered_voters"]
        registration.as_of_date = date.fromisoformat(said["registration"]["as_of"])
        registration.source_url = data["sources"]["general"]
        registration.notes = said["registration"]["note"]

    office = _row(db, Office, state_fips=fips, type=OfficeType(data["office"]))
    # Who held the office going in, so a result reads as a hold or a flip like every other U.S. race: the sitting mayor's party, unless the file says ("previous_party").
    # An office with an earlier election held here keeps its record: later cycles read the winner of that election.
    held = {data["parties"].get(name) for name in data["incumbents"]} - {None}
    first_day = date(min(date.fromisoformat(spec["date"]) for spec in data["races"]).year, 1, 1)
    earlier = db.query(Race.id).filter(Race.office_id == office.id, Race.election_date < first_day).execution_options(all_election_years=True).first() if office.id else None
    if earlier is None:
        office.previous_party = data.get("previous_party") or (held.pop() if len(held) == 1 else office.previous_party)
    db.flush()

    snapshots = 0
    for spec in data["races"]:
        day = date.fromisoformat(spec["date"])
        race = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType(spec["type"]), Race.election_date == day).execution_options(all_election_years=True)
        if spec.get("upcoming"):
            partisan = data["upcoming"]["partisan"] and spec["type"] == "PRIMARY"
            for party in ("DEM", "REP") if partisan else (None,):
                if race.filter(Race.party == party).first() is None:
                    db.add(Race(office_id=office.id, election_type=ElectionType(spec["type"]), election_date=day, party=party, is_runoff=False, status=RaceStatus.UPCOMING))
            close = _row(db, PollClose, state_fips=fips, election_date=day)
            close.local_close_time, close.timezone = close_time, data["timezone"]
            close.notes = said["close_note"]
            continue
        certified = datetime.fromisoformat(spec["certified"] + "T12:00:00")
        race = race.first()
        if race is None:
            race = Race(office_id=office.id, election_type=ElectionType(spec["type"]), election_date=day)
            db.add(race)
        race.party, race.is_runoff, race.status = None, False, RaceStatus.CALLED
        race.call_basis, race.called_at, race.final_check_completed_at = "PROVIDER_FINAL", certified, certified
        db.flush()

        candidates = {}
        for name in spec["totals"]:
            candidate = _row(db, Candidate, race_id=race.id, name=name)
            candidate.party = data["parties"].get(name, "NP")
            candidate.incumbent = name in data["incumbents"]
            candidate.photo_url = portrait_manifest.canonical_for(name) or candidate.photo_url
            candidates[name] = candidate
        db.flush()

        db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.source_provider.in_([citywide_provider, district_provider])).delete(synchronize_session=False)
        units = [(None, spec["totals"])] + list(spec["districts"].items())
        for county_fips, votes in units:
            total = sum(votes.values())
            for name, count in votes.items():
                db.add(ResultSnapshot(
                    race_id=race.id, county_fips=county_fips, candidate_id=candidates[name].id, votes=count, vote_pct=count / total if total else 0.0, pct_reporting=1.0,
                    is_final=True, timestamp=certified, reporting_basis=said["reporting_basis"], source_provider=citywide_provider if county_fips is None else district_provider,
                    winner=(name == spec["winner"]) if county_fips is None and spec["winner"] else None,
                    advanced=(name in spec["advanced"]) if county_fips is None and spec["advanced"] else None,
                ))
                snapshots += 1

        close = _row(db, PollClose, state_fips=fips, election_date=day)
        close.local_close_time, close.timezone = close_time, data["timezone"]
        close.notes = said["close_note"]
    db.flush()
    return {"districts": len(data["districts"]), "races": len(data["races"]), "result_rows": snapshots}


def carry_advanced(db, data: dict) -> list[int]:
    """A first round already called for two candidates whose runoff date was not known then: now that the file states it, the runoff is created and they are carried into it."""
    if not data.get("upcoming"):
        return []
    changed: list[int] = []
    firsts = (db.query(Race).join(Office).filter(Office.state_fips == data["fips"], Race.election_type == ElectionType.PRIMARY, Race.party.is_(None), Race.status == RaceStatus.CALLED)
              .execution_options(all_election_years=True).all())
    for first in firsts:
        marks = {row.candidate_id: "advanced" for row in race_calling_service.statewide_latest_snapshots(db, first.id) if row.advanced}
        if marks:
            changed += city_elections.apply_outcome(db, first, marks)
    return changed


def main(argv: list[str]) -> None:
    apply = "--apply" in argv
    paths = [a for a in argv if a != "--apply"]
    with SessionLocal() as db:
        for path in paths:
            print(path, load(db, json.loads(Path(path).read_text(encoding="utf-8"))))
        if apply:
            db.commit()
            print("committed")
            for path in paths:
                carried = carry_advanced(db, json.loads(Path(path).read_text(encoding="utf-8")))
                if carried:
                    print(path, "runoff filled: races", carried)
        else:
            db.rollback()
            print("dry run: nothing written (add --apply)")


if __name__ == "__main__":
    main(sys.argv[1:])
