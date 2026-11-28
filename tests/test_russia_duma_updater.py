from datetime import date

import pytest

from app.services import russia_duma_updater as updater
from app.services.russia_duma_client import Candidate, Constituency


def _constituency(number: int, with_votes: bool) -> Constituency:
    return Constituency(
        number=number, name=f"District {number}", region="Test Region", is_disputed_territory=False,
        candidates=[
            Candidate(
                party="Единая Россия", name="Candidate A", status="зарегистрирован",
                withdrawn=False, smart_voting_endorsed=False,
                votes=1000 if with_votes else None, pct=55.0 if with_votes else None,
            ),
        ],
    )


class _FakeDate(date):
    _today = date(2026, 9, 14)

    @classmethod
    def today(cls):
        return cls._today


@pytest.mark.asyncio
async def test_refresh_once_upcoming_before_voting_starts(monkeypatch):
    async def fake_build():
        return [_constituency(1, with_votes=False)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 14)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.UPCOMING_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_live_during_voting_window(monkeypatch):
    async def fake_build():
        return [_constituency(1, with_votes=False)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 19)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.LIVE_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_live_during_grace_window_even_with_votes(monkeypatch):
    async def fake_build():
        return [_constituency(1, with_votes=True)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 22)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.LIVE_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_stays_live_past_grace_window_if_nothing_declared_yet(monkeypatch):
    async def fake_build():
        return [_constituency(1, with_votes=False)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 25)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.LIVE_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_final_past_grace_window_with_real_votes(monkeypatch):
    async def fake_build():
        return [_constituency(1, with_votes=True)]

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 25)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.FINAL_INTERVAL


@pytest.mark.asyncio
async def test_refresh_once_never_raises_on_fetch_failure(monkeypatch):
    async def fake_build():
        raise RuntimeError("simulated Wikipedia outage")

    monkeypatch.setattr(updater, "build_and_write_all", fake_build)
    _FakeDate._today = date(2026, 9, 14)
    monkeypatch.setattr(updater, "date", _FakeDate)
    interval = await updater.refresh_once()
    assert interval == updater.UPCOMING_INTERVAL
