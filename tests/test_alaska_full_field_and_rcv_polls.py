"""Alaska's top-four primary and general election in the polls (the whole ballot is listed, polled or not) and ranked-choice polls (first-choice and final-round numbers kept apart).
In-memory database, synthetic races -- no real poll is invented here."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models.election import Candidate, ElectionType, Office, OfficeType, Poll, PollResponse, Race, RaceStatus, ResultSnapshot, State
from app.services import pollster_ratings, polling_service


@pytest.fixture()
def db(monkeypatch):
    monkeypatch.delenv("POLL_ACCURACY_WEIGHTING", raising=False)
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    pollster_ratings.clear_cache()
    yield session
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def make_race(db, fips, abbr, election_type, party, names):
    if not db.get(State, fips):
        db.add(State(fips=fips, name=abbr, abbr=abbr, timezone_ids="America/Anchorage"))
    office = Office(type=OfficeType.SENATE, state_fips=fips)
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=election_type, party=party, election_date=date(2026, 8, 18) if election_type == ElectionType.PRIMARY else date(2026, 11, 3),
                status=RaceStatus.UPCOMING)
    db.add(race)
    db.flush()
    cands = {}
    for name, cparty, withdrawn in names:
        cands[name] = Candidate(race_id=race.id, name=name, party=cparty, withdrawn=withdrawn)
        db.add(cands[name])
    db.commit()
    return race, cands


def add_poll(db, race, cands, pollster, shares, stage=None, sample=800, ended=None):
    poll = Poll(race_id=race.id, pollster=pollster, field_end_date=ended or date.today(), source_url="https://example.com/p", sample_size=sample, rcv_stage=stage)
    db.add(poll)
    db.flush()
    db.add_all([PollResponse(poll_id=poll.id, candidate_id=cands[name].id, pct=pct) for name, pct in shares.items()])
    db.commit()
    return poll


def test_the_alaska_general_lists_every_candidate_on_the_ballot_not_just_the_polled_two(db, client):
    race, cands = make_race(db, "02", "AK", ElectionType.GENERAL, None, [("Peltola", "DEM", False), ("Sullivan", "REP", False), ("Sullivan Jr.", "REP", False), ("Leslie", "DEM", True)])
    add_poll(db, race, cands, "Alpha", {"Peltola": 0.47, "Sullivan": 0.45})
    data = client.get(f"/api/state/02/race/{race.id}/polling").json()
    assert [c["name"] for c in data["candidates"]] == ["Peltola", "Sullivan"] and data["unpolled_candidates"] == [
        {"name": "Sullivan Jr.", "party": "REP", "photo_url": None, "withdrawn": False, "advanced": True}]    # everyone still on the ballot; a candidate who withdrew is no longer listed


def test_the_alaska_primary_lists_the_whole_field_with_the_four_who_advanced_first(db, client):
    names = [("A", "DEM", False), ("B", "REP", False), ("C", "REP", False), ("D", "DEM", False), ("E", "IND", False), ("F", "LIB", False)]
    race, cands = make_race(db, "02", "AK", ElectionType.PRIMARY, None, names)
    add_poll(db, race, cands, "Alpha", {"A": 0.5, "B": 0.4})
    for votes, name in ((500, "A"), (400, "B"), (60, "C"), (50, "D"), (30, "E"), (20, "F")):
        db.add(ResultSnapshot(race_id=race.id, candidate_id=cands[name].id, county_fips=None, votes=votes, vote_pct=votes / 1060, pct_reporting=1.0, is_final=True, timestamp=__import__("datetime").datetime(2026, 8, 31)))
    db.commit()
    data = client.get(f"/api/state/02/race/{race.id}/polling").json()
    rest = data["unpolled_candidates"]
    assert [c["name"] for c in rest] == ["C", "D", "E", "F"]                                      # ordered by the primary result
    assert [c["advanced"] for c in rest] == [True, True, False, False]                             # top four = A, B, C, D


def test_an_ordinary_race_still_lists_only_the_candidates_that_were_polled(db, client):
    race, cands = make_race(db, "33", "NH", ElectionType.GENERAL, None, [("X", "DEM", False), ("Y", "REP", False), ("Z", "LIB", False)])
    add_poll(db, race, cands, "Alpha", {"X": 0.5, "Y": 0.45})
    assert client.get(f"/api/state/33/race/{race.id}/polling").json()["unpolled_candidates"] == []


def test_ranked_choice_polls_keep_first_choice_and_final_round_apart(db, client):
    race, cands = make_race(db, "02", "AK", ElectionType.GENERAL, None, [("Peltola", "DEM", False), ("Sullivan", "REP", False), ("Sullivan Jr.", "REP", False)])
    add_poll(db, race, cands, "Alpha", {"Peltola": 0.44, "Sullivan": 0.41, "Sullivan Jr.": 0.05}, stage="FIRST_CHOICE")
    add_poll(db, race, cands, "Alpha", {"Peltola": 0.48, "Sullivan": 0.46}, stage="FINAL_ROUND")
    result = polling_service.average_polling(db, race)
    first = {c["name"]: c["avg_pct"] for c in result["averaged"]}
    final = {c["name"]: c["avg_pct"] for c in result["final_round"]}
    assert first == pytest.approx({"Peltola": 0.44, "Sullivan": 0.41, "Sullivan Jr.": 0.05}) and final == pytest.approx({"Peltola": 0.48, "Sullivan": 0.46})
    assert "Sullivan Jr." not in final and result["unpolled_candidates"] == []                      # the third candidate WAS polled (first choice)
    data = client.get(f"/api/state/02/race/{race.id}/polling").json()
    assert sorted(p["rcv_stage"] for p in data["polls"]) == ["FINAL_ROUND", "FIRST_CHOICE"] and [c["name"] for c in data["final_round"]] == ["Peltola", "Sullivan"]
    assert all(c["margin_of_error"] is not None for c in data["final_round"])


def test_untagged_polls_behave_exactly_as_before_and_report_no_final_round(db):
    race, cands = make_race(db, "33", "NH", ElectionType.GENERAL, None, [("X", "DEM", False), ("Y", "REP", False)])
    add_poll(db, race, cands, "Alpha", {"X": 0.5, "Y": 0.45})
    result = polling_service.average_polling(db, race)
    assert result["final_round"] == [] and {c["name"]: c["avg_pct"] for c in result["averaged"]} == pytest.approx({"X": 0.5, "Y": 0.45})


def test_the_poll_loader_keeps_the_two_ranked_choice_stages_as_two_polls(db, tmp_path, monkeypatch):
    from ingestion import load_polls

    db.add(State(fips="02", name="Alaska", abbr="AK", timezone_ids="America/Anchorage"))
    office = Office(type=OfficeType.SENATE, state_fips="02")
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING)
    db.add(race)
    db.flush()
    db.add_all([Candidate(race_id=race.id, name="Peltola", party="DEM"), Candidate(race_id=race.id, name="Sullivan", party="REP")])
    db.commit()
    header = "state_abbr,office_type,election_type,party,is_runoff,pollster,field_end_date,sample_size,population,source_url,candidate_name,pct,rcv_stage\n"
    rows = "".join(f"AK,SENATE,GENERAL,,false,Alpha,2026-10-01,800,LV,https://example.com/p,{n},{v},{stage}\n" for stage, n, v in (("FIRST_CHOICE", "Peltola", 0.44), ("FIRST_CHOICE", "Sullivan", 0.41), ("FINAL_ROUND", "Peltola", 0.49), ("FINAL_ROUND", "Sullivan", 0.46), ("BOGUS", "Peltola", 0.1)))
    path = tmp_path / "polls.csv"
    path.write_text(header + rows, encoding="utf-8")
    monkeypatch.setattr(load_polls, "SessionLocal", lambda: db)
    monkeypatch.setattr(load_polls, "init_db", lambda: None)
    load_polls.main(path)
    stages = sorted((p.rcv_stage or "") for p in db.query(Poll).all())
    assert stages == ["FINAL_ROUND", "FIRST_CHOICE"]                                               # two polls from one survey; the bogus stage was refused, not guessed
    load_polls.main(path)
    assert db.query(Poll).count() == 2                                                             # re-running replaces rather than duplicates


def test_polled_candidates_who_advanced_from_the_top_four_primary_are_marked_too(db, client):
    names = [("A", "DEM", False), ("B", "REP", False), ("C", "REP", False), ("D", "DEM", False), ("E", "IND", False)]
    race, cands = make_race(db, "02", "AK", ElectionType.PRIMARY, None, names)
    add_poll(db, race, cands, "Alpha", {"A": 0.5, "B": 0.4})
    for votes, name in ((500, "A"), (400, "B"), (60, "C"), (50, "D"), (30, "E")):
        db.add(ResultSnapshot(race_id=race.id, candidate_id=cands[name].id, county_fips=None, votes=votes, vote_pct=votes / 1040, pct_reporting=1.0, is_final=True, timestamp=__import__("datetime").datetime(2026, 8, 31)))
    db.commit()
    data = client.get(f"/api/state/02/race/{race.id}/polling").json()
    assert [(c["name"], c["advanced"]) for c in data["candidates"]] == [("A", True), ("B", True)]
