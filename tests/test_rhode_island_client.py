from types import SimpleNamespace

from app.models.election import OfficeType
from app.services.rhode_island_client import (
    contests_for_office,
    is_supported_office,
    match_candidate,
    town_slug,
)


def _candidate(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


# ---------- is_supported_office ----------

def test_is_supported_office_covers_real_tracked_offices():
    assert is_supported_office(OfficeType.SENATE)
    assert is_supported_office(OfficeType.HOUSE)
    assert is_supported_office(OfficeType.GOVERNOR)
    assert is_supported_office(OfficeType.LIEUTENANT_GOVERNOR)
    assert is_supported_office(OfficeType.ATTORNEY_GENERAL)
    assert is_supported_office(OfficeType.SECRETARY_OF_STATE)
    assert not is_supported_office(OfficeType.BALLOT_MEASURE)


# ---------- town_slug ----------

def test_town_slug_matches_real_confirmed_ri_gov_convention():
    assert town_slug("West Greenwich") == "west_greenwich"
    assert town_slug("Providence") == "providence"
    assert town_slug("New Shoreham") == "new_shoreham"


# ---------- contests_for_office ----------

# Real shape confirmed live 2024-cycle: contest_party_designation gives
# party directly; a candidate's own real trailing "*" marks the incumbent.
REAL_SHAPE_DATA = {
    "election_name": "Statewide Primary",
    "precinct_count": "395",
    "precincts_reporting": "384",
    "contests": [
        {
            "name": "REP Senator in Congress",
            "contest_party_designation": "REP",
            "precinct_count": "395",
            "precincts_reporting": "395",
            "total_votes": "18789",
            "candidates": [
                {"name": "Patricia Morgan", "party_code": "REP", "votes": "12108"},
                {"name": "Raymond T. McKay", "party_code": "REP", "votes": "6681"},
            ],
        },
        {
            "name": "DEM Representative in Congress District 2",
            "contest_party_designation": "DEM",
            "precinct_count": "207",
            "precincts_reporting": "206",
            "total_votes": "25157",
            "candidates": [
                {"name": "Seth Magaziner*", "party_code": "DEM", "votes": "25157"},
            ],
        },
        # An untracked local/legislative contest -- must be silently skipped.
        {
            "name": "DEM State Senator District 5",
            "contest_party_designation": "DEM",
            "precinct_count": "10",
            "precincts_reporting": "10",
            "total_votes": "500",
            "candidates": [{"name": "Some Local Candidate", "party_code": "DEM", "votes": "500"}],
        },
    ],
}


def test_contests_for_office_maps_senate_with_no_district():
    contests = contests_for_office(REAL_SHAPE_DATA)
    senate = next(c for c in contests if c.office_type == OfficeType.SENATE)
    assert senate.party == "REP"
    assert senate.district is None
    assert [(ch.raw_name, ch.votes) for ch in senate.choices] == [
        ("Patricia Morgan", 12108), ("Raymond T. McKay", 6681),
    ]
    assert senate.pct_reporting == 1.0  # contest's own 395/395, not the statewide default


def test_contests_for_office_parses_house_district_number():
    contests = contests_for_office(REAL_SHAPE_DATA)
    house = next(c for c in contests if c.office_type == OfficeType.HOUSE)
    assert house.district == "2"
    assert house.party == "DEM"
    assert round(house.pct_reporting, 4) == round(206 / 207, 4)


def test_contests_for_office_skips_untracked_local_contest():
    contests = contests_for_office(REAL_SHAPE_DATA)
    assert all(c.office_type != OfficeType.OTHER_STATEWIDE for c in contests)
    assert len(contests) == 2  # only Senate + House, the local Senate-district race is dropped


def test_contests_for_office_falls_back_to_statewide_pct_when_contest_omits_its_own():
    data = {
        "precinct_count": "100",
        "precincts_reporting": "50",
        "contests": [{
            "name": "REP Governor",
            "contest_party_designation": "REP",
            "candidates": [{"name": "A Candidate", "party_code": "REP", "votes": "10"}],
        }],
    }
    contests = contests_for_office(data)
    assert contests[0].pct_reporting == 0.5


# ---------- match_candidate ----------

def test_match_candidate_strips_incumbent_asterisk():
    candidates = [_candidate("Seth Magaziner")]
    assert match_candidate("Seth Magaziner*", candidates) is candidates[0]


def test_match_candidate_matches_by_surname():
    candidates = [_candidate("Patricia Morgan"), _candidate("Raymond T. McKay")]
    assert match_candidate("Patricia Morgan", candidates) is candidates[0]


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    candidates = [_candidate("Joseph Solomon"), _candidate("Robert Solomon")]
    assert match_candidate("Joseph Solomon*", candidates) is candidates[0]


def test_match_candidate_returns_none_when_still_ambiguous():
    candidates = [_candidate("Joseph Solomon"), _candidate("Joseph J. Solomon")]
    # Both share first token "Joseph" and surname "Solomon" -- genuinely
    # ambiguous, must never guess.
    assert match_candidate("Joseph Solomon", candidates) is None


def test_match_candidate_returns_none_for_no_surname_match():
    candidates = [_candidate("Patricia Morgan")]
    assert match_candidate("Someone Else", candidates) is None
