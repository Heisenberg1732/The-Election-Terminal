import json
from datetime import date, datetime, timezone

import httpx
import pytest

from app.models.election import (
    Candidate,
    ClarityCountyElection,
    ClarityElection,
    County,
    ElectionType,
    EnhancedVotingElection,
    Office,
    OfficeType,
    Race,
)
from app.services import (
    alaska_client, california_client, florida_client, massachusetts_client, wyoming_client,
)
from app.services.results_provider import (
    APResultsProvider,
    AlaskaResultsProvider,
    CaliforniaResultsProvider,
    WyomingResultsProvider,
    ClarityResultsProvider,
    CompositeResultsProvider,
    DelawareResultsProvider,
    EnhancedVotingResultsProvider,
    FloridaResultsProvider,
    GeorgiaResultsProvider,
    KansasResultsProvider,
    MassachusettsResultsProvider,
    MichiganCountyResultsProvider,
    MockResultsProvider,
    NbcSouthCarolinaSenateSpecialResultsProvider,
    NewHampshireResultsProvider,
    OklahomaResultsProvider,
    RaceResultRecord,
    RhodeIslandResultsProvider,
    UnavailableResultsProvider,
    get_results_provider,
)


def _race(state_fips="21", party=None, office_type=OfficeType.SENATE, district=None,
          election_type=None, election_date=None) -> Race:
    election_type = election_type or (ElectionType.GENERAL if election_date == date(2026, 11, 3) else ElectionType.PRIMARY)
    race = Race(id=1, office_id=1, election_type=election_type, party=party,
                election_date=election_date)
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

    def options(self, *_loader_options):
        return self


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
    race = _race()
    race.candidates = [Candidate(name="Jane Doe", party="REP"), Candidate(name="John Smith", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert [r.candidate_external_id for r in result] == ["Jane Doe", "John Smith"]
    assert [r.votes for r in result] == [600, 400]
    assert [r.vote_pct for r in result] == [0.6, 0.4]
    assert all(r.pct_reporting == 0.5 for r in result)
    assert all(r.is_final is False for r in result)  # never auto-final from this provider


@pytest.mark.asyncio
async def test_clarity_provider_rejects_stale_contest_with_more_candidates_than_race(monkeypatch):
    # Real regression this guards (2026-08-25, South Carolina): a runoff
    # race's own Clarity site can keep serving its first round's contest
    # verbatim (same site_code/election_id/contest identity, no version or
    # round marker) right up through the runoff's own election day.
    # match_contest matches by office+party alone, so it still resolves to
    # that stale contest; match_candidate would then quietly pick out just
    # the runoff's own two finalists' OLD first-round tallies from it,
    # read as a complete, current result. A genuine contest for this race
    # can never legitimately list more candidates than this race's own
    # already-ingested Candidate rows, so a contest with more should be
    # rejected outright rather than partially matched.
    config = ClarityElection(
        state_fips="45", election_id="127017", site_code="SC",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    provider = ClarityResultsProvider(session_factory=lambda: _FakeSession([config]))

    stale_first_round_contest = {
        "C": "U.S.  Senate  - REP", "TP": 46, "PR": 0,
        "CH": ["Darline Graham", "Ralph Norman", "Russell Fry"],
        "V": [109881, 82627, 65955], "PCT": [32.7, 24.6, 19.7], "W": [0, 0, 0],
    }

    async def fake_fetch_summary(client, site_code, election_id):
        return [stale_first_round_contest]

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    race = _race(state_fips="45", party="REP")
    race.candidates = [Candidate(name="Darline Graham", party="REP"), Candidate(name="Ralph Norman", party="REP")]
    result = await provider.fetch_results(race)

    assert result is None


# ---------- NbcSouthCarolinaSenateSpecialResultsProvider ----------

def _sc_special_race():
    race = _race(state_fips="45", party="REP", office_type=OfficeType.SENATE)
    race.is_runoff = True
    race.candidates = [Candidate(name="Darline Graham", party="REP"), Candidate(name="Ralph W Norman", party="REP")]
    return race


def _nbc_special_payload(votes=(130713, 120027), percent_in=66.0):
    return {
        "races": [{
            "summary": {
                "percentIn": percent_in,
                "candidates": [
                    {"name": "Darline Graham", "party": "gop", "votes": votes[0]},
                    {"name": "Ralph Norman", "party": "gop", "votes": votes[1]},
                ],
            },
        }],
    }


@pytest.mark.asyncio
async def test_nbc_sc_special_provider_returns_none_for_other_states_or_offices():
    provider = NbcSouthCarolinaSenateSpecialResultsProvider()
    assert await provider.fetch_results(_race(state_fips="21", party="REP")) is None
    other_office = _sc_special_race()
    other_office.office.type = OfficeType.GOVERNOR
    assert await provider.fetch_results(other_office) is None


@pytest.mark.asyncio
async def test_nbc_sc_special_provider_returns_none_for_non_runoff():
    # The special race's own first round is already CALLED/historical --
    # this provider only ever covers the live runoff (see its own docstring).
    provider = NbcSouthCarolinaSenateSpecialResultsProvider()
    race = _sc_special_race()
    race.is_runoff = False
    assert await provider.fetch_results(race) is None


@pytest.mark.asyncio
async def test_nbc_sc_special_provider_maps_real_votes_and_pct_reporting(monkeypatch):
    # Real regression this guards (2026-08-25): South Carolina's own
    # Clarity feed kept serving a stale, frozen first-round contest through
    # the runoff's own election night (see ClarityResultsProvider's own
    # stale-contest guard above) -- this provider sources the same real
    # race from NBC's own separately-live "2026-primary-special-elections"
    # season instead.
    monkeypatch.setattr(
        "app.services.results_provider.nbc_client.fetch_race_json",
        lambda url: _nbc_special_payload(),
    )
    provider = NbcSouthCarolinaSenateSpecialResultsProvider()
    result = await provider.fetch_results(_sc_special_race())

    assert result is not None
    by_name = {r.candidate_external_id: r for r in result}
    assert by_name["Darline Graham"].votes == 130713
    assert by_name["Ralph W Norman"].votes == 120027  # matched from NBC's "Ralph Norman" by surname
    assert all(r.pct_reporting == pytest.approx(0.66) for r in result)
    assert all(r.is_final is False for r in result)  # never auto-final -- NBC's own call status is never read


@pytest.mark.asyncio
async def test_nbc_sc_special_provider_returns_none_when_nbc_has_no_page(monkeypatch):
    monkeypatch.setattr("app.services.results_provider.nbc_client.fetch_race_json", lambda url: None)
    provider = NbcSouthCarolinaSenateSpecialResultsProvider()
    result = await provider.fetch_results(_sc_special_race())
    assert result is None


@pytest.mark.asyncio
async def test_nbc_sc_special_provider_adds_real_per_county_rows_resolved_by_name(monkeypatch):
    # NBC's own "areas" array is exactly what its own site renders its
    # county-level choropleth from -- real per-county vote counts and
    # percentIn for every South Carolina county, not an apportionment of
    # the statewide total.
    abbeville = County(fips="45001", state_fips="45", name="Abbeville")
    payload = _nbc_special_payload()
    payload["races"][0]["areas"] = [{
        "name": "Abbeville", "percentIn": 95, "votes": 2101,
        "candidates": [
            {"name": "Ralph Norman", "votes": 1064},
            {"name": "Darline Graham", "votes": 1037},
        ],
    }]
    monkeypatch.setattr("app.services.results_provider.nbc_client.fetch_race_json", lambda url: payload)
    provider = NbcSouthCarolinaSenateSpecialResultsProvider(session_factory=lambda: _FakeSession([abbeville]))

    result = await provider.fetch_results(_sc_special_race())

    assert result is not None
    county_rows = {(r.county_fips, r.candidate_external_id): r.votes for r in result if r.county_fips is not None}
    assert county_rows == {("45001", "Ralph W Norman"): 1064, ("45001", "Darline Graham"): 1037}
    county_pct_reporting = [r.pct_reporting for r in result if r.county_fips is not None]
    assert county_pct_reporting == pytest.approx([0.95, 0.95])


@pytest.mark.asyncio
async def test_nbc_sc_special_provider_statewide_survives_unresolvable_county(monkeypatch):
    payload = _nbc_special_payload()
    payload["races"][0]["areas"] = [{
        "name": "Not A Real County", "percentIn": 50, "votes": 10,
        "candidates": [{"name": "Ralph Norman", "votes": 6}, {"name": "Darline Graham", "votes": 4}],
    }]
    monkeypatch.setattr("app.services.results_provider.nbc_client.fetch_race_json", lambda url: payload)
    provider = NbcSouthCarolinaSenateSpecialResultsProvider(session_factory=lambda: _FakeSession([]))

    result = await provider.fetch_results(_sc_special_race())

    assert result is not None
    assert all(r.county_fips is None for r in result)


class _ClarityModelAwareSession:
    """Distinguishes ClarityElection vs County queries -- needed since
    ClarityResultsProvider now looks up both from the same session_factory
    (see _counties)."""

    def __init__(self, configs, counties):
        self._configs = configs
        self._counties = counties
        self._current = None

    def query(self, model):
        self._current = model
        return self

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return self._counties if self._current is County else self._configs

    def close(self):
        pass

    def options(self, *_loader_options):
        return self


@pytest.mark.asyncio
async def test_clarity_provider_adds_real_per_county_rows_matched_by_k(monkeypatch):
    # Real regression this guards (2026-08-20, Iowa): details.json's own
    # Contests array is NOT in the same order as summary.json's contest
    # list -- must join by the real shared "K" value, not array position.
    config = ClarityElection(
        state_fips="19", election_id="126082", site_code="IA",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    counties = [County(fips="19141", state_fips="19", name="O'Brien")]
    provider = ClarityResultsProvider(session_factory=lambda: _ClarityModelAwareSession([config], counties))

    contest = {
        "C": "United States Senator", "K": "1000", "TP": 99, "PR": 88,
        "CH": ["Jane Doe", "John Smith"], "V": [600, 400], "PCT": [60.0, 40.0], "W": [0, 0],
    }
    other_contest = {"K": "9999", "P": ["Nowhere"], "V": [[1, 1]]}
    obrien_detail = {"K": "1000", "P": ["O'Brien", "Unresolvable County"], "V": [[10, 5], [1, 1]]}

    async def fake_fetch_summary(client, site_code, election_id):
        return [contest]

    async def fake_fetch_details(client, site_code, election_id):
        return [other_contest, obrien_detail]  # out of order on purpose -- K must still resolve correctly

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_details", fake_fetch_details)
    race = _race(state_fips="19")
    race.candidates = [Candidate(name="Jane Doe", party="REP"), Candidate(name="John Smith", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips is not None]
    assert [r.votes for r in statewide] == [600, 400]

    # Only O'Brien resolves to a real County row -- "Unresolvable County"
    # contributes nothing, never guessed at.
    assert {r.county_fips for r in county_rows} == {"19141"}
    obrien_votes = {r.candidate_external_id: r.votes for r in county_rows}
    assert obrien_votes == {"Jane Doe": 10, "John Smith": 5}


@pytest.mark.asyncio
async def test_clarity_provider_skips_per_county_rows_when_details_json_unavailable(monkeypatch):
    config = ClarityElection(
        state_fips="19", election_id="126082", site_code="IA",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    counties = [County(fips="19141", state_fips="19", name="O'Brien")]
    provider = ClarityResultsProvider(session_factory=lambda: _ClarityModelAwareSession([config], counties))

    contest = {
        "C": "United States Senator", "K": "1000", "TP": 99, "PR": 88,
        "CH": ["Jane Doe", "John Smith"], "V": [600, 400], "PCT": [60.0, 40.0], "W": [0, 0],
    }

    async def fake_fetch_summary(client, site_code, election_id):
        return [contest]

    async def fake_fetch_details(client, site_code, election_id):
        return None  # this election has no real details.json

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_details", fake_fetch_details)
    race = _race(state_fips="19")
    race.candidates = [Candidate(name="Jane Doe", party="REP"), Candidate(name="John Smith", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips is None for r in result)


@pytest.mark.asyncio
async def test_clarity_provider_derives_pct_reporting_from_counties_reporting_when_pr_stuck_at_zero(monkeypatch):
    # Real, confirmed regression this guards (2026-08-22): South Carolina's
    # real Aug 11 2026 US Senate special Republican primary reports real,
    # substantial vote totals while Clarity's own top-level PR field stays
    # stuck at 0 for this contest -- confirmed live against results.enr
    # .clarityelections.com/SC/127017. A real per-county detail.json IS
    # available though, with every real county reporting real votes -- that
    # real signal should be used instead of leaving an in-progress race
    # looking like "0% reporting, no votes in" everywhere pct_reporting is
    # shown (the race-level bar AND every per-county record).
    config = ClarityElection(
        state_fips="45", election_id="127017", site_code="SC",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    counties = [
        County(fips="45001", state_fips="45", name="Abbeville"),
        County(fips="45003", state_fips="45", name="Aiken"),
    ]
    provider = ClarityResultsProvider(session_factory=lambda: _ClarityModelAwareSession([config], counties))

    contest = {
        "C": "U.S. Senate - REP", "K": "26001", "TP": 46, "PR": 0,
        "CH": ["Darline Graham", "Ralph Norman"], "V": [109881, 82627],
        "PCT": [32.75, 24.62], "W": [0, 0],
    }
    details = [{
        "K": "26001",
        "P": ["Abbeville", "Aiken"],
        "V": [[633, 469], [4312, 1815]],  # both real counties have real votes in
    }]

    async def fake_fetch_summary(client, site_code, election_id):
        return [contest]

    async def fake_fetch_details(client, site_code, election_id):
        return details

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_details", fake_fetch_details)
    race = _race(state_fips="45", party="REP")
    race.candidates = [Candidate(name="Darline Graham", party="REP"), Candidate(name="Ralph Norman", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    # 2 of 2 real counties have real votes in -- 100%, not the broken 0%
    # Clarity's own top-level PR field reported.
    assert all(r.pct_reporting == 1.0 for r in result)
    statewide = [r for r in result if r.county_fips is None]
    assert {r.votes for r in statewide} == {109881, 82627}


@pytest.mark.asyncio
async def test_clarity_provider_derives_partial_pct_reporting_when_some_counties_still_at_zero(monkeypatch):
    config = ClarityElection(
        state_fips="45", election_id="127017", site_code="SC",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    counties = [
        County(fips="45001", state_fips="45", name="Abbeville"),
        County(fips="45003", state_fips="45", name="Aiken"),
    ]
    provider = ClarityResultsProvider(session_factory=lambda: _ClarityModelAwareSession([config], counties))

    contest = {
        "C": "U.S. Senate - REP", "K": "26001", "TP": 46, "PR": 0,
        "CH": ["Darline Graham", "Ralph Norman"], "V": [633, 469],
        "PCT": [57.4, 42.6], "W": [0, 0],
    }
    details = [{
        "K": "26001",
        "P": ["Abbeville", "Aiken"],
        "V": [[633, 469], [0, 0]],  # Aiken hasn't reported anything real yet
    }]

    async def fake_fetch_summary(client, site_code, election_id):
        return [contest]

    async def fake_fetch_details(client, site_code, election_id):
        return details

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_details", fake_fetch_details)
    race = _race(state_fips="45", party="REP")
    race.candidates = [Candidate(name="Darline Graham", party="REP"), Candidate(name="Ralph Norman", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.pct_reporting == 0.5 for r in result)  # 1 of 2 real counties reporting


@pytest.mark.asyncio
async def test_clarity_provider_never_overrides_a_real_nonzero_pct_reporting(monkeypatch):
    # A genuinely low-but-real reporting figure (not "stuck at 0") must
    # never be replaced by the coarser counties-reporting fallback -- the
    # fallback only ever kicks in for a literal 0.0 top-level reading.
    config = ClarityElection(
        state_fips="19", election_id="126082", site_code="IA",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    counties = [County(fips="19141", state_fips="19", name="O'Brien")]
    provider = ClarityResultsProvider(session_factory=lambda: _ClarityModelAwareSession([config], counties))

    contest = {
        "C": "United States Senator", "K": "1000", "TP": 99, "PR": 5,
        "CH": ["Jane Doe", "John Smith"], "V": [600, 400], "PCT": [60.0, 40.0], "W": [0, 0],
    }
    details = [{"K": "1000", "P": ["O'Brien"], "V": [[10, 5]]}]

    async def fake_fetch_summary(client, site_code, election_id):
        return [contest]

    async def fake_fetch_details(client, site_code, election_id):
        return details

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_details", fake_fetch_details)
    race = _race(state_fips="19")
    race.candidates = [Candidate(name="Jane Doe", party="REP"), Candidate(name="John Smith", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.pct_reporting == 5 / 99 for r in result)


@pytest.mark.asyncio
async def test_clarity_provider_leaves_zero_reporting_alone_when_no_real_votes_exist_yet(monkeypatch):
    # A genuinely brand-new race (0% reporting, 0 real votes anywhere) must
    # stay at 0 -- the fallback requires real recorded votes, never fires
    # just because PR happens to read 0 on a race that truly hasn't started.
    config = ClarityElection(
        state_fips="45", election_id="127017", site_code="SC",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    counties = [County(fips="45001", state_fips="45", name="Abbeville")]
    provider = ClarityResultsProvider(session_factory=lambda: _ClarityModelAwareSession([config], counties))

    contest = {
        "C": "U.S. Senate - REP", "K": "26001", "TP": 46, "PR": 0,
        "CH": ["Darline Graham", "Ralph Norman"], "V": [0, 0], "PCT": [0.0, 0.0], "W": [0, 0],
    }
    details = [{"K": "26001", "P": ["Abbeville"], "V": [[0, 0]]}]

    async def fake_fetch_summary(client, site_code, election_id):
        return [contest]

    async def fake_fetch_details(client, site_code, election_id):
        return details

    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_summary", fake_fetch_summary)
    monkeypatch.setattr("app.services.results_provider.clarity_client.fetch_details", fake_fetch_details)
    race = _race(state_fips="45", party="REP")
    race.candidates = [Candidate(name="Darline Graham", party="REP"), Candidate(name="Ralph Norman", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.pct_reporting == 0.0 for r in result)


# ---------- EnhancedVotingResultsProvider ----------
from app.services.enhanced_voting_client import fetch_election_date as _REAL_FETCH_ELECTION_DATE  # noqa: E402  (kept before the autouse fixture below replaces it)

@pytest.fixture(autouse=True)
def _no_enhanced_voting_date_lookup(monkeypatch):
    """The provider asks the platform for each configured election's date (to skip other stages' elections); these tests never touch the network, so by default the date is
    simply unknown. Tests of the date rule patch it themselves."""
    async def unknown(client, base_url, election_id):
        return None

    monkeypatch.setattr("app.services.results_provider.enhanced_voting_client.fetch_election_date", unknown)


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


class _ModelAwareSession:
    """Returns different canned rows depending on which model .query() is
    called with -- needed once a provider queries more than one table (here:
    EnhancedVotingResultsProvider queries both EnhancedVotingElection configs
    and County rows for real per-county fips resolution)."""

    def __init__(self, rows_by_model):
        self._rows_by_model = rows_by_model
        self._current = None

    def query(self, model):
        self._current = model
        return self

    def filter(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows_by_model.get(self._current, [])

    def first(self):
        rows = self._rows_by_model.get(self._current, [])
        return rows[0] if rows else None

    def close(self):
        pass

    def options(self, *_loader_options):
        return self


@pytest.mark.asyncio
async def test_enhanced_voting_provider_resolves_va_county_by_real_map_feature_id(monkeypatch):
    # Virginia's own real convention: mapFeatureId IS the FIPS county-code
    # suffix -- resolved directly, no name-matching needed at all.
    config = EnhancedVotingElection(
        state_fips="51", base_url="https://example.com/api/elections/virginia",
        election_id="rep-primary", party="REP",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    accomack = County(fips="51001", state_fips="51", name="Accomack")
    session = _ModelAwareSession({EnhancedVotingElection: [config], County: [accomack]})
    provider = EnhancedVotingResultsProvider(session_factory=lambda: session)

    async def fake_fetch_ballot_items(client, base_url, election_id):
        return [{
            "id": "contest-1",
            "name": [{"languageId": "en", "text": "Member, United States Senate"}],
            "voteTotal": 1059,
            "reportingStatus": {"reportingUnits": 1, "totalUnits": 1},
            "summaryResults": {"ballotOptions": [
                {"name": [{"languageId": "en", "text": "Bert Mizusawa"}], "voteCount": 1059, "isWinner": None},
            ]},
        }]

    async def fake_fetch_detail(client, base_url, election_id, ballot_item_id):
        assert ballot_item_id == "contest-1"
        return {
            "breakdownResults": [{
                "locality": {"name": [{"languageId": "en", "text": "ACCOMACK COUNTY"}], "mapFeatureId": "001"},
                "voteTotal": 1059,
                "precinctReportingStatus": {"reportingUnits": 16, "totalUnits": 16},
                "ballotOptions": [
                    {"name": [{"languageId": "en", "text": "Bert Mizusawa"}], "voteCount": 1059, "isWinner": None},
                ],
            }]
        }

    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_items", fake_fetch_ballot_items
    )
    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_item_detail", fake_fetch_detail
    )
    result = await provider.fetch_results(_race(state_fips="51", party="REP"))

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips is not None]
    assert len(statewide) == 1
    assert len(county_rows) == 1
    assert county_rows[0].county_fips == "51001"
    assert county_rows[0].votes == 1059


@pytest.mark.asyncio
async def test_enhanced_voting_provider_resolves_wa_county_by_real_name(monkeypatch):
    # Washington's own real convention: mapFeatureId is the county's own
    # name, not a FIPS suffix -- resolved by name against this app's real
    # County rows instead.
    config = EnhancedVotingElection(
        state_fips="53", base_url="https://example.com/api/elections/washington",
        election_id="20260804", party=None,
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    king = County(fips="53033", state_fips="53", name="King")
    session = _ModelAwareSession({EnhancedVotingElection: [config], County: [king]})
    provider = EnhancedVotingResultsProvider(session_factory=lambda: session)

    async def fake_fetch_ballot_items(client, base_url, election_id):
        return [{
            "id": "contest-2",
            "name": [{"languageId": "en", "text": "Governor"}],
            "voteTotal": 63173,
            "reportingStatus": {"reportingUnits": 1, "totalUnits": 1},
            "summaryResults": {"ballotOptions": [
                {"name": [{"languageId": "en", "text": "Candidate A"}], "voteCount": 63173, "isWinner": None},
            ]},
        }]

    async def fake_fetch_detail(client, base_url, election_id, ballot_item_id):
        return {
            "breakdownResults": [{
                "locality": {"name": [{"languageId": "en", "text": "King County"}], "mapFeatureId": "KING"},
                "voteTotal": 63173,
                "precinctReportingStatus": {"reportingUnits": 400, "totalUnits": 500},
                "ballotOptions": [
                    {"name": [{"languageId": "en", "text": "Candidate A"}], "voteCount": 63173, "isWinner": None},
                ],
            }]
        }

    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_items", fake_fetch_ballot_items
    )
    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_item_detail", fake_fetch_detail
    )
    result = await provider.fetch_results(_race(state_fips="53", office_type=OfficeType.GOVERNOR))

    county_rows = [r for r in result if r.county_fips is not None]
    assert len(county_rows) == 1
    assert county_rows[0].county_fips == "53033"


@pytest.mark.asyncio
async def test_enhanced_voting_provider_statewide_survives_a_broken_detail_fetch(monkeypatch):
    # Real, disclosed-gap failure mode (same precedent as
    # AlaskaResultsProvider): a per-county detail hiccup for one poll cycle
    # must never take the real, working statewide numbers down with it.
    config = EnhancedVotingElection(
        state_fips="51", base_url="https://example.com/api/elections/virginia",
        election_id="rep-primary", party="REP",
        last_verified=date(2026, 1, 1), source_url="https://example.com",
    )
    session = _ModelAwareSession({EnhancedVotingElection: [config], County: []})
    provider = EnhancedVotingResultsProvider(session_factory=lambda: session)

    async def fake_fetch_ballot_items(client, base_url, election_id):
        return [{
            "id": "contest-1",
            "name": [{"languageId": "en", "text": "Member, United States Senate"}],
            "voteTotal": 1059,
            "reportingStatus": {"reportingUnits": 1, "totalUnits": 1},
            "summaryResults": {"ballotOptions": [
                {"name": [{"languageId": "en", "text": "Bert Mizusawa"}], "voteCount": 1059, "isWinner": None},
            ]},
        }]

    async def fake_fetch_detail_fails(client, base_url, election_id, ballot_item_id):
        raise httpx.ConnectError("boom")

    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_items", fake_fetch_ballot_items
    )
    monkeypatch.setattr(
        "app.services.results_provider.enhanced_voting_client.fetch_ballot_item_detail", fake_fetch_detail_fails
    )
    result = await provider.fetch_results(_race(state_fips="51", party="REP"))

    assert result is not None
    assert all(r.county_fips is None for r in result)
    assert result[0].votes == 1059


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


@pytest.mark.asyncio
async def test_kansas_provider_adds_real_county_rows_from_the_same_page(monkeypatch):
    allen = County(fips="20001", state_fips="20", name="Allen")
    provider = KansasResultsProvider(session_factory=lambda: _FakeSession([allen]))

    html = """
    <div class='race'><div class='container-md'>
    <div class='row race-heading'><div class='col-11'><h3>United States Senate (R)</h3></div></div>
    <div class='row race-subheading'><div class='col-6'><p>Precincts Reporting: 10 of 4150</p></div></div>
    <div class='race-candidate-list'>
    <div class='row'><div class='col-6'><p>Roger Marshall</p></div><div class='col-2'><p>500</p></div><div class='col-1'><p>100%</p></div></div>
    </div>
    <div class='race-details collapse'>
    <map name='Map1'>
    <area alt='Allen' title="<table><tr><td colspan='2'><span class='county'>Allen County</span><br/>22 of 22 precincts reporting</td></tr><tr><td>Candidate</td><td>Votes</td></tr><tr><td colspan='2'><hr/></td><tr><tr><td>R-Roger Marshall</td><td>500</td></tr></table>" />
    </map>
    </div>
    </div></div>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html)

    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(_race(state_fips="20", party="REP"))

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips is not None]
    assert len(statewide) == 1
    assert len(county_rows) == 1
    assert county_rows[0].county_fips == "20001"
    assert county_rows[0].votes == 500
    assert county_rows[0].vote_pct == 1.0  # only candidate reported in that county
    assert county_rows[0].pct_reporting == pytest.approx(22 / 22)


@pytest.mark.asyncio
async def test_kansas_provider_skips_county_row_with_no_matching_county():
    # No County rows configured -- the real per-county data is simply
    # dropped rather than guessed at, while the statewide row still comes
    # through untouched.
    provider = KansasResultsProvider(session_factory=lambda: _FakeSession([]))

    html = """
    <div class='race'><div class='container-md'>
    <div class='row race-heading'><div class='col-11'><h3>United States Senate (R)</h3></div></div>
    <div class='row race-subheading'><div class='col-6'><p>Precincts Reporting: 10 of 4150</p></div></div>
    <div class='race-candidate-list'>
    <div class='row'><div class='col-6'><p>Roger Marshall</p></div><div class='col-2'><p>500</p></div><div class='col-1'><p>100%</p></div></div>
    </div>
    <div class='race-details collapse'>
    <map name='Map1'>
    <area alt='Allen' title="<table><tr><td colspan='2'><span class='county'>Allen County</span><br/>22 of 22 precincts reporting</td></tr><tr><td>Candidate</td><td>Votes</td></tr><tr><td colspan='2'><hr/></td><tr><tr><td>R-Roger Marshall</td><td>500</td></tr></table>" />
    </map>
    </div>
    </div></div>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html)

    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(_race(state_fips="20", party="REP"))

    assert result is not None
    assert all(r.county_fips is None for r in result)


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


# ---------- FloridaResultsProvider ----------


@pytest.mark.asyncio
async def test_florida_provider_returns_none_for_non_florida_race():
    provider = FloridaResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="21"))
    assert result is None


@pytest.mark.asyncio
async def test_florida_provider_writes_statewide_and_real_county_records(monkeypatch):
    # This app's own DeSoto vs. the site's "Desoto" -- the case-insensitive
    # match is exactly what's supposed to paper over that one spelling
    # difference (see FloridaResultsProvider._county_by_name).
    alachua = County(fips="12001", state_fips="12", name="Alachua")
    provider = FloridaResultsProvider(session_factory=lambda: _FakeSession([alachua]))

    contest = florida_client.FloridaContest(
        contest_id="160001", office_type=OfficeType.SENATE, district=None, party="REP",
    )

    async def fake_discover_catalog(client):
        return {(OfficeType.SENATE, None, "REP"): contest}

    async def fake_fetch_contest_html(client, contest_id):
        assert contest_id == "160001"
        return "<html>contest</html>"

    async def fake_fetch_reporting_status_html(client):
        return "<html>reporting</html>"

    monkeypatch.setattr("app.services.results_provider.florida_client.discover_catalog", fake_discover_catalog)
    monkeypatch.setattr("app.services.results_provider.florida_client.fetch_contest_html", fake_fetch_contest_html)
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.fetch_reporting_status_html", fake_fetch_reporting_status_html
    )
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.parse_contest_totals",
        lambda html: [florida_client.FloridaChoiceResult(raw_name="Ashley Moody", votes=100)],
    )
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.parse_contest_by_county",
        lambda html: {"Alachua": [florida_client.FloridaChoiceResult(raw_name="Ashley Moody", votes=40)]},
    )
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.parse_reporting_status",
        lambda html: [
            florida_client.CountyReportingRow(county_name="Alachua", registered_voters=1000, precincts_reporting_pct=0.75)
        ],
    )

    race = _race(state_fips="12", party="REP", office_type=OfficeType.SENATE)
    race.candidates = [Candidate(name="Ashley Moody", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips is not None]
    assert len(statewide) == 1 and statewide[0].votes == 100
    assert len(county_rows) == 1
    row = county_rows[0]
    assert row.county_fips == "12001"
    assert row.votes == 40
    assert row.vote_pct == 1.0  # only candidate in that county's own total
    # That county's OWN real reporting pct (0.75), never the statewide
    # voter-weighted blend -- the whole point of pct_reporting_by_county.
    assert row.pct_reporting == 0.75


@pytest.mark.asyncio
async def test_florida_provider_skips_a_county_name_with_no_matching_county_row(monkeypatch):
    # No County rows configured at all -- every by-county row should be
    # silently dropped rather than guessed at, while the statewide row
    # (which doesn't depend on county matching) still comes through.
    provider = FloridaResultsProvider(session_factory=lambda: _FakeSession([]))

    contest = florida_client.FloridaContest(
        contest_id="160001", office_type=OfficeType.SENATE, district=None, party="REP",
    )

    async def fake_discover_catalog(client):
        return {(OfficeType.SENATE, None, "REP"): contest}

    async def fake_fetch_contest_html(client, contest_id):
        return "<html>contest</html>"

    async def fake_fetch_reporting_status_html(client):
        return "<html>reporting</html>"

    monkeypatch.setattr("app.services.results_provider.florida_client.discover_catalog", fake_discover_catalog)
    monkeypatch.setattr("app.services.results_provider.florida_client.fetch_contest_html", fake_fetch_contest_html)
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.fetch_reporting_status_html", fake_fetch_reporting_status_html
    )
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.parse_contest_totals",
        lambda html: [florida_client.FloridaChoiceResult(raw_name="Ashley Moody", votes=100)],
    )
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.parse_contest_by_county",
        lambda html: {"NoSuchCounty": [florida_client.FloridaChoiceResult(raw_name="Ashley Moody", votes=40)]},
    )
    monkeypatch.setattr(
        "app.services.results_provider.florida_client.parse_reporting_status",
        lambda html: [],
    )

    race = _race(state_fips="12", party="REP", office_type=OfficeType.SENATE)
    race.candidates = [Candidate(name="Ashley Moody", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips is None for r in result)  # unmatched county row never guessed onto a fips


# ---------- AlaskaResultsProvider ----------

_AK_STATEWIDE_DATA = {
    "certified": False,
    "contestNames": ["U.S. Senator"],
    "candidateNames": ["Sullivan, Dan S. (REP)", "Peltola, Mary (DEM)"],
    "totals": [{"n": 0, "p": 403, "r": 100, "c": [{"n": 0, "t": 900}, {"n": 1, "t": 600}]}],
}


@pytest.mark.asyncio
async def test_alaska_provider_adds_real_district_rows_alongside_statewide(monkeypatch):
    provider = AlaskaResultsProvider()

    async def fake_fetch_statewide(client):
        return _AK_STATEWIDE_DATA

    async def fake_fetch_precinct_csv(client):
        return "csv"

    monkeypatch.setattr("app.services.results_provider.alaska_client.fetch_statewide", fake_fetch_statewide)
    monkeypatch.setattr("app.services.results_provider.alaska_client.fetch_precinct_csv", fake_fetch_precinct_csv)
    monkeypatch.setattr(
        "app.services.results_provider.alaska_client.parse_precinct_csv",
        lambda csv_text: ["row1", "row2"],  # opaque -- district_choice_results is monkeypatched below too
    )
    monkeypatch.setattr(
        "app.services.results_provider.alaska_client.district_choice_results",
        lambda rows, office_type: {
            "01": [alaska_client.AlaskaChoiceResult(raw_name="Sullivan, Dan S. (REP)", votes=80)],
        },
    )
    monkeypatch.setattr(
        "app.services.results_provider.alaska_client.district_pct_reporting",
        lambda rows, office_type: {"01": 0.5},
    )

    race = _race(state_fips="02", office_type=OfficeType.SENATE)
    race.candidates = [Candidate(name="Dan Sullivan", party="REP"), Candidate(name="Mary Peltola", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    district_rows = [r for r in result if r.county_fips is not None]
    assert {r.votes for r in statewide} == {900, 600}
    assert len(district_rows) == 1
    assert district_rows[0].county_fips == "01"  # AlaskaHouseDistrict.district_number -- see provider docstring
    assert district_rows[0].votes == 80
    assert district_rows[0].vote_pct == 1.0
    assert district_rows[0].pct_reporting == 0.5


@pytest.mark.asyncio
async def test_alaska_provider_statewide_survives_a_broken_precinct_csv_fetch(monkeypatch):
    # A real, disclosed-gap failure mode: the precinct CSV endpoint hiccups
    # for one poll cycle -- the real, working statewide numbers must still
    # come through rather than the whole race silently returning nothing.
    provider = AlaskaResultsProvider()

    async def fake_fetch_statewide(client):
        return _AK_STATEWIDE_DATA

    async def fake_fetch_precinct_csv_fails(client):
        raise httpx.ConnectError("boom")

    monkeypatch.setattr("app.services.results_provider.alaska_client.fetch_statewide", fake_fetch_statewide)
    monkeypatch.setattr(
        "app.services.results_provider.alaska_client.fetch_precinct_csv", fake_fetch_precinct_csv_fails
    )

    race = _race(state_fips="02", office_type=OfficeType.SENATE)
    race.candidates = [Candidate(name="Dan Sullivan", party="REP"), Candidate(name="Mary Peltola", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips is None for r in result)
    assert {r.votes for r in result} == {900, 600}


# ---------- CaliforniaResultsProvider ----------

@pytest.mark.asyncio
async def test_california_provider_returns_none_for_wrong_race():
    provider = CaliforniaResultsProvider(session_factory=lambda: _FakeSession([]))
    # Right state, wrong office/district -- this provider only covers CD-14.
    result = await provider.fetch_results(_race(state_fips="06", office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_california_provider_attributes_to_the_real_single_county(monkeypatch):
    # CD-14 is confirmed (by the page's own text) entirely within Alameda
    # county -- the district-wide total IS the real county-wide total here.
    alameda = County(fips="06001", state_fips="06", name="Alameda")
    provider = CaliforniaResultsProvider(session_factory=lambda: _FakeSession([alameda]))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="ok")))
    monkeypatch.setattr(
        "app.services.results_provider.california_client.parse_results",
        lambda html: [
            california_client.CaliforniaChoiceResult(name="Aisha Wahab", votes=6750, pct_reporting=0.5),
            california_client.CaliforniaChoiceResult(name="Melissa Hernandez", votes=4500, pct_reporting=0.5),
        ],
    )
    monkeypatch.setattr(
        "app.services.results_provider.california_client.parse_single_county", lambda html: "Alameda"
    )

    race = _race(state_fips="06", office_type=OfficeType.HOUSE_SPECIAL, district="14")
    race.candidates = [Candidate(name="Aisha Wahab", party="DEM"), Candidate(name="Melissa Hernandez", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips == "06001" for r in result)
    assert {r.votes for r in result} == {6750, 4500}


@pytest.mark.asyncio
async def test_california_provider_no_county_fips_when_page_names_no_single_county(monkeypatch):
    # A hypothetical multi-county special election -- parse_single_county
    # correctly returns None rather than guessing, so results stay
    # district-wide (county_fips=None) instead of being misattributed.
    provider = CaliforniaResultsProvider(session_factory=lambda: _FakeSession([]))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="ok")))
    monkeypatch.setattr(
        "app.services.results_provider.california_client.parse_results",
        lambda html: [california_client.CaliforniaChoiceResult(name="Aisha Wahab", votes=100, pct_reporting=0.5)],
    )
    monkeypatch.setattr(
        "app.services.results_provider.california_client.parse_single_county", lambda html: None
    )

    race = _race(state_fips="06", office_type=OfficeType.HOUSE_SPECIAL, district="14")
    race.candidates = [Candidate(name="Aisha Wahab", party="DEM")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips is None for r in result)


# ---------- WyomingResultsProvider ----------

@pytest.mark.asyncio
async def test_wyoming_provider_returns_none_for_non_wyoming_race():
    provider = WyomingResultsProvider()
    result = await provider.fetch_results(_race(state_fips="21", office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_wyoming_provider_returns_none_when_nothing_posted_yet(monkeypatch):
    # The real state of election night before WY posts anything -- a real,
    # disclosed gap, never a fabricated in-progress count.
    provider = WyomingResultsProvider()

    async def fake_fetch_page(client, url):
        return "<html><body>no results yet</body></html>"

    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.fetch_results_page_html", fake_fetch_page
    )

    result = await provider.fetch_results(_race(state_fips="56", party="REP", office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_wyoming_provider_returns_none_for_a_blanket_race_with_no_party():
    provider = WyomingResultsProvider()
    result = await provider.fetch_results(_race(state_fips="56", party=None, office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_wyoming_provider_matches_columns_positionally_by_real_surname_order(monkeypatch):
    provider = WyomingResultsProvider()

    async def fake_fetch_page(client, url):
        return "<html><body><a href='/x.pdf'>Statewide Candidates Summary</a></body></html>"

    async def fake_fetch_pdf(client, pdf_url):
        return b"fake-pdf-bytes"

    # Real PDF column order is alphabetical by surname (Barrasso, Morrow) --
    # candidates below are deliberately constructed out of that order to
    # prove the provider itself re-sorts them before zipping, rather than
    # trusting race.candidates' own incidental ordering.
    results = wyoming_client.WyomingResults(
        party_totals=[
            wyoming_client.WyomingPartyTotals(
                office_type=OfficeType.SENATE, party="REP", votes_in_ballot_order=[9737], pct_reporting=0.5
            ),
            wyoming_client.WyomingPartyTotals(
                office_type=OfficeType.SENATE, party="DEM", votes_in_ballot_order=[7745], pct_reporting=0.5
            ),
        ],
        is_official=False,
    )

    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.fetch_results_page_html", fake_fetch_page
    )
    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_pdf_bytes", fake_fetch_pdf)
    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.parse_statewide_summary_pdf", lambda pdf_bytes: results
    )

    rep_race = _race(state_fips="56", party="REP", office_type=OfficeType.SENATE)
    rep_race.candidates = [Candidate(name="John Barrasso", party="REP")]
    rep_result = await provider.fetch_results(rep_race)
    assert rep_result is not None
    assert rep_result[0].votes == 9737
    assert not rep_result[0].is_final  # not yet "Official"
    assert rep_result[0].pct_reporting == pytest.approx(0.5)
    assert rep_result[0].county_fips is None  # statewide only -- see class docstring

    dem_race = _race(state_fips="56", party="DEM", office_type=OfficeType.SENATE)
    dem_race.candidates = [Candidate(name="Scott Morrow", party="DEM")]
    dem_result = await provider.fetch_results(dem_race)
    assert dem_result is not None
    assert dem_result[0].votes == 7745


@pytest.mark.asyncio
async def test_wyoming_provider_refuses_to_guess_on_a_candidate_count_mismatch(monkeypatch):
    # Real risk this guards against: a withdrawn-but-still-printed candidate
    # (Wyoming's own real disclosure) adds an extra column the PDF gives no
    # way to identify -- rather than misattribute votes, a count mismatch
    # between this app's active roster and the PDF's real column count must
    # return no data at all.
    provider = WyomingResultsProvider()

    async def fake_fetch_page(client, url):
        return "<html><body><a href='/x.pdf'>Statewide Candidates Summary</a></body></html>"

    async def fake_fetch_pdf(client, pdf_url):
        return b"fake-pdf-bytes"

    results = wyoming_client.WyomingResults(
        party_totals=[
            wyoming_client.WyomingPartyTotals(
                office_type=OfficeType.HOUSE, party="REP", votes_in_ballot_order=[100, 200, 300], pct_reporting=0.5
            ),
        ],
        is_official=False,
    )
    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.fetch_results_page_html", fake_fetch_page
    )
    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_pdf_bytes", fake_fetch_pdf)
    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.parse_statewide_summary_pdf", lambda pdf_bytes: results
    )

    race = _race(state_fips="56", party="REP", office_type=OfficeType.HOUSE)
    # Only 2 active candidates in this app's roster, but the PDF has 3 real
    # columns (an extra withdrawn-but-printed one) -- must not guess.
    race.candidates = [Candidate(name="A", party="REP"), Candidate(name="B", party="REP")]
    result = await provider.fetch_results(race)
    assert result is None


@pytest.mark.asyncio
async def test_wyoming_provider_is_final_once_document_says_official(monkeypatch):
    provider = WyomingResultsProvider()

    async def fake_fetch_page(client, url):
        return "<html><body><a href='/x.pdf'>Statewide Candidates Summary</a></body></html>"

    async def fake_fetch_pdf(client, pdf_url):
        return b"fake-pdf-bytes"

    results = wyoming_client.WyomingResults(
        party_totals=[
            wyoming_client.WyomingPartyTotals(
                office_type=OfficeType.SENATE, party="REP", votes_in_ballot_order=[9737], pct_reporting=1.0
            ),
        ],
        is_official=True,
    )

    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.fetch_results_page_html", fake_fetch_page
    )
    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_pdf_bytes", fake_fetch_pdf)
    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.parse_statewide_summary_pdf", lambda pdf_bytes: results
    )

    race = _race(state_fips="56", party="REP", office_type=OfficeType.SENATE)
    race.candidates = [Candidate(name="John Barrasso", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.is_final for r in result)
    assert all(r.pct_reporting == 1.0 for r in result)


def _wyoming_statewide_patches(monkeypatch, statewide_results):
    async def fake_fetch_page(client, url):
        return "<html><body><a href='/x.pdf'>Statewide Candidates Summary</a></body></html>"

    async def fake_fetch_pdf(client, pdf_url):
        return b"fake-statewide-pdf-bytes"

    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_results_page_html", fake_fetch_page)
    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_pdf_bytes", fake_fetch_pdf)
    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.parse_statewide_summary_pdf", lambda pdf_bytes: statewide_results
    )


_WY_STATEWIDE_SENATE_REP = wyoming_client.WyomingResults(
    party_totals=[
        wyoming_client.WyomingPartyTotals(
            office_type=OfficeType.SENATE, party="REP", votes_in_ballot_order=[9737], pct_reporting=1.0
        ),
    ],
    is_official=True,
)


@pytest.mark.asyncio
async def test_wyoming_provider_adds_real_per_county_rows_from_pbp_files(monkeypatch):
    fremont = County(fips="56013", state_fips="56", name="Fremont")
    provider = WyomingResultsProvider(session_factory=lambda: _FakeSession([fremont]))
    _wyoming_statewide_patches(monkeypatch, _WY_STATEWIDE_SENATE_REP)

    seen_county_names = []

    async def fake_fetch_county_pbp(client, year, county_name, election_type):
        seen_county_names.append((county_name, year, election_type))
        return b"fake-county-pdf-bytes"

    county_totals = [
        wyoming_client.WyomingCountyPartyTotals(
            office_type=OfficeType.SENATE, party="REP", votes_in_ballot_order=[1500], is_final=True,
        )
    ]
    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_county_pbp_pdf", fake_fetch_county_pbp)
    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.parse_county_pbp_pdf", lambda pdf_bytes: county_totals
    )

    race = _race(
        state_fips="56", party="REP", office_type=OfficeType.SENATE,
        election_type=ElectionType.PRIMARY, election_date=date(2026, 8, 18),
    )
    race.candidates = [Candidate(name="John Barrasso", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert seen_county_names == [("Fremont", 2026, "PRIMARY")]
    statewide_rows = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips == "56013"]
    assert len(statewide_rows) == 1 and statewide_rows[0].votes == 9737
    assert len(county_rows) == 1
    assert county_rows[0].votes == 1500
    assert county_rows[0].is_final is True
    assert county_rows[0].pct_reporting == 1.0


@pytest.mark.asyncio
async def test_wyoming_provider_statewide_unaffected_when_county_pbp_not_posted_yet(monkeypatch):
    # Real 404 -- this county's canvassing board hasn't certified yet (see
    # wyoming_client's module docstring). Must not block/alter the
    # statewide result already in hand.
    fremont = County(fips="56013", state_fips="56", name="Fremont")
    provider = WyomingResultsProvider(session_factory=lambda: _FakeSession([fremont]))
    _wyoming_statewide_patches(monkeypatch, _WY_STATEWIDE_SENATE_REP)

    async def fake_fetch_county_pbp_not_posted(client, year, county_name, election_type):
        return None

    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.fetch_county_pbp_pdf", fake_fetch_county_pbp_not_posted
    )

    race = _race(
        state_fips="56", party="REP", office_type=OfficeType.SENATE,
        election_type=ElectionType.PRIMARY, election_date=date(2026, 8, 18),
    )
    race.candidates = [Candidate(name="John Barrasso", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips is None for r in result)
    assert result[0].votes == 9737


@pytest.mark.asyncio
async def test_wyoming_county_pdf_is_fetched_and_parsed_once_for_races_polled_together(monkeypatch):
    # Every Wyoming race walks every county and the races are polled at the same moment: the PDF parse (pure-Python CPU holding the GIL) must happen once per county, not once per race.
    import asyncio

    provider = WyomingResultsProvider()
    calls = {"fetch": 0, "parse": 0}

    async def ready_client():
        return None

    async def fake_fetch(client, year, county_name, election_type):
        calls["fetch"] += 1
        await asyncio.sleep(0.01)                   # concurrent callers all arrive while the first is still loading
        return b"%PDF same bytes"

    def fake_parse(pdf_bytes):
        calls["parse"] += 1
        return []

    monkeypatch.setattr(provider, "_ready_client", ready_client)
    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_county_pbp_pdf", fake_fetch)
    monkeypatch.setattr("app.services.results_provider.wyoming_client.parse_county_pbp_pdf", fake_parse)

    results = await asyncio.gather(*(provider._county_party_totals("Fremont", 2026, "primary") for _ in range(12)))
    assert results == [[]] * 12 and calls == {"fetch": 1, "parse": 1}

    # Once the cache expires the file is fetched again, but bytes that have not changed are not parsed again.
    provider._county_pbp_cache_at["Fremont"] = -10 ** 9
    await provider._county_party_totals("Fremont", 2026, "primary")
    assert calls == {"fetch": 2, "parse": 1}

    # A changed file is parsed.
    async def changed_fetch(client, year, county_name, election_type):
        return b"%PDF different bytes"

    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_county_pbp_pdf", changed_fetch)
    provider._county_pbp_cache_at["Fremont"] = -10 ** 9
    await provider._county_party_totals("Fremont", 2026, "primary")
    assert calls["parse"] == 2


@pytest.mark.asyncio
async def test_wyoming_provider_statewide_survives_a_broken_per_county_fetch(monkeypatch):
    fremont = County(fips="56013", state_fips="56", name="Fremont")
    provider = WyomingResultsProvider(session_factory=lambda: _FakeSession([fremont]))
    _wyoming_statewide_patches(monkeypatch, _WY_STATEWIDE_SENATE_REP)

    async def fake_fetch_county_pbp_broken(client, year, county_name, election_type):
        raise httpx.ConnectError("boom")

    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.fetch_county_pbp_pdf", fake_fetch_county_pbp_broken
    )

    race = _race(
        state_fips="56", party="REP", office_type=OfficeType.SENATE,
        election_type=ElectionType.PRIMARY, election_date=date(2026, 8, 18),
    )
    race.candidates = [Candidate(name="John Barrasso", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips is None for r in result)


@pytest.mark.asyncio
async def test_wyoming_provider_county_refuses_to_guess_on_a_candidate_count_mismatch(monkeypatch):
    fremont = County(fips="56013", state_fips="56", name="Fremont")
    provider = WyomingResultsProvider(session_factory=lambda: _FakeSession([fremont]))
    _wyoming_statewide_patches(monkeypatch, _WY_STATEWIDE_SENATE_REP)

    async def fake_fetch_county_pbp(client, year, county_name, election_type):
        return b"fake-county-pdf-bytes"

    # This county's real PDF has 2 columns (e.g. a withdrawn-but-printed
    # candidate) but this app's active roster only has 1 -- must not guess.
    county_totals = [
        wyoming_client.WyomingCountyPartyTotals(
            office_type=OfficeType.SENATE, party="REP", votes_in_ballot_order=[100, 200], is_final=True,
        )
    ]
    monkeypatch.setattr("app.services.results_provider.wyoming_client.fetch_county_pbp_pdf", fake_fetch_county_pbp)
    monkeypatch.setattr(
        "app.services.results_provider.wyoming_client.parse_county_pbp_pdf", lambda pdf_bytes: county_totals
    )

    race = _race(
        state_fips="56", party="REP", office_type=OfficeType.SENATE,
        election_type=ElectionType.PRIMARY, election_date=date(2026, 8, 18),
    )
    race.candidates = [Candidate(name="John Barrasso", party="REP")]
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.county_fips is None for r in result)  # county contributed nothing


# ---------- GeorgiaResultsProvider ----------

def _ga_race():
    race = _race(
        state_fips="13", party=None, office_type=OfficeType.HOUSE_SPECIAL, district="13",
        election_type=ElectionType.PRIMARY, election_date=date(2026, 8, 25),
    )
    race.is_runoff = True
    race.candidates = [Candidate(name="Marcye Scott", party="DEM"), Candidate(name="Everton Blair", party="DEM")]
    return race


def _ga_contest(votes=(0, 0)):
    return {
        "id": "ballot-item-1",
        "name": [{"languageId": "en", "text": "US House of Representatives - District 13"}],
        "voteTotal": sum(votes),
        "reportingStatus": {"reportingUnits": 0, "totalUnits": 6},
        "summaryResults": {
            "ballotOptions": [
                {"name": [{"languageId": "en", "text": 'Everton "EJ" Blair (Dem)'}], "voteCount": votes[0], "isWinner": None},
                {"name": [{"languageId": "en", "text": "Marcye Scott (Dem)"}], "voteCount": votes[1], "isWinner": None},
            ]
        },
    }


def _ga_handler(votes=(0, 0), county_votes=None, is_official=False, child_localities=None):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/jurisdictions/Georgia" in url:
            body = {"elections": [{"publicElectionId": "08252026SpecialElectionRunoff", "electionDate": "2026-08-25"}]}
            if child_localities is not None:
                body["childLocalities"] = child_localities
            return httpx.Response(200, json=body)
        if url.endswith("/data"):
            return httpx.Response(200, json={
                "ballotItems": [_ga_contest(votes)], "election": {"isOfficialResults": is_official},
            })
        if "/data/ballot-item/" in url:
            if county_votes is None:
                return httpx.Response(200, json={"ballotItemWithBreakdown": None})
            breakdown_results = []
            for county_name, (blair_votes, scott_votes) in county_votes.items():
                contest = _ga_contest((blair_votes, scott_votes))
                breakdown_results.append({
                    "locality": {"name": [{"languageId": "en", "text": f"{county_name} County"}], "mapFeatureId": county_name},
                    "voteTotal": blair_votes + scott_votes,
                    "precinctReportingStatus": {"reportingUnits": 0, "totalUnits": 1},
                    "ballotOptions": contest["summaryResults"]["ballotOptions"],
                })
            return httpx.Response(200, json={
                "ballotItemWithBreakdown": {**_ga_contest(votes), "breakdownResults": breakdown_results},
            })
        raise AssertionError(f"unexpected request: {url}")
    return handler


@pytest.mark.asyncio
async def test_georgia_provider_returns_none_for_non_georgia_race():
    provider = GeorgiaResultsProvider()
    result = await provider.fetch_results(_race(state_fips="21", office_type=OfficeType.HOUSE))
    assert result is None


@pytest.mark.asyncio
async def test_georgia_provider_returns_none_when_no_election_configured_for_the_date():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"elections": []})

    provider = GeorgiaResultsProvider()
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(_ga_race())
    assert result is None


@pytest.mark.asyncio
async def test_georgia_provider_matches_house_special_and_cleans_candidate_names():
    provider = GeorgiaResultsProvider()
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(_ga_handler(votes=(4000, 3500))))
    result = await provider.fetch_results(_ga_race())

    assert result is not None
    statewide = {r.candidate_external_id: r.votes for r in result if r.county_fips is None}
    assert statewide == {"Everton Blair": 4000, "Marcye Scott": 3500}
    assert not any(r.is_final for r in result)  # isOfficialResults was False


