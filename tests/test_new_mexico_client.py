"""New Mexico's official county-level feed (app/services/new_mexico_client). Offline: recorded real responses from electionresults.sos.nm.gov (2026-11-09)."""
import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.models.election import Candidate, ElectionType, Office, OfficeType, Race
from app.services import new_mexico_client as nm

FIX = Path(__file__).parent / "fixtures" / "new_mexico"
CONTESTS = nm.parse_contests((FIX / "statewide_contests.csv").read_text(encoding="utf-8"))
COUNTIES = {nm.fold(n): f"35{i:03d}" for i, n in enumerate(["Bernalillo", "Catron", "Chaves", "Cibola", "Colfax", "Curry", "De Baca", "Doña Ana", "Eddy", "Grant", "Guadalupe", "Harding", "Hidalgo",
                                                           "Lea", "Lincoln", "Los Alamos", "Luna", "McKinley", "Mora", "Otero", "Quay", "Rio Arriba", "Roosevelt", "San Juan", "San Miguel",
                                                           "Sandoval", "Santa Fe", "Sierra", "Socorro", "Taos", "Torrance", "Union", "Valencia"], 1)}


def race(kind, title=None, district=None, candidates=()):
    r = Race(id=1, office_id=1, election_type=ElectionType.GENERAL, party=None, election_date=date(2026, 11, 3))
    r.office = Office(state_fips="35", type=kind, title=title, district=district)
    r.candidates = [Candidate(id=i + 1, name=n, party=p, withdrawn=False) for i, (n, p) in enumerate(candidates)]
    return r


def tallies(race_id):
    return nm.parse_counties(json.loads((FIX / f"map_{race_id}.json").read_text(encoding="utf-8")))


# The titles and measure numbers the app really holds for New Mexico, and the official contest each one is.
@pytest.mark.parametrize("kind, title, district, official", [
    (OfficeType.OTHER_STATEWIDE, "New Mexico Commissioner of Public Lands", None, 11195),
    (OfficeType.OTHER_STATEWIDE, "New Mexico State Auditor", None, 11192),
    (OfficeType.OTHER_STATEWIDE, "New Mexico State Treasurer", None, 11193),
    (OfficeType.OTHER_STATEWIDE, "New Mexico Judge of the Court of Appeals Position 1", None, 11515),
    (OfficeType.OTHER_STATEWIDE, "New Mexico Court of Appeals - J Miles Hanisee Retention", None, 1351),
    (OfficeType.OTHER_STATEWIDE, "New Mexico Supreme Court - David K Thomson Retention", None, 1338),
    (OfficeType.OTHER_STATEWIDE, "New Mexico Supreme Court - Shannon Bacon Retention", None, 1340),
    (OfficeType.BALLOT_MEASURE, "New Mexico Constitutional Amendment 1", "Amendment 1", 1375),
    (OfficeType.BALLOT_MEASURE, "New Mexico Constitutional Amendment 2", "Amendment 2", 1376),
    (OfficeType.BALLOT_MEASURE, "New Mexico Constitutional Amendment 4", "Amendment 4", 1378),
    (OfficeType.BALLOT_MEASURE, "Senior Citizen Facilities Bond", "Bond Question 1", 1379),
    (OfficeType.BALLOT_MEASURE, "Public Library Bond", "Bond Question 2", 1380),
    (OfficeType.BALLOT_MEASURE, "Higher Education Capital Bond", "Bond Question 3", 1385),
    # the legacy resolution-number rows are the same four amendments, identified by the official ballot text
    (OfficeType.BALLOT_MEASURE, "Eliminate Governor's Pocket Veto", "HJR 2", 1375),
    (OfficeType.BALLOT_MEASURE, "School Board Election Timing Amendment", "SJR 1", 1376),
    (OfficeType.BALLOT_MEASURE, "Board of Regents Nominating Committees", "HJR 1", 1377),
    (OfficeType.BALLOT_MEASURE, "Legislative Salary Amendment", "HJR 5", 1378),
])
def test_every_new_mexico_race_title_resolves_to_its_own_official_contest(kind, title, district, official):
    contest = nm.contest_for_race(race(kind, title, district), CONTESTS)
    assert contest is not None and contest.race_id == official


def test_amendment_2_is_not_confused_with_bond_question_2_and_unknown_titles_match_nothing():
    amendment = nm.contest_for_race(race(OfficeType.BALLOT_MEASURE, "x", "Amendment 2"), CONTESTS)
    bond = nm.contest_for_race(race(OfficeType.BALLOT_MEASURE, "x", "Bond Question 2"), CONTESTS)
    assert amendment.race_id != bond.race_id
    assert nm.contest_for_race(race(OfficeType.BALLOT_MEASURE, "A measure nobody heard of", "Question 9"), CONTESTS) is None
    assert nm.contest_for_race(race(OfficeType.OTHER_STATEWIDE, "New Mexico Dog Catcher"), CONTESTS) is None
    assert nm.contest_for_race(race(OfficeType.SENATE, "x"), CONTESTS) is None          # races other feeds already carry are not claimed


