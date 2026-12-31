"""Nigeria's 2027 elections: the candidate and boundary files, and the results built from hand-entered official declarations (made-up figures, never published)."""
import json
from datetime import datetime
from pathlib import Path

from ingestion import build_nigeria_results as build
from ingestion import nigeria_common as ng

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
CANDIDATES = json.loads((DATA / "nigeria_candidates.json").read_text(encoding="utf-8"))
REGISTRATION = json.loads(build.REGISTRATION_PATH.read_text(encoding="utf-8"))
AFTER = datetime.fromisoformat("2027-01-17T12:00:00+01:00")
BEFORE = datetime.fromisoformat("2027-01-16T12:00:00+01:00")


def _shapes(name):
    return json.loads((DATA / f"nigeria_{name}.geojson").read_text(encoding="utf-8"))["features"]


def test_every_seat_and_state_has_a_shape_and_candidates():
    assert (len(CANDIDATES["senate"]), len(CANDIDATES["house"]), len(CANDIDATES["president"])) == (109, 360, 18)
    assert len(_shapes("states")) == len(ng.STATES) == 37
    assert {f["id"] for f in _shapes("states")} == set(REGISTRATION["states"])
    for chamber in ("senate", "house"):
        drawn = [seat for f in _shapes(chamber) for seat in f["properties"]["seats"]]
        assert sorted(drawn) == sorted(CANDIDATES[chamber])                        # every seat once, none invented
        for seat in CANDIDATES[chamber].values():
            parties = [c["party"] for c in seat["candidates"]]
            assert parties and len(parties) == len(set(parties))                   # one candidate a party: declarations name candidates by party
    assert sum(REGISTRATION["states"].values()) == REGISTRATION["total"]


def _declarations():
    seat = next(iter(CANDIDATES["senate"]))
    parties = [c["party"] for c in CANDIDATES["senate"][seat]["candidates"]]
    return {"president": {"states": {"NG-LA": {"votes": {"APC": 600, "NDC": 400}, "source": "https://example.invalid/a"},
                                     "NG-KN": {"votes": {"APC": 100, "ADC": 900}, "source": "https://example.invalid/b"}}, "winner": None},
            "senate": {seat: {"winner": parties[0], "source": "https://example.invalid/c"}}, "house": {}}, seat


def test_nothing_is_shown_before_polls_close():
    declarations, _ = _declarations()
    out, problems = build.build(CANDIDATES, declarations, REGISTRATION, now=BEFORE)
    assert out["meta"]["status"] == "SCHEDULED" and not out["president"]["states"] and not out["senate"]["seats"]
    assert problems
    empty, none = build.build(CANDIDATES, {"president": {"states": {}, "winner": None}, "senate": {}, "house": {}}, REGISTRATION, now=BEFORE)
    assert empty["meta"]["status"] == "SCHEDULED" and not none                      # the empty template is not "entered early"


def test_a_count_adds_up_and_no_winner_is_worked_out():
    declarations, seat = _declarations()
    out, problems = build.build(CANDIDATES, declarations, REGISTRATION, now=AFTER)
    national = out["president"]["national"]
    assert not problems and out["meta"]["status"] == "COUNTING"
    assert national["votes"] == {"ADC": 900, "APC": 700, "NDC": 400} and national["total"] == 2000 and national["winner"] is None
    assert national["statesWithQuarter"] == {"ADC": 1, "APC": 1, "NDC": 1}
    assert national["expectedFraction"] == round((REGISTRATION["states"]["NG-LA"] + REGISTRATION["states"]["NG-KN"]) / REGISTRATION["total"], 6)
    assert out["senate"]["national"]["declared"] == 1 and out["senate"]["seats"][seat]["votes"] is None
    assert not out["senate"]["national"]["votesComplete"]


def test_entries_that_do_not_hold_are_left_out():
    declarations, seat = _declarations()
    declarations["president"]["states"]["NG-LA"]["source"] = ""
    declarations["president"]["states"]["NG-KN"]["votes"] = {"APC": -1}
    declarations["president"]["winner"] = {"candidate": "XYZ", "source": "https://example.invalid/d"}
    declarations["senate"][seat]["votes"] = {declarations["senate"][seat]["winner"]: 1, CANDIDATES["senate"][seat]["candidates"][1]["party"]: 2}
    out, problems = build.build(CANDIDATES, declarations, REGISTRATION, now=AFTER)
    assert len(problems) == 4 and out["meta"]["status"] == "SCHEDULED"


def test_the_page_is_wired():
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert html.index("/static/js/nigeria.js") < html.index("/static/js/map_app.js")          # registered before the opening link is read
    for name in ("states", "senate", "house"):
        assert f"nigeria_{name}.geojson" in html
    script = (ROOT / "app" / "static" / "js" / "nigeria.js").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "NGA"' in script