@pytest.mark.asyncio
async def test_georgia_provider_is_final_once_election_marked_official():
    provider = GeorgiaResultsProvider()
    provider._http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(_ga_handler(votes=(4000, 3500), is_official=True))
    )
    result = await provider.fetch_results(_ga_race())
    assert result is not None
    assert all(r.is_final for r in result)


@pytest.mark.asyncio
async def test_georgia_provider_adds_real_per_county_rows_resolved_by_name():
    clayton = County(fips="13063", state_fips="13", name="Clayton")
    dekalb = County(fips="13089", state_fips="13", name="DeKalb")
    provider = GeorgiaResultsProvider(session_factory=lambda: _FakeSession([clayton, dekalb]))
    handler = _ga_handler(votes=(4000, 3500), county_votes={"Clayton": (1000, 900), "DeKalb": (3000, 2600)})
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    result = await provider.fetch_results(_ga_race())

    assert result is not None
    county_rows = {(r.county_fips, r.candidate_external_id): r.votes for r in result if r.county_fips is not None}
    assert county_rows == {
        ("13063", "Everton Blair"): 1000, ("13063", "Marcye Scott"): 900,
        ("13089", "Everton Blair"): 3000, ("13089", "Marcye Scott"): 2600,
    }


@pytest.mark.asyncio
async def test_georgia_provider_statewide_survives_missing_breakdown():
    provider = GeorgiaResultsProvider(session_factory=lambda: _FakeSession([]))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(_ga_handler(votes=(10, 5), county_votes=None)))

    result = await provider.fetch_results(_ga_race())

    assert result is not None
    assert all(r.county_fips is None for r in result)


