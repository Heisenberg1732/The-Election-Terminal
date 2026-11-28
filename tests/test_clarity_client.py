import httpx
import pytest

from app.models.election import OfficeType
from app.services import clarity_client
from app.services.clarity_client import ClarityChoiceResult, contest_to_results, match_contest


# ---------- contest_to_results ----------

def test_contest_to_results_maps_parallel_arrays():
    contest = {
        "C": "Governor", "TP": 100, "PR": 25,
        "CH": ["Jane Doe", "John Smith"], "V": [750, 250], "PCT": [75.0, 25.0], "W": [0, 0],
    }
    results = contest_to_results(contest)
    assert results == [
        ClarityChoiceResult(name="Jane Doe", votes=750, vote_pct=0.75, pct_reporting=0.25, declared_winner=None),
        ClarityChoiceResult(name="John Smith", votes=250, vote_pct=0.25, pct_reporting=0.25, declared_winner=None),
    ]


def test_contest_to_results_zero_precincts_reports_zero_not_error():
    contest = {"C": "Empty Race", "TP": 0, "PR": 0, "CH": ["Only One"], "V": [0], "PCT": [0.0], "W": [0]}
    results = contest_to_results(contest)
    assert results[0].pct_reporting == 0.0


def test_contest_to_results_zero_before_any_declared_winner_is_none_not_false():
    # No candidate has W=1 yet -> undecided, every candidate's declared_winner is None
    contest = {
        "C": "Governor", "TP": 10, "PR": 3,
        "CH": ["A", "B"], "V": [10, 5], "PCT": [66.6, 33.3], "W": [0, 0],
    }
    results = contest_to_results(contest)
    assert [r.declared_winner for r in results] == [None, None]


def test_contest_to_results_declared_winner_true_and_false_once_someone_is_declared():
    contest = {
        "C": "Governor", "TP": 100, "PR": 100,
        "CH": ["A", "B"], "V": [900, 100], "PCT": [90.0, 10.0], "W": [1, 0],
    }
    results = contest_to_results(contest)
    assert results[0].declared_winner is True
    assert results[1].declared_winner is False


# ---------- match_contest ----------

CONTESTS = [
    {"C": "Amendment 1 (CONSTITUTIONAL)", "CH": ["Yes", "No"]},
    {"C": "Governor", "CH": ["A", "B"]},
    {"C": "United States Senator", "CH": ["C", "D"]},
    {"C": "United States Representative - District 5", "CH": ["E", "F"]},
    {"C": "United States Representative - District 12", "CH": ["G", "H"]},
]


def test_match_contest_governor():
    assert match_contest(CONTESTS, OfficeType.GOVERNOR, None)["C"] == "Governor"


def test_match_contest_senate():
    assert match_contest(CONTESTS, OfficeType.SENATE, None)["C"] == "United States Senator"


def test_match_contest_house_by_district():
    result = match_contest(CONTESTS, OfficeType.HOUSE, "5")
    assert result["C"] == "United States Representative - District 5"


def test_match_contest_house_zero_padded_district():
    result = match_contest(CONTESTS, OfficeType.HOUSE, "05")
    assert result["C"] == "United States Representative - District 5"


def test_match_contest_house_ambiguous_district_without_narrowing():
    # District given but doesn't narrow to exactly one -> don't guess
    assert match_contest(CONTESTS, OfficeType.HOUSE, "99") is None


def test_match_contest_no_keyword_match_returns_none():
    assert match_contest(CONTESTS, OfficeType.ATTORNEY_GENERAL, None) is None


def test_match_contest_unsupported_office_type_returns_none():
    assert match_contest(CONTESTS, OfficeType.BALLOT_MEASURE, None) is None


def test_match_contest_ambiguous_statewide_match_returns_none():
    contests = [{"C": "Governor Special Election"}, {"C": "Governor"}]
    assert match_contest(contests, OfficeType.GOVERNOR, None) is None


# ---------- match_contest party filtering (real gap: South Carolina's live
# Clarity feed runs concurrent REP/DEM Senate contests under the same
# office keyword, confirmed live 2026-08-20) ----------

_PARTISAN_SENATE_CONTESTS = [
    {"C": "U.S.  Senate  - REP", "CH": ["A", "B"]},
    {"C": "U.S.  Senate  - DEM", "CH": ["C", "D"]},
]


def test_match_contest_party_selects_the_matching_partisan_contest():
    rep = match_contest(_PARTISAN_SENATE_CONTESTS, OfficeType.SENATE, None, "REP")
    dem = match_contest(_PARTISAN_SENATE_CONTESTS, OfficeType.SENATE, None, "DEM")
    assert rep["C"] == "U.S.  Senate  - REP"
    assert dem["C"] == "U.S.  Senate  - DEM"


def test_match_contest_without_party_stays_ambiguous_between_partisan_contests():
    assert match_contest(_PARTISAN_SENATE_CONTESTS, OfficeType.SENATE, None) is None


def test_match_contest_party_never_matches_the_other_partys_contest():
    # Real regression this guards: a DEM-party race must never silently
    # fall back to the REP contest just because it's the only one present.
    rep_only = [{"C": "U.S.  Senate  - REP", "CH": ["A", "B"]}]
    assert match_contest(rep_only, OfficeType.SENATE, None, "DEM") is None
    assert match_contest(rep_only, OfficeType.SENATE, None, "REP") is not None


