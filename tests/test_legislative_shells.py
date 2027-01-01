"""The upcoming national legislative elections of the 2027 plan (and South Korea's 2028 National Assembly election): the source-backed manifest, geometry/party files, polling parsers and app wiring."""
import json
from pathlib import Path

import pytest

from app.services import legislature_polling_client as polling
from ingestion.build_legislature_parties import abbreviation_of, parse_infobox_parties, parse_leader, parse_party

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
MANIFEST = json.loads((DATA / "legislative_manifest.json").read_text(encoding="utf-8"))
EVENTS = {e["key"]: e for e in MANIFEST["events"] if not e.get("parent")}        # the Canadian provincial elections (parent "CAN") are tested in test_canada_2027.py
UNIT_COUNTS = {"mexico": 32, "uae": 7, "greece": 13, "montenegro": 25, "fiji": 5, "png": 22, "lesotho": 10, "finland": 13, "south_korea": 17}


def test_manifest_has_the_eight_events_with_honest_date_status():
    assert set(EVENTS) == set(UNIT_COUNTS)
    for e in EVENTS.values():
        assert e["dateStatus"] in {"confirmed", "deadline", "window", "expected"}
        assert (e["date"] is not None) == (e["dateStatus"] == "confirmed")        # a date is never invented to enable a country
        assert e["tiers"] and e["sources"] and e["geography"]["note"]
    assert EVENTS["mexico"]["date"] == "2027-06-06" and EVENTS["finland"]["date"] == "2027-04-18"
    assert EVENTS["fiji"]["yearStatus"] == "unverified"
    kr = EVENTS["south_korea"]
    assert kr["year"] == kr["worldYear"] == 2028 and kr["date"] is None and kr["dateStatus"] == "deadline"      # the law gives a deadline, never a day we invented
    assert [t["seats"] for t in kr["tiers"]] == [254, 46] and kr["polls"] is True


def test_tier_seats_reconcile_where_known():
    for key, e in EVENTS.items():
        known = [t["seats"] for t in e["tiers"] if t["seats"] is not None]
        if known and len(known) == len(e["tiers"]) and key != "uae":
            assert sum(known) == e["totalMembership"], key
    uae = EVENTS["uae"]
    assert sum(t["seats"] for t in uae["tiers"]) == uae["totalMembership"] == 40 and uae["seatsContested"] == 20
    assert sum(uae["unitSeats"].values()) == 20                                    # elected seats by emirate
    assert sum(EVENTS["mexico"]["unitSeats"].values()) == 300 and sum(EVENTS["lesotho"]["unitSeats"].values()) == 80
    assert sum(EVENTS["south_korea"]["unitSeats"].values()) == 254                   # the 2024 districting; the 46 list seats are national


@pytest.mark.parametrize("key,count", UNIT_COUNTS.items())
def test_unit_geometry_files(key, count):
    feats = json.loads((DATA / f"leg_{key}_units.geojson").read_text(encoding="utf-8"))["features"]
    assert len(feats) == count and len({f["id"] for f in feats}) == count
    assert all(f["properties"]["name"] for f in feats)


def test_finland_districts_carry_the_200_seats_and_aland():
    feats = json.loads((DATA / "leg_finland_units.geojson").read_text(encoding="utf-8"))["features"]
    assert sum(f["properties"]["seats"] for f in feats) == 200
    assert next(f for f in feats if f["properties"]["name"] == "Åland")["properties"]["seats"] == 1


@pytest.mark.parametrize("key", [k for k in UNIT_COUNTS if k != "uae"])
def test_party_files_hold_outgoing_parliament_only(key):
    d = json.loads((DATA / f"leg_{key}_parties.json").read_text(encoding="utf-8"))
    assert d["parties"] and all(p["name"] and p["color"] for p in d["parties"])
    assert all(p["outgoingSeats"] is None or p["outgoingSeats"] >= 0 for p in d["parties"])


def test_infobox_party_parsing():
    text = """{{Infobox legislative election
| party1 = [[Europe Now!|PES]]—[[Democratic Montenegro|DCG]]
| leader1 = [[Milojko Spajić]]
| current_seats1 = 26
| party2 = Isamaa
| leader2 = {{ill|Mehmet Zenka|sq}}
| seats_before2 = [[Hjallis Harkimo|1]]
| party3 = Independents
| leader3 = –
| current_seats3 = 9
}}"""
    one, two, three = parse_infobox_parties(text)
    assert one["label"] == "PES—DCG" and one["article"] == "Europe Now!" and one["leaderName"] == "Milojko Spajić" and one["outgoingSeats"] == 26
    assert two["leaderTitle"] is None and two["leaderName"] == "Mehmet Zenka" and two["outgoingSeats"] == 1
    assert three["leaderName"] is None and three["outgoingSeats"] == 9           # a dash is no leader; independents are kept
    assert parse_party("[[Albanian Forum|FSH]]")["abbr"] == "FSH" and parse_leader("''Vacant''") == (None, None)
    assert abbreviation_of("| abbreviation = {{langx|fi|Kok}}<br />{{langx|sv|Saml}}\n}}") == "Kok"


FINLAND_SAMPLE = """==== 2026 ====
{| class="wikitable"
! rowspan="2" | Dates conducted
! rowspan="2" | Polling firm
! rowspan="2" | Sample size
! [[National Coalition Party|KOK]]
! [[Finns Party|PS]]
! rowspan="2" | Others
|-
! data-sort-type="number" style="background:#006288;" |
! data-sort-type="number" style="background:#FFDE55;" |
|-
| data-sort-value="2026-10-05 " |7 Sep–5 Oct 2026
| Taloustutkimus
| 2,807
| 16.3
| 16.5
| 1.9
|}
==== 2025 ===="""


def test_polling_parser_reads_finland_and_mexico_date_forms():
    polls = polling.parse_polls(FINLAND_SAMPLE)
    assert len(polls) == 1 and polls[0].field_date.isoformat() == "2026-10-05" and polls[0].sample_size == 2807
    assert polls[0].party_pct == {"National Coalition Party": 16.3, "Finns Party": 16.5}
    assert polling.parse_date("{{Opdrts|27|29|Sep|2026}}").isoformat() == "2026-09-29"


def test_polling_files_use_the_party_abbreviations_of_the_sidebar():
    for key in ("finland", "mexico"):
        parties = json.loads((DATA / f"leg_{key}_parties.json").read_text(encoding="utf-8"))["parties"]
        polls = json.loads((DATA / f"leg_{key}_polls.json").read_text(encoding="utf-8"))
        assert polls["polls"] and {a["party"] for a in polls["averaged"]} <= {p["abbr"] or p["name"] for p in parties}
        assert EVENTS[key]["polls"] is True


def test_legislative_shell_is_wired_without_presidential_or_results_wording():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    seg = js[js.index("const LEGISLATIVE_EVENTS"): js.index("// Upcoming presidential elections from the 2027 presidential plan")]
    assert "registerWorldYearCountry(ev.worldYear" in seg and "enterLegislativeShell" in seg
    assert "National Results" not in seg and "PRESIDENT" not in seg and "WINNER" not in seg
    assert "<h3>Nationwide Results</h3>" in seg and "worldCountryEntryAllowed(ev.iso3)" in seg
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert "legislative-candidate-list" in html and '{% extends "base.html" %}' in html
    assert "LEGISLATIVE_MANIFEST" in (ROOT / "app" / "templates" / "base.html").read_text(encoding="utf-8")      # once, for every page
