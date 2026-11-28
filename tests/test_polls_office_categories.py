"""Polls for every kind of statewide race and for ballot measures: the /polls page groups them by race type, offers each type in the Office filter, and names a ballot measure by its number and
title. In-memory database, synthetic races."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models.election import Candidate, ElectionType, Office, OfficeType, Poll, PollResponse, Race, RaceStatus, State
from app.services import pollster_ratings


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    pollster_ratings.clear_cache()
    app.dependency_overrides[get_db] = lambda: session
    yield session
    app.dependency_overrides.pop(get_db, None)


def make(db, fips, abbr, name, office_type, candidates, district=None, title=None):
    if not db.get(State, fips):
        db.add(State(fips=fips, name=name, abbr=abbr, timezone_ids="America/New_York"))
    office = Office(type=office_type, state_fips=fips, district=district, title=title)
    db.add(office)
    db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3), status=RaceStatus.UPCOMING)
    db.add(race)
    db.flush()
    cands = {n: Candidate(race_id=race.id, name=n, party=p) for n, p in candidates}
    db.add_all(cands.values())
    db.flush()
    poll = Poll(race_id=race.id, pollster="Alpha", field_end_date=date.today(), source_url="https://example.com", sample_size=800, population="LV")
    db.add(poll)
    db.flush()
    for (n, _p), pct in zip(candidates, (0.55, 0.40)):
        db.add(PollResponse(poll_id=poll.id, candidate_id=cands[n].id, pct=pct))
    db.commit()
    return race


def test_attorney_general_secretary_of_state_lieutenant_governor_and_ballot_measures_are_listed_and_filterable(db):
    ag = make(db, "04", "AZ", "Arizona", OfficeType.ATTORNEY_GENERAL, [("Ann", "DEM"), ("Bob", "REP")])
    sos = make(db, "32", "NV", "Nevada", OfficeType.SECRETARY_OF_STATE, [("Cy", "DEM"), ("Di", "REP")])
    lg = make(db, "48", "TX", "Texas", OfficeType.LIEUTENANT_GOVERNOR, [("Ed", "REP"), ("Flo", "DEM")])
    bm = make(db, "06", "CA", "California", OfficeType.BALLOT_MEASURE, [("Yes", "YES"), ("No", "NO")], district="Proposition 40", title="One-Time Wealth Tax on Billionaires")
    html = TestClient(app).get("/polls").text
    for label in ("Attorney General", "Secretary of State", "Lieutenant Governor", "Ballot Measures"):
        assert f">{label}</option>" in html and f'polls-group-heading">{label}<' in html, label                  # a filter choice AND its own section
    assert "Proposition 40: One-Time Wealth Tax on Billionaires" in html and "Ballot Measure District" not in html
    for race in (ag, sos, lg, bm):
        assert f"/polls/{race.id}" in html
    order = [html.index(f'polls-group-heading">{g}<') for g in ("Attorney General", "Secretary of State", "Lieutenant Governor", "Ballot Measures")]
    assert order == sorted(order)                                                                              # offices first, ballot measures last


def test_a_ballot_measure_page_and_api_use_yes_and_no_and_a_title_with_its_number(db):
    bm = make(db, "06", "CA", "California", OfficeType.BALLOT_MEASURE, [("Yes", "YES"), ("No", "NO")], district="Proposition 40", title="One-Time Wealth Tax on Billionaires")
    client = TestClient(app)
    assert "California — Proposition 40: One-Time Wealth Tax on Billionaires — General" in client.get(f"/polls/{bm.id}").text
    data = client.get(f"/api/state/06/race/{bm.id}/polling").json()
    assert [c["name"] for c in data["candidates"]] == ["Yes", "No"] and data["candidates"][0]["avg_pct"] == pytest.approx(0.55)
    assert all(c["margin_of_error"] is not None for c in data["candidates"])


# ---- demographic breakdown bars -----------------------------------------------------------------------------------------------------------------------------------
def test_demographic_breakdown_segments_add_to_100_percent_and_use_exclusive_population_groups(db):
    from app.models.election import County, CountyAgeDistribution, CountyEducation, CountyEthnicity

    db.add(State(fips="01", name="Test", abbr="TS", timezone_ids="America/Chicago"))
    for fips, geom in (("01001", "{}"), ("01002", "{}"), ("01003", None)):
        db.add(County(fips=fips, state_fips="01", name=f"C{fips}", geometry_geojson=geom))
    db.flush()
    eth = dict(vintage="2019-2023", source_url="x")
    db.add(CountyEthnicity(county_fips="01001", total_population=100, white_alone=50, black_alone=20, hispanic_latino=15, asian_alone=5, american_indian_alaska_native_alone=2,
                           native_hawaiian_pacific_islander_alone=1, two_or_more_or_other=7, total_voting_age_population=80, white_alone_vap=45, black_alone_vap=25, hispanic_latino_vap=20,
                           asian_alone_vap=9, american_indian_alaska_native_alone_vap=3, native_hawaiian_pacific_islander_alone_vap=1, two_or_more_or_other_vap=30, **eth))
    db.add(CountyEthnicity(county_fips="01002", total_population=100, white_alone=30, black_alone=30, hispanic_latino=30, asian_alone=5, american_indian_alaska_native_alone=2,
                           native_hawaiian_pacific_islander_alone=1, two_or_more_or_other=2, total_voting_age_population=70, **eth))                                   # voting-age columns missing: still usable here
    db.add(CountyAgeDistribution(county_fips="01001", total_population=100, age_18_29=20, age_30_44=25, age_45_64=25, age_65_plus=10, **eth))
    db.add(CountyEducation(county_fips="01001", population_25_plus=70, no_schooling=1, grade_school=2, some_high_school=7, high_school_diploma=20, some_college=15, associate=5, bachelors=12,
                           masters=5, professional=2, doctorate=1, **eth))
    db.commit()
    client = TestClient(app)
    ethnic = client.get("/api/state/01/demographic-breakdown?category=ethnic").json()
    assert ethnic["available"] and ethnic["counties_with_data"] == 2 and ethnic["total"] == 200 and sum(s["count"] for s in ethnic["segments"]) == 200
    white = next(s for s in ethnic["segments"] if s["key"] == "white")
    assert white["count"] == 80 and white["share"] == pytest.approx(0.40) and abs(sum(s["share"] for s in ethnic["segments"]) - 1) < 1e-9     # non-Hispanic groups, a true partition
    age = client.get("/api/state/01/demographic-breakdown?category=age").json()
    assert [s["key"] for s in age["segments"]] == ["age_18_29", "age_30_44", "age_45_64", "age_65_plus"] and age["segments"][0]["share"] == pytest.approx(20 / 80)
    education = client.get("/api/state/01/demographic-breakdown?category=education").json()
    assert len(education["segments"]) == 10 and education["total"] == 70 and abs(sum(s["share"] for s in education["segments"]) - 1) < 1e-9
    assert client.get("/api/state/01/demographic-breakdown?category=socioeconomic").status_code == 400                                           # socioeconomic keeps its own maps
    assert client.get("/api/state/99/demographic-breakdown?category=age").status_code == 404
    db.query(CountyAgeDistribution).delete()
    db.commit()
    assert client.get("/api/state/01/demographic-breakdown?category=age").json()["available"] is False                                           # no data: nothing is invented
