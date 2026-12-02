"""The sidebar's Year menu: which seats can be switched between years (/api/state/{fips}/seat-years), and the 2028 presidential maps' wiring."""
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models.election import ElectionType, Office, OfficeType, Race, RaceStatus, State

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([State(fips="39", name="Ohio", abbr="OH", timezone_ids="America/New_York"), State(fips="48", name="Texas", abbr="TX", timezone_ids="America/Chicago"),
                State(fips="06", name="California", abbr="CA", timezone_ids="America/Los_Angeles")])
    db.flush()

    def seat(state, kind, when, *, district=None, special=False, senate_class=None):
        office = db.query(Office).filter_by(state_fips=state, type=kind, district=district).first()
        if office is None:
            office = Office(state_fips=state, type=kind, district=district, is_special_election=special, senate_class=senate_class)
            db.add(office)
            db.flush()
        db.add(Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=when, status=RaceStatus.UPCOMING))

    seat("39", OfficeType.SENATE, date(2026, 11, 3), special=True, senate_class="III")      # Ohio: a special in 2026 for the Class III seat, up again in 2028
    seat("39", OfficeType.SENATE, date(2028, 11, 7), special=True, senate_class="III")
    seat("06", OfficeType.SENATE, date(2026, 11, 3), senate_class="II")                      # California: its 2026 and 2028 Senate races are two different seats
    seat("06", OfficeType.SENATE, date(2028, 11, 7), senate_class="II")
    seat("48", OfficeType.HOUSE, date(2026, 11, 3), district="18")
    seat("48", OfficeType.HOUSE_SPECIAL, date(2026, 1, 31), district="18")
    seat("48", OfficeType.HOUSE_SPECIAL, date(2027, 6, 1), district="07")                  # a special in another year does not count for 2026
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)
    db.close()


def test_a_seat_that_was_a_special_in_2026_and_is_up_in_2028_can_be_switched(client):
    answer = client.get("/api/state/39/seat-years").json()
    assert answer["senate"] == [{"year": 2026, "special": True, "label": "2026 Special"}, {"year": 2028, "special": False, "label": "2028"}]
    assert client.get("/api/state/39/seat-years", headers={"X-Election-Year": "2028"}).json() == answer       # the same answer whichever cycle is showing


def test_other_states_senate_races_are_different_seats(client):
    assert client.get("/api/state/06/seat-years").json()["senate"] is None


def test_a_district_with_a_special_in_2026_is_named_as_such(client):
    assert client.get("/api/state/48/seat-years").json()["house"] == {"specials": ["4818"]}
    assert client.get("/api/state/39/seat-years").json()["house"] == {"specials": []}


def test_an_unknown_state_is_refused(client):
    assert client.get("/api/state/99/seat-years").status_code == 404
    assert client.get("/api/state/abc/seat-years").status_code == 404


def test_front_end_wiring():
    base = (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    assert 'id="nav-dropdown-presidential"' in base and "Presidential Election Maps" in base and "Other Election Maps" in base
    for office in ("PRES_GENERAL", "PRES_DEM_PRIMARY", "PRES_REP_PRIMARY"):
        assert f'data-office="{office}"' in base
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert "body.us-2028-mode #nav-dropdown-presidential { display: block; }" in css and '.nav-label-2028 { display: none; }' in css
    assert ':not([data-office^="PRES_"])' in css                                                  # the 2028 menu rule must not hide the presidential links
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "const PRESIDENTIAL_MAPS" in js and "function syncTerritoryInsets" in js and 'territories: true' in js
    assert js.count("territories: true") == 2 and js.count("territories: false") == 1                # the two primaries have territory boxes, the general election does not
    assert "syncSeatYearToggle" in js
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert 'id="nav-dropdown-seat-year"' in html and 'id="seat-year-toggle"' not in html and "js/seat_year.js" in html
    years = (ROOT / "app" / "static" / "js" / "seat_year.js").read_text(encoding="utf-8")
    assert '"2026 Regular" : "2026"' in years and '"2026 Special"' in years and "label: \"2028\"" in years
