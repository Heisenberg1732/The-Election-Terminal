from types import SimpleNamespace

import httpx

from app.models.election import ElectionType, OfficeType
from app.services import nbc_client
from app.services.nbc_client import (
    NbcCandidateCall,
    extract_calls,
    extract_house_district_calls,
    is_supported_office,
    match_candidate,
    race_url,
    season_slug,
    surname_key,
)


def _candidate(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


# ---------- race_url / season_slug / is_supported_office ----------

def test_season_slug_primary_confirmed_live():
    assert season_slug(ElectionType.PRIMARY) == "2026-primary-elections"


def test_season_slug_general_not_yet_published():
    # Confirmed live 2026-08-19: no real general-election season page
    # exists on NBC's site yet -- never a guessed slug.
    assert season_slug(ElectionType.GENERAL) is None


def test_race_url_builds_real_confirmed_pattern():
    url = race_url("Alaska", OfficeType.SENATE, ElectionType.PRIMARY)
    assert url == "https://www.nbcnews.com/firecracker/api/v2/state-results/2026-primary-elections/alaska-senate-results"


def test_race_url_none_for_unsupported_office():
    assert race_url("Alaska", OfficeType.LIEUTENANT_GOVERNOR, ElectionType.PRIMARY) is None


def test_race_url_none_for_general_election_currently():
    assert race_url("Alaska", OfficeType.SENATE, ElectionType.GENERAL) is None


def test_is_supported_office_covers_confirmed_live_office_types():
    assert is_supported_office(OfficeType.SENATE)
    assert is_supported_office(OfficeType.GOVERNOR)
    assert is_supported_office(OfficeType.HOUSE)
    assert is_supported_office(OfficeType.ATTORNEY_GENERAL)
    assert is_supported_office(OfficeType.SECRETARY_OF_STATE)
    assert not is_supported_office(OfficeType.LIEUTENANT_GOVERNOR)
    assert not is_supported_office(OfficeType.BALLOT_MEASURE)


# ---------- extract_calls (real shape, verified live 2026-08-19 against
# the actual Alaska Senate primary page) ----------

REAL_SENATE_RESPONSE = {
    "races": [{
        "summary": {
            "callStatusCode": "M",
            "callStatusText": "Runoff",
            "candidates": [
                {"callStatus": "P", "code": 70718, "name": "Mary Peltola", "firstName": "Mary", "lastName": "Peltola",
                 "isWinner": True, "votes": 53817, "party": "dem"},
                {"callStatus": "P", "code": 64262, "name": "Dan Sullivan", "firstName": "Dan", "lastName": "Sullivan",
                 "isWinner": True, "votes": 50988, "party": "gop"},
                {"callStatus": "", "code": 177716, "name": "Daniel Sullivan Jr.", "firstName": "Daniel",
                 "lastName": "Sullivan", "isWinner": False, "votes": 2785, "party": "gop"},
            ],
        },
    }],
}


def test_extract_calls_reads_real_per_candidate_call():
    result = extract_calls(REAL_SENATE_RESPONSE)
    assert result is not None
    assert result.race_call_status_text == "Runoff"
    peltola = next(c for c in result.calls if c.name == "Mary Peltola")
    assert peltola.is_winner is True
    assert peltola.call_status == "P"
    assert peltola.votes == 53817


def test_extract_calls_none_for_empty_races():
    assert extract_calls({"races": []}) is None
    assert extract_calls({}) is None


def test_extract_calls_none_for_no_candidates():
    assert extract_calls({"races": [{"summary": {"candidates": []}}]}) is None


# ---------- extract_house_district_calls (real bulk shape, verified live
# 2026-08-19 against the actual Alaska house-results page) ----------

REAL_HOUSE_RESPONSE = {
    "districtTables": [{
        "title": " Alaska House District Results",
        "races": [
            {
                "name": "District 1", "district": 1, "percentIn": 65.7, "callStatus": "M",
                "candidates": [
                    {"callStatus": "P", "code": 70724, "name": "Nick Begich III", "firstName": "Nick",
                     "lastName": "Begich", "isWinner": True, "votes": 53078, "party": "gop"},
                    {"callStatus": "", "code": 177723, "name": "Matt Schultz", "firstName": "Matt",
                     "lastName": "Schultz", "isWinner": False, "votes": 9104, "party": "dem"},
                ],
            },
            {
                "name": "District 2", "district": 2, "percentIn": 50.0, "callStatus": "",
                "candidates": [
                    {"callStatus": "", "code": 1, "name": "Someone Else", "firstName": "Someone",
                     "lastName": "Else", "isWinner": False, "votes": 100, "party": "dem"},
                ],
            },
        ],
    }],
}


def test_extract_house_district_calls_matches_real_district_number():
    result = extract_house_district_calls(REAL_HOUSE_RESPONSE, "1")
    assert result is not None
    begich = next(c for c in result.calls if c.last_name == "Begich")
    assert begich.is_winner is True
    assert begich.votes == 53078
    assert all(c.last_name != "Else" for c in result.calls)


def test_extract_house_district_calls_strips_leading_zeros():
    # This app's own district_number is zero-padded ("01"); NBC's own
    # district field is a plain int -- neither side's exact format should
    # matter to the match.
    result = extract_house_district_calls(REAL_HOUSE_RESPONSE, "01")
    assert result is not None
    assert any(c.last_name == "Begich" for c in result.calls)


def test_extract_house_district_calls_none_for_unmatched_district():
    assert extract_house_district_calls(REAL_HOUSE_RESPONSE, "99") is None


# ---------- surname_key / match_candidate (real name-format mismatch:
# NBC gives "Daniel Sullivan Jr." for the same real candidate this app's
# own roster stores as "Daniel J. Sullivan", distinct from "Dan Sullivan"
# in the same real race) ----------

def test_surname_key_strips_generational_suffix():
    assert surname_key("Daniel Sullivan Jr.") == "sullivan"


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    call_dan = NbcCandidateCall(
        name="Dan Sullivan", first_name="Dan", last_name="Sullivan",
        is_winner=True, call_status="P", votes=50988, party="gop",
    )
    call_daniel = NbcCandidateCall(
        name="Daniel Sullivan Jr.", first_name="Daniel", last_name="Sullivan",
        is_winner=False, call_status="", votes=2785, party="gop",
    )
    db_candidates = [_candidate("Dan Sullivan"), _candidate("Daniel J. Sullivan")]
    assert match_candidate(call_dan, db_candidates).name == "Dan Sullivan"
    assert match_candidate(call_daniel, db_candidates).name == "Daniel J. Sullivan"


def test_match_candidate_unique_surname_needs_no_first_name():
    call = NbcCandidateCall(
        name="Mary Peltola", first_name="Mary", last_name="Peltola",
        is_winner=True, call_status="P", votes=53817, party="dem",
    )
    db_candidates = [_candidate("Mary Peltola"), _candidate("Nick Begich III")]
    assert match_candidate(call, db_candidates).name == "Mary Peltola"


def test_match_candidate_no_surname_match_returns_none():
    call = NbcCandidateCall(
        name="Nobody Real", first_name="Nobody", last_name="Real",
        is_winner=True, call_status="P", votes=1, party="dem",
    )
    assert match_candidate(call, [_candidate("Mary Peltola")]) is None


def test_match_candidate_ambiguous_and_unresolvable_returns_none():
    call = NbcCandidateCall(
        name="Someone Smith", first_name="Someone", last_name="Smith",
        is_winner=True, call_status="P", votes=1, party="dem",
    )
    db_candidates = [_candidate("Bob Smith"), _candidate("Steve Smith")]
    assert match_candidate(call, db_candidates) is None


# ---------- fetch_race_json (HTTP), via a mocked transport ----------

def test_fetch_race_json_returns_none_on_real_404(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="not found")

    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Client(transport=httpx.MockTransport(handler)).get(url))
    assert nbc_client.fetch_race_json("https://www.nbcnews.com/firecracker/api/v2/x") is None


def test_fetch_race_json_returns_parsed_json(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"races": []})

    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Client(transport=httpx.MockTransport(handler)).get(url))
    assert nbc_client.fetch_race_json("https://www.nbcnews.com/firecracker/api/v2/x") == {"races": []}
