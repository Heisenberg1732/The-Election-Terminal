"""Minnesota's municipal map is drawn from the state's reporting areas and filled from its precinct file: naming, matching and the sums that must agree."""
from types import SimpleNamespace

import pytest

from app.geo.minnesota_municipal_boundaries import unit_labels
from app.models.election import OfficeType
from ingestion import load_minnesota_precinct_results as mn


def _line(county="01", precinct="0005", office="U.S. Senator", district="", name="Alex Alpha", votes=6, total=10):
    return ";".join(["MN", county, precinct, "0102", office, district, "1001", name, "", "", "DFL", "1", "1", str(votes), "60.00", str(total)])


def test_the_precincts_must_add_up_to_the_states_own_county_and_statewide_totals():
    precincts = mn.parse(_line() + "\n" + _line(precinct="0010", votes=4) + "\n")
    county = mn.parse(_line(precinct="", votes=10))
    mn.reconcile(precincts, county, mn.parse(_line(county="", precinct="", votes=10)))
    with pytest.raises(ValueError, match="county totals differ"):
        mn.reconcile(precincts, mn.parse(_line(precinct="", votes=11)), [])
    with pytest.raises(ValueError, match="totals file"):
        mn.reconcile(precincts, county, mn.parse(_line(county="", precinct="", votes=11)))


def test_the_county_files_estimate_of_blank_amendment_ballots_is_not_a_choice():
    assert mn.parse(_line(office="CONSTITUTIONAL AMENDMENT 1", name="ESTIMATED BLANKS")) == []


def test_each_contest_goes_to_one_race_and_an_unknown_one_stops_the_load():
    assert mn.race_key("U.S. Representative District 1") == (OfficeType.HOUSE, "01")
    assert mn.race_key("State Senator District 7") == (OfficeType.STATE_LEG_UPPER, "007")
    assert mn.race_key("State Representative District 2B") == (OfficeType.STATE_LEG_LOWER, "02B")
    assert mn.race_key("Judge - Court of Appeals 13") == (OfficeType.OTHER_STATEWIDE, "Minnesota Court of Appeals Judge 13")
    assert mn.race_key("Judge - 4th District Court 12") is None and mn.race_key("County Sheriff") is None
    with pytest.raises(ValueError, match="unknown contest"):
        mn.race_key("Lieutenant Commissioner of Lakes")


def test_a_name_in_the_file_finds_one_candidate_of_the_race():
    people = [SimpleNamespace(id=i, name=n, withdrawn=w) for i, n, w in
              [(1, "Amy Klobuchar", False), (2, "Ronald Schutz", False), (3, "Ron Schutz", False), (4, "Write-in", False), (5, "Total Write-ins", False), (6, "Ronald Schutz", True)]]
    race = SimpleNamespace(id=9, candidates=people)
    assert mn.candidate_for("Amy Klobuchar and Ben Schierer", race, {}).id == 1          # a ticket is the governor's race
    assert mn.candidate_for("Ronald J. Schutz", race, {}).id == 2
    assert mn.candidate_for("WRITE-IN", race, {5: 391}).id == 5                          # the write-in line that carries the statewide figure
    assert mn.candidate_for("Nobody Atall", race, {}) is None


def test_unorganized_areas_are_named_for_what_they_hold():
    def unit(kind, names, precincts, county="27001"):
        return {"county": county, "kind": kind, "names": set(names), "precincts": precincts}

    labels = unit_labels({
        "a": unit("township", ["Aitkin Twp"], ["Aitkin Twp"]),
        "b": unit("city", ["Hill City"], ["Hill City"]),
        "c": unit("unorganized territory", ["Corona Unorg", "Sawyer Unorg"], ["CORONA UNORG", "SAWYER UNORG"]),
        "d": unit("unorganized territory", ["Beltrami Forest Unorg"], ["0030 - 3-A UNORG"]),
        "e": unit("unorganized territory", ["Beltrami Forest Unorg"], ["0050 - 5-A UNORG"])})
    assert labels["a"] == ("township", "Aitkin Township") and labels["b"] == ("city", "Hill City City")
    assert labels["c"][1] == "Corona / Sawyer Unorganized Territory"
    assert (labels["d"][1], labels["e"][1]) == ("3-A Unorganized Territory", "5-A Unorganized Territory")
