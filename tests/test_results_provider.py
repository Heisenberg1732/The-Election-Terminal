from datetime import datetime, timezone

import pytest

from app.models.election import ElectionType, Office, OfficeType, Race
from app.services.results_provider import (
    APResultsProvider,
    MockResultsProvider,
    RaceResultRecord,
    UnavailableResultsProvider,
    get_results_provider,
)


def _race() -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.GENERAL, party=None,
                election_date=None)
    race.office = Office(state_fips="21", type=OfficeType.SENATE)
    return race


@pytest.mark.asyncio
async def test_unavailable_provider_returns_none():
    provider = UnavailableResultsProvider()
    result = await provider.fetch_results(_race())
    assert result is None


@pytest.mark.asyncio
async def test_mock_provider_returns_canned_data():
    record = RaceResultRecord(
        candidate_external_id="Jane Doe",
        county_fips=None,
        votes=1000,
        vote_pct=0.55,
        pct_reporting=0.8,
        is_final=False,
        timestamp=datetime.now(timezone.utc),
    )
    provider = MockResultsProvider(canned={1: [record]})
    result = await provider.fetch_results(_race())
    assert result == [record]


@pytest.mark.asyncio
async def test_mock_provider_returns_none_for_unknown_race():
    provider = MockResultsProvider()
    assert await provider.fetch_results(_race()) is None


def test_ap_provider_requires_api_key():
    with pytest.raises(ValueError):
        APResultsProvider("")


@pytest.mark.asyncio
async def test_ap_provider_not_implemented_without_full_integration():
    provider = APResultsProvider("fake-key")
    with pytest.raises(NotImplementedError):
        await provider.fetch_results(_race())


def test_get_results_provider_defaults_to_unavailable(monkeypatch):
    monkeypatch.delenv("AP_ELECTIONS_API_KEY", raising=False)
    assert isinstance(get_results_provider(), UnavailableResultsProvider)


def test_get_results_provider_uses_ap_when_key_present(monkeypatch):
    monkeypatch.setenv("AP_ELECTIONS_API_KEY", "fake-key")
    assert isinstance(get_results_provider(), APResultsProvider)