@pytest.mark.asyncio
async def test_georgia_provider_prefers_jurisdiction_pct_reporting_over_contest_ratio():
    # Real, confirmed regression (2026-08-25): Georgia's 13th congressional
    # district special-election runoff spans exactly 6 counties, so the
    # contest-level reportingStatus.reportingUnits/totalUnits ratio
    # (what choice.pct_reporting is built from) reads "6 of 6" (100%) the
    # instant every county has posted its very first partial update --
    # while real vote totals kept climbing well past that point. The
    # jurisdiction's own childLocalities carry each of those same counties'
    # real, fractional precinctsReporting instead -- averaging them (0.625,
    # 1.0, 0.6911765, 0.8823529, 1.0, 1.0 -> ~0.866) is what this provider
    # should actually report, not the misleading 100% the raw contest ratio
    # implies, NOR the same-shaped but wrong childLocalities field
    # percentReporting (a real, confirmed second regression, also
    # 2026-08-25: percentReporting moved only ~38%->46% over an hour of
    # real counting while MSNBC's own reporting -- and this same
    # precinctsReporting field -- had already reached ~87-88%). A 100%
    # reading here previously fed straight into is_mathematically_clinched
    # and called a leader "clinched" days before Georgia's own
    # isOfficialResults ever went true.
    child_localities = [
        {"name": [{"languageId": "en", "text": "Clayton County"}], "precinctsReporting": 0.625},
        {"name": [{"languageId": "en", "text": "DeKalb County"}], "precinctsReporting": 1.0},
        {"name": [{"languageId": "en", "text": "Gwinnett County"}], "precinctsReporting": 0.6911765},
        {"name": [{"languageId": "en", "text": "Henry County"}], "precinctsReporting": 0.8823529},
        {"name": [{"languageId": "en", "text": "Newton County"}], "precinctsReporting": 1.0},
        {"name": [{"languageId": "en", "text": "Rockdale County"}], "precinctsReporting": 1.0},
    ]
    provider = GeorgiaResultsProvider(session_factory=lambda: _FakeSession([]))
    handler = _ga_handler(votes=(5329, 4782), child_localities=child_localities)
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    result = await provider.fetch_results(_ga_race())

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    assert statewide  # sanity: the contest itself still matched
    expected = sum(loc["precinctsReporting"] for loc in child_localities) / len(child_localities)
    for r in statewide:
        assert r.pct_reporting == pytest.approx(expected)


