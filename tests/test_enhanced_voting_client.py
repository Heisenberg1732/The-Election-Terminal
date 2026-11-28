import httpx
import pytest

from app.models.election import OfficeType
from app.services import enhanced_voting_client
from app.services.enhanced_voting_client import (
    EnhancedVotingChoiceResult,
    breakdown_to_localities,
    contest_to_results,
    match_contest,
)

# Real shape verified live against Virginia's real API on 2026-08-18
# (.../ballot-items/{id} detail response's breakdownResults array), trimmed
# to the fields the code actually reads. mapFeatureId "001" is Virginia's
# own real 3-digit FIPS county-code suffix for Accomack County (real fips
# 51001).
_REAL_VA_BREAKDOWN_DETAIL = {
    "breakdownResults": [
        {
            "locality": {"name": [{"languageId": "en", "text": "ACCOMACK COUNTY"}], "mapFeatureId": "001"},
            "voteTotal": 1059,
            "precinctReportingStatus": {"reportingUnits": 16, "totalUnits": 16},
            "ballotOptions": [
                {"name": [{"languageId": "en", "text": "Bert Mizusawa"}], "voteCount": 607, "isWinner": None},
                {"name": [{"languageId": "en", "text": "Kim Farington"}], "voteCount": 452, "isWinner": None},
            ],
        },
        {
            "locality": {"name": [{"languageId": "en", "text": "ALEXANDRIA CITY"}], "mapFeatureId": "510"},
            "voteTotal": 1560,
            "precinctReportingStatus": {"reportingUnits": 12, "totalUnits": 12},
            "ballotOptions": [
                {"name": [{"languageId": "en", "text": "Bert Mizusawa"}], "voteCount": 700, "isWinner": None},
                {"name": [{"languageId": "en", "text": "Kim Farington"}], "voteCount": 860, "isWinner": None},
            ],
        },
    ]
}

# Real shape verified live against Washington's real API. mapFeatureId here
# is the county's own name, not a FIPS suffix (Washington's real convention).
_REAL_WA_BREAKDOWN_DETAIL = {
    "breakdownResults": [
        {
            "locality": {"name": [{"languageId": "en", "text": "King County"}], "mapFeatureId": "KING"},
            "voteTotal": 63173,
            "precinctReportingStatus": {"reportingUnits": 400, "totalUnits": 500},
            "ballotOptions": [{"name": [{"languageId": "en", "text": "A"}], "voteCount": 63173, "isWinner": None}],
        },
    ]
}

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


# ---------- breakdown_to_localities ----------

def test_breakdown_to_localities_reads_real_va_shape():
    localities = breakdown_to_localities(_REAL_VA_BREAKDOWN_DETAIL)
    assert [l.locality_name for l in localities] == ["ACCOMACK COUNTY", "ALEXANDRIA CITY"]
    assert [l.map_feature_id for l in localities] == ["001", "510"]
    accomack = localities[0]
    assert accomack.choices == [
        EnhancedVotingChoiceResult(
            name="Bert Mizusawa", votes=607, vote_pct=pytest.approx(607 / 1059),
            pct_reporting=1.0, declared_winner=None,
        ),
        EnhancedVotingChoiceResult(
            name="Kim Farington", votes=452, vote_pct=pytest.approx(452 / 1059),
            pct_reporting=1.0, declared_winner=None,
        ),
    ]


def test_breakdown_to_localities_reads_real_wa_shape_with_name_map_feature_id():
    localities = breakdown_to_localities(_REAL_WA_BREAKDOWN_DETAIL)
    assert localities[0].locality_name == "King County"
    assert localities[0].map_feature_id == "KING"
    assert localities[0].choices[0].pct_reporting == pytest.approx(400 / 500)


def test_breakdown_to_localities_empty_when_no_breakdown_results():
    assert breakdown_to_localities({}) == []


# ---------- fetch_ballot_item_detail (HTTP), via a mocked transport ----------

