from types import SimpleNamespace

import httpx
import pytest

from app.models.election import OfficeType
from app.services import florida_client
from app.services.florida_client import (
    match_candidate,
    parse_catalog_page,
    parse_contest_by_county,
    parse_contest_totals,
    parse_reporting_status,
    pct_reporting_by_county,
    statewide_pct_reporting,
)


def _candidate(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


# ---------- parse_catalog_page ----------

CATALOG_HTML = """
<div class="btn-block titleDescription">United States Senator</div>
<div class="row"><div class="col-2 sub-title"><strong> Republican </strong></div>
<a href="/ContestResultsByCounty/120001">Contest Results by County</a></div>
<div class="btn-block titleDescription">Representative in Congress, District 6</div>
<div class="row"><div class="col-2 sub-title"><strong> Democrat </strong></div>
<a href="/ContestResultsByCounty/140062">Contest Results by County</a></div>
<div class="btn-block titleDescription">Circuit Judge, 11th Judicial Circuit, Group 5</div>
<div class="row"><div class="col-2 sub-title"><strong> Nonpartisan </strong></div>
<a href="/ContestResultsByCounty/551105">Contest Results by County</a></div>
<div class="btn-block titleDescription">State Senator, District 34</div>
<div class="row"><div class="col-2 sub-title"><strong> Democrat </strong></div>
<a href="/ContestResultsByCounty/240342">Contest Results by County</a></div>
"""


def test_parse_catalog_page_extracts_supported_offices():
    contests = parse_catalog_page(CATALOG_HTML)
    keys = {(c.office_type, c.district, c.party): c.contest_id for c in contests}
    assert keys == {
        (OfficeType.SENATE, None, "REP"): "120001",
        (OfficeType.HOUSE, "06", "DEM"): "140062",
    }


def test_parse_catalog_page_skips_nonpartisan_and_state_legislature():
    contests = parse_catalog_page(CATALOG_HTML)
    assert all(c.office_type in (OfficeType.SENATE, OfficeType.HOUSE) for c in contests)


# ---------- parse_contest_totals ----------

CONTEST_HTML = """
<table class="table-county table-countystriped">
<tr><th>County</th><th class="text-right">Chris Gleason </th><th class="text-right">Ashley Moody </th></tr>
<tr><td>Alachua</td><td class="text-right">10</td><td class="text-right">20</td></tr>
<tr><td>Baker</td><td class="text-right">5</td><td class="text-right">15</td></tr>
<tr><td class="totalTd countyWidth"><strong>Total:</strong></td>
<td class="totalTd text-right"><strong>900</strong></td>
<td class="totalTd text-right"><strong>1,600</strong></td></tr>
</table>
"""


def test_parse_contest_totals_reads_real_total_row_not_summed_by_hand():
    results = parse_contest_totals(CONTEST_HTML)
    assert results == [
        florida_client.FloridaChoiceResult(raw_name="Chris Gleason", votes=900),
        florida_client.FloridaChoiceResult(raw_name="Ashley Moody", votes=1600),
    ]


def test_parse_contest_totals_no_table_returns_none():
    assert parse_contest_totals("<html><body>no data</body></html>") is None


# ---------- parse_contest_by_county ----------


def test_parse_contest_by_county_reads_every_real_county_row():
    by_county = parse_contest_by_county(CONTEST_HTML)
    assert by_county == {
        "Alachua": [
            florida_client.FloridaChoiceResult(raw_name="Chris Gleason", votes=10),
            florida_client.FloridaChoiceResult(raw_name="Ashley Moody", votes=20),
        ],
        "Baker": [
            florida_client.FloridaChoiceResult(raw_name="Chris Gleason", votes=5),
            florida_client.FloridaChoiceResult(raw_name="Ashley Moody", votes=15),
        ],
    }


def test_parse_contest_by_county_excludes_the_statewide_total_row():
    by_county = parse_contest_by_county(CONTEST_HTML)
    assert "Total:" not in by_county
    assert "Total" not in by_county


def test_parse_contest_by_county_no_table_returns_none():
    assert parse_contest_by_county("<html><body>no data</body></html>") is None


# ---------- reporting status ----------

REPORTING_HTML = """
<table class="reportingTable"><tbody>
<tr class="reporting-row">
<td class="linkCounty">Alachua</td>
<td class="voter-column"><span>0</span></td>
<td class="voter-column"><span>100,000</span></td>
<td class="voter-column"><span>0%</span></td>
<td class="voter-column"><span>50%</span></td>
</tr>
<tr class="reporting-row">
<td class="linkCounty">Baker</td>
<td class="voter-column"><span>0</span></td>
<td class="voter-column"><span>50,000</span></td>
<td class="voter-column"><span>0%</span></td>
<td class="voter-column"><span>100%</span></td>
</tr>
</tbody></table>
"""


def test_statewide_pct_reporting_is_voter_weighted():
    rows = parse_reporting_status(REPORTING_HTML)
    # (100000*0.5 + 50000*1.0) / 150000 = 100000/150000
    assert statewide_pct_reporting(rows) == pytest.approx(100000 / 150000)


def test_statewide_pct_reporting_no_rows_is_zero_not_error():
    assert statewide_pct_reporting([]) == 0.0


def test_pct_reporting_by_county_keeps_each_countys_own_real_pct():
    rows = parse_reporting_status(REPORTING_HTML)
    assert pct_reporting_by_county(rows) == {"Alachua": 0.5, "Baker": 1.0}


# ---------- match_candidate ----------

def test_match_candidate_strips_running_mate_from_governor_ticket():
    # Real bug, real live data (FL Governor DEM primary, 2026-08-18): the
    # site lists this ballot line as "David Jolly and Gwen Graham" -- a
    # naive last-word surname match would grab "Graham" (the running
    # mate's surname) and silently fail to match Jolly at all, dropping
    # every one of that ticket's real votes (740,221 in the live case that
    # surfaced this -- easily the largest total in the race).
    db_candidates = [_candidate("David Jolly"), _candidate("Jerry Demings")]
    assert match_candidate("David Jolly and Gwen Graham", db_candidates).name == "David Jolly"


def test_match_candidate_unique_surname_ignores_nickname():
    db_candidates = [_candidate("Ernest Rivera")]
    assert match_candidate('Ernest "Ernie" Rivera', db_candidates).name == "Ernest Rivera"


def test_match_candidate_keeps_nickname_if_db_row_kept_it():
    db_candidates = [_candidate('Lateresa "LA" Jones')]
    assert match_candidate('Lateresa "LA" Jones', db_candidates).name == 'Lateresa "LA" Jones'


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    db_candidates = [_candidate("John Williams"), _candidate("Bronco Williams")]
    assert match_candidate("John Williams", db_candidates).name == "John Williams"


def test_match_candidate_disambiguates_shared_surname_by_nickname():
    db_candidates = [_candidate("Joseph Kaufman"), _candidate("Joe Smith")]
    result = match_candidate('Joseph "Joe" Kaufman', db_candidates)
    assert result.name == "Joseph Kaufman"


def test_match_candidate_no_surname_match_returns_none():
    db_candidates = [_candidate("Ashley Moody")]
    assert match_candidate("Nobody Random", db_candidates) is None


def test_match_candidate_ambiguous_and_unresolvable_returns_none():
    db_candidates = [_candidate("Bob Smith"), _candidate("Steve Smith")]
    assert match_candidate("Someone Smith", db_candidates) is None


# ---------- HTTP fetches, via a mocked transport ----------

@pytest.mark.asyncio
async def test_fetch_trackcounty_html_sends_user_agent():
    seen_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers["user-agent"] = request.headers.get("user-agent")
        assert request.url.path == "/TrackCounty/ALA"
        return httpx.Response(200, text=CATALOG_HTML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        html = await florida_client.fetch_trackcounty_html(client, "ALA")
    assert html == CATALOG_HTML
    assert seen_headers["user-agent"] == florida_client.USER_AGENT


@pytest.mark.asyncio
async def test_discover_catalog_unions_all_counties():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=CATALOG_HTML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        catalog = await florida_client.discover_catalog(client)
    assert catalog[(OfficeType.SENATE, None, "REP")].contest_id == "120001"
    assert catalog[(OfficeType.HOUSE, "06", "DEM")].contest_id == "140062"
