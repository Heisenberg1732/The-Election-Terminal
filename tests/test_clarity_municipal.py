"""County Clarity precinct detail -> municipal results (ingestion/clarity_municipal): the assignment, matching and reconciliation rules. Offline: synthetic payloads in Clarity's own shapes."""
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race
from ingestion import clarity_municipal as cm

FIX = Path(__file__).parent / "fixtures" / "municipal"
ESSEX, GLOUCESTER = "34013", "34015"
NEWARK, MONTCLAIR = "3401351000", "3401347500"


@pytest.fixture(autouse=True)
def boundaries(monkeypatch):
    monkeypatch.setattr(cm, "state_path", lambda fips: FIX / f"{fips}.json")


def test_precinct_labels_are_assigned_to_the_municipality_they_begin_with():
    essex = cm.Municipalities("34", ESSEX)
    assert essex.assign("Newark N-1") == NEWARK                    # "N-1": a one-letter designator, not part of the name
    assert essex.assign("NEWARK W2 D3") == NEWARK
    assert essex.assign("Newark City 4-2 - Early Voting") == NEWARK
    assert essex.assign("Montclair 12-3") == MONTCLAIR             # the type word may be missing from the label
    assert essex.assign("Montclair Twp D 4") == MONTCLAIR          # ... or abbreviated
    assert essex.assign("10th Congressional District") is None      # a subtotal row is not a place
    assert essex.assign("Federal CD 11") is None
    assert cm.Municipalities("34", GLOUCESTER).assign("Franklin Township D 1") is not None


def test_a_misspelled_but_unambiguous_township_is_still_found_and_an_ambiguous_one_is_not():
    michigan = cm.Municipalities.__new__(cm.Municipalities)
    michigan.items = [{"geoid": "A", "full": "au sable township", "bare": "au sable", "types": {"township"}}, {"geoid": "B", "full": "hillyard township", "bare": "hillyard", "types": {"township"}},
                      {"geoid": "C", "full": "grand haven city", "bare": "grand haven", "types": {"city"}}, {"geoid": "D", "full": "grand haven township", "bare": "grand haven", "types": {"township"}}]
    assert michigan.assign("AUSABLE TWP 1") == "A" and michigan.assign("Hilyard") == "B"
    assert michigan.assign("City of Grand Haven, Precinct 1") == "C" and michigan.assign("Grand Haven Township, Precinct 2") == "D"
    assert michigan.assign("Grand Haven Precinct 3") is None        # city or township: refusing to guess


def test_office_types_tell_the_us_senate_from_a_state_senate_seat_and_a_governor_from_a_lieutenant_governor():
    assert cm.office_types_for("United States Senator") == {OfficeType.SENATE}
    assert cm.office_types_for("Senator in the General Assembly 32nd District") == set()
    assert cm.office_types_for("Governor and Lieutenant Governor") == {OfficeType.GOVERNOR}
    assert cm.office_types_for("Lieutenant Governor") == set()
    assert cm.office_types_for("Member of the House of Representatives (8th Congressional District)") == {OfficeType.HOUSE}
    assert cm.office_types_for("Representative in the General Assembly 51st District") == set()
    assert cm.surname("Josh Shapiro - Austin Davis") == "shapiro" and cm.surname("Cory A. Booker Jr.") == "booker"


# ---- a whole county event, from payloads in Clarity's shape --------------------------------------------------------------------------------------------------
@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all([Office(id=1, state_fips="34", type=OfficeType.SENATE), Office(id=2, state_fips="34", type=OfficeType.GOVERNOR),
                     Race(id=1, office_id=1, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3)),
                     Race(id=2, office_id=2, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3)),
                     Candidate(id=1, race_id=1, name="Alex Alpha", party="DEM"), Candidate(id=2, race_id=1, name="Blair Beta", party="REP"),
                     Candidate(id=3, race_id=2, name="Casey Gamma", party="DEM"), Candidate(id=4, race_id=2, name="Dana Delta", party="REP")])
    session.commit()
    yield session
    session.close()


def run(db, monkeypatch, summary, details):
    monkeypatch.setattr(cm, "fetch_event", lambda client, state, slug, eid: (summary, details))
    entry = {"state": "NJ", "slug": "Essex", "county": "Essex", "county_fips": ESSEX}
    return cm.county_rows(db, None, entry, {"eid": "1", "name": "2026 General Election"}, "GENERAL", {})


def contest(key, name, choices, parties, totals, tp=10, pr=10):
    return {"K": key, "C": name, "CH": choices, "P": parties, "V": totals, "TP": tp, "PR": pr}


def detail(key, areas):
    return {key: {"K": key, "P": [a for a, _ in areas], "V": [v for _, v in areas]}}


