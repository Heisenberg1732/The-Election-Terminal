from datetime import timedelta

import pytest

from app.services import uk_holborn_stpancras_updater as updater
from app.services.uk_holborn_stpancras_client import BallotResult


def _ballot(declared: bool) -> BallotResult:
    return BallotResult(
        election_date="2026-10-08",
        sopn_published=True,
        candidates_locked=True,
        declared=declared,
    )


@pytest.mark.asyncio
async def test_refresh_once_upcoming_before_poll_close(monkeypatch):
    async def fake_build():
        return _ballot(declared=False)

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    monkeypatch.setattr(
        updater, "datetime",
        type("_FakeDatetime", (), {"now": staticmethod(lambda tz=None: updater.POLL_CLOSE_UTC - timedelta(days=1))}),
    )
    interval = await updater.refresh_once()
    assert interval == updater.UPCOMING_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_live_after_poll_close_not_yet_declared(monkeypatch):
    async def fake_build():
        return _ballot(declared=False)

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    monkeypatch.setattr(
        updater, "datetime",
        type("_FakeDatetime", (), {"now": staticmethod(lambda tz=None: updater.POLL_CLOSE_UTC + timedelta(minutes=5))}),
    )
    interval = await updater.refresh_once()
    assert interval == updater.LIVE_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_final_once_declared_even_right_after_close(monkeypatch):
    async def fake_build():
        return _ballot(declared=True)

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    monkeypatch.setattr(
        updater, "datetime",
        type("_FakeDatetime", (), {"now": staticmethod(lambda tz=None: updater.POLL_CLOSE_UTC + timedelta(minutes=5))}),
    )
    interval = await updater.refresh_once()
    assert interval == updater.FINAL_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_clamps_pre_close_sleep_to_remaining_time(monkeypatch):
    # Confirmed-live bug (see improvements.txt's own "HOLBORN AND ST
    # PANCRAS" plan): a plain 6-hour UPCOMING_INTERVAL begun shortly
    # before real poll close would sleep straight PAST close, skipping
    # the switch to LIVE_INTERVAL and the whole declaration-watch window.
    # One hour before close, the real wait must be clamped to that one
    # real remaining hour, not the full 6-hour interval.
    async def fake_build():
        return _ballot(declared=False)

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    monkeypatch.setattr(
        updater, "datetime",
        type("_FakeDatetime", (), {"now": staticmethod(lambda tz=None: updater.POLL_CLOSE_UTC - timedelta(hours=1))}),
    )
    interval = await updater.refresh_once()
    assert interval == timedelta(hours=1)


@pytest.mark.asyncio
async def test_refresh_once_pre_close_sleep_never_negative_right_at_close(monkeypatch):
    # A real wake landing exactly AT (or a few seconds before) real poll
    # close must never compute a negative/huge wraparound sleep.
    async def fake_build():
        return _ballot(declared=False)

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    monkeypatch.setattr(
        updater, "datetime",
        type("_FakeDatetime", (), {"now": staticmethod(lambda tz=None: updater.POLL_CLOSE_UTC - timedelta(seconds=1))}),
    )
    interval = await updater.refresh_once()
    assert timedelta(0) <= interval <= timedelta(seconds=1)


@pytest.mark.asyncio
async def test_refresh_once_never_raises_on_fetch_failure(monkeypatch):
    async def fake_build():
        raise RuntimeError("simulated Democracy Club outage")

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    monkeypatch.setattr(
        updater, "datetime",
        type("_FakeDatetime", (), {"now": staticmethod(lambda tz=None: updater.POLL_CLOSE_UTC - timedelta(days=1))}),
    )
    interval = await updater.refresh_once()
    assert interval == updater.UPCOMING_INTERVAL
