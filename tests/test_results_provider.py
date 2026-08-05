from datetime import date, datetime, timezone

import httpx
import pytest

from app.models.election import (
    ClarityCountyElection,
    ClarityElection,
    County,
    ElectionType,
    EnhancedVotingElection,
    Office,
    OfficeType,
    Race,
)
from app.services.results_provider import (
    APResultsProvider,
    ClarityResultsProvider,
    CompositeResultsProvider,
    EnhancedVotingResultsProvider,
    KansasResultsProvider,
    MichiganCountyResultsProvider,
    MockResultsProvider,
    RaceResultRecord,
    UnavailableResultsProvider,
    get_results_provider,
)


def _race(state_fips="21", party=None, office_type=OfficeType.SENATE, district=None) -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.GENERAL, party=party,
                election_date=None)
    race.office = Office(state_fips=state_fips, type=office_type, district=district)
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


def test_get_results_provider_defaults_to_composite_not_ap(monkeypatch):
    monkeypatch.delenv("AP_ELECTIONS_API_KEY", raising=False)
    assert not isinstance(get_results_provider(), APResultsProvider)


def test_get_results_provider_uses_ap_when_key_present(monkeypatch):
    monkeypatch.setenv("AP_ELECTIONS_API_KEY", "fake-key")
    assert isinstance(get_results_provider(), APResultsProvider)


class _FakeSession:
    """Minimal stand-in for a Session that only needs .query(Model)[.join(...)][.filter(...)].all() —
    join/filter are no-ops that just return self so both the simple
    (ClarityElection/EnhancedVotingElection) and chained
    (MichiganCountyResultsProvider's join+filter) query patterns work
    against the same preset list."""

    def __init__(self, configs):
        self._configs = configs

    def query(self, model):
        return self

    def join(self, *args, **kwargs):
        return self

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return self._configs

    def close(self):
        pass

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


# ---------- EnhancedVotingResultsProvider ----------

@pytest.mark.asyncio
async def test_enhanced_voting_provider_returns_none_for_unconfigured_state():
    provider = EnhancedVotingResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="51"))
    assert result is None


