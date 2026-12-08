"""2027 Canadian provincial / territorial general elections (Manitoba, Alberta, Prince Edward Island, Northwest Territories), opened from the 2027 Canada map."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
EVENTS = {e["key"]: e for e in json.loads((DATA / "legislative_manifest.json").read_text(encoding="utf-8"))["events"] if e.get("parent") == "CAN"}
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
SEATS = {"canada_manitoba": 57, "canada_alberta": 87, "canada_pei": 27, "canada_nwt": 19}   # ridings drawn (NWT: the 19 current districts; 22 elect in 2027)


def test_four_events_with_sourced_dates():
    assert set(EVENTS) == set(SEATS)
    assert {k: e["date"] for k, e in EVENTS.items()} == {"canada_manitoba": "2027-10-05", "canada_alberta": "2027-10-18", "canada_pei": "2027-10-04", "canada_nwt": "2027-10-05"}
    for e in EVENTS.values():
        assert e["provinceId"] and e["sources"] and e["geography"]["note"] and e["flag"].startswith("canada_provinces/")
        assert (ROOT / "app" / "static" / "images" / "flags" / e["flag"]).exists()
    assert EVENTS["canada_nwt"]["seatsContested"] == 22 and "19 current districts" in EVENTS["canada_nwt"]["geography"]["note"]   # the boundary shortcut is disclosed


@pytest.mark.parametrize("key,count", SEATS.items())
def test_riding_files(key, count):
    feats = json.loads((DATA / f"leg_{key}_units.geojson").read_text(encoding="utf-8"))["features"]
    assert len(feats) == count and len({f["id"] for f in feats}) == count
    assert all(f["properties"]["name"] and f["geometry"]["type"] in ("Polygon", "MultiPolygon") for f in feats)


@pytest.mark.parametrize("key,total", [("canada_manitoba", 57), ("canada_alberta", 87), ("canada_pei", 26)])
def test_party_seats_add_up_to_the_sitting_assembly(key, total):
    data = json.loads((DATA / f"leg_{key}_parties.json").read_text(encoding="utf-8"))
    assert sum(p["outgoingSeats"] for p in data["parties"]) + data["vacant"] == (27 if key == "canada_pei" else total)
    vacant_leadership = {"Progressive Tory Party of Alberta", "Wildrose Independence Party of Alberta", "Republican Party of Alberta"}   # no leader at 2026-12-07
    assert all(p["leader"] or p["name"] in vacant_leadership | {"Independent"} for p in data["parties"])
    feats = json.loads((DATA / f"leg_{key}_units.geojson").read_text(encoding="utf-8"))["features"]
    assert sum(1 for f in feats if not f["properties"]["incumbent"]) == data["vacant"]


def test_front_end_wiring():
    assert "function canada2027EventFor" in JS and "enterLegislativeShell(ev.key)" in JS
    assert 'LEGISLATIVE_EVENTS.filter((ev) => !ev.parent).forEach' in JS            # a province is never registered on the world map
    assert "provinceEvent.parent" in JS and "canada-2027-mode" in JS
