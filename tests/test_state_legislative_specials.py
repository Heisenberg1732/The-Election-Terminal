"""A chamber with no regular 2026 election still shows the district holding a special election (Louisiana's Senate District 14), and its runoff has a results feed."""
from datetime import date
from types import SimpleNamespace as Obj

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import routes_state_legislative as sl
from app.db import Base
from app.models.election import ElectionType, Office, OfficeType, Race, State
from app.services import louisiana_results as la


def make_db(special: bool):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="22", name="Louisiana", abbr="LA", timezone_ids="America/Chicago"))
    office = Office(state_fips="22", type=OfficeType.STATE_LEG_UPPER, district="014")
    db.add(office)
    db.flush()
    db.add(Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=date(2026, 12, 12), is_runoff=True, is_special=special))
    db.commit()
    return db


def chamber(state, key):
    return next(c for c in state["chambers"] if c["key"] == key)


def test_a_special_election_puts_its_district_and_only_that_chamber_on_the_map():
    plain = sl._state_entry("22")
    merged = sl._with_special_elections(make_db(special=True), plain)
    senate = chamber(merged, "upper")
    assert (senate["seats_up"], senate["districts"], senate["special_dates"]) == (1, ["014"], ["2026-12-12"])
    assert chamber(merged, "lower")["seats_up"] == 0
    assert chamber(plain, "upper")["seats_up"] == 0      # the cached manifest is not rewritten


def test_a_race_not_marked_special_changes_nothing():
    plain = sl._state_entry("22")
    assert sl._with_special_elections(make_db(special=False), plain) == plain


def race(office_type, special, district="014"):
    return Obj(election_date=date(2026, 12, 12), is_special=special, office=Obj(state_fips="22", type=office_type, district=district))


def test_louisiana_feed_serves_the_state_senate_special_but_not_regular_legislative_seats():
    provider = la.LouisianaResultsProvider()
    assert provider.state_legislative_states() == frozenset({"22"})
    assert provider.covers_race(race(OfficeType.STATE_LEG_UPPER, True))
    assert not provider.covers_race(race(OfficeType.STATE_LEG_UPPER, False))
    assert not provider.covers_race(race(OfficeType.STATE_LEG_LOWER, True))


def test_the_senate_contest_is_matched_by_its_district_number():
    rows = [{"SpecificTitle": "State Senator -- 14th Senatorial District", "ID": "70170"},
            {"SpecificTitle": "U. S. Representative -- 5th Congressional District", "ID": "71423"}]
    assert la.match_contest(rows, race(OfficeType.STATE_LEG_UPPER, True))["ID"] == "70170"
    assert la.match_contest(rows, race(OfficeType.STATE_LEG_UPPER, True, "015")) is None
