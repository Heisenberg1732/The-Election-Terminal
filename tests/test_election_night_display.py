"""The pure rules of election_night_display.js under Node (ELECTION_NIGHT_DISPLAY_AUDIT.md, stages 2-4): the light-versus-solid fill rule, seat-bar accounting, payload validation and which live
updates concern which view. No DOM, no network, synthetic fixtures only."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "app" / "static" / "js" / "election_night_display.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

PALETTE = "{DEM:'#2166ac', REP:'#b2182b', INDEPENDENT:'#6a3d9a'}"
SENATE = "{totalSeats:100, seatsUp:35, majoritySeats:51, republican:{before:53, up:22, notUp:31}, democratic:{before:47, up:13, notUp:34}}"
HOUSE = "{totalSeats:435, seatsUp:435, majoritySeats:218, republican:{before:219, up:219, notUp:0}, democratic:{before:214, up:214, notUp:0}}"


def node(expression: str):
    script = f"const m = require({json.dumps(str(MODULE))}); const P = {PALETTE}; console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout)


def result(phase, leading=None, called=None, tied=False, kind="GENERAL"):
    return json.dumps({"election_type": kind, "phase": phase, "leading_party": leading, "called_party": called, "tied": tied})


def fill(res):
    return node(f"m.fillForResult({res}, P)")


def test_uncalled_leader_is_a_light_tint_and_a_call_is_the_full_colour():
    leading, called = fill(result("live", leading="DEM")), fill(result("called", leading="REP", called="DEM"))
    assert leading["kind"] == "leading" and called["kind"] == "called"
    assert called["color"] == "#2166ac" and leading["color"] != called["color"]
    lightness = lambda c: sum(int(c[i:i + 2], 16) for i in (1, 3, 5))
    assert lightness(leading["color"]) > lightness(called["color"]) + 150          # visibly lighter: a huge early lead can never look called


def test_a_call_wins_over_who_currently_leads_and_independents_have_their_own_colour():
    assert fill(result("called", leading="DEM", called="REP"))["party"] == "REP"
    assert fill(result("called", called="OTHER"))["color"] == "#6a3d9a"
    assert fill(result("live", leading="OTHER"))["kind"] == "leading"


@pytest.mark.parametrize("res", [
    result("live", tied=True), result("live"), result("awaiting"), result("upcoming"), result("mixed"), result("called"),   # a call with no identified winner invents none
    result("live", leading="DEM", kind="PRIMARY"),
])
def test_ties_no_returns_mixed_and_unresolved_calls_earn_no_party_fill(res):
    assert fill(res) is None


def test_missing_result_is_ignored():
    assert node("m.fillForResult(null, P)") is None and node("m.fillForResult(undefined, P)") is None


def test_tooltip_never_words_a_lead_as_a_win():
    assert "Leading" in node(f"m.tooltipLine({result('live', leading='REP')})") and "not yet called" in node(f"m.tooltipLine({result('live', leading='REP')})")
    assert "Results: Democratic" in node(f"m.tooltipLine({result('called', called='DEM')})")
    assert "Called" not in node(f"m.tooltipLine({result('called', called='DEM')})")
    assert "Tied" in node(f"m.tooltipLine({result('live', tied=True)})")
    assert node("m.tooltipLine(null)") == ""


def counts(dem=0, rep=0, other=0, **extra):
    return json.dumps({"calledDem": dem, "calledRep": rep, "calledOther": other, **extra})


def test_senate_calls_secure_seats_and_unresolved_shrinks_by_the_same_amount():
    view = node(f"m.segmentsFor({SENATE}, {counts(3, 2, 1)}, P)")
    assert (view["demSecured"], view["repSecured"], view["unresolved"], view["calledOther"]) == (37, 33, 29, 1)
    assert view["valid"] and sum(s["count"] for s in view["list"]) == 100
    assert [s["key"] for s in view["list"]] == ["dem", "unresolved", "other", "rep"]       # four keyed segments, zero width included


def test_house_starts_all_unresolved_and_reconciles_to_435():
    view = node(f"m.segmentsFor({HOUSE}, {counts(100, 120, 2)}, P)")
    assert (view["demSecured"], view["repSecured"], view["unresolved"]) == (100, 120, 213) and view["valid"]
    assert sum(s["count"] for s in view["list"]) == 435


def test_a_count_larger_than_the_seats_up_is_flagged_not_clamped():
    view = node(f"m.segmentsFor({SENATE}, {counts(40)}, P)")                             # 40 calls for 35 seats up
    assert view["valid"] is False and view["unresolved"] == -5


@pytest.mark.parametrize("payload", ["null", "[]", "{calledDem:-1,calledRep:0,calledOther:0}", "{calledDem:1.5,calledRep:0,calledOther:0}", "{calledDem:'3',calledRep:0,calledOther:0}",
                                     "{calledDem:1,calledRep:0}", "{calledDem:1,calledRep:0,calledOther:0,issue:'contested seats 436 != 435'}"])
def test_malformed_or_flagged_payloads_are_not_used(payload):
    assert node(f"m.validCounts({payload})") is None


def test_a_well_formed_payload_is_accepted_with_its_revision():
    assert node("m.validCounts({calledDem:2,calledRep:1,calledOther:0,revision:'ab12',extra:1})") == {"calledDem": 2, "calledRep": 1, "calledOther": 0, "revision": "ab12"}


def relevant(msg, view):
    return node(f"m.isRelevantUpdate({json.dumps(msg)}, {json.dumps(view)})")


NATIONAL_SENATE = {"mode": "national", "officeType": "SENATE"}
OVERVIEW = {"mode": "state", "officeType": "HOUSE", "stateFips": "42", "districtOverview": True}


def test_updates_are_matched_to_the_view_they_concern():
    senate = {"type": "race_update", "race_id": 1, "office_type": "SENATE", "election_type": "GENERAL", "state_fips": "42"}
    assert relevant(senate, NATIONAL_SENATE)
    assert not relevant({**senate, "office_type": "GOVERNOR"}, NATIONAL_SENATE)          # another office: no redraw
    assert not relevant({**senate, "election_type": "PRIMARY"}, NATIONAL_SENATE)         # a primary: no redraw
    assert relevant({**senate, "office_type": "HOUSE", "state_fips": "42"}, OVERVIEW)
    assert not relevant({**senate, "office_type": "HOUSE", "state_fips": "06"}, OVERVIEW)  # another state's districts
    assert not relevant(senate, OVERVIEW)                                                  # a Senate race does not redraw a House overview
    assert relevant({"type": "race_update", "race_id": 9}, NATIONAL_SENATE)               # an update that does not say what it is: refresh anyway
    assert not relevant({"type": "pong"}, NATIONAL_SENATE)
    assert not relevant(senate, {"mode": "state", "officeType": "SENATE", "stateFips": "42", "districtOverview": False})


def test_light_tint_is_fixed_and_rejects_non_colours():
    assert node("[m.lightTint('#2166ac'), m.lightTint('#2166ac')]") == ["#a6c2de", "#a6c2de"]
    assert node("m.lightTint('blue')") is None


def test_a_state_chamber_with_independents_not_up_reconciles_and_shows_them_in_the_other_segment():
    balance = "{totalSeats:40, seatsUp:30, majoritySeats:21, republican:{before:20, up:15, notUp:5}, democratic:{before:15, up:11, notUp:4}, other:{before:5, up:4, notUp:1}}"
    view = node(f"m.segmentsFor({balance}, {counts(3, 2, 1)}, P)")
    assert (view["demSecured"], view["repSecured"], view["unresolved"], view["calledOther"]) == (7, 7, 24, 2)    # the one independent not up joins the called one
    assert view["valid"] and sum(s["count"] for s in view["list"]) == 40


def test_a_state_chamber_that_does_not_add_up_is_flagged():
    balance = "{totalSeats:40, seatsUp:30, majoritySeats:21, republican:{before:20, up:15, notUp:5}, democratic:{before:15, up:11, notUp:4}, other:{before:5, up:4, notUp:2}}"
    assert node(f"m.segmentsFor({balance}, {counts(0)}, P)")["valid"] is False


def test_state_legislative_chamber_updates_concern_only_that_state_and_office():
    view = "{mode:'state', slegChamber:true, stateFips:'26'}"
    assert node(f"m.isRelevantUpdate({{type:'race_update', office_type:'STATE_LEG_UPPER', state_fips:'26'}}, {view})") is True
    assert node(f"m.isRelevantUpdate({{type:'race_update', office_type:'STATE_LEG_LOWER', state_fips:'04'}}, {view})") is False
    assert node(f"m.isRelevantUpdate({{type:'race_update', office_type:'SENATE', state_fips:'26'}}, {view})") is False
