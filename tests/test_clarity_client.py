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
