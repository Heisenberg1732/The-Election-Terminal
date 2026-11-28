"""Client for Washington's official Ballot Return Statistics dashboard
(sos.wa.gov's Power BI "publish to web" embed) -- a real, live,
continuously-updated statewide ballot-processing dashboard, entirely
distinct from the actual county-level results feed this app already
consumes via EnhancedVotingResultsProvider (see enhanced_voting_client.py).

The dashboard's public HTML/iframe embed renders client-side with no
usable data in the raw page source. Reverse-engineered by loading the
embed URL directly and capturing its network traffic: the real underlying
Power BI Gov Cloud public REST API is
`https://wabi-us-gov-iowa-api.analysis.usgovcloudapi.net/public/reports/
querydata?synchronous=true` (POST). Confirmed live 2026-08-21 that this
exact request replays successfully via plain httpx with no browser and no
session/cookie state -- the `x-powerbi-resourcekey` header alone
authorizes the (intentionally public) report, matching the `k` value
Power BI's own `app.powerbigov.us/view?r=...` embed URL encodes.

Real fields available from the "Measures Table"/"Last Updated" tables:
  - Election Title (e.g. "2026 August Primary - Ballot Return Statistics")
  - # TotalReturned -- ballots physically received by county elections
    offices, not yet signature-verified.
  - # Accepted -- ballots that have passed signature verification and are
    queued for tabulation. This is the one figure genuinely analogous to
    Alaska's/California's "real outstanding votes" signal: an Accepted
    ballot WILL be counted (barring a rare later reversal), so
    (Accepted - votes already reflected in this app's own live county
    results) is a real, bounded, near-certain "ballots in the pipeline"
    count.
  - # Challenged -- flagged pending voter cure; NOT counted as accepted.

Deliberately NOT using # TotalReturned, Challenged, or the dashboard's
separate "VotersInElection" (total ballots mailed to every registered
voter, ~5.1M) figure for this purpose -- each would badly OVERSTATE real
outstanding votes the same way Florida's "Not Yet Returned" figure did
(most registered voters who haven't returned a ballot yet simply won't
vote at all; only Accepted ballots are a real, known-will-be-counted
pool). See CLAUDE.md's no-fabricated-data rule and the Florida near-miss
this app's history already documents.

Pure functions only -- no ResultsProvider/DB dependency, matching the
alaska_client.py/california_client.py convention. See
app/api/routes_map.py's _wa_extended_count_expected_votes_left for the
adapter that nets this against a race's live precinct-ratio estimate.
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

QUERY_URL = "https://wabi-us-gov-iowa-api.analysis.usgovcloudapi.net/public/reports/querydata?synchronous=true"

# Real, live constants captured from the dashboard's own embed traffic
# 2026-08-21 -- these identify the specific published report/dataset, not
# per-request session state, so they're stable across requests (unlike a
# session cookie or activity id, which real Power BI requests don't
# actually require for a public resourceKey-scoped report).
_RESOURCE_KEY = "ee5c8d35-6d63-4e73-9b4e-875fead2e391"
_DATASET_ID = "46f92d9a-c627-4e48-991f-2b2885d2756a"
_REPORT_ID = "e105bd62-fcb0-4589-960c-14e0801498b3"
_MODEL_ID = 1034937
_TITLE_VISUAL_ID = "7dee9a958adaeeae0941"
_STATS_VISUAL_ID = "3ff1e03d0b5ab4ba4526"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {
    "x-powerbi-resourcekey": _RESOURCE_KEY,
    "content-type": "application/json;charset=UTF-8",
    "accept": "application/json, text/plain, */*",
    "user-agent": USER_AGENT,
}


def _application_context(visual_id: str) -> dict:
    return {
        "DatasetId": _DATASET_ID,
        "Sources": [{"ReportId": _REPORT_ID, "VisualId": visual_id}],
    }


def title_query_body() -> dict:
    return {
        "version": "1.0.0",
        "queries": [
            {
                "Query": {
                    "Commands": [
                        {
                            "SemanticQueryDataShapeCommand": {
                                "Query": {
                                    "Version": 2,
                                    "From": [{"Name": "l", "Entity": "Last Updated", "Type": 0}],
                                    "Select": [
                                        {
                                            "Aggregation": {
                                                "Expression": {
                                                    "Column": {
                                                        "Expression": {"SourceRef": {"Source": "l"}},
                                                        "Property": "Election Title",
                                                    }
                                                },
                                                "Function": 3,
                                            },
                                            "Name": "Min(Last Updated.Election Title)",
                                        }
                                    ],
                                },
                                "Binding": {"Primary": {"Groupings": [{"Projections": [0]}]}, "Version": 1},
                                "ExecutionMetricsKind": 1,
                            }
                        }
                    ]
                },
                "QueryId": "",
                "ApplicationContext": _application_context(_TITLE_VISUAL_ID),
            }
        ],
        "cancelQueries": [],
        "modelId": _MODEL_ID,
    }


def stats_query_body() -> dict:
    return {
        "version": "1.0.0",
        "queries": [
            {
                "Query": {
                    "Commands": [
                        {
                            "SemanticQueryDataShapeCommand": {
                                "Query": {
                                    "Version": 2,
                                    "From": [{"Name": "m", "Entity": "Measures Table", "Type": 0}],
                                    "Select": [
                                        {
                                            "Measure": {
                                                "Expression": {"SourceRef": {"Source": "m"}},
                                                "Property": "# TotalReturned",
                                            },
                                            "Name": "Measures Table.# TotalReturned",
                                        },
                                        {
                                            "Measure": {
                                                "Expression": {"SourceRef": {"Source": "m"}},
                                                "Property": "# Accepted",
                                            },
                                            "Name": "Measures Table.# Accepted",
                                        },
                                        {
                                            "Measure": {
                                                "Expression": {"SourceRef": {"Source": "m"}},
                                                "Property": "# Challenged",
                                            },
                                            "Name": "Measures Table.# Challenged",
                                        },
                                    ],
                                },
                                "Binding": {"Primary": {"Groupings": [{"Projections": [0, 1, 2]}]}, "Version": 1},
                                "ExecutionMetricsKind": 1,
                            }
                        }
                    ]
                },
                "QueryId": "",
                "ApplicationContext": _application_context(_STATS_VISUAL_ID),
            }
        ],
        "cancelQueries": [],
        "modelId": _MODEL_ID,
    }


@dataclass(frozen=True)
class BallotReturnStats:
    total_returned: int
    accepted: int
    challenged: int


def _first_row_values(response_json: dict) -> list | None:
    try:
        dm0 = response_json["results"][0]["result"]["data"]["dsr"]["DS"][0]["PH"][0]["DM0"][0]
    except (KeyError, IndexError, TypeError):
        return None
    if "C" in dm0:
        return dm0["C"]
    if "M0" in dm0:
        return [dm0["M0"]]
    return None


def parse_election_title(response_json: dict) -> str | None:
    """The dashboard's own real, live 'Election Title' string (e.g. "2026
    August Primary - Ballot Return Statistics") -- matched by substring
    the same way alaska_client.outstanding_ballots matches its <h3> text,
    never assumed from a hardcoded id, since Power BI query results
    carry no other reliable per-cycle label."""
    values = _first_row_values(response_json)
    if not values or not isinstance(values[0], str):
        return None
    return values[0]


def parse_ballot_return_stats(response_json: dict) -> BallotReturnStats | None:
    values = _first_row_values(response_json)
    if not values or len(values) < 3:
        return None
    try:
        total_returned, accepted, challenged = (int(v) for v in values[:3])
    except (TypeError, ValueError):
        return None
    return BallotReturnStats(total_returned=total_returned, accepted=accepted, challenged=challenged)


async def fetch_election_title(client: httpx.AsyncClient) -> str | None:
    resp = await client.post(QUERY_URL, headers=HEADERS, json=title_query_body())
    resp.raise_for_status()
    return parse_election_title(resp.json())


async def fetch_ballot_return_stats(client: httpx.AsyncClient) -> BallotReturnStats | None:
    resp = await client.post(QUERY_URL, headers=HEADERS, json=stats_query_body())
    resp.raise_for_status()
    return parse_ballot_return_stats(resp.json())