# ---------- OklahomaResultsProvider ----------

_OK_TOKEN_BODY = json.dumps("Yfaketoken")


def _ok_config_response(have_sw=True, have_cw=True, counties=None):
    counties = counties if counties is not None else {"Options": ["", "", "Alpha", "Beta"], "Values": ["", "", "01", "02"]}
    return {"elecValid": True, "haveSWElec": have_sw, "haveCWElec": have_cw, "counties": counties}


def _ok_sw_payload(gov_rep_votes=(600, 400), reporting_pct=100.0, is_official=False):
    return {
        "isOfficial": is_official,
        "races": [
            {
                "raceID": 12001, "raceTitle": "FOR GOVERNOR", "raceTitle2": "Republican",
                "raceCandidates": [{"candName": "GENTNER DRUMMOND"}, {"candName": "MIKE MAZZEI"}],
            },
        ],
        "results": [
            {
                "raceID": 12001, "totalPrecincts": 100, "reportingPrecincts": int(reporting_pct),
                "reportingPercent": reporting_pct,
                "candResults": [{"totalVotes": gov_rep_votes[0]}, {"totalVotes": gov_rep_votes[1]}],
            },
        ],
    }


def _ok_cw_payload(votes):
    return {
        "isOfficial": False,
        "races": [
            {
                "raceID": 12001, "raceTitle": "FOR GOVERNOR", "raceTitle2": "Republican",
                "raceCandidates": [{"candName": "GENTNER DRUMMOND"}, {"candName": "MIKE MAZZEI"}],
            },
        ],
        "results": [
            {
                "raceID": 12001, "totalPrecincts": 10, "reportingPrecincts": 10, "reportingPercent": 100.0,
                "candResults": [{"totalVotes": votes[0]}, {"totalVotes": votes[1]}],
            },
        ],
    }


