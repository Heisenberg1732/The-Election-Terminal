"""Iowa's municipal map: the title/candidate matching and the rule that precinct lines add up to county totals, plus the integrity of the committed area table."""
import json
from types import SimpleNamespace

import pytest

from app.geo.iowa_municipal_boundaries import AREAS
from app.geo.municipal_boundaries import state_path
from app.models.election import OfficeType
from app.services import municipal_service
from ingestion import iowa_municipal as iowa
from ingestion import iowa_primary_official as official


def test_titles_name_the_office_district_and_primary_party():
    assert iowa.parse_title("Governor and Lt. Governor") == (OfficeType.GOVERNOR, None, None)
    assert iowa.parse_title("United States Senator - Rep.") == (OfficeType.SENATE, None, "REP")
    assert iowa.parse_title("State Representative District 7 - Dem.") == (OfficeType.STATE_LEG_LOWER, "007", "DEM")
    assert iowa.parse_title("United States Representative District 3") == (OfficeType.HOUSE, "03", None)
    assert iowa.parse_title("Constitutional Amendment 1") == (OfficeType.BALLOT_MEASURE, "Amendment 1", None)
    assert iowa.parse_title("County Sheriff") is None


def test_a_short_reporting_flag_does_not_make_a_fully_counted_county_look_partial():
    counted = {"reported": 0, "of": 2, "precincts": [("A", [5, 4]), ("B", [3, 2])]}
    waiting = {"reported": 1, "of": 2, "precincts": [("A", [5, 4]), ("B", [0, 0])]}
    assert iowa.counted_share(counted, "GENERAL") == 1.0
    assert iowa.counted_share(waiting, "GENERAL") == 0.5
    assert iowa.counted_share(waiting, "PRIMARY") == 1.0


def _candidate(number, name):
    return SimpleNamespace(id=number, name=name, withdrawn=False)


def test_a_governor_ticket_is_matched_by_the_candidate_for_governor():
    race = SimpleNamespace(id=1, office=SimpleNamespace(type=OfficeType.GOVERNOR), election_type=SimpleNamespace(value="GENERAL"),
                           candidates=[_candidate(1, "Zach Lahn"), _candidate(2, "Rob Sand"), _candidate(3, "Write-in")])
    mapping = iowa.candidates_for(race, ["Zach Lahn and Derek Wulf", "Rob Sand and Jane Doe", "Write-in"], lambda c: 0)
    assert {index: c.id for index, c in mapping.items()} == {0: 1, 1: 2, 2: 3}


def test_precinct_lines_must_add_up_to_the_county_totals():
    contest = {"totals": [1000, 600], "precincts": [("A", [400, 300]), ("B", [598, 299]), ("Z", [2, 1])]}
    sums, outside = iowa.contest_rows(contest, {"A": "x", "B": "x"}, {"Z"})
    assert sums == {"x": [998, 599]} and outside == [2, 1]
    with pytest.raises(ValueError, match="belongs to no area"):
        iowa.contest_rows(contest, {"A": "x"}, {"Z"})
    with pytest.raises(ValueError, match="do not equal"):
        iowa.contest_rows({**contest, "totals": [1001, 600]}, {"A": "x", "B": "x"}, {"Z"})


def test_every_precinct_is_in_exactly_one_area_and_every_result_line_names_a_real_one():
    data = json.loads(AREAS.read_text(encoding="utf-8"))
    ids = [area["id"] for area in data["areas"]]
    assert len(ids) == len(set(ids))
    assert len({area["county_fips"] for area in data["areas"]}) == 99
    assert all(area["id"].startswith(area["county_fips"]) for area in data["areas"])
    precincts = [p for area in data["areas"] for p in area["precincts"]]
    assert len(precincts) == len(set(precincts)) >= 1600
    for kind in ("PRIMARY", "GENERAL"):
        assert len(data["labels"][kind]) == 99
        assert {area for county in data["labels"][kind].values() for area in county.values()} <= set(ids)


def test_the_map_file_draws_exactly_the_areas():
    path = state_path("19")
    if not path.exists():
        pytest.skip("Iowa municipal boundaries are not built here")
    drawn = {f["properties"]["fips"] for f in json.loads(path.read_text(encoding="utf-8"))["features"]}
    assert drawn == {area["id"] for area in json.loads(AREAS.read_text(encoding="utf-8"))["areas"]}


def test_a_district_view_drops_only_thin_overlaps_of_areas_that_did_not_vote_in_it(tmp_path, monkeypatch):
    def square(fips, side):
        return {"type": "Feature", "properties": {"fips": fips}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, side], [side, side], [side, 0], [0, 0]]]}}

    whole = tmp_path / "19.json"
    whole.write_text(json.dumps({"type": "FeatureCollection", "features": [square(i, 1) for i in ("voted", "overlap", "large")]}), encoding="utf-8")
    monkeypatch.setattr(municipal_service, "state_path", lambda fips: whole)
    pieces = [square("voted", 0.1), square("overlap", 0.1), square("large", 0.9)]
    kept = municipal_service.without_neighbour_overlaps("19", pieces, {"voted"})
    assert [f["properties"]["fips"] for f in kept] == ["voted", "large"]
    assert municipal_service.without_neighbour_overlaps("19", pieces, set()) == pieces       # nothing is known before results
    assert municipal_service.without_neighbour_overlaps("34", pieces, {"voted"}) == pieces


def test_primary_corrections_change_only_differing_figures_and_never_move_a_marked_winner():
    def row(candidate, votes, winner=None):
        return SimpleNamespace(candidate_id=candidate, votes=votes, winner=winner, advanced=None)

    stale = {1: row(1, 51, winner=True), 2: row(2, 18)}
    changes = official.corrections(stale, {1: 153, 2: 53}, 207, True)
    assert [(r.candidate_id, votes, share) for r, votes, share in changes] == [(1, 153, 0.7391), (2, 53, 0.256)]
    assert official.corrections({1: row(1, 153), 2: row(2, 53)}, {1: 153, 2: 53}, 207, True) == []
    assert official.corrections(stale, {1: 40, 2: 60}, 100, True) is None
    assert len(official.corrections(stale, {1: 40, 2: 60}, 100, False)) == 2          # a county the race's winner did not carry
