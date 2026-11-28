from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import State, VoterRegistrationSource
from app.services import voter_registration_updater as svc


def _make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _add_state(db, fips, abbr):
    db.add(State(fips=fips, name=abbr, abbr=abbr, timezone_ids="America/New_York"))


def test_due_sources_never_checked_is_due():
    db = _make_db()
    _add_state(db, "33", "NH")
    db.add(VoterRegistrationSource(
        state_fips="33", check_interval_days=7, source_url="https://example.test", notes="test",
    ))
    db.commit()

    original_fetchers = dict(svc.FETCHERS)
    svc.FETCHERS.clear()
    svc.FETCHERS["33"] = lambda db: None
    try:
        due = svc._due_sources(db, datetime.now(timezone.utc))
        assert [s.state_fips for s in due] == ["33"]
    finally:
        svc.FETCHERS.clear()
        svc.FETCHERS.update(original_fetchers)


def test_due_sources_recently_checked_is_not_due():
    db = _make_db()
    _add_state(db, "33", "NH")
    now = datetime.now(timezone.utc)
    db.add(VoterRegistrationSource(
        state_fips="33", check_interval_days=7, source_url="https://example.test", notes="test",
        last_checked_at=now - timedelta(days=1),
    ))
    db.commit()

    original_fetchers = dict(svc.FETCHERS)
    svc.FETCHERS["33"] = lambda db: None
    try:
        due = svc._due_sources(db, now)
        assert due == []
    finally:
        svc.FETCHERS.clear()
        svc.FETCHERS.update(original_fetchers)


def test_due_sources_interval_elapsed_is_due():
    db = _make_db()
    _add_state(db, "33", "NH")
    now = datetime.now(timezone.utc)
    db.add(VoterRegistrationSource(
        state_fips="33", check_interval_days=7, source_url="https://example.test", notes="test",
        last_checked_at=now - timedelta(days=8),
    ))
    db.commit()

    original_fetchers = dict(svc.FETCHERS)
    svc.FETCHERS["33"] = lambda db: None
    try:
        due = svc._due_sources(db, now)
        assert [s.state_fips for s in due] == ["33"]
    finally:
        svc.FETCHERS.clear()
        svc.FETCHERS.update(original_fetchers)


def test_due_sources_skips_state_with_no_registered_fetcher():
    db = _make_db()
    _add_state(db, "36", "NY")
    db.add(VoterRegistrationSource(
        state_fips="36", check_interval_days=7, source_url="https://example.test", notes="test",
    ))
    db.commit()

    original_fetchers = dict(svc.FETCHERS)
    svc.FETCHERS.clear()
    try:
        due = svc._due_sources(db, datetime.now(timezone.utc))
        assert due == []
    finally:
        svc.FETCHERS.clear()
        svc.FETCHERS.update(original_fetchers)


async def test_check_all_due_updates_last_checked_and_as_of():
    db = _make_db()
    _add_state(db, "33", "NH")
    db.add(VoterRegistrationSource(
        state_fips="33", check_interval_days=7, source_url="https://example.test", notes="test",
    ))
    db.commit()

    async def fake_fetcher(db):
        return 243, 0, "2026-08-03"

    original_fetchers = dict(svc.FETCHERS)
    svc.FETCHERS.clear()
    svc.FETCHERS["33"] = fake_fetcher
    try:
        results = await svc.check_all_due(db)
        assert results == [("33", 243, 0, "2026-08-03")]
        source = db.get(VoterRegistrationSource, "33")
        assert source.last_checked_at is not None
        assert source.last_known_as_of.isoformat() == "2026-08-03"
    finally:
        svc.FETCHERS.clear()
        svc.FETCHERS.update(original_fetchers)


async def test_check_all_due_fetcher_exception_does_not_crash():
    db = _make_db()
    _add_state(db, "33", "NH")
    db.add(VoterRegistrationSource(
        state_fips="33", check_interval_days=7, source_url="https://example.test", notes="test",
    ))
    db.commit()

    async def failing_fetcher(db):
        raise RuntimeError("network is down")

    original_fetchers = dict(svc.FETCHERS)
    svc.FETCHERS.clear()
    svc.FETCHERS["33"] = failing_fetcher
    try:
        results = await svc.check_all_due(db)
        assert results == [("33", 0, 0, None)]
        source = db.get(VoterRegistrationSource, "33")
        # A failed check still records that a real attempt was made (so the
        # loop doesn't retry the same broken source every wake-up), but
        # never fabricates an as_of date for data that was never fetched.
        assert source.last_checked_at is not None
        assert source.last_known_as_of is None
    finally:
        svc.FETCHERS.clear()
        svc.FETCHERS.update(original_fetchers)


async def test_check_all_due_nothing_due_returns_empty_and_no_commit_needed():
    db = _make_db()
    _add_state(db, "33", "NH")
    now = datetime.now(timezone.utc)
    db.add(VoterRegistrationSource(
        state_fips="33", check_interval_days=7, source_url="https://example.test", notes="test",
        last_checked_at=now,
    ))
    db.commit()

    original_fetchers = dict(svc.FETCHERS)
    svc.FETCHERS["33"] = lambda db: None
    try:
        results = await svc.check_all_due(db)
        assert results == []
    finally:
        svc.FETCHERS.clear()
        svc.FETCHERS.update(original_fetchers)