def _ok_race(county_row_names=("Alpha", "Beta")):
    race = _race(state_fips="40", party="REP", office_type=OfficeType.GOVERNOR, election_date=date(2026, 8, 25))
    race.candidates = [Candidate(name="Gentner Drummond", party="REP"), Candidate(name="Mike Mazzei", party="REP")]
    counties = [County(fips=f"400{i:02d}", state_fips="40", name=name) for i, name in enumerate(county_row_names)]
    race._test_counties = counties
    return race


@pytest.mark.asyncio
async def test_oklahoma_provider_returns_none_for_non_oklahoma_race():
    provider = OklahomaResultsProvider()
    result = await provider.fetch_results(_race(state_fips="21", office_type=OfficeType.GOVERNOR))
    assert result is None


@pytest.mark.asyncio
async def test_oklahoma_provider_returns_none_when_results_not_ready_yet():
    # Real pre-election-night state (confirmed live 2026-08-20 against the
    # real 2026-08-25 runoff): getconfig says the election is valid but
    # getelec's own races/results arrays are still empty.
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            return httpx.Response(200, text=_OK_TOKEN_BODY)
        if "getconfig" in str(request.url):
            return httpx.Response(200, json=_ok_config_response())
        return httpx.Response(200, json={"isOfficial": False, "races": [], "results": []})

    provider = OklahomaResultsProvider(session_factory=lambda: _FakeSession([]))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(_ok_race())
    assert result is None


