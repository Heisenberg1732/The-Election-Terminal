from types import SimpleNamespace

from app.models.election import OfficeType
from app.services.delaware_client import (
    contests_for_office,
    county_json_url,
    is_supported_office,
    match_candidate,
    results_url,
    statewide_json_url,
)


def _candidate(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


# ---------- is_supported_office / URL builders ----------

def test_is_supported_office_covers_real_tracked_offices():
    assert is_supported_office(OfficeType.SENATE)
    assert is_supported_office(OfficeType.HOUSE)
    assert not is_supported_office(OfficeType.SECRETARY_OF_STATE)


def test_results_url_matches_real_confirmed_new_site_path():
    assert results_url(2026, "PR") == "https://elections.delaware.gov/results/enr/PR2026.html"
    assert results_url(2024, "GE") == "https://elections.delaware.gov/results/enr/GE2024.html"


def test_json_urls_match_real_confirmed_electionid_convention():
    assert statewide_json_url(2026, "PR") == (
        "https://elections.delaware.gov/results/enr/Election_StatewideResults_ID_PR2026.json"
    )
    assert county_json_url(2026, "PR") == (
        "https://elections.delaware.gov/results/enr/Election_ByCountyWithWilmington_ID_PR2026.json"
    )


# ---------- contests_for_office ----------

# Real row shape confirmed live 2026-09-17 against
# elections.delaware.gov/results/enr/Election_StatewideResults_ID_PR2026.json
# and .../Election_ByCountyWithWilmington_ID_PR2026.json.
STATEWIDE_ROWS = [
    {
        "Total Precincts": 530, "Precincts Reported": 530,
        "Party Name": "Democratic Party", "Contest Title": "U.S. Senator",
        "Candidate Name": "CHRIS COONS", "Total Votes": "68,154", "Percentage": 77.99,
    },
    {
        "Total Precincts": 530, "Precincts Reported": 530,
        "Party Name": "Democratic Party", "Contest Title": "U.S. Senator",
        "Candidate Name": "JEFF APPELHANS", "Total Votes": "9,294", "Percentage": 10.63,
    },
    {
        "Total Precincts": 530, "Precincts Reported": 530,
        "Party Name": "Republican Party", "Contest Title": "U.S. Senator",
        "Candidate Name": "MICHAEL KATZ", "Total Votes": "30,896", "Percentage": 77.34,
    },
    {
        "Total Precincts": 530, "Precincts Reported": 530,
        "Party Name": "Independent Party of Delaware", "Contest Title": "U.S. Senator",
        "Candidate Name": "SOME INDEPENDENT", "Total Votes": "500", "Percentage": 0.5,
    },
    {
        "Total Precincts": 530, "Precincts Reported": 530,
        "Party Name": "Democratic Party", "Contest Title": "State Senator District 1",
        "Candidate Name": "SOME LOCAL CANDIDATE", "Total Votes": "1,000", "Percentage": 100.0,
    },
]
COUNTY_ROWS = [
    {
        "Contest Title": "U.S. Senator", "Candidate Name": "CHRIS COONS",
        "Wilmington": 6588, "Rest of New Castle": 35181, "New Castle": 41769,
        "Sussex": 17343, "Kent": 9042, "State": 68154,
    },
    {
        "Contest Title": "U.S. Senator", "Candidate Name": "JEFF APPELHANS",
        "Wilmington": 982, "Rest of New Castle": 5303, "New Castle": 6285,
        "Sussex": 1619, "Kent": 1390, "State": 9294,
    },
    {
        "Contest Title": "U.S. Senator", "Candidate Name": "MICHAEL KATZ",
        "Wilmington": 2000, "Rest of New Castle": 15000, "New Castle": 17000,
        "Sussex": 8000, "Kent": 5896, "State": 30896,
    },
]


def test_contests_for_office_parses_real_county_and_state_columns():
    contests = contests_for_office(STATEWIDE_ROWS, COUNTY_ROWS)
    senate = next(c for c in contests if c.office_type == OfficeType.SENATE)
    dem = next(ch for ch in senate.choices if ch.raw_name == "CHRIS COONS")
    assert dem.party == "DEM"
    assert dem.county_votes == {"New Castle": 41769, "Kent": 9042, "Sussex": 17343}
    assert dem.state_votes == 68154


def test_contests_for_office_reads_real_precincts_reported_fraction():
    contests = contests_for_office(STATEWIDE_ROWS, COUNTY_ROWS)
    assert contests[0].pct_reporting == 1.0


def test_contests_for_office_skips_minor_party_row():
    contests = contests_for_office(STATEWIDE_ROWS, COUNTY_ROWS)
    senate = next(c for c in contests if c.office_type == OfficeType.SENATE)
    assert {ch.party for ch in senate.choices} == {"DEM", "REP"}
    assert not any("INDEPENDENT" in ch.raw_name for ch in senate.choices)


def test_contests_for_office_skips_untracked_local_contest():
    contests = contests_for_office(STATEWIDE_ROWS, COUNTY_ROWS)
    assert len(contests) == 1  # only U.S. Senator -- State Senator isn't tracked


def test_contests_for_office_returns_empty_when_statewide_rows_missing():
    assert contests_for_office(None, COUNTY_ROWS) == []
    assert contests_for_office([], COUNTY_ROWS) == []


def test_contests_for_office_tolerates_missing_county_rows():
    contests = contests_for_office(STATEWIDE_ROWS, None)
    senate = next(c for c in contests if c.office_type == OfficeType.SENATE)
    dem = next(ch for ch in senate.choices if ch.raw_name == "CHRIS COONS")
    assert dem.county_votes == {}
    assert dem.state_votes == 68154


def test_pct_reporting_reflects_partial_precinct_count():
    partial_rows = [dict(row, **{"Precincts Reported": 265}) for row in STATEWIDE_ROWS]
    contests = contests_for_office(partial_rows, COUNTY_ROWS)
    assert contests[0].pct_reporting == 0.5


# ---------- match_candidate ----------

def test_match_candidate_matches_all_caps_page_name_to_db_candidate():
    candidates = [_candidate("Lisa Blunt Rochester"), _candidate("Eric Hansen")]
    assert match_candidate("LISA BLUNT ROCHESTER", candidates) is candidates[0]


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    candidates = [_candidate("Jeff Appelhans"), _candidate("Chris Coons")]
    assert match_candidate("JEFF APPELHANS", candidates) is candidates[0]


def test_match_candidate_returns_none_for_no_surname_match():
    candidates = [_candidate("Chris Coons")]
    assert match_candidate("SOMEONE ELSE", candidates) is None
