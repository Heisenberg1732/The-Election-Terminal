from datetime import date

import pytest

from app.services import morocco_updater as updater
from app.services.morocco_client import PartyResult


def _party(number: int, declared: bool) -> PartyResult:
    return PartyResult(
        number=number, name=f"Party {number}", leader="Leader",
        regional_votes=1000 if declared else None, regional_seats=5 if declared else None,
        local_votes=2000 if declared else None, local_seats=10 if declared else None,
        total_seats=15 if declared else None, seat_change=1 if declared else None,
    )


class _FakeDate(date):
    _today = date(2026, 9, 15)

    @classmethod
    def today(cls):
        return cls._today


@pytest.mark.asyncio
async def test_refresh_once_upcoming_before_voting_day(monkeypatch):
    async def fake_build():
        return [_party(1, declared=False)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 15)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.UPCOMING_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_live_on_voting_day(monkeypatch):
    async def fake_build():
        return [_party(1, declared=False)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 23)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.LIVE_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_stays_live_past_grace_window_if_nothing_declared_yet(monkeypatch):
    async def fake_build():
        return [_party(1, declared=False)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 29)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.LIVE_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_final_past_grace_window_with_real_seats(monkeypatch):
    async def fake_build():
        return [_party(1, declared=True)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 29)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.FINAL_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_never_raises_on_fetch_failure(monkeypatch):
    async def fake_build():
        raise RuntimeError("simulated Wikipedia outage")

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 15)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.UPCOMING_INTERVAL