@pytest.mark.asyncio
async def test_oklahoma_provider_matches_statewide_and_real_per_county_records():
    race = _ok_race()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "PUT":
            return httpx.Response(200, text=_OK_TOKEN_BODY)
        if "getconfig" in url:
            return httpx.Response(200, json=_ok_config_response())
        if "/SW/" in url:
            return httpx.Response(200, json=_ok_sw_payload())
        if "/CW/01" in url:
            return httpx.Response(200, json=_ok_cw_payload((60, 40)))
        if "/CW/02" in url:
            return httpx.Response(200, json=_ok_cw_payload((30, 20)))
        raise AssertionError(f"unexpected request: {url}")

    provider = OklahomaResultsProvider(session_factory=lambda: _FakeSession(race._test_counties))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(race)

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips is not None]
    assert {r.candidate_external_id: r.votes for r in statewide} == {"Gentner Drummond": 600, "Mike Mazzei": 400}
    assert not statewide[0].is_final  # isOfficial was False
    assert {r.county_fips for r in county_rows} == {"40000", "40001"}
    alpha_rows = {r.candidate_external_id: r.votes for r in county_rows if r.county_fips == "40000"}
    assert alpha_rows == {"Gentner Drummond": 60, "Mike Mazzei": 40}


@pytest.mark.asyncio
async def test_oklahoma_provider_is_final_once_statewide_marked_official():
    race = _ok_race(county_row_names=())

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "PUT":
            return httpx.Response(200, text=_OK_TOKEN_BODY)
        if "getconfig" in url:
            return httpx.Response(200, json=_ok_config_response(have_cw=False))
        return httpx.Response(200, json=_ok_sw_payload(is_official=True))

    provider = OklahomaResultsProvider(session_factory=lambda: _FakeSession([]))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(race)

    assert result is not None
    assert all(r.is_final for r in result)


@pytest.mark.asyncio
async def test_oklahoma_provider_skips_a_county_name_with_no_matching_county_row():
    race = _ok_race(county_row_names=("Alpha",))  # config lists Alpha + Beta, DB only has Alpha

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "PUT":
            return httpx.Response(200, text=_OK_TOKEN_BODY)
        if "getconfig" in url:
            return httpx.Response(200, json=_ok_config_response())
        if "/SW/" in url:
            return httpx.Response(200, json=_ok_sw_payload())
        if "/CW/01" in url:
            return httpx.Response(200, json=_ok_cw_payload((60, 40)))
        raise AssertionError(f"unexpected request for unmatched county: {url}")

    provider = OklahomaResultsProvider(session_factory=lambda: _FakeSession(race._test_counties))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(race)

    assert result is not None
    county_rows = [r for r in result if r.county_fips is not None]
    assert {r.county_fips for r in county_rows} == {"40000"}


@pytest.mark.asyncio
async def test_oklahoma_provider_matches_real_ballot_measure_by_question_number():
    # Real, confirmed gap this closes (2026-08-26): the real Aug 25 2026
    # feed carries real "STATE QUESTION NO. 844 LEGISLATIVE REFERENDUM NO.
    # 378"-style contests (real Yes/No vote totals) alongside the partisan
    # office races, but OklahomaResultsProvider never even tried to match
    # them -- is_supported_office didn't recognize BALLOT_MEASURE at all,
    # and the top-level `if not race.party: return None` gate rejected a
    # ballot measure's real party=None before ever reaching match_race.
    race = _race(state_fips="40", office_type=OfficeType.BALLOT_MEASURE,
                 district="State Question 845", election_date=date(2026, 8, 25))
    race.candidates = [Candidate(name="Yes", party=None), Candidate(name="No", party=None)]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "PUT":
            return httpx.Response(200, text=_OK_TOKEN_BODY)
        if "getconfig" in url:
            return httpx.Response(200, json=_ok_config_response(have_cw=False))
        return httpx.Response(200, json={
            "isOfficial": False,
            "races": [
                {
                    "raceID": 30003, "raceTitle": "STATE QUESTION NO. 845 LEGISLATIVE REFERENDUM NO. 380",
                    "raceTitle2": "",
                    "raceCandidates": [{"candName": "FOR THE PROPOSAL - YES"}, {"candName": "AGAINST THE PROPOSAL - NO"}],
                },
                # A different real question number in the same feed --
                # proves match_race keys off the real number right after
                # the matched prefix, not the referendum number or a bare
                # substring check, so this is never confused for it.
                {
                    "raceID": 30002, "raceTitle": "STATE QUESTION NO. 844 LEGISLATIVE REFERENDUM NO. 378",
                    "raceTitle2": "",
                    "raceCandidates": [{"candName": "FOR THE PROPOSAL - YES"}, {"candName": "AGAINST THE PROPOSAL - NO"}],
                },
            ],
            "results": [
                {
                    "raceID": 30003, "totalPrecincts": 100, "reportingPrecincts": 100, "reportingPercent": 100.0,
                    "candResults": [{"totalVotes": 292481}, {"totalVotes": 243064}],
                },
                {
                    "raceID": 30002, "totalPrecincts": 100, "reportingPrecincts": 100, "reportingPercent": 100.0,
                    "candResults": [{"totalVotes": 999}, {"totalVotes": 999}],
                },
            ],
        })

    provider = OklahomaResultsProvider(session_factory=lambda: _FakeSession([]))
    provider._http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    result = await provider.fetch_results(race)

    assert result is not None
    statewide = {r.candidate_external_id: r.votes for r in result if r.county_fips is None}
    assert statewide == {"Yes": 292481, "No": 243064}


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
    from dataclasses import replace
    assert result == [replace(record, source_provider="MockResultsProvider")]


