from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Poll, PollResponse, Race, RaceStatus, State
from app.services.polling_service import average_polling
from ingestion.refresh_senate_key_races import classify

TODAY = date(2026, 11, 2)


@pytest.fixture
def race_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        db.add(State(fips="99", name="Test", abbr="TT", timezone_ids="America/New_York"))
        office = Office(type=OfficeType.SENATE, state_fips="99")
        db.add(office)
        db.flush()
        race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING)
        db.add(race)
        db.flush()
        candidates = [Candidate(race_id=race.id, name="A", party="REP"), Candidate(race_id=race.id, name="B", party="IND", photo_url="/b.png")]
        db.add_all(candidates)
        db.commit()
        yield db, race, candidates
    engine.dispose()


def poll(db, race, candidates, firm, gap, age=1):
    p = Poll(race_id=race.id, pollster=firm, field_end_date=TODAY - timedelta(days=age), source_url="https://example.test/poll", sample_size=1000)
    db.add(p)
    db.flush()
    for candidate, share in zip(candidates, [.47 + gap / 100, .47]):
        db.add(PollResponse(poll_id=p.id, candidate_id=candidate.id, pct=share))
    db.commit()


@pytest.mark.parametrize("gap,expected", [(2.9, True), (3.0, True), (3.1, False)])
def test_threshold_and_independent_candidates_ignore_portrait_sort_order(race_db, gap, expected):
    db, race, candidates = race_db
    poll(db, race, candidates, "Firm A", gap)
    poll(db, race, candidates, "Firm B", gap)
    result = classify(db, race, TODAY)
    assert result["is_tossup"] is expected
    assert result["candidates"][0]["name"] == "A"
    assert result["margin_pp"] == pytest.approx(gap)
    assert not race.office.is_key_race  # classification is read-only


def test_recent_window_excludes_old_and_future_polls_and_requires_two_firms(race_db):
    db, race, candidates = race_db
    poll(db, race, candidates, "Firm A", 1)
    poll(db, race, candidates, "Firm A", 1, age=2)
    poll(db, race, candidates, "Old firm", 20, age=31)
    poll(db, race, candidates, "Future firm", 20, age=-1)
    result = classify(db, race, TODAY)
    assert not result["is_tossup"] and result["pollsters"] == 1
    assert result["paired_polls"] == 2 and result["margin_pp"] == pytest.approx(1)
    assert len(average_polling(db, race)["polls"]) == 4  # existing callers unchanged


def test_withdrawn_candidate_and_no_recent_data_are_not_tossups(race_db):
    db, race, candidates = race_db
    assert not classify(db, race, TODAY)["is_tossup"]
    poll(db, race, candidates, "Firm A", 0)
    poll(db, race, candidates, "Firm B", 0)
    candidates[1].withdrawn = True
    db.commit()
    assert not classify(db, race, TODAY)["is_tossup"]
