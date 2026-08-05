import httpx
import pytest

from app.models.election import OfficeType
from app.services import kansas_client
from app.services.kansas_client import match_race, parse_page, race_to_results

# Trimmed but structurally real fixture -- mirrors the actual DOM verified
# live against https://www.kssos.org/ent/kssos_ent.html on 2026-08-04,
# including the "Total Votes" summary row and the same-numbered *state*
# legislature race that match_race must not confuse with the US House race.
_REAL_PAGE_HTML = """
<html><body>
<div class='race'>
<div class='container-md'>
<div class='row race-heading'><div class='col-11'><h3>United States Senate (R)</h3></div></div>
<div class='row race-subheading'>
<div class='col-6'><p>Precincts Reporting: 0 of 4150</p></div>
<div class='col-2'><p>Votes</p></div>
<div class='col-1'><p>%</p></div>
</div>
<div class='race-candidate-list'>
<div class='row'>
<div class='col-6'><p>Roger Marshall</p></div>
<div class='col-2'><p>0</p></div>
<div class='col-1'><p>0%</p></div>
</div>
<div class='row'><div class='col-12 spacer'></div></div>
<div class='row'>
<div class='col-6'><p>Pond Naramore</p></div>
<div class='col-2'><p>0</p></div>
<div class='col-1'><p>0%</p></div>
</div>
<div class='row'>
<div class='col-12 spacer-bold'></div>
<div class='col-6'><p>Total Votes</p></div>
<div class='col-2'><p>0</p></div>
<div class='col-1'><p>&nbsp;</p></div>
</div>
</div>
</div>
</div>
<div class='race'>
<div class='container-md'>
<div class='row race-heading'><div class='col-11'><h3>United States House of Representatives 1 (D)</h3></div></div>
<div class='row race-subheading'>
<div class='col-6'><p>Precincts Reporting: 12 of 1410</p></div>
<div class='col-2'><p>Votes</p></div>
<div class='col-1'><p>%</p></div>
</div>
<div class='race-candidate-list'>
<div class='row'>
<div class='col-6'><p>Colin McRoberts</p></div>
<div class='col-2'><p>734</p></div>
<div class='col-1'><p>60%</p></div>
</div>
<div class='row'>
<div class='col-6'><p>Lauren Reinhold</p></div>
<div class='col-2'><p>489</p></div>
<div class='col-1'><p>40%</p></div>
</div>
</div>
</div>
</div>
<div class='race'>
<div class='container-md'>
<div class='row race-heading'><div class='col-11'><h3>Kansas House of Representatives 1 (D)</h3></div></div>
<div class='row race-subheading'>
<div class='col-6'><p>Precincts Reporting: 0 of 20</p></div>
<div class='col-2'><p>Votes</p></div>
<div class='col-1'><p>%</p></div>
</div>
<div class='race-candidate-list'>
<div class='row'>
<div class='col-6'><p>Some State Legislature Candidate</p></div>
<div class='col-2'><p>0</p></div>
<div class='col-1'><p>0%</p></div>
</div>
</div>
</div>
</div>
</body></html>
"""


def test_parse_page_finds_all_races():
    races = parse_page(_REAL_PAGE_HTML)
    headings = [r.heading for r in races]
    assert headings == [
        "United States Senate (R)",
        "United States House of Representatives 1 (D)",
        "Kansas House of Representatives 1 (D)",
    ]


def test_parse_page_excludes_total_votes_row():
    races = parse_page(_REAL_PAGE_HTML)
    senate = races[0]
    names = [c[0] for c in senate.candidates]
    assert names == ["Roger Marshall", "Pond Naramore"]
    assert "Total Votes" not in names


def test_parse_page_extracts_precincts_reporting():
    races = parse_page(_REAL_PAGE_HTML)
    house1 = races[1]
    assert house1.precincts_reporting == 12
    assert house1.total_precincts == 1410


def test_parse_page_extracts_votes_and_pct():
    races = parse_page(_REAL_PAGE_HTML)
    house1 = races[1]
    assert house1.candidates == [("Colin McRoberts", 734, 0.60), ("Lauren Reinhold", 489, 0.40)]


def test_match_race_senate_by_party():
    races = parse_page(_REAL_PAGE_HTML)
    matched = match_race(races, OfficeType.SENATE, "REP", None)
    assert matched.heading == "United States Senate (R)"


def test_match_race_house_by_district_and_party():
    races = parse_page(_REAL_PAGE_HTML)
    matched = match_race(races, OfficeType.HOUSE, "DEM", "1")
    assert matched.heading == "United States House of Representatives 1 (D)"


def test_match_race_never_confuses_state_legislature_with_us_house():
    races = parse_page(_REAL_PAGE_HTML)
    matched = match_race(races, OfficeType.HOUSE, "DEM", "1")
    assert matched is not None
    assert "United States" in matched.heading
    assert matched.heading != "Kansas House of Representatives 1 (D)"


def test_match_race_no_keyword_match_returns_none():
    races = parse_page(_REAL_PAGE_HTML)
    assert match_race(races, OfficeType.ATTORNEY_GENERAL, "REP", None) is None


def test_race_to_results_computes_pct_reporting():
    races = parse_page(_REAL_PAGE_HTML)
    results = race_to_results(races[1])  # US House 1 (D), 12 of 1410
    assert results[0].pct_reporting == pytest.approx(12 / 1410)
    assert results[0].votes == 734
    assert results[0].vote_pct == 0.60


@pytest.mark.asyncio
async def test_client_module_sends_user_agent_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["user_agent"] = request.headers.get("user-agent")
        return httpx.Response(200, text=_REAL_PAGE_HTML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        resp = await client.get(kansas_client.RESULTS_URL, headers=kansas_client.HEADERS)
    assert resp.status_code == 200
    assert seen["user_agent"] == kansas_client.USER_AGENT
