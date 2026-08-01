from datetime import date, datetime, timezone

import pytest

from app.models.election import ClarityElection, ElectionType, Office, OfficeType, Race
from app.services.results_provider import (
    APResultsProvider,
    ClarityResultsProvider,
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


def test_get_results_provider_defaults_to_clarity(monkeypatch):
    monkeypatch.delenv("AP_ELECTIONS_API_KEY", raising=False)
    assert isinstance(get_results_provider(), ClarityResultsProvider)


def test_get_results_provider_uses_ap_when_key_present(monkeypatch):
    monkeypatch.setenv("AP_ELECTIONS_API_KEY", "fake-key")
    assert isinstance(get_results_provider(), APResultsProvider)


class _FakeSession:
    """Minimal stand-in for a Session that only needs .query(ClarityElection).all()."""

    def __init__(self, configs):
        self._configs = configs

    def query(self, model):
        return self

    def all(self):
        return self._configs

    def close(self):
        pass


@pytest.mark.asyncio
async def test_clarity_provider_returns_none_for_unconfigured_state():
    provider = ClarityResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race())
    assert result is None


@pytest.mark.asyncio
async def test_clarity_provider_returns_none_when_no_contest_matches(monkeypatch):
    config = ClarityElection(
        state_fips="21", election_id="999999", site_code="KY",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    provider = ClarityResultsProvider(session_factory=lambda: _FakeSession([config]))

    async def fake_fetch_summary(client, site_code, election_id):
        return []  # no contests at all -> match_contest can't find anything

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    result = await provider.fetch_results(_race())
    assert result is None


@pytest.mark.asyncio
async def test_clarity_provider_maps_matched_contest_to_records(monkeypatch):
    config = ClarityElection(
        state_fips="21", election_id="999999", site_code="KY",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    provider = ClarityResultsProvider(session_factory=lambda: _FakeSession([config]))

    contest = {
        "C": "United States Senator", "TP": 100, "PR": 50,
        "CH": ["Jane Doe", "John Smith"], "V": [600, 400], "PCT": [60.0, 40.0], "W": [0, 0],
    }

    async def fake_fetch_summary(client, site_code, election_id):
        return [contest]

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    result = await provider.fetch_results(_race())

    assert result is not None
    assert [r.candidate_external_id for r in result] == ["Jane Doe", "John Smith"]
    assert [r.votes for r in result] == [600, 400]
    assert [r.vote_pct for r in result] == [0.6, 0.4]
    assert all(r.pct_reporting == 0.5 for r in result)
    assert all(r.is_final is False for r in result)  # never auto-final from this provider
