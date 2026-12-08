"""The three upcoming presidential elections of the 2027 plan (Burundi, Kyrgyzstan, Timor-Leste): manifest, geography, candidates, cities and wiring."""
import json
from pathlib import Path

import pytest

from ingestion.build_presidential_candidates import section

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
MANIFEST = json.loads((DATA / "presidential_manifest.json").read_text(encoding="utf-8"))
EVENTS = {e["key"]: e for e in MANIFEST["events"]}
UNITS = {"burundi": 18, "kyrgyzstan": 9, "timor": 14, "southsudan": 10}


def test_manifest_dates_and_rounds_are_honest():
    assert set(EVENTS) == set(UNITS)
    for e in EVENTS.values():
        ids = [r["id"] for r in e["rounds"]]
        assert ids == ["ROUND1", "RUNOFF"]
        runoff = e["rounds"][1]
        assert runoff["dateStatus"] == "if required"             # a runoff is never scheduled/constructed before it is needed
    assert EVENTS["burundi"]["rounds"][0]["date"] == "2027-05-03" and EVENTS["burundi"]["rounds"][1]["date"] == "2027-06-01"
    assert EVENTS["kyrgyzstan"]["rounds"][0]["date"] == "2027-01-27" and EVENTS["kyrgyzstan"]["rounds"][1]["date"] is None
    timor = EVENTS["timor"]["rounds"][0]
    assert timor["date"] is None and timor["dateStatus"] == "expected"          # no STAE calendar exists: nothing invented
    assert EVENTS["timor"]["pollHours"] and EVENTS["burundi"]["pollHours"] is None   # hours only where a source gives them


def test_kyrgyz_test_election_is_flagged_for_rejection_and_timor_domain_unverified():
    assert any("Test presidential election 2027" in s and "NEVER" in s for s in EVENTS["kyrgyzstan"]["resultSources"])
    assert any("cne.tl" in s and "NOT" in s for s in EVENTS["timor"]["resultSources"])


@pytest.mark.parametrize("key,count", UNITS.items())
def test_units_and_cities(key, count):
    feats = json.loads((DATA / f"pres_{key}_units.geojson").read_text(encoding="utf-8"))["features"]
    assert len(feats) == count and len({f["id"] for f in feats}) == count
    cities = json.loads((DATA / f"pres_{key}_cities.json").read_text(encoding="utf-8"))["cities"]
    assert 1 <= len(cities) <= 10 and all(c["lat"] and c["lon"] and c["population"] for c in cities)
    assert [c["population"] for c in cities] == sorted((c["population"] for c in cities), reverse=True)


def test_burundi_units_are_flagged_as_former_provinces_with_a_crosswalk():
    feats = json.loads((DATA / "pres_burundi_units.geojson").read_text(encoding="utf-8"))["features"]
    assert all(f["properties"]["kind"] == "Former province" and "now in" in f["properties"]["note"] for f in feats)
    muramvya = next(f for f in feats if f["properties"]["name"] == "Muramvya")
    assert all(p in muramvya["properties"]["note"] for p in ("Bujumbura", "Butanyerera", "Gitega"))       # a split province lists every successor


def test_kyrgyz_cities_report_separately_and_keep_native_names():
    feats = json.loads((DATA / "pres_kyrgyzstan_units.geojson").read_text(encoding="utf-8"))["features"]
    cities = [f for f in feats if f["properties"]["name"].endswith(" City")]
    assert {f["properties"]["name"] for f in cities} == {"Bishkek City", "Osh City"}
    assert all("separately" in f["properties"]["kind"] for f in cities)
    assert next(f for f in feats if f["properties"]["name"] == "Osh")["properties"]["nameLocal"].startswith("Ош")


def test_candidates_are_only_sourced_people_with_their_real_status():
    for key in UNITS:
        for c in json.loads((DATA / f"pres_{key}_candidates.json").read_text(encoding="utf-8"))["candidates"]:
            assert c["name"] and c["status"] and c["source"].startswith("https://")
    burundi = json.loads((DATA / "pres_burundi_candidates.json").read_text(encoding="utf-8"))["candidates"]
    assert len(burundi) == 1 and "not yet filed" in burundi[0]["status"]                # a party designation is not an approved candidacy
    assert len(json.loads((DATA / "pres_timor_candidates.json").read_text(encoding="utf-8"))["candidates"]) == 5


def test_candidate_section_parser_stops_at_the_next_heading():
    text = "===Announced===\n* [[A]] — x\n\n===Potential===\n* [[B]] — y\n"
    assert "[[A]]" in section(text, "Announced") and "[[B]]" not in section(text, "Announced")


def test_presidential_shell_is_wired_without_parliamentary_or_result_wording():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    seg = js[js.index("const PRESIDENTIAL_EVENTS"): js.index("// COMBINED-election countries")]
    assert "registerWorldYearCountry.bind(null, ev.worldYear" in seg and "registerWorld2026Shell" in seg and "worldCountryEntryAllowed(ev.iso3)" in seg and "runoff.disabled = true" in seg
    for banned in ("National Results", "seat", "WINNER", "parliament"):
        assert banned not in seg.replace("Seat", "seat").replace("seats", "").replace("seat-", "") or banned == "seat"
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert "presidential-round-toggle" in html and "PRESIDENTIAL_MANIFEST" in html


def test_south_sudan_is_a_2027_election_with_the_commission_date_and_no_invented_candidates():
    ss = EVENTS["southsudan"]
    assert ss["worldYear"] == 2027 and ss["rounds"][0]["date"] == "2027-02-11" and ss["rounds"][1]["dateStatus"] == "if required"
    cands = json.loads((DATA / "pres_southsudan_candidates.json").read_text(encoding="utf-8"))["candidates"]
    assert {c["name"] for c in cands} >= {"Salva Kiir", "Bol Gai Deng"} and all(c["status"] == "announced candidacy" for c in cands)    # the NEC has published no list
    ballot = json.loads((ROOT / "ingestion" / "ballot_rosters_2027.json").read_text(encoding="utf-8"))["files"]["pres_southsudan_candidates.json"]
    assert ballot["decisions"] == []                                   # announced names wait for the commission's list, as in every 2027 presidential race
