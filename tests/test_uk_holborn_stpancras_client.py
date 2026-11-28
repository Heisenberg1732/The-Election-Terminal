import pytest

from app.services.uk_holborn_stpancras_client import parse_ballot
from tests.fixtures.uk_holborn_stpancras import (
    REAL_HOLBORN_STPANCRAS_PROVISIONAL,
    REAL_MAKERFIELD_DECLARED,
)


# ---------- provisional (pre-nomination-close) ballot ----------

def test_parse_ballot_provisional_not_declared():
    result = parse_ballot(REAL_HOLBORN_STPANCRAS_PROVISIONAL)
    assert result.election_date == "2026-10-08"
    assert result.sopn_published is False
    assert result.candidates_locked is False
    assert result.declared is False
    assert result.turnout is None
    assert result.total_electorate is None
    assert result.source_url is None


def test_parse_ballot_provisional_candidates_have_no_votes_yet():
    result = parse_ballot(REAL_HOLBORN_STPANCRAS_PROVISIONAL)
    assert len(result.candidates) == 4
    names = {c.name for c in result.candidates}
    assert names == {"Sagal Abdi-Wali", "Barmy Brunch", "Ewan Cameron", "Zack Polanski"}
    for c in result.candidates:
        assert c.votes is None
        assert c.elected is None


def test_parse_ballot_provisional_keeps_real_party_names_and_ec_ids():
    result = parse_ballot(REAL_HOLBORN_STPANCRAS_PROVISIONAL)
    by_name = {c.name: c for c in result.candidates}
    assert by_name["Sagal Abdi-Wali"].party_name == "Labour Party"
    assert by_name["Sagal Abdi-Wali"].party_ec_id == "PP53"
    assert by_name["Barmy Brunch"].party_name == "The Official Monster Raving Loony Party"
    assert by_name["Barmy Brunch"].party_ec_id == "PP66"


# ---------- declared (already-decided) ballot ----------

def test_parse_ballot_declared_true_once_results_present():
    result = parse_ballot(REAL_MAKERFIELD_DECLARED)
    assert result.declared is True
    assert result.candidates_locked is True
    assert result.sopn_published is True


def test_parse_ballot_declared_real_turnout_and_source():
    result = parse_ballot(REAL_MAKERFIELD_DECLARED)
    assert result.turnout == 45476
    assert result.turnout_pct == pytest.approx(58.71)
    assert result.total_electorate == 77462
    assert result.spoilt_ballots == 48
    assert result.source_url == "https://electionresults.wigan.gov.uk/ParliamentaryElections/Home/Index/3"


def test_parse_ballot_declared_sorts_candidates_by_real_votes_descending():
    result = parse_ballot(REAL_MAKERFIELD_DECLARED)
    votes = [c.votes for c in result.candidates]
    assert votes == sorted(votes, reverse=True)
    assert result.candidates[0].name == "Andy Burnham"
    assert result.candidates[0].votes == 24927
    assert result.candidates[0].elected is True
    assert result.candidates[-1].name == "Paul Gould"
    assert result.candidates[-1].votes == 8


def test_parse_ballot_declared_only_winner_marked_elected():
    result = parse_ballot(REAL_MAKERFIELD_DECLARED)
    elected = [c for c in result.candidates if c.elected]
    assert len(elected) == 1
    assert elected[0].name == "Andy Burnham"


def test_parse_ballot_not_declared_when_results_present_but_no_elected_candidate():
    # Confirmed-live gap (see improvements.txt's own "HOLBORN AND ST
    # PANCRAS" plan): a non-null top-level `results` object alone must
    # never mean "declared" -- Democracy Club's own real schema could in
    # principle publish real turnout/metadata while counting is still in
    # progress, before any real candidacy.elected is actually set. Only a
    # real elected candidate establishes a real declared winner.
    in_progress = {
        **REAL_MAKERFIELD_DECLARED,
        "candidacies": [
            {**c, "elected": False, "result": {"elected": False, "num_ballots": c["result"]["num_ballots"]}}
            for c in REAL_MAKERFIELD_DECLARED["candidacies"]
        ],
        "results": {
            "num_turnout_reported": 45476,
            "turnout_percentage": 58.71,
            "num_spoilt_ballots": 48,
            "source": "https://electionresults.wigan.gov.uk/ParliamentaryElections/Home/Index/3",
            "total_electorate": 77462,
        },
    }
    result = parse_ballot(in_progress)
    assert result.declared is False


def test_parse_ballot_declared_matches_already_hand_sourced_app_data():
    # Cross-check against UK_BYELECTIONS.E14001350's own hand-sourced
    # (from Wikipedia) figures already trusted elsewhere in this app
    # (map_app.js) -- confirms this live API agrees with that source
    # exactly rather than silently disagreeing with it.
    result = parse_ballot(REAL_MAKERFIELD_DECLARED)
    by_name = {c.name: c.votes for c in result.candidates}
    assert by_name["Andy Burnham"] == 24927
    assert by_name["Rob Kenyon"] == 15696
    assert by_name["Rebecca Shepherd"] == 3111
    assert by_name["Michael Winstanley"] == 997
