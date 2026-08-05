import httpx
import pytest

from app.models.election import OfficeType
from app.services import enhanced_voting_client
from app.services.enhanced_voting_client import EnhancedVotingChoiceResult, contest_to_results, match_contest

# Literal shape verified live against Virginia's real API on 2026-08-04
# (enr.elections.virginia.gov/results/public/api/elections/virginia/2026-August-Republican-Primary/ballot-items/{id}),
# trimmed to the fields the code actually reads.
_REAL_CONTEST = {
    "id": "01000000-58cf-15cc-1fa5-08deddc90e34",
    "name": [{"languageId": "en", "text": "Member, United States Senate"}],
    "voteTotal": 184757,
    "reportingStatus": {"reportingUnits": 129, "totalUnits": 133},
    "summaryResults": {
        "ballotOptions": [
            {
                "name": [{"languageId": "en", "text": "Bert Mizusawa"}],
                "voteCount": 95550,
                "party": {"abbreviation": "R"},
                "isWriteIn": False,
                "isWinner": None,
            },
            {
                "name": [{"languageId": "en", "text": "Kim Farington"}],
                "voteCount": 36151,
                "party": {"abbreviation": "R"},
                "isWriteIn": False,
                "isWinner": None,
            },
        ],
    },
}


# ---------- contest_to_results ----------

def test_contest_to_results_maps_real_va_shape():
    results = contest_to_results(_REAL_CONTEST)
    assert results == [
        EnhancedVotingChoiceResult(
            name="Bert Mizusawa", votes=95550, vote_pct=pytest.approx(95550 / 184757),
            pct_reporting=pytest.approx(129 / 133), declared_winner=None,
        ),
        EnhancedVotingChoiceResult(
            name="Kim Farington", votes=36151, vote_pct=pytest.approx(36151 / 184757),
            pct_reporting=pytest.approx(129 / 133), declared_winner=None,
        ),
    ]


def test_contest_to_results_zero_vote_total_reports_zero_not_error():
    contest = {
        "voteTotal": 0,
        "reportingStatus": {"reportingUnits": 0, "totalUnits": 2},
        "summaryResults": {"ballotOptions": [{"name": [{"languageId": "en", "text": "A"}], "voteCount": 0}]},
    }
    results = contest_to_results(contest)
    assert results[0].vote_pct == 0.0
    assert results[0].pct_reporting == 0.0


def test_contest_to_results_declared_winner_true_and_false_once_someone_is_declared():
    contest = {
        "voteTotal": 1000,
        "reportingStatus": {"reportingUnits": 133, "totalUnits": 133},
        "summaryResults": {"ballotOptions": [
            {"name": [{"languageId": "en", "text": "A"}], "voteCount": 900, "isWinner": True},
            {"name": [{"languageId": "en", "text": "B"}], "voteCount": 100, "isWinner": False},
        ]},
    }
    results = contest_to_results(contest)
    assert results[0].declared_winner is True
    assert results[1].declared_winner is False


def test_contest_to_results_no_declared_winner_yet_is_none_not_false():
    contest = {
        "voteTotal": 1000,
        "reportingStatus": {"reportingUnits": 1, "totalUnits": 133},
        "summaryResults": {"ballotOptions": [
            {"name": [{"languageId": "en", "text": "A"}], "voteCount": 10, "isWinner": None},
            {"name": [{"languageId": "en", "text": "B"}], "voteCount": 5, "isWinner": None},
        ]},
    }
    results = contest_to_results(contest)
    assert [r.declared_winner for r in results] == [None, None]


# ---------- match_contest ----------

_CONTESTS = [
    {"name": [{"languageId": "en", "text": "Member, United States Senate"}]},
    {"name": [{"languageId": "en", "text": "Governor"}]},
    {"name": [{"languageId": "en", "text": "Member, House of Representatives (5th District)"}]},
    {"name": [{"languageId": "en", "text": "U.S. Representative - Congressional District 1"}]},
]


def test_match_contest_senate_va_phrasing():
    result = match_contest(_CONTESTS, OfficeType.SENATE, None)
    assert enhanced_voting_client._english_text(result["name"]) == "Member, United States Senate"


def test_match_contest_house_va_phrasing_by_district():
    result = match_contest(_CONTESTS, OfficeType.HOUSE, "05")
    assert "5th District" in enhanced_voting_client._english_text(result["name"])


def test_match_contest_house_wa_phrasing_by_district():
    result = match_contest(_CONTESTS, OfficeType.HOUSE, "1")
    assert "Congressional District 1" in enhanced_voting_client._english_text(result["name"])


def test_match_contest_no_keyword_match_returns_none():
    assert match_contest(_CONTESTS, OfficeType.ATTORNEY_GENERAL, None) is None


def test_match_contest_house_ambiguous_district_returns_none():
    assert match_contest(_CONTESTS, OfficeType.HOUSE, "99") is None


# ---------- fetch_ballot_items (HTTP), via a mocked transport ----------

@pytest.mark.asyncio
async def test_fetch_ballot_items_unwraps_data_key_and_sends_user_agent():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["user_agent"] = request.headers.get("user-agent")
        return httpx.Response(200, json={"data": [{"id": "x"}], "limit": 0, "offset": 0, "totalRecordCount": 1})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await enhanced_voting_client.fetch_ballot_items(client, "https://example.com/api/elections/virginia", "2026-slug")

    assert items == [{"id": "x"}]
    assert seen["url"] == "https://example.com/api/elections/virginia/2026-slug/ballot-items"
    assert seen["user_agent"] == enhanced_voting_client.USER_AGENT
