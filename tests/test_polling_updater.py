from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import PollingRefreshState
from app.services import polling_updater as svc


def _make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_is_due_never_run_is_due():
    state = PollingRefreshState(id=1, last_run_at=None)
    assert svc.is_due(state, datetime.now(timezone.utc)) is True


def test_is_due_recently_run_is_not_due():
    now = datetime.now(timezone.utc)
    state = PollingRefreshState(id=1, last_run_at=now - timedelta(hours=1))
    assert svc.is_due(state, now) is False


def test_is_due_interval_elapsed_is_due():
    now = datetime.now(timezone.utc)
    state = PollingRefreshState(id=1, last_run_at=now - timedelta(hours=25))
    assert svc.is_due(state, now) is True


async def test_run_refresh_if_due_creates_state_row_and_runs_sweep():
    db = _make_db()
    calls = []

    def fake_sweep(state_filter, office_filter, dry_run):
        calls.append((state_filter, office_filter, dry_run))
        return {"races_checked": 3, "inserted": 2}

    summary = await svc.run_refresh_if_due(db, sweep=fake_sweep)
    assert summary == {"races_checked": 3, "inserted": 2}
    assert calls == [(None, None, False)]

    state = db.get(PollingRefreshState, 1)
    assert state is not None
    assert state.last_run_at is not None


async def test_run_refresh_if_due_skips_when_not_due():
    db = _make_db()
    now = datetime.now(timezone.utc)
    db.add(PollingRefreshState(id=1, last_run_at=now))
    db.commit()

    def fake_sweep(*args):
        raise AssertionError("sweep should not run when not due")

    summary = await svc.run_refresh_if_due(db, sweep=fake_sweep)
    assert summary is None


async def test_run_refresh_if_due_sweep_failure_still_records_last_run():
    db = _make_db()

    def failing_sweep(*args):
        raise RuntimeError("wikipedia is down")

    summary = await svc.run_refresh_if_due(db, sweep=failing_sweep)
    assert summary is None
    state = db.get(PollingRefreshState, 1)
    # A failed sweep still records that a real attempt was made (same
    # convention as voter_registration_updater's check_all_due), so a
    # persistently-broken source doesn't retry every LOOP_WAKE_INTERVAL tick.
    assert state.last_run_at is not None
