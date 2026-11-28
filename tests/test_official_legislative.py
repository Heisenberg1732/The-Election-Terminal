"""Source contracts and regression guards; no live requests or production DB."""

import copy
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.models.election import ElectionType, OfficeType
from app.services import official_legislative as official


def texas():
    return """<title>Tuesday, November 3, 2026</title><h1>2026 NOVEMBER GENERAL ELECTION (Updated 11/03/2026 11:40 PM)</h1>
    <div class="election">STATE REPRESENTATIVE DISTRICT 1</div><div class="polling">Polling Locations Reporting: 47%</div>
    <table class="election"><tr><th>Party</th></tr>
    <tr><td class="party">REPUBLICAN</td><td class="candidate">Alpha (I)</td><td class="ballot">600</td></tr>
    <tr><td class="party">DEMOCRATIC</td><td class="candidate">Beta</td><td class="ballot">400</td></tr></table>
    <div class="election">STATE REPRESENTATIVE DISTRICT 2</div><table class="election"><tr><td class="party">REPUBLICAN</td>"""


def binding(contest):
    return dict(
        state="TX",
        fips="48",
        key=contest["key"],
        office_type=contest["office_type"],
        district=contest["district"],
        source_id=contest["source_id"],
        units=[],
        choices={c["key"]: dict(candidate_id=i, db_name=c["name"], source_name=c["name"], source_party=c["party"]) for i, c in enumerate(contest["choices"], 1)},
    )


def indiana():
    local = {
        "OFFICEID": "10",
        "Jurisdiction": {"FIPS": "18001"},
        "Candidates": {
            "Candidate": [
                {"CANDIDATEID": "1", "NAME_ON_BALLOT": "Alpha", "PARTY_ABBREV": "D", "TOTAL_VOTES": 60},
                {"CANDIDATEID": "2", "NAME_ON_BALLOT": "Beta", "PARTY_ABBREV": "R", "TOTAL_VOTES": 40},
            ]
        },
    }
    summary = {"Candidates": {"Candidate": [{"NAME_ON_BALLOT": "Alpha", "PARTY": "D", "TOTAL": 60}, {"NAME_ON_BALLOT": "Beta", "PARTY": "R", "TOTAL": 40}]}}
    return {"Root": {"CurrentElection": "11/03/2026", "ElectionType": "G", "StateFP": "18", "Certified": "F"}}, {
        "STATE_LEG_LOWER": {
            "Root": {
                "WriteTime": "2026-11-04T02:00:00",
                "OfficeCategory": {
                    "OFFICE_CATEGORY_NAME": "State Representative",
                    "Regions": {"Region": [{"MAP_JURISDICTION_NAME": "001", "Races": {"Race": local}, "RegionSummary": {"Race": summary}}]},
                },
            }
        }
    }


def test_texas_only_complete_contests_and_source_progress():
    result = official.parse_texas(texas())
    assert set(result) == {"STATE_LEG_LOWER:1"}
    contest = result["STATE_LEG_LOWER:1"]
    rows = official.records(contest, binding(contest), datetime(2026, 11, 4, 8, tzinfo=timezone.utc))
    assert [r.votes for r in rows] == [600, 400]
    assert all(r.county_fips is None and not r.is_final and r.pct_reporting == 0.47 for r in rows)
    assert rows[0].candidate_external_id == "Alpha"


def test_texas_wrong_election_and_negative_counts_rejected():
    with pytest.raises(ValueError):
        official.parse_texas(texas().replace("Tuesday, November 3, 2026", "Tuesday, March 3, 2026"))
    with pytest.raises(ValueError):
        official.parse_texas(texas().replace(">600<", ">-1<"))


