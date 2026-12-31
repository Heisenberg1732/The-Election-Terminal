"""The automatic voter-registration refresh: only a newer, believable report replaces what is held."""
from datetime import date, datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import County, CountyVoterRegistration, State
from app.services import registration_updater as updater
from app.services.registration_readers import Report


def make_db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(State(fips="10", name="Delaware", abbr="DE", timezone_ids="America/New_York"))
    for fips, name, total in (("10001", "Kent", 100000), ("10003", "New Castle", 400000)):
        db.add(County(fips=fips, state_fips="10", name=name))
        db.add(CountyVoterRegistration(county_fips=fips, registered_voters=total, dem_registered_voters=total // 2,
                                       rep_registered_voters=total // 4, as_of_date=date(2026, 10, 1), source_url="https://old.example"))
    db.commit()
    return db


def report(as_of=date(2026, 12, 1), kent=101000, extra=None):
    rows = {"KENT": (kent, 50000, 25000), "NEW CASTLE": (401000, 200000, 100000), "Grand Total": (502000, 250000, 125000), **(extra or {})}
    return Report(as_of, "https://new.example", rows, "Test report.")


def test_a_newer_report_replaces_the_figures_and_keeps_its_own_date():
    db = make_db()
    assert updater.apply_report(db, "DE", report(), date(2027, 1, 1)).startswith("updated")
    row = db.get(CountyVoterRegistration, "10001")
    assert (row.registered_voters, row.as_of_date) == (101000, date(2026, 12, 1))


def test_an_older_or_same_report_changes_nothing():
    db = make_db()
    assert updater.apply_report(db, "DE", report(as_of=date(2026, 10, 1)), date(2027, 1, 1)).startswith("unchanged")


def test_unbelievable_or_incomplete_reports_are_rejected():
    db = make_db()
    assert updater.apply_report(db, "DE", report(kent=10000), date(2027, 1, 1)).startswith("rejected")
    assert updater.apply_report(db, "DE", report(extra={"Sussex": (5, 1, 1)}), date(2027, 1, 1)).startswith("rejected")
    assert updater.apply_report(db, "DE", report(as_of=date(2027, 3, 1)), date(2027, 1, 1)).startswith("rejected")
    assert db.get(CountyVoterRegistration, "10001").registered_voters == 100000


def test_every_state_is_checked_again_just_after_new_year_eastern_time():
    before = datetime(2027, 1, 1, 4, 55, tzinfo=timezone.utc)            # 11:55 pm on 31 December in New York
    after = datetime(2027, 1, 1, 5, 5, tzinfo=timezone.utc)
    checked = datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc).isoformat()
    assert not updater.due(checked, before)
    assert updater.due(checked, after)
    assert not updater.due(after.isoformat(), datetime(2027, 1, 1, 6, 0, tzinfo=timezone.utc))
