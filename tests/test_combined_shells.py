"""The five combined presidential + parliamentary countries of the 2027 plan (Libya, Kenya, Argentina, Guatemala, Palestine)."""
import json
from pathlib import Path

import pytest

from ingestion.build_legislature_parties import legislative_module, parse_infobox_parties

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
MANIFEST = json.loads((DATA / "combined_manifest.json").read_text(encoding="utf-8"))
EVENTS = {e["key"]: e for e in MANIFEST["events"]}
UNITS = {"libya": 23, "kenya": 47, "argentina": 24, "guatemala": 22, "palestine": 16}


def test_every_country_has_a_presidential_office_with_its_own_dates():
    assert set(EVENTS) == set(UNITS)
    for e in EVENTS.values():
        # the legislative offices were removed on request; only Argentina's chambers are back (owner, 2027-01-01)
        assert [o["id"] for o in e["offices"]] == (["PRESIDENT", "DEPUTIES", "SENATE"] if e["key"] == "argentina" else ["PRESIDENT"])
        pres = e["offices"][0]
        assert [r["id"] for r in pres["rounds"]] == ["ROUND1", "RUNOFF"] and pres["rounds"][1]["dateStatus"] == "if required"
        assert (pres["date"] is not None) == (pres["dateStatus"] in {"confirmed", "announced"})       # no invented date for an expected/unconfirmed one
        assert pres["overseas"]
    assert EVENTS["libya"]["offices"][0]["dateStatus"] == "unconfirmed" and EVENTS["guatemala"]["offices"][0]["date"] is None
    assert EVENTS["kenya"]["offices"][0]["date"] == "2027-08-10" and EVENTS["argentina"]["offices"][0]["date"] == "2027-10-24"
    assert EVENTS["palestine"]["offices"][0]["date"] == "2027-09-11"


def test_argentinas_chambers_renew_half_the_deputies_and_eight_provinces_of_senators():
    offices = {o["id"]: o for o in EVENTS["argentina"]["offices"]}
    units = {f["id"] for f in json.loads((DATA / "com_argentina_units.geojson").read_text(encoding="utf-8"))["features"]}
    deputies, senate = offices["DEPUTIES"], offices["SENATE"]
    assert set(deputies["unitSeats"]) == units and sum(deputies["unitSeats"].values()) == deputies["seatsContested"] == 130 and deputies["totalMembership"] == 257
    assert deputies["unitSeats"]["AR-B"] == 35 and deputies["unitSeats"]["AR-C"] == 12 and deputies["unitSeats"]["AR-Q"] == 2
    # Catamarca, Chubut, Córdoba, Corrientes, La Pampa, Mendoza, Santa Fe, Tucumán: terms ending 9 December 2027
    assert senate["unitSeats"] == {f"AR-{c}": 3 for c in "KUXWLMST"} and senate["seatsContested"] == 24
    for office in (deputies, senate):
        assert office["kind"] == "legislative" and office["date"] == "2027-10-24"
        parties = json.loads((DATA / office["parties"]).read_text(encoding="utf-8"))["parties"]
        assert parties and all(p["leader"] or p["name"] for p in parties)
    names = lambda office: {p["name"] for p in json.loads((DATA / office["parties"]).read_text(encoding="utf-8"))["parties"]}
    assert names(senate) < names(deputies) and "For San Juan" not in names(senate)          # a province's own party, with no Senate race there, is not listed


@pytest.mark.parametrize("key,count", UNITS.items())
def test_units(key, count):
    feats = json.loads((DATA / f"com_{key}_units.geojson").read_text(encoding="utf-8"))["features"]
    assert len(feats) == count and len({f["id"] for f in feats}) == count


def test_candidate_files_are_sourced_declared_people():
    for key in ("argentina", "guatemala", "kenya", "libya", "palestine"):
        held = json.loads((DATA / f"com_{key}_president_candidates.json").read_text(encoding="utf-8"))
        assert held["basis"] == "declared" and held["sourceUrl"].startswith("https://")       # people who only expressed interest are not listed
        assert all(c["status"] and c["source"].startswith("https://") and "<ref" not in c["note"] for c in held["candidates"])


def test_legislative_module_extracts_one_chamber_from_a_nested_infobox():
    # kept for when the legislative offices are revisited
    text = """{{Infobox election
| module = {{Infobox legislative election
| election_name = Chamber of Deputies
| party1 = Alpha
| leader1 = [[Ann]]
| current_seats1 = 5
| module = {{Infobox legislative election
| election_name = Senate
| party1 = Beta
| current_seats1 = 9
}}}}
}}"""
    box = legislative_module(text, "Chamber of Deputies")
    parties = parse_infobox_parties(text, box)
    assert [p["article"] for p in parties] == ["Alpha"] and parties[0]["outgoingSeats"] == 5


def test_combined_shell_is_wired_with_office_isolation():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    seg = js[js.index("const COMBINED_EVENTS"): js.index("// 2027 NATIONAL MAP SHELLS")]
    assert "combinedGeneration += 1" in seg and "const stale = () => generation !== combinedGeneration" in seg
    assert "setCombinedOffice" in seg and "legislativePartyRowHtml" in seg and 'combinedIsChamber(ev) ? "none" : "flex"' in seg      # chambers have no rounds
    assert "registerWorldYearCountry(ev.worldYear" in seg and "worldCountryEntryAllowed(ev.iso3)" in seg and "runoff.disabled = true" in seg
    assert "National Results" not in seg and "WINNER" not in seg
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert "combined-office-toggle" in html and '{% extends "base.html" %}' in html
    assert "COMBINED_MANIFEST" in (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")      # once, for every page