def test_indiana_counties_sum_once_and_must_match_district():
    settings, data = indiana()
    contest = official.parse_indiana(settings, data)["STATE_LEG_LOWER:1"]
    b = binding(contest)
    b.update(state="IN", fips="18", units=["18001"])
    rows = official.records(contest, b, datetime(2026, 11, 4, 8, tzinfo=timezone.utc))
    assert sum(r.votes for r in rows if r.county_fips is None) == 100
    assert sum(r.votes for r in rows if r.county_fips == "18001") == 100
    assert all(not r.is_final and r.pct_reporting == 0 for r in rows)
    data["STATE_LEG_LOWER"]["Root"]["OfficeCategory"]["Regions"]["Region"][0]["Races"]["Race"]["Candidates"]["Candidate"][0]["TOTAL_VOTES"] = 61
    with pytest.raises(ValueError, match="disagree"):
        official.parse_indiana(settings, data)


def test_changed_roster_and_future_timestamp_rejected():
    contest = official.parse_texas(texas())["STATE_LEG_LOWER:1"]
    b = binding(contest)
    other = copy.deepcopy(contest)
    other["choices"][0]["name"] = "Different Person"
    with pytest.raises(ValueError):
        official.records(other, b, datetime(2026, 11, 4, 8, tzinfo=timezone.utc))
    with pytest.raises(ValueError, match="publication"):
        official.records(contest, b, datetime(2026, 11, 3, 8, tzinfo=timezone.utc))


def maryland(county=None):
    suffix = county + " County" if county else "State Senator"
    return f"""<h1> Unofficial 2026 Gubernatorial General Election Results for {suffix}</h1>
    <div>Last refreshed: 11/04/2026 02:58:36 AM</div><h2>State Senator</h2><h3>District 1</h3><h4>Vote for 1</h4>
    <a>County Break Down</a>(3 of 4 election day precincts reported)<div class="tableWrapper"><table class="table-banded">
    <thead><tr><th>Name</th><th>Party</th><th>Total</th><th>Percentage</th></tr></thead><tbody>
    <tr><td>Alpha</td><td>Democratic</td><td>600</td><td>60%</td></tr>
    <tr><td>Beta</td><td>Republican</td><td>400</td><td>40%</td></tr>
    <tr><td>Totals</td><td></td><td>1,000</td><td>100%</td></tr></tbody></table></div>"""


def test_maryland_native_county_and_reporting_progress_stay_separate():
    contest = official.parse_maryland([maryland()], {"24001": ("Allegany", maryland("Allegany"))})["STATE_LEG_UPPER:1"]
    b = binding(contest)
    b.update(state="MD", fips="24", units=["24001"])
    rows = official.records(contest, b, datetime(2026, 11, 4, 8, tzinfo=timezone.utc))
    assert len(rows) == 4 and all(r.pct_reporting == 0.75 and not r.is_final for r in rows)
    assert sum(r.votes for r in rows if r.county_fips is None) == 1000
    assert sum(r.votes for r in rows if r.county_fips == "24001") == 1000
    assert rows[0].source_published_at.hour == 7  # local source time normalized before SQLite persistence


def test_maryland_wrong_election_county_and_missing_totals_rejected():
    with pytest.raises(ValueError):
        official.parse_maryland_page(maryland().replace("General Election", "Primary Election"))
    with pytest.raises(ValueError):
        official.parse_maryland_page(maryland("Allegany"), county_name="Garrett")
    with pytest.raises(ValueError):
        official.parse_maryland_page(maryland().replace(">600<", ">NR<"))


@pytest.mark.asyncio
async def test_state_feed_is_shared_and_race_scope_is_strict(monkeypatch):
    contest = official.parse_texas(texas())["STATE_LEG_LOWER:1"]
    b = binding(contest)
    calls = []
    monkeypatch.setattr(official, "registry", lambda: {"races": {"1": b}})

    def response(req):
        calls.append(req)
        return httpx.Response(200, text=texas())

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        provider = official.OfficialLegislativeResultsProvider(client)
        race = SimpleNamespace(id=1, election_type=ElectionType.GENERAL, election_date="2026-11-03", office=SimpleNamespace(type=OfficeType.STATE_LEG_LOWER, state_fips="48", district="001"))
        assert await provider.fetch_results(race)
        assert await provider.fetch_results(race)
        assert len(calls) == 1
        race.office.district = "002"
        assert await provider.fetch_results(race) is None
        race.office.district = "001"
        race.election_type = ElectionType.PRIMARY
        assert await provider.fetch_results(race) is None