def test_a_contest_whose_municipal_sums_equal_the_county_totals_loads_with_shares_of_all_votes(db, monkeypatch):
    summary = [contest("1", "United States Senator", ["Alex Alpha", "Blair Beta", "Write-in", "Pat Public"], ["DEM", "REP", "", ""], [600, 380, 10, 10])]
    details = detail("1", [("Newark N-1", [200, 100, 3, 1]), ("Newark N-2", [100, 100, 2, 1]), ("Montclair 1-1", [300, 180, 5, 8])])
    rows, report = run(db, monkeypatch, summary, details)
    assert report[0]["status"] == "ok" and report[0]["municipalities"] == 2
    newark = {r["candidate_id"]: r for r in rows if r["geoid"] == NEWARK}
    assert newark[1]["votes"] == 300 and newark[2]["votes"] == 200 and newark[1]["total_votes"] == 507      # shares are of every vote, write-ins and an unlisted choice included
    assert all(r["is_final"] == "false" and r["source_name"].startswith("Essex County, NJ") for r in rows)


def test_a_subtotal_row_that_would_be_counted_twice_rejects_the_contest(db, monkeypatch):
    summary = [contest("1", "United States Senator", ["Alex Alpha", "Blair Beta"], ["DEM", "REP"], [300, 200])]
    details = detail("1", [("Newark N-1", [300, 200]), ("10th Congressional District", [300, 200])])        # the district subtotal also assigns nowhere ... and a duplicate Newark row would
    assert run(db, monkeypatch, summary, details)[1][0]["status"] == "ok"                                      # an unassignable subtotal row is simply ignored
    doubled = detail("1", [("Newark N-1", [300, 200]), ("Newark N-2", [300, 200])])
    rows, report = run(db, monkeypatch, summary, doubled)
    assert report[0]["status"] == "rejected" and "do not equal" in report[0]["reason"] and rows == []


def test_votes_the_county_reports_under_no_municipality_are_tolerated_only_when_tiny_and_are_disclosed(db, monkeypatch):
    summary = [contest("1", "United States Senator", ["Alex Alpha", "Blair Beta"], ["DEM", "REP"], [5003, 4999])]
    small = detail("1", [("Newark N-1", [5000, 4997]), ("Federal CD 11", [3, 2])])                              # 5 of 10,002 votes: 0.05%
    rows, report = run(db, monkeypatch, summary, small)
    assert report[0]["status"] == "ok" and report[0]["unattributed_votes"] == 5 and "excludes 5 votes" in rows[0]["source_name"]
    big = detail("1", [("Newark N-1", [4000, 4000]), ("Federal CD 11", [1003, 999])])                           # 20% of the vote is unattributed
    assert run(db, monkeypatch, summary, big)[1][0]["status"] == "rejected"


def test_a_municipality_where_an_unlisted_choice_leads_is_left_out_rather_than_shown_with_the_wrong_winner(db, monkeypatch):
    summary = [contest("1", "United States Senator", ["Alex Alpha", "Blair Beta", "Zed Unlisted"], ["DEM", "REP", "IND"], [150, 120, 400])]
    details = detail("1", [("Newark N-1", [100, 100, 10]), ("Montclair 1-1", [50, 20, 390])])                   # Zed leads Montclair and is not a candidate the app has
    rows, report = run(db, monkeypatch, summary, details)
    assert {r["geoid"] for r in rows} == {NEWARK} and report[0]["municipalities_left_out_unlisted_choice_led"] == 1


def test_two_contests_that_map_to_one_race_are_both_rejected_and_the_house_contests_are_told_apart_by_who_is_on_them(db, monkeypatch):
    db.add_all([Office(id=3, state_fips="34", type=OfficeType.HOUSE, district="08"), Office(id=4, state_fips="34", type=OfficeType.HOUSE, district="10"),
                Race(id=3, office_id=3, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3)), Race(id=4, office_id=4, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3)),
                Candidate(id=5, race_id=3, name="Eli Echo", party="DEM"), Candidate(id=6, race_id=3, name="Finn Foxtrot", party="REP"),
                Candidate(id=7, race_id=4, name="Gus Golf", party="DEM"), Candidate(id=8, race_id=4, name="Hal Hotel", party="REP")])
    db.commit()
    house = [contest("1", "Member of the House of Representatives", ["Gus Golf", "Hal Hotel"], ["DEM", "REP"], [50, 40]),                       # same title,
             contest("2", "Member of the House of Representatives", ["Eli Echo", "Finn Foxtrot"], ["DEM", "REP"], [70, 30])]                  # different people
    details = {**detail("1", [("Newark N-1", [50, 40])]), **detail("2", [("Newark N-2", [70, 30])])}
    rows, report = run(db, monkeypatch, house, details)
    assert [r["status"] for r in report] == ["ok", "ok"] and {r["race_id"] for r in rows} == {3, 4}
    again = house + [contest("3", "Member of the House of Representatives", ["Eli Echo", "Finn Foxtrot"], ["DEM", "REP"], [1, 1])]
    rows, report = run(db, monkeypatch, again, {**details, **detail("3", [("Newark N-1", [1, 1])])})
    assert [r["status"] for r in report][1:] == ["rejected", "rejected"] and 3 not in {r["race_id"] for r in rows}