def test_public_lands_counties_sum_to_the_official_statewide_totals_and_use_real_precincts():
    contest = nm.contest_for_race(race(OfficeType.OTHER_STATEWIDE, "New Mexico Commissioner of Public Lands"), CONTESTS)
    r = race(OfficeType.OTHER_STATEWIDE, "New Mexico Commissioner of Public Lands", candidates=[("Michael Jack Perry", "REP"), ("Juan De Jesus Sanchez IIi", "DEM")])
    records = nm.build_records(r, contest, tallies(11195), COUNTIES, datetime.now(timezone.utc))
    state = {x.candidate_external_id: x for x in records if x.county_fips is None}
    official = {c.name: next(int(row["CandidateVotes"]) for row in csv.DictReader(open(FIX / "statewide_contests.csv", encoding="utf-8")) if row["CandidateName"] == c.name and row["RaceID"] == "11195") for c in contest.choices}
    assert state["Michael Jack Perry"].votes == official["MICHAEL JACK PERRY"] == 281007
    assert state["Juan De Jesus Sanchez IIi"].votes == official["JUAN DE JESUS SANCHEZ III"] == 433889
    assert state["Michael Jack Perry"].pct_reporting == 1.0 and not state["Michael Jack Perry"].is_final
    assert all(x.reporting_basis == "precincts" and x.source_provider == "nm_sos:11195" and x.candidate_id for x in records)
    county_rows = [x for x in records if x.county_fips]
    assert len({x.county_fips for x in county_rows}) == 33                               # every county, Doña Ana included (accent-folded match)
    assert sum(x.votes for x in county_rows if x.candidate_external_id == "Michael Jack Perry") == 281007


def test_a_yes_no_question_maps_by_party_and_never_swaps_the_sides():
    contest = nm.contest_for_race(race(OfficeType.BALLOT_MEASURE, "x", "Amendment 2"), CONTESTS)
    r = race(OfficeType.BALLOT_MEASURE, "x", "Amendment 2", candidates=[("For", "YES"), ("Against", "NO")])
    records = nm.build_records(r, contest, tallies(1376), COUNTIES, datetime.now(timezone.utc))
    state = {x.candidate_external_id: x.votes for x in records if x.county_fips is None}
    assert state == {"For": 426681, "Against": 231606}


def test_an_unmappable_choice_makes_the_whole_race_unavailable_not_partial():
    contest = nm.contest_for_race(race(OfficeType.OTHER_STATEWIDE, "New Mexico Commissioner of Public Lands"), CONTESTS)
    only_one = race(OfficeType.OTHER_STATEWIDE, "New Mexico Commissioner of Public Lands", candidates=[("Michael Jack Perry", "REP")])
    assert nm.build_records(only_one, contest, tallies(11195), COUNTIES, datetime.now(timezone.utc)) is None
    wrong_party = race(OfficeType.OTHER_STATEWIDE, "New Mexico Commissioner of Public Lands", candidates=[("Michael Jack Perry", "REP"), ("Somebody Else", "DEM")])
    assert nm.build_records(wrong_party, contest, tallies(11195), COUNTIES, datetime.now(timezone.utc)) is None


def test_an_uncontested_judge_with_one_choice_is_served_once_with_every_county():
    contest = nm.contest_for_race(race(OfficeType.OTHER_STATEWIDE, "New Mexico Judge of the Court of Appeals Position 1"), CONTESTS)
    r = race(OfficeType.OTHER_STATEWIDE, "New Mexico Judge of the Court of Appeals Position 1", candidates=[("Kris Houghton", "DEM")])
    records = nm.build_records(r, contest, tallies(11515), COUNTIES, datetime.now(timezone.utc))
    assert sum(1 for x in records if x.county_fips is None) == 1 and len({x.county_fips for x in records if x.county_fips}) == 33


def test_a_masked_county_count_is_left_out_not_invented():
    rows = json.loads((FIX / "map_1376.json").read_text(encoding="utf-8"))
    rows[0]["calcCandidateVotes"] = "*"
    assert len(nm.parse_counties(rows)) == 32


@pytest.mark.asyncio
async def test_races_polled_together_share_one_fetch_per_contest(monkeypatch):
    calls = {"csv": 0, "map": 0}
    csv_text = (FIX / "statewide_contests.csv").read_text(encoding="utf-8")
    map_rows = (FIX / "map_11195.json").read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        if "resultsCSV" in str(request.url):
            calls["csv"] += 1
            return httpx.Response(200, text=csv_text)
        calls["map"] += 1
        return httpx.Response(200, text=map_rows, headers={"content-type": "application/json"})

    provider = nm.NewMexicoResultsProvider(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    provider._counties = COUNTIES
    import asyncio

    races = [race(OfficeType.OTHER_STATEWIDE, "New Mexico Commissioner of Public Lands", candidates=[("Michael Jack Perry", "REP"), ("Juan De Jesus Sanchez IIi", "DEM")]) for _ in range(6)]
    results = await asyncio.gather(*(provider.fetch_results(r) for r in races))
    assert all(res for res in results) and calls == {"csv": 1, "map": 1}


@pytest.mark.asyncio
async def test_primaries_and_other_states_are_never_touched():
    provider = nm.NewMexicoResultsProvider()
    primary = race(OfficeType.OTHER_STATEWIDE, "New Mexico State Auditor")
    primary.election_type = ElectionType.PRIMARY
    other_state = race(OfficeType.OTHER_STATEWIDE, "New Mexico State Auditor")
    other_state.office.state_fips = "04"
    assert await provider.fetch_results(primary) is None and await provider.fetch_results(other_state) is None