@pytest.mark.asyncio
async def test_composite_provider_returns_none_when_all_providers_come_up_empty():
    provider = CompositeResultsProvider([UnavailableResultsProvider(), UnavailableResultsProvider()])
    result = await provider.fetch_results(_race())
    assert result is None


def test_get_results_provider_defaults_to_composite(monkeypatch):
    monkeypatch.delenv("AP_ELECTIONS_API_KEY", raising=False)
    assert isinstance(get_results_provider(), CompositeResultsProvider)


# ---------- RhodeIslandResultsProvider ----------

_RI_STATEWIDE_DATA = {
    "precinct_count": "395",
    "precincts_reporting": "395",
    "contests": [{
        "name": "REP Senator in Congress",
        "contest_party_designation": "REP",
        "precinct_count": "395",
        "precincts_reporting": "395",
        "candidates": [
            {"name": "Patricia Morgan", "party_code": "REP", "votes": "12108"},
            {"name": "Raymond T. McKay", "party_code": "REP", "votes": "6681"},
        ],
    }],
}

_RI_TOWN_DATA = {
    "precinct_count": "10",
    "precincts_reporting": "10",
    "contests": [{
        "name": "REP Senator in Congress",
        "contest_party_designation": "REP",
        "precinct_count": "10",
        "precincts_reporting": "10",
        "candidates": [
            {"name": "Patricia Morgan", "party_code": "REP", "votes": "500"},
            {"name": "Raymond T. McKay", "party_code": "REP", "votes": "100"},
        ],
    }],
}


def _ri_race(party="REP", office_type=OfficeType.SENATE, district=None):
    race = _race(state_fips="44", party=party, office_type=office_type, district=district)
    race.candidates = [
        Candidate(name="Patricia Morgan", party="REP", withdrawn=False),
        Candidate(name="Raymond T. McKay", party="REP", withdrawn=False),
    ]
    return race


@pytest.mark.asyncio
async def test_rhode_island_provider_returns_none_for_non_ri_race():
    provider = RhodeIslandResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="21", office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_rhode_island_provider_returns_none_for_a_race_with_no_party():
    provider = RhodeIslandResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_ri_race(party=None))
    assert result is None


@pytest.mark.asyncio
async def test_rhode_island_provider_returns_none_when_statewide_not_posted_yet(monkeypatch):
    # Real state before RI's S3 bucket posts anything -- a real 403
    # AccessDenied, surfaced as None by rhode_island_client, never a
    # fabricated in-progress count.
    async def fake_fetch(client, year, election_type, slug):
        return None

    monkeypatch.setattr(
        "app.services.results_provider.rhode_island_client.fetch_results_json", fake_fetch
    )
    provider = RhodeIslandResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_ri_race())
    assert result is None


@pytest.mark.asyncio
async def test_rhode_island_provider_returns_statewide_and_town_records(monkeypatch):
    county = County(fips="4400109280", state_fips="44", name="Bristol")

    async def fake_fetch(client, year, election_type, slug):
        if slug == "statewide":
            return _RI_STATEWIDE_DATA
        if slug == "bristol":
            return _RI_TOWN_DATA
        return None  # every other real town simply hasn't posted in this test

    monkeypatch.setattr(
        "app.services.results_provider.rhode_island_client.fetch_results_json", fake_fetch
    )
    provider = RhodeIslandResultsProvider(session_factory=lambda: _FakeSession([county]))
    result = await provider.fetch_results(_ri_race())

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    town = [r for r in result if r.county_fips is not None]

    assert {r.candidate_external_id: r.votes for r in statewide} == {
        "Patricia Morgan": 12108, "Raymond T. McKay": 6681,
    }
    assert {r.candidate_external_id: r.votes for r in town} == {
        "Patricia Morgan": 500, "Raymond T. McKay": 100,
    }
    assert all(r.county_fips == "4400109280" for r in town)
    assert all(not r.is_final for r in result)  # RI's own feed never marks a race certified/final


@pytest.mark.asyncio
async def test_rhode_island_provider_returns_none_for_district_mismatch(monkeypatch):
    # House is district-scoped -- a District 1 race must never pick up
    # District 2's real contest data.
    async def fake_fetch(client, year, election_type, slug):
        if slug != "statewide":
            return None
        return {
            "precinct_count": "10", "precincts_reporting": "10",
            "contests": [{
                "name": "DEM Representative in Congress District 2",
                "contest_party_designation": "DEM",
                "candidates": [{"name": "Seth Magaziner*", "party_code": "DEM", "votes": "25157"}],
            }],
        }

    monkeypatch.setattr(
        "app.services.results_provider.rhode_island_client.fetch_results_json", fake_fetch
    )
    provider = RhodeIslandResultsProvider(session_factory=lambda: _FakeSession([]))
    race = _ri_race(party="DEM", office_type=OfficeType.HOUSE, district="1")
    race.candidates = [Candidate(name="Seth Magaziner", party="DEM", withdrawn=False)]
    result = await provider.fetch_results(race)
    assert result is None


# ---------- DelawareResultsProvider ----------

# Real row shape confirmed live 2026-09-17 against elections.delaware.gov's
# real new results.enr JSON API (see delaware_client.py's own module
# docstring for the real 2026-09-17 site migration this replaced the old
# scraped-HTML shape with).
_DE_STATEWIDE_ROWS = [
    {
        "Total Precincts": 533, "Precincts Reported": 533,
        "Party Name": "Democratic Party", "Contest Title": "U.S. Senator",
        "Candidate Name": "CHRIS COONS", "Total Votes": "1500", "Percentage": 75.0,
    },
    {
        "Total Precincts": 533, "Precincts Reported": 533,
        "Party Name": "Republican Party", "Contest Title": "U.S. Senator",
        "Candidate Name": "MICHAEL KATZ", "Total Votes": "500", "Percentage": 25.0,
    },
]
_DE_COUNTY_ROWS = [
    {
        "Contest Title": "U.S. Senator", "Candidate Name": "CHRIS COONS",
        "New Castle": 1000, "Kent": 200, "Sussex": 300, "State": 1500,
    },
    {
        "Contest Title": "U.S. Senator", "Candidate Name": "MICHAEL KATZ",
        "New Castle": 300, "Kent": 100, "Sussex": 100, "State": 500,
    },
]


def _de_race(party="DEM", office_type=OfficeType.SENATE):
    race = _race(state_fips="10", party=party, office_type=office_type)
    race.candidates = [
        Candidate(name="Chris Coons", party="DEM", withdrawn=False),
        Candidate(name="Michael Katz", party="REP", withdrawn=False),
    ]
    return race


@pytest.mark.asyncio
async def test_delaware_provider_returns_none_for_non_de_race():
    provider = DelawareResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="21", office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_delaware_provider_returns_none_when_nothing_posted_yet(monkeypatch):
    async def fake_fetch(client, url):
        return None

    monkeypatch.setattr(
        "app.services.results_provider.delaware_client.fetch_json", fake_fetch
    )
    provider = DelawareResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_de_race())
    assert result is None


@pytest.mark.asyncio
async def test_delaware_provider_returns_statewide_and_county_records(monkeypatch):
    counties = [
        County(fips="10003", state_fips="10", name="New Castle"),
        County(fips="10001", state_fips="10", name="Kent"),
        County(fips="10005", state_fips="10", name="Sussex"),
    ]

    async def fake_fetch(client, url):
        return _DE_STATEWIDE_ROWS if "Statewide" in url else _DE_COUNTY_ROWS

    monkeypatch.setattr(
        "app.services.results_provider.delaware_client.fetch_json", fake_fetch
    )
    provider = DelawareResultsProvider(session_factory=lambda: _FakeSession(counties))
    result = await provider.fetch_results(_de_race(party="DEM"))

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips is not None]

    assert len(statewide) == 1
    assert statewide[0].candidate_external_id == "Chris Coons"
    assert statewide[0].votes == 1500
    assert statewide[0].pct_reporting == 1.0

    assert {r.county_fips: r.votes for r in county_rows} == {"10003": 1000, "10001": 200, "10005": 300}
    assert all(r.candidate_external_id == "Chris Coons" for r in county_rows)


@pytest.mark.asyncio
async def test_delaware_provider_only_returns_the_requested_partys_rows(monkeypatch):
    counties = [County(fips="10003", state_fips="10", name="New Castle")]

    async def fake_fetch(client, url):
        return _DE_STATEWIDE_ROWS if "Statewide" in url else _DE_COUNTY_ROWS

    monkeypatch.setattr(
        "app.services.results_provider.delaware_client.fetch_json", fake_fetch
    )
    provider = DelawareResultsProvider(session_factory=lambda: _FakeSession(counties))
    result = await provider.fetch_results(_de_race(party="REP"))
    assert result is not None
    assert all(r.candidate_external_id == "Michael Katz" for r in result)


# ---------- NewHampshireResultsProvider ----------

_NH_REAL_SHAPE_HTML = """
<html><body><div class="field__item"><div>
<p>Governor - <a href="/sites/g/files/x/gov-rep.xlsx" filename="a.xlsx">excel</a></p>
</div></div></body></html>
"""


def _nh_make_workbook_bytes(rows):
    import io as _io

    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_NH_WORKBOOK_ROWS = [
    ["", "State of New Hampshire - Primary Election"],
    ["2026-09-08", "Governor - Republican"],
    ["Summary By Counties", "Kelly Ayotte, r", "Joyce Craig, d", "Write-Ins", "Overvotes", "Undervotes"],
    ["Belknap", 5869, 20, 15, 8, 123],
    ["Carroll", 4181, 13, 6, 2, 67],
    ["TOTALS", 10050, 33, 21, 10, 190],
]


def _nh_race(party="REP", office_type=OfficeType.GOVERNOR):
    race = _race(state_fips="33", party=party, office_type=office_type)
    race.candidates = [
        Candidate(name="Kelly Ayotte", party="REP", withdrawn=False),
        Candidate(name="Joyce Craig", party="DEM", withdrawn=False),
    ]
    return race


@pytest.mark.asyncio
async def test_new_hampshire_provider_returns_none_for_non_nh_race():
    provider = NewHampshireResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="21", office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_new_hampshire_provider_returns_none_when_nothing_posted_yet(monkeypatch):
    async def fake_fetch_html(client, url):
        return None

    monkeypatch.setattr(
        "app.services.results_provider.new_hampshire_client.fetch_results_html", fake_fetch_html
    )
    provider = NewHampshireResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_nh_race())
    assert result is None


