from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import State, VoterRegistrationSource
from ingestion.load_voter_registration_sources import load_csv


def _make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _write_csv(tmp_path: Path, rows: list[str]) -> Path:
    p = tmp_path / "sources.csv"
    p.write_text("state_abbr,check_interval_days,source_url,notes\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return p


def test_load_csv_creates_new_row(tmp_path):
    db = _make_db()
    db.add(State(fips="33", name="New Hampshire", abbr="NH", timezone_ids="America/New_York"))
    db.commit()

    csv_path = _write_csv(tmp_path, ['NH,7,https://example.test/nh,"real notes"'])
    n_created, n_updated = load_csv(db, csv_path)
    assert (n_created, n_updated) == (1, 0)

    source = db.get(VoterRegistrationSource, "33")
    assert source.check_interval_days == 7
    assert source.source_url == "https://example.test/nh"


def test_load_csv_updates_existing_row_without_touching_check_history(tmp_path):
    from datetime import date, datetime, timezone

    db = _make_db()
    db.add(State(fips="33", name="New Hampshire", abbr="NH", timezone_ids="America/New_York"))
    checked_at = datetime(2026, 8, 3, tzinfo=timezone.utc)
    db.add(VoterRegistrationSource(
        state_fips="33", check_interval_days=7, source_url="https://old.example.test", notes="old",
        last_checked_at=checked_at, last_known_as_of=date(2026, 8, 3),
    ))
    db.commit()

    csv_path = _write_csv(tmp_path, ['NH,14,https://new.example.test,"updated notes"'])
    n_created, n_updated = load_csv(db, csv_path)
    assert (n_created, n_updated) == (0, 1)

    source = db.get(VoterRegistrationSource, "33")
    assert source.check_interval_days == 14
    assert source.source_url == "https://new.example.test"
    # Real refresh history (written by voter_registration_updater itself,
    # not this CSV) must survive a cadence/source-URL edit untouched.
    # SQLite (unlike Postgres) doesn't preserve tzinfo on round-trip, so
    # the read-back value is naive UTC -- compare on those terms rather
    # than assuming SQLite behaves like production Postgres here.
    assert source.last_checked_at.replace(tzinfo=timezone.utc) == checked_at
    assert source.last_known_as_of == date(2026, 8, 3)


def test_load_csv_unknown_state_raises(tmp_path):
    db = _make_db()
    csv_path = _write_csv(tmp_path, ['ZZ,7,https://example.test,"notes"'])
    try:
        load_csv(db, csv_path)
        assert False, "expected ValueError for unknown state"
    except ValueError as e:
        assert "ZZ" in str(e)