def test_match_contest_party_does_not_exclude_a_contest_with_no_party_suffix():
    # A real nonpartisan/blanket contest (no recognizable party token in its
    # own name) should never be excluded just because the caller's race
    # happens to have a party.
    nonpartisan = [{"C": "United States Senate", "CH": ["A", "B"]}]
    assert match_contest(nonpartisan, OfficeType.SENATE, None, "DEM") is not None


# ---------- match_candidate ----------

class _FakeCandidate:
    def __init__(self, name):
        self.name = name


def test_match_candidate_exact_name():
    candidates = [_FakeCandidate("Jane Doe"), _FakeCandidate("John Smith")]
    assert clarity_client.match_candidate("Jane Doe", candidates).name == "Jane Doe"


def test_match_candidate_tolerates_a_missing_middle_name():
    # Real regression this guards: Clarity's own feed dropped the middle
    # initial this app's stored Candidate.name kept (confirmed live
    # 2026-08-20: South Carolina's "Ralph Norman" vs this app's "Ralph W
    # Norman") -- an exact-string match would silently drop these votes.
    candidates = [_FakeCandidate("Ralph W Norman"), _FakeCandidate("Darline Graham")]
    assert clarity_client.match_candidate("Ralph Norman", candidates).name == "Ralph W Norman"


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    candidates = [_FakeCandidate("Brandon Brown"), _FakeCandidate("Charlie Brown")]
    assert clarity_client.match_candidate("Brandon Brown", candidates).name == "Brandon Brown"


def test_match_candidate_returns_none_for_unresolvable_ambiguous_surname():
    candidates = [_FakeCandidate("Pat Herrmann"), _FakeCandidate("Chris Herrmann")]
    assert clarity_client.match_candidate("J Herrmann", candidates) is None


def test_match_candidate_returns_none_when_no_surname_matches_at_all():
    candidates = [_FakeCandidate("Jane Doe")]
    assert clarity_client.match_candidate("Totally Different Person", candidates) is None


# ---------- fetch_summary (HTTP + caching), via a mocked transport ----------

@pytest.mark.asyncio
async def test_fetch_summary_two_step_fetch_and_cache(monkeypatch):
    clarity_client._cache.clear()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path.endswith("current_ver.txt"):
            return httpx.Response(200, text="42")
        assert "/42/json/en/summary.json" in str(request.url)
        return httpx.Response(200, json=[{"C": "Governor"}])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        contests = await clarity_client.fetch_summary(client, "CO", "111056")
        assert contests == [{"C": "Governor"}]
        assert len(calls) == 2

        # second call within the TTL should hit the cache, not issue new requests
        contests_again = await clarity_client.fetch_summary(client, "CO", "111056")
        assert contests_again == [{"C": "Governor"}]
        assert len(calls) == 2


@pytest.mark.asyncio
async def test_fetch_summary_sends_user_agent_header():
    seen_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers["user-agent"] = request.headers.get("user-agent")
        if request.url.path.endswith("current_ver.txt"):
            return httpx.Response(200, text="1")
        return httpx.Response(200, json=[])

    clarity_client._cache.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await clarity_client.fetch_summary(client, "GA", "555")
    assert seen_headers["user-agent"] == clarity_client.USER_AGENT


# ---------- county_results_for_contest ----------

def test_county_results_for_contest_matches_by_real_k_not_array_position():
    # Real regression this guards (2026-08-20, Iowa): details.json's own
    # Contests array is NOT in the same order as summary.json's contest
    # list -- Iowa's real "Governor - Rep." is summary index 5 but details
    # index 10. K is the only reliable real join key.
    details_contests = [
        {"K": "9999", "P": ["Wrong County"], "V": [[1, 2]]},
        {"K": "2000", "P": ["Adair", "O'Brien"], "V": [[10, 20], [30, 40]]},
    ]
    rows = clarity_client.county_results_for_contest(details_contests, "2000")
    assert rows == [("Adair", [10, 20]), ("O'Brien", [30, 40])]


def test_county_results_for_contest_empty_for_unmatched_key():
    details_contests = [{"K": "1000", "P": ["Adair"], "V": [[1, 2]]}]
    assert clarity_client.county_results_for_contest(details_contests, "9999") == []


def test_county_results_for_contest_empty_for_none_key():
    details_contests = [{"K": "1000", "P": ["Adair"], "V": [[1, 2]]}]
    assert clarity_client.county_results_for_contest(details_contests, None) == []


# ---------- fetch_details (HTTP + caching), via a mocked transport ----------

@pytest.mark.asyncio
async def test_fetch_details_two_step_fetch_and_cache():
    clarity_client._cache.clear()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path.endswith("current_ver.txt"):
            return httpx.Response(200, text="42")
        assert "/42/json/details.json" in str(request.url)
        return httpx.Response(200, json={"Contests": [{"K": "1000", "P": ["Adair"], "V": [[1, 2]]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        details = await clarity_client.fetch_details(client, "IA", "126082")
        assert details == [{"K": "1000", "P": ["Adair"], "V": [[1, 2]]}]
        assert len(calls) == 2

        details_again = await clarity_client.fetch_details(client, "IA", "126082")
        assert details_again == details
        assert len(calls) == 2  # cached, no new requests


@pytest.mark.asyncio
async def test_fetch_details_returns_none_when_the_election_has_no_details_json():
    clarity_client._cache.clear()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("current_ver.txt"):
            return httpx.Response(200, text="1")
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        details = await clarity_client.fetch_details(client, "WY", "1")
        assert details is None