@pytest.mark.asyncio
async def test_new_hampshire_provider_returns_statewide_and_county_records(monkeypatch):
    counties = [
        County(fips="33001", state_fips="33", name="Belknap"),
        County(fips="33003", state_fips="33", name="Carroll"),
    ]

    async def fake_fetch_html(client, url):
        return _NH_REAL_SHAPE_HTML

    async def fake_fetch_workbook(client, url, referer):
        return _nh_make_workbook_bytes(_NH_WORKBOOK_ROWS)

    monkeypatch.setattr(
        "app.services.results_provider.new_hampshire_client.fetch_results_html", fake_fetch_html
    )
    monkeypatch.setattr(
        "app.services.results_provider.new_hampshire_client.fetch_workbook_bytes", fake_fetch_workbook
    )
    provider = NewHampshireResultsProvider(session_factory=lambda: _FakeSession(counties))
    result = await provider.fetch_results(_nh_race(party="REP"))

    assert result is not None
    statewide = [r for r in result if r.county_fips is None]
    county_rows = [r for r in result if r.county_fips is not None]

    assert len(statewide) == 1
    assert statewide[0].candidate_external_id == "Kelly Ayotte"
    assert statewide[0].votes == 10050

    assert {r.county_fips: r.votes for r in county_rows} == {"33001": 5869, "33003": 4181}


@pytest.mark.asyncio
async def test_new_hampshire_provider_excludes_the_other_partys_write_in_candidate(monkeypatch):
    # NH's semi-closed primary lets a real Democratic write-in appear on
    # the Republican workbook -- a REP-party race must never surface it.
    counties = [County(fips="33001", state_fips="33", name="Belknap")]

    async def fake_fetch_html(client, url):
        return _NH_REAL_SHAPE_HTML

    async def fake_fetch_workbook(client, url, referer):
        return _nh_make_workbook_bytes(_NH_WORKBOOK_ROWS)

    monkeypatch.setattr(
        "app.services.results_provider.new_hampshire_client.fetch_results_html", fake_fetch_html
    )
    monkeypatch.setattr(
        "app.services.results_provider.new_hampshire_client.fetch_workbook_bytes", fake_fetch_workbook
    )
    provider = NewHampshireResultsProvider(session_factory=lambda: _FakeSession(counties))
    result = await provider.fetch_results(_nh_race(party="REP"))
    assert result is not None
    assert all(r.candidate_external_id == "Kelly Ayotte" for r in result)


# ---------- MassachusettsResultsProvider ----------

_MA_BOSTON_HTML = """
<div class="paragraphs-item-election-contest-results" id="5">
  <h3 class="m-v000">Governor - Democratic Primary</h3>
  <div class="precinct precinct_total g--4"><span>250 of 255| 98.04% </span></div>
  <div class="paragraphs-item-election-candidate-results">
    <div class="g candidate_results">
      <div><strong> Maura Healey</strong></div>
      <div><span>Votes: 120,000 | 88.00%</span></div>
    </div>
  </div>
</div>
"""


def _ma_race(party="DEM", office_type=OfficeType.GOVERNOR):
    race = _race(state_fips="25", party=party, office_type=office_type)
    race.candidates = [Candidate(name="Maura Healey", party="DEM", withdrawn=False)]
    return race


@pytest.mark.asyncio
async def test_massachusetts_provider_returns_none_for_non_ma_race():
    provider = MassachusettsResultsProvider(session_factory=lambda: _FakeSession([]))
    result = await provider.fetch_results(_race(state_fips="21", office_type=OfficeType.SENATE))
    assert result is None


@pytest.mark.asyncio
async def test_massachusetts_provider_only_returns_data_for_configured_towns(monkeypatch):
    # Real, disclosed design: most of MA's 351 real towns have no
    # registered parser at all -- a town without one is never fetched,
    # never guessed at, simply absent from the result.
    boston = County(fips="2507000", state_fips="25", name="Boston")
    unconfigured_town = County(fips="2599999", state_fips="25", name="SomeUnconfiguredTown")

    async def fake_fetch(client, url):
        return _MA_BOSTON_HTML

    monkeypatch.setattr(
        "app.services.results_provider.massachusetts_client.fetch_results_html", fake_fetch
    )
    provider = MassachusettsResultsProvider(session_factory=lambda: _FakeSession([boston, unconfigured_town]))
    result = await provider.fetch_results(_ma_race())

    assert result is not None
    assert len(result) == 1
    assert result[0].county_fips == "2507000"
    assert result[0].candidate_external_id == "Maura Healey"
    assert result[0].votes == 120000


@pytest.mark.asyncio
async def test_massachusetts_provider_never_emits_a_statewide_row(monkeypatch):
    # A partial-town sum dressed up as a statewide total would be exactly
    # the fabrication CLAUDE.md prohibits -- see class docstring.
    boston = County(fips="2507000", state_fips="25", name="Boston")

    async def fake_fetch(client, url):
        return _MA_BOSTON_HTML

    monkeypatch.setattr(
        "app.services.results_provider.massachusetts_client.fetch_results_html", fake_fetch
    )
    provider = MassachusettsResultsProvider(session_factory=lambda: _FakeSession([boston]))
    result = await provider.fetch_results(_ma_race())
    assert result is not None
    assert all(r.county_fips is not None for r in result)


@pytest.mark.asyncio
async def test_massachusetts_provider_returns_none_when_no_town_has_data(monkeypatch):
    async def fake_fetch(client, url):
        return None

    monkeypatch.setattr(
        "app.services.results_provider.massachusetts_client.fetch_results_html", fake_fetch
    )
    boston = County(fips="2507000", state_fips="25", name="Boston")
    provider = MassachusettsResultsProvider(session_factory=lambda: _FakeSession([boston]))
    result = await provider.fetch_results(_ma_race())
    assert result is None


@pytest.mark.asyncio
async def test_massachusetts_provider_matches_the_correct_house_district(monkeypatch):
    # Real gap this guards (found live against Bedford's own real Sept 3,
    # 2024 State Primary PDF): a MA town can carry TWO real U.S. House
    # contests on the same ballot (MA-05 and MA-06 both real, both on
    # Bedford's own document) -- matching on office_type/party alone
    # would silently pick whichever came first in the source, regardless
    # of which district this specific Race actually is.
    bedford = County(fips="2505690", state_fips="25", name="Bedford")

    def fake_parser(text):
        return [
            massachusetts_client.TownContest(
                office_type=OfficeType.HOUSE, party="DEM", district="05",
                choices=[massachusetts_client.TownChoiceResult(raw_name="Katherine M. Clark", votes=85, pct_reporting=1.0)],
            ),
            massachusetts_client.TownContest(
                office_type=OfficeType.HOUSE, party="DEM", district="06",
                choices=[massachusetts_client.TownChoiceResult(raw_name="Seth Moulton", votes=1561, pct_reporting=1.0)],
            ),
        ]

    monkeypatch.setitem(
        massachusetts_client.TOWN_PARSERS, "Bedford",
        massachusetts_client.TownConfig(results_url="https://example.invalid/bedford.pdf", parser=fake_parser, content_type="pdf"),
    )

    async def fake_fetch(client, url):
        return "irrelevant -- fake_parser ignores its own text argument"

    monkeypatch.setattr(
        "app.services.results_provider.massachusetts_client.fetch_results_pdf_text", fake_fetch
    )
    provider = MassachusettsResultsProvider(session_factory=lambda: _FakeSession([bedford]))

    race_05 = _race(state_fips="25", party="DEM", office_type=OfficeType.HOUSE, district="05")
    race_05.candidates = [Candidate(name="Katherine M. Clark", party="DEM", withdrawn=False)]
    result_05 = await provider.fetch_results(race_05)
    assert result_05 is not None
    assert len(result_05) == 1
    assert result_05[0].candidate_external_id == "Katherine M. Clark"
    assert result_05[0].votes == 85

    race_06 = _race(state_fips="25", party="DEM", office_type=OfficeType.HOUSE, district="06")
    race_06.candidates = [Candidate(name="Seth Moulton", party="DEM", withdrawn=False)]
    result_06 = await provider.fetch_results(race_06)
    assert result_06 is not None
    assert len(result_06) == 1
    assert result_06[0].candidate_external_id == "Seth Moulton"
    assert result_06[0].votes == 1561


@pytest.mark.asyncio
async def test_enhanced_voting_provider_never_reads_another_stages_election_for_a_race(monkeypatch):
    """A state keeps its August primaries configured. A November GENERAL Senate race must come from the November election's contests, never from the primary's Senate contest."""
    primary = EnhancedVotingElection(state_fips="51", base_url="https://example.com/api/elections/virginia", election_id="2026-August-Republican-Primary", party=None,
                                     last_verified=date(2026, 8, 4), source_url="https://example.com")
    general = EnhancedVotingElection(state_fips="51", base_url="https://example.com/api/elections/virginia", election_id="2026-November-General", party=None,
                                     last_verified=date(2026, 10, 22), source_url="https://example.com")
    provider = EnhancedVotingResultsProvider(session_factory=lambda: _FakeSession([primary, general]))
    dates = {"2026-August-Republican-Primary": "2026-08-04", "2026-November-General": "2026-11-03"}
    asked = []

    async def verified(client, base_url, election_id, day):
        if dates[election_id] != day or day != "2026-11-03":
            raise ValueError("wrong stage")
        return {"electionDate": day, "isProduction": True}

    monkeypatch.setattr("app.services.results_provider.enhanced_voting_client.verify_general_election", verified)

    async def fake_date(client, base_url, election_id):
        return dates[election_id]

    async def fake_items(client, base_url, election_id):
        asked.append(election_id)
        return [{
            "name": [{"languageId": "en", "text": "Member, United States Senate"}], "voteTotal": 100, "reportingStatus": {"reportingUnits": 1, "totalUnits": 1},
            "summaryResults": {"ballotOptions": [{"name": [{"languageId": "en", "text": f"Candidate of {election_id}"}], "voteCount": 100, "isWinner": None}]},
        }]

    monkeypatch.setattr("app.services.results_provider.enhanced_voting_client.fetch_election_date", fake_date)
    monkeypatch.setattr("app.services.results_provider.enhanced_voting_client.fetch_ballot_items", fake_items)

    result = await provider.fetch_results(_race(state_fips="51", election_date=date(2026, 11, 3)))
    assert asked == ["2026-November-General"] and result[0].candidate_external_id == "Candidate of 2026-November-General"      # the primary was skipped, not read
    asked.clear()
    assert (await provider.fetch_results(_race(state_fips="51", election_date=date(2026, 8, 4))))[0].candidate_external_id == "Candidate of 2026-August-Republican-Primary"
    asked.clear()
    assert await provider.fetch_results(_race(state_fips="51", election_date=date(2026, 12, 1))) is None and asked == []         # no configured election on that date


@pytest.mark.asyncio
async def test_election_date_lookup_reads_the_platforms_own_date_and_remembers_it():
    from app.services import enhanced_voting_client as evc

    real_lookup = _REAL_FETCH_ELECTION_DATE                                   # the autouse fixture above replaces the module attribute
    calls = []

    class Client:
        async def get(self, url, headers=None):
            calls.append(url)

            class R:
                content = b'{"electionDate":"2026-11-03T00:00:00"}'

                def raise_for_status(self):
                    return None

                def json(self):
                    return {"electionDate": "2026-11-03T00:00:00"}

            return R()

    evc._election_date_cache.clear()
    assert await real_lookup(Client(), "https://x/api/elections/virginia", "g") == "2026-11-03"
    assert await real_lookup(Client(), "https://x/api/elections/virginia", "g") == "2026-11-03" and len(calls) == 1
