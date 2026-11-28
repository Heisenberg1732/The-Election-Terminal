import httpx
import pytest

from app.services import california_client
from app.services.california_client import (
    CaliforniaChoiceResult,
    outstanding_ballots_for_county,
    parse_results,
    parse_single_county,
)

REAL_SHAPE_HTML = """
<html><body>
<div class="precinctRptgMsg">
<p>( 12 of 323 ) precincts <i>partially</i> reporting as of August 18, 2026, 9:00 p.m.</p>
</div>
<table class="stateCountyCandResultsTbl" data-sortable>
<thead><tr><th>Candidate</th><th class="votes">Votes</th><th>Percent</th></tr></thead>
<tbody>
<tr class="oddRow"><td class="incumbent"></td><td class="candName">Melissa Hernandez<br /><div class="partyPref">(Party Preference: DEM)</div></td><td class="textRight">4,500</td><td><div class="resultsGraph"><span class="resultsBar" style="width: 40%;">40.0%</span></div></td></tr>
<tr class="evenRow"><td class="incumbent"></td><td class="candName">Aisha Wahab<br /><div class="partyPref">(Party Preference: DEM)</div></td><td class="textRight">6,750</td><td><div class="resultsGraph"><span class="resultsBar" style="width: 60%;">60.0%</span></div></td></tr>
</tbody>
</table>
<h3 id="county-list">County Results</h3>
<div class="findDistrict" translate="no">
<p style="margin-left:15px">This district is entirely contained in Alameda county.</p>
</div>
</body></html>
"""


def test_parse_results_reads_names_votes_and_reporting():
    results = parse_results(REAL_SHAPE_HTML)
    assert results == [
        CaliforniaChoiceResult(name="Melissa Hernandez", votes=4500, pct_reporting=pytest.approx(12 / 323)),
        CaliforniaChoiceResult(name="Aisha Wahab", votes=6750, pct_reporting=pytest.approx(12 / 323)),
    ]


def test_parse_results_strips_party_preference_from_name():
    results = parse_results(REAL_SHAPE_HTML)
    assert all("Party Preference" not in r.name for r in results)


def test_parse_results_no_table_returns_none():
    assert parse_results("<html><body>no data yet</body></html>") is None


def test_parse_results_no_precincts_text_reports_zero_not_error():
    html_no_reporting_line = """
    <table class="stateCountyCandResultsTbl"><tbody>
    <tr><td class="incumbent"></td><td class="candName">A<br/><div class="partyPref">(DEM)</div></td><td class="textRight">0</td></tr>
    </tbody></table>
    """
    results = parse_results(html_no_reporting_line)
    assert results[0].pct_reporting == 0.0


# ---------- parse_single_county ----------

def test_parse_single_county_reads_real_page_sentence():
    assert parse_single_county(REAL_SHAPE_HTML) == "Alameda"


def test_parse_single_county_none_when_sentence_absent():
    # A real multi-county district's page doesn't use this "entirely
    # contained in" phrasing at all -- never guess which county in that case.
    assert parse_single_county("<html><body>no county sentence here</body></html>") is None


@pytest.mark.asyncio
async def test_results_url_sends_user_agent():
    seen_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers["user-agent"] = request.headers.get("user-agent")
        return httpx.Response(200, text=REAL_SHAPE_HTML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        resp = await client.get(california_client.RESULTS_URL, headers=california_client.HEADERS)
    assert seen_headers["user-agent"] == california_client.USER_AGENT
    assert parse_results(resp.text) is not None


# ---------- outstanding_ballots_for_county ----------

# Real page shape confirmed live 2026-08-21 against
# electionresults.sos.ca.gov/unprocessed-ballots-status.
REAL_UNPROCESSED_HTML = """
<table>
<thead>
<tr class="crsTblHdrTop">
<th scope="col" class="crsCountyName">County</th>
<th scope="col" class="crsTotPrecincts">Cumulative Total<br /> Number of<br /> Processed Ballots</th>
<th scope="col" class="crsTotPrecincts">Estimated <br /> Total Ballots <br /> Remaining</th>
<th scope="col" class="crsTotPrecincts">Last Report</th>
</tr>
</thead>
<tbody>
<tr class="evenRow textCenter">
<td class="textLeft" translate="no"> <countyspan>Alameda </countyspan></td>
<td class="textRight">97,618</td>
<td class="textRight">2</td>
<td class="textRight">8/20/26 3:20 PM</td>
</tr>
<tr class="evenRow textCenter">
<td>STATEWIDE</td>
<td class="textRight">97,618</td>
<td class="textRight">2</td>
<td class="textRight"></td>
</tr>
</tbody>
</table>
"""


def test_outstanding_ballots_for_county_matches_real_row():
    assert outstanding_ballots_for_county(REAL_UNPROCESSED_HTML, "Alameda") == 2


def test_outstanding_ballots_for_county_is_case_and_whitespace_insensitive():
    assert outstanding_ballots_for_county(REAL_UNPROCESSED_HTML, "  alameda  ") == 2


def test_outstanding_ballots_for_county_returns_none_for_missing_county():
    # The page currently covers a different real election with no row for
    # this county -- never guessed/assumed.
    assert outstanding_ballots_for_county(REAL_UNPROCESSED_HTML, "Los Angeles") is None


def test_outstanding_ballots_for_county_returns_none_when_column_missing():
    html_no_remaining_column = """
    <table><thead><tr><th>County</th><th>Votes</th></tr></thead>
    <tbody><tr><td>Alameda</td><td>100</td></tr></tbody></table>
    """
    assert outstanding_ballots_for_county(html_no_remaining_column, "Alameda") is None
