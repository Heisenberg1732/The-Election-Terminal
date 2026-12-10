"""The 2027 and 2028 statewide offices other than governor (lieutenant governor, attorney general, secretary of state, treasurer, auditor, ...): the CSVs
ingestion/build_us_statewide.py writes, its readers (fixtures, no network), the loader's office titles and the declared-candidates updater's seats."""
import csv
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, State
from app.services import declared_candidates_us as us
from ingestion import build_us_statewide as sw
from ingestion.build_us_2028 import primaries
from ingestion.load_races_candidates import _get_or_create_office

ROOT = Path(__file__).resolve().parents[1]
STATES = {"Kentucky": "KY", "Mississippi": "MS", "Missouri": "MO", "Washington": "WA", "Indiana": "IN", "Vermont": "VT"}


def rows(year):
    with open(ROOT / "ingestion" / f"races_candidates_{year}_statewide.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def seats(year):
    found = defaultdict(list)
    for r in rows(year):
        found[(r["state_abbr"], r["office_type"], r["office_title"])].append(r)
    return found


def test_the_2027_files_cover_the_three_states_with_the_governor_races_dates():
    by_state = defaultdict(set)
    for (abbr, office, _title), seat in seats(2027).items():
        by_state[abbr].add(office)
        assert {r["election_date"][:4] for r in seat} == {"2027"} and all(r["source_url"].startswith("https://") for r in seat)
    assert set(by_state) == {"KY", "LA", "MS"}
    assert {"ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "OTHER_STATEWIDE"} <= by_state["KY"] and "LIEUTENANT_GOVERNOR" not in by_state["KY"]      # Kentucky's runs on the governor's ticket
    assert {"LIEUTENANT_GOVERNOR", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "OTHER_STATEWIDE"} <= by_state["LA"] & by_state["MS"]
    days = {(r["state_abbr"], r["election_type"], r["party"], r["election_date"], r["is_runoff"]) for r in rows(2027)}
    assert {d for d in days if d[0] == "KY"} == {("KY", "PRIMARY", "DEM", "2027-05-18", "false"), ("KY", "PRIMARY", "REP", "2027-05-18", "false")}
    assert {d for d in days if d[0] == "LA"} == {("LA", "GENERAL", "", "2027-10-09", "false"), ("LA", "GENERAL", "", "2027-11-20", "true")}
    assert {d for d in days if d[0] == "MS"} == {("MS", "PRIMARY", "DEM", "2027-08-03", "false"), ("MS", "PRIMARY", "REP", "2027-08-03", "false")}


def test_every_2027_and_2028_race_day_has_a_poll_close_time():
    for year in (2027, 2028):
        with open(ROOT / "ingestion" / f"election_calendar_{year}.csv", encoding="utf-8") as f:
            known = {(c["state_abbr"], c["election_date"]) for c in csv.DictReader(f)}
        assert {(r["state_abbr"], r["election_date"]) for r in rows(year)} <= known


def test_2028_has_the_seats_the_national_articles_list():
    found = seats(2028)
    states = lambda office, title="": {abbr for (abbr, o, t) in found if o == office and (not title or title in t)}
    assert states("ATTORNEY_GENERAL") == {"IN", "MO", "MT", "NC", "OR", "PA", "UT", "VT", "WA", "WV"}          # ten, as "2028 United States elections" says
    assert states("SECRETARY_OF_STATE") == {"MO", "MT", "NC", "OR", "VT", "WA", "WV"}
    assert states("LIEUTENANT_GOVERNOR") == {"DE", "MO", "NC", "VT", "WA"}                                      # Indiana's, Montana's, Utah's and North Dakota's run on the governor's ticket
    assert all(t for (_a, o, t) in found if o == "OTHER_STATEWIDE") and all(not t for (_a, o, t) in found if o != "OTHER_STATEWIDE")
    assert all(r["incumbent"] != "true" for seat in found.values() for r in seat if r["office_type"] == "ATTORNEY_GENERAL")      # nobody is named as holding a 2028 AG seat


def test_2028_seats_are_nominated_where_the_governors_are():
    found = primaries()
    for (abbr, office, _title), seat in seats(2028).items():
        primary = [r for r in seat if r["election_type"] == "PRIMARY"]
        general = [r for r in seat if r["election_type"] == "GENERAL"]
        assert general and {r["election_date"] for r in general} == {"2028-11-07"}
        if (abbr, office) in sw.CONVENTION:
            assert not primary                  # nominated at a convention, not at a primary
            continue
        assert primary and {r["election_date"] for r in primary} == {found[abbr]["election_date"]}
        assert {r["party"] for r in primary} == ({"DEM", "REP"} if found[abbr]["system"] == "PARTISAN" else {""})
        assert all(r["candidate_party"] == r["party"] for r in primary if r["party"] and r["candidate_name"])


def test_nobody_is_listed_twice_for_a_seat():
    for year in (2027, 2028):
        names = Counter((r["state_abbr"], r["office_type"], r["office_title"], r["election_type"], r["party"], r["election_date"], r["candidate_name"]) for r in rows(year) if r["candidate_name"])
        assert not names or max(names.values()) == 1


SUMMARY = """== Race summary ==
{| class="wikitable sortable"
! State
! State Treasurer
|-
! [[2028 Vermont State Treasurer election|Vermont]]
| {{sortname|Mike|Pieciak}}
| {{party shading/Text/Democratic}}
| Incumbent running
| {{plainlist |
*{{Party stripe|Republican Party (US)}}Pat Example (Republican)<ref name=x/>
}}
|-
! [[#Guam|Guam]]
| {{sortname|Some|Body}}
| TBD
|}
"""


def test_a_list_gives_each_states_incumbent_candidates_and_office_title():
    found = sw.read_list(2028, "STATE_TREASURER", STATES | {"Vermont": "VT"}, text=SUMMARY)
    assert found == [{"state": "VT", "incumbent": "Mike Pieciak", "candidates": [("Pat Example", "REP")], "source": sw.WIKI + "2028_United_States_state_treasurer_elections",
                      "title": "Vermont State Treasurer", "kind": "STATE_TREASURER"}]          # Guam is not a state: left out


def test_the_2028_attorney_general_seats_are_refused_when_the_count_does_not_match_the_main_article():
    last = "== Race summary ==\n{|\n|-\n! [[2024 Indiana Attorney General election|Indiana]]\n| x\n|-\n! [[2024 Missouri Attorney General election|Missouri]]\n| x\n|}\n"
    assert [s["state"] for s in sw.attorneys_general_2028(STATES, main="Two states will be holding Attorney general elections.", last=last)] == ["IN", "MO"]
    with pytest.raises(RuntimeError):
        sw.attorneys_general_2028(STATES, main="Ten states will be holding Attorney general elections.", last=last)
    with pytest.raises(RuntimeError):
        sw.attorneys_general_2028(STATES, main="nothing useful", last=last)


def test_other_statewide_offices_come_from_the_state_article_headings_only():
    article = ("== Governor ==\n== Commissioner of Agriculture ==\nIncumbent Republican commissioner [[Jane Roe]] was elected.\n=== Republican primary ===\n"
               "===== Declared =====\n*[[Jane Roe]], incumbent\n== Public Service Commission ==\n{{main|2027 Mississippi Public Service Commission election}}\n")
    found = sw.extra_offices(2027, "KY", "Kentucky", text=article)
    assert [(o["title"], o["incumbent"], o["candidates"]) for o in found] == [("Kentucky Commissioner of Agriculture", "Jane Roe", [("Jane Roe", "REP")])]


def test_a_seat_reuses_the_office_title_its_2026_race_has():
    races = [{"state": "VT", "title": "Vermont State Treasurer", "kind": "STATE_TREASURER"}, {"state": "PA", "title": "Pennsylvania State Treasurer", "kind": "STATE_TREASURER"},
             {"state": "KY", "title": "Kentucky State Treasurer", "kind": "STATE_TREASURER"}]
    sw.resolve_titles(races, {"VT": ["Vermont Treasurer"], "PA": ["Pennsylvania Supreme Court Retention", "Pennsylvania Treasurer"], "KY": ["Kentucky Treasurer", "Kentucky Treasurer Special"]})
    assert [r["title"] for r in races] == ["Vermont Treasurer", "Pennsylvania Treasurer", "Kentucky State Treasurer"]          # two candidates for the title: no guess


def database():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False)()
    db.add(State(fips="50", name="Vermont", abbr="VT", timezone_ids="America/New_York"))
    db.commit()
    db.info["election_year"] = 2028
    return db


def test_the_loader_keeps_a_states_other_statewide_offices_apart_by_title():
    db = database()
    state = db.query(State).one()
    treasurer = _get_or_create_office(db, state, OfficeType.OTHER_STATEWIDE, None, "Vermont State Treasurer")
    auditor = _get_or_create_office(db, state, OfficeType.OTHER_STATEWIDE, None, "Vermont State Auditor")
    assert treasurer.id != auditor.id and treasurer.title == "Vermont State Treasurer"
    assert _get_or_create_office(db, state, OfficeType.OTHER_STATEWIDE, None, "Vermont State Treasurer").id == treasurer.id
    attorney = _get_or_create_office(db, state, OfficeType.ATTORNEY_GENERAL, None)
    assert _get_or_create_office(db, state, OfficeType.ATTORNEY_GENERAL, None).id == attorney.id and attorney.title is None


def test_the_updater_keeps_a_treasurer_seat_from_its_national_list():
    db = database()
    db.add_all([Office(id=1, type=OfficeType.OTHER_STATEWIDE, state_fips="50", title="Vermont State Treasurer"),
                Office(id=2, type=OfficeType.OTHER_STATEWIDE, state_fips="50", title="Vermont Supreme Court Justice Retention"),
                Office(id=3, type=OfficeType.OTHER_STATEWIDE, state_fips="50", title="Vermont State Auditor")])
    db.add_all([Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=date(2028, 8, 8)),
                Race(id=2, office_id=1, election_type=ElectionType.PRIMARY, party="REP", election_date=date(2028, 8, 8)),
                Race(id=3, office_id=2, election_type=ElectionType.GENERAL, election_date=date(2028, 11, 7))])
    db.commit()
    assert [us.seat_id(o) for o in db.query(Office).order_by(Office.id)] == ["STATE_TREASURER", None, "STATE_AUDITOR"]      # a judge's retention is not a seat it keeps
    found = us.Listing(complete=True, incumbent="Mike Pieciak")
    found.add("Mike Pieciak", "DEM")
    found.add("Pat Example", "REP")
    changes = us.write_races(db, 2028, {("VT", OfficeType.OTHER_STATEWIDE, "STATE_TREASURER"): found}, date(2026, 12, 9), {})
    db.commit()
    assert sorted(changes) == ["+ VT OTHER_STATEWIDE STATE_TREASURER PRIMARY DEM: Mike Pieciak (DEM)", "+ VT OTHER_STATEWIDE STATE_TREASURER PRIMARY REP: Pat Example (REP)"]
    assert db.query(Candidate).filter(Candidate.name == "Mike Pieciak").one().incumbent is True