@pytest.mark.asyncio
async def test_fetch_ballot_item_detail_hits_real_url_shape():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json=_REAL_VA_BREAKDOWN_DETAIL)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        detail = await enhanced_voting_client.fetch_ballot_item_detail(
            client, "https://example.com/api/elections/virginia", "2026-slug", "abc-123"
        )

    assert detail == _REAL_VA_BREAKDOWN_DETAIL
    assert seen["url"] == "https://example.com/api/elections/virginia/2026-slug/ballot-items/abc-123"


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


# ---------- Georgia's "V2" platform shape ----------

def test_clean_georgia_candidate_name_strips_party_suffix_and_quoted_nickname():
    assert enhanced_voting_client.clean_georgia_candidate_name('Everton "EJ" Blair (Dem)') == "Everton Blair"
    assert enhanced_voting_client.clean_georgia_candidate_name("Marcye Scott (Dem)") == "Marcye Scott"
    assert enhanced_voting_client.clean_georgia_candidate_name("No Suffix Here") == "No Suffix Here"


def test_find_election_id_matches_by_real_election_date():
    jurisdiction_data = {
        "elections": [
            {"publicElectionId": "2014JanSpec", "electionDate": "2014-01-07"},
            {"publicElectionId": "08252026SpecialElectionRunoff", "electionDate": "2026-08-25"},
        ]
    }
    assert enhanced_voting_client.find_election_id(jurisdiction_data, "2026-08-25") == "08252026SpecialElectionRunoff"
    assert enhanced_voting_client.find_election_id(jurisdiction_data, "2099-01-01") is None


@pytest.mark.asyncio
async def test_fetch_election_data_hits_real_v2_url_shape():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"ballotItems": [], "election": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data = await enhanced_voting_client.fetch_election_data(
            client, "https://results.sos.ga.gov/results/public/api", "Georgia", "08252026SpecialElectionRunoff",
        )

    assert data == {"ballotItems": [], "election": {}}
    assert seen["url"] == (
        "https://results.sos.ga.gov/results/public/api/elections/Georgia/08252026SpecialElectionRunoff/data"
    )


@pytest.mark.asyncio
async def test_fetch_ballot_item_breakdown_unwraps_and_hits_real_url_shape():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"ballotItemWithBreakdown": {"breakdownResults": []}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        breakdown = await enhanced_voting_client.fetch_ballot_item_breakdown(
            client, "https://results.sos.ga.gov/results/public/api", "Georgia",
            "08252026SpecialElectionRunoff", "ballot-item-id",
        )

    assert breakdown == {"breakdownResults": []}
    assert seen["url"] == (
        "https://results.sos.ga.gov/results/public/api/elections/Georgia/"
        "08252026SpecialElectionRunoff/data/ballot-item/ballot-item-id"
    )


@pytest.mark.asyncio
async def test_fetch_ballot_item_breakdown_returns_none_when_platform_has_nothing_yet():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ballotItemWithBreakdown": None})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        breakdown = await enhanced_voting_client.fetch_ballot_item_breakdown(
            client, "https://example.com/api", "Georgia", "election-id", "ballot-item-id",
        )
    assert breakdown is None


def test_utah_phrasing_matches_the_federal_house_contests_but_never_the_state_legislature():
    """Real contest names from Utah's 2026-11-03 general ballot-items (2026-10-22)."""
    from app.models.election import OfficeType
    from app.services.enhanced_voting_client import match_contest

    names = ["Constitutional Amendment A", "State Senate District 1 (Multi-County)", "State House District 1", "U.S. House District 1", "U.S. House District 2",
             "U.S. House District 3", "U.S. House District 4", "Shall AMY JO OLIVER be retained in the office of Judge of the Court of Appeals of Utah?"]
    contests = [{"id": str(n), "name": [{"languageId": "en", "text": text}]} for n, text in enumerate(names)]
    assert match_contest(contests, OfficeType.HOUSE, "01")["id"] == "3"
    assert match_contest(contests, OfficeType.HOUSE, "04")["id"] == "6"
    assert match_contest(contests, OfficeType.HOUSE, "07") is None                  # no such district: never guessed
    assert match_contest(contests, OfficeType.SENATE, None) is None                 # "State Senate" is not a U.S. Senate contest
