"""Maine's 2nd District 2026 ranked-choice tabulation loader: rounds, the final round as the current standing, and the call."""
import csv
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models.election import Base, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, State
from app.services import race_calling_service
from ingestion import load_maine_cd2_rcv as loader


def _db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="23", name="Maine", abbr="ME", timezone_ids="America/New_York"))
    office = Office(state_fips="23", type=OfficeType.HOUSE, district="02")
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.LIVE)
    db.add(race)
    db.flush()
    for name, party in (("Paul LePage", "REP"), ("Matthew Dunlap", "DEM"), ("Write-in", "NP")):
        db.add(Candidate(race_id=race.id, name=name, party=party))
    db.commit()
    return db, race


def test_the_final_round_is_the_current_standing_and_the_race_is_called():
    db, race = _db()
    with loader.CSV_PATH.open(newline="", encoding="utf-8") as handle:
        result = loader.load(db, list(csv.DictReader(handle)))
    assert result["rounds"] == 3 and result["winner"] == "Paul LePage"
    db.refresh(race)
    assert race.is_rcv and race.status == RaceStatus.CALLED
    current = {s.candidate.name: s for s in race_calling_service.statewide_latest_snapshots(db, race.id)}
    assert current["Paul LePage"].votes == 170890 and current["Matthew Dunlap"].votes == 165432
    assert current["Paul LePage"].round_number == 3 and current["Paul LePage"].winner is True
    assert round(current["Paul LePage"].vote_pct, 4) == 0.5081
