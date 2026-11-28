import httpx
import pytest

from app.services import washington_client
from app.services.washington_client import (
    BallotReturnStats,
    parse_ballot_return_stats,
    parse_election_title,
)

# Real Power BI querydata response shapes, confirmed live 2026-08-21
# against wabi-us-gov-iowa-api.analysis.usgovcloudapi.net for WA's Ballot
# Return Statistics dashboard.
REAL_TITLE_RESPONSE = {
    "results": [
        {
            "result": {
                "data": {
                    "dsr": {
                        "DS": [
                            {
                                "PH": [
                                    {
                                        "DM0": [
                                            {
                                                "S": [{"N": "M0", "T": 1}],
                                                "M0": "2026 August Primary - Ballot Return Statistics",
                                            }
                                        ]
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
        }
    ]
}

REAL_STATS_RESPONSE = {
    "results": [
        {
            "result": {
                "data": {
                    "dsr": {
                        "DS": [
                            {
                                "PH": [
                                    {
                                        "DM0": [
                                            {
                                                "S": [{"N": "M0", "T": 4}, {"N": "M1", "T": 4}, {"N": "M2", "T": 4}],
                                                "C": [1919353, 1892281, 27072],
                                            }
                                        ]
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
        }
    ]
}


def test_parse_election_title_reads_real_title_string():
    assert parse_election_title(REAL_TITLE_RESPONSE) == "2026 August Primary - Ballot Return Statistics"


def test_parse_election_title_returns_none_on_unexpected_shape():
    assert parse_election_title({"results": []}) is None


def test_parse_ballot_return_stats_reads_real_values():
    assert parse_ballot_return_stats(REAL_STATS_RESPONSE) == BallotReturnStats(
        total_returned=1919353, accepted=1892281, challenged=27072
    )


def test_parse_ballot_return_stats_returns_none_on_unexpected_shape():
    assert parse_ballot_return_stats({"results": []}) is None


def test_parse_ballot_return_stats_returns_none_when_too_few_values():
    malformed = {
        "results": [
            {
                "result": {
                    "data": {
                        "dsr": {
                            "DS": [{"PH": [{"DM0": [{"S": [{"N": "M0", "T": 4}], "C": [123]}]}]}]
                        }
                    }
                }
            }
        ]
    }
    assert parse_ballot_return_stats(malformed) is None


@pytest.mark.asyncio
async def test_fetch_ballot_return_stats_sends_resource_key_header():
    seen_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers["x-powerbi-resourcekey"] = request.headers.get("x-powerbi-resourcekey")
        return httpx.Response(200, json=REAL_STATS_RESPONSE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        stats = await washington_client.fetch_ballot_return_stats(client)

    assert seen_headers["x-powerbi-resourcekey"] == washington_client._RESOURCE_KEY
    assert stats == BallotReturnStats(total_returned=1919353, accepted=1892281, challenged=27072)