@pytest.mark.asyncio
async def test_enhanced_voting_provider_prefers_matching_party_config(monkeypatch):
    rep_config = EnhancedVotingElection(
        state_fips="51", base_url="https://example.com/api/elections/virginia",
        election_id="rep-primary", party="REP",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    dem_config = EnhancedVotingElection(
        state_fips="51", base_url="https://example.com/api/elections/virginia",
        election_id="dem-primary", party="DEM",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    provider = EnhancedVotingResultsProvider(session_factory=lambda: _FakeSession([rep_config, dem_config]))

    seen_election_ids = []

    async def fake_fetch_ballot_items(client, base_url, election_id):
        seen_election_ids.append(election_id)
        return [{
            "name": [{"languageId": "en", "text": "Member, United States Senate"}],
            "voteTotal": 100,
            "reportingStatus": {"reportingUnits": 1, "totalUnits": 1},
            "summaryResults": {"ballotOptions": [
                {"name": [{"languageId": "en", "text": "Candidate A"}], "voteCount": 100, "isWinner": None},
            ]},
        }]

    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_items", fake_fetch_ballot_items
    )
    result = await provider.fetch_results(_race(state_fips="51", party="REP"))

    assert seen_election_ids == ["rep-primary"]  # only the matching-party config was tried
    assert result is not None
    assert result[0].candidate_external_id == "Candidate A"


@pytest.mark.asyncio
async def test_enhanced_voting_provider_returns_none_when_no_contest_matches(monkeypatch):
    config = EnhancedVotingElection(
        state_fips="53", base_url="https://example.com/api/elections/washington",
        election_id="20260804", party=None,
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    provider = EnhancedVotingResultsProvider(session_factory=lambda: _FakeSession([config]))

    async def fake_fetch_ballot_items(client, base_url, election_id):
        return []

    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_items", fake_fetch_ballot_items
    )
    result = await provider.fetch_results(_race(state_fips="53"))
    assert result is None


# ---------- KansasResultsProvider ----------

@pytest.mark.asyncio
async def test_kansas_provider_returns_none_for_non_kansas_race():
    provider = KansasResultsProvider()
    result = await provider.fetch_results(_race(state_fips="51"))
    assert result is None


@pytest.mark.asyncio
async def test_kansas_provider_fetches_and_matches(monkeypatch):
    provider = KansasResultsProvider()

    html = """
    <div class='race'><div class='container-md'>
    <div class='row race-heading'><div class='col-11'><h3>United States Senate (R)</h3></div></div>
    <div class='row race-subheading'><div class='col-6'><p>Precincts Reporting: 10 of 4150</p></div></div>
    <div class='race-candidate-list'>
    <div class='row'><div class='col-6'><p>Roger Marshall</p></div><div class='col-2'><p>500</p></div><div class='col-1'><p>100%</p></div></div>
    </div>
    </div></div>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html)

    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(_race(state_fips="20", party="REP"))

    assert result is not None
    assert result[0].candidate_external_id == "Roger Marshall"
    assert result[0].votes == 500


# ---------- MichiganCountyResultsProvider ----------

@pytest.mark.asyncio
async def test_michigan_provider_returns_none_for_non_michigan_race():
    provider = MichiganCountyResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="51"))
    assert result is None


@pytest.mark.asyncio
async def test_michigan_provider_returns_none_when_unconfigured():
    provider = MichiganCountyResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="26"))
    assert result is None


@pytest.mark.asyncio
async def test_michigan_provider_returns_per_county_records_not_a_fake_statewide_row(monkeypatch):
    county = County(fips="26049", name="Genesee", state_fips="26")
    config = ClarityCountyElection(
        county_fips="26049", site_code="126773", election_id="377694",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    config.county = county
    provider = MichiganCountyResultsProvider(session_factory=lambda: _FakeSession([config]))

    async def fake_fetch_county_summary(client, state_abbr, county_name, site_code, election_id):
        assert state_abbr == "MI"
        assert county_name == "Genesee"
        return [
            # "C" deliberately doesn't spell out the party (mirrors Ottawa
            # County's real, verified naming, which differs from Genesee's
            # "DEM- ..." convention) -- only "P" reliably distinguishes them.
            {"C": "United States Senator", "P": ["DEM"], "TP": 142, "PR": 10, "CH": ["A"], "V": [50], "PCT": [100.0], "W": [0]},
            {"C": "United States Senator", "P": ["REP"], "TP": 142, "PR": 10, "CH": ["B"], "V": [80], "PCT": [100.0], "W": [0]},
        ]

    monkeypatch.setattr(
        "app.services.results_provider.clarity_client.fetch_county_summary", fake_fetch_county_summary
    )
    result = await provider.fetch_results(_race(state_fips="26", party="DEM"))

    assert result is not None
    assert len(result) == 1
    assert result[0].candidate_external_id == "A"
    assert result[0].county_fips == "26049"  # never a fabricated statewide (None) row from partial data


# ---------- CompositeResultsProvider ----------

@pytest.mark.asyncio
async def test_composite_provider_tries_each_until_one_succeeds():
    record = RaceResultRecord(
        candidate_external_id="Jane Doe", county_fips=None, votes=1, vote_pct=1.0,
        pct_reporting=1.0, is_final=False, timestamp=datetime.now(timezone.utc),
    )
    provider = CompositeResultsProvider([
        UnavailableResultsProvider(),
        MockResultsProvider(canned={1: [record]}),
    ])
    result = await provider.fetch_results(_race())
    assert result == [record]


@pytest.mark.asyncio
async def test_composite_provider_returns_none_when_all_providers_come_up_empty():
    provider = CompositeResultsProvider([UnavailableResultsProvider(), UnavailableResultsProvider()])
    result = await provider.fetch_results(_race())
    assert result is None


def test_get_results_provider_defaults_to_composite(monkeypatch):
    monkeypatch.delenv("AP_ELECTIONS_API_KEY", raising=False)
    assert isinstance(get_results_provider(), CompositeResultsProvider)
