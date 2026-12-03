"""The U.S. polls pages of each cycle: 2027 and 2028 exist, hold no 2026 polls, name their calendar, and share the one Poll Grading page."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.main import app
from app.models.election import ElectionType, Office, OfficeType, Race, RaceStatus, State


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="21", name="Kentucky", abbr="KY", timezone_ids="America/New_York"))
    db.flush()
    for kind, when in ((OfficeType.GOVERNOR, date(2027, 11, 2)), (OfficeType.SENATE, date(2028, 11, 7)), (OfficeType.HOUSE, date(2028, 11, 7))):
        office = Office(state_fips="21", type=kind, district="01" if kind == OfficeType.HOUSE else None)
        db.add(office)
        db.flush()
        db.add(Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=when, status=RaceStatus.UPCOMING))
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)
    db.close()


def test_later_cycles_have_their_own_empty_polls_page(client):
    for year, groups in (("2027", ["Governor"]), ("2028", ["President", "Senate", "House"])):
        page = client.get(f"/polls?year={year}").text
        assert f"<h1>{year} Polls</h1>" in page and f"No {year} polls have been added yet." in page
        for group in groups:
            assert f'data-calendar-group="{group}' in page or f'data-calendar-group="U.S. {group}' in page, (year, group)
        assert "Generic Congressional Ballot" not in page                       # 2026's national polls stay on 2026's page
        assert f'href="/polls?year={year}"' in page                              # the Polls menu's "Election Polls" stays in that cycle


def test_every_cycle_offers_the_year_menu_and_the_one_poll_grading_page(client):
    for url in ("/polls", "/polls?year=2027", "/polls?year=2028", "/polls?year=1999"):
        page = client.get(url).text
        assert 'id="nav-dropdown-poll-year"' in page and 'href="/polls/grading"' in page, url
        assert 'href="/polls?year=2027"' in page and 'href="/polls?year=2028"' in page
    assert "Year: 2026" in client.get("/polls?year=1999").text                    # an unknown year is 2026
    assert 'id="nav-dropdown-poll-year"' not in client.get("/polls/grading").text   # grading is cumulative: no year of its own
