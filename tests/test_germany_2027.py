"""The five German state elections of 2027, on the same map as 2026."""
import json
import re
from pathlib import Path

from shapely.geometry import shape

from app.services import legislature_polling_client as polling
from app.services.german_state_elections import STATES, key_of, polling_events

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
AREAS = {"schleswig_holstein": 35, "saarland": 3, "nordrhein_westfalen": 128, "bremen": 2, "niedersachsen": 90}


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_the_map_script_has_the_same_dates():
    block = re.search(r"const GERMANY_STATE_ELECTION_DATES_2027 = \{(.*?)\};", JS, re.S).group(1)
    assert dict(re.findall(r'(\w+): "([\d-]+)"', block)) == {s["state_id"]: s["date"] for s in STATES}


def test_every_state_has_its_map_flag_and_background_note():
    notes = load("election_backgrounds.json")
    notes = notes.get("entries", notes)
    page = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    script = (ROOT / "app" / "static" / "js" / "election_background.js").read_text(encoding="utf-8")
    for state in STATES:
        slug = state["slug"]
        document = load(f"germany_{slug}_constituencies.geojson")
        assert len(document["features"]) == AREAS[slug]
        assert (ROOT / "app" / "static" / "images" / "flags" / "german_states" / f"{slug}.svg").exists()
        assert f"germany_{slug}_constituencies.geojson" in page and f"german_states/{slug}.svg" in page
        key = re.search(rf'{state["state_id"]}: "(DEU-\w+-2027)"', script).group(1)
        assert key in notes
    assert "DEU-2027" in notes


def test_nothing_is_counted_and_no_outgoing_seats_are_shown():
    for state in STATES:
        document = load(f"germany_{state['slug']}_constituencies.geojson")
        for party in document["properties"]["statewide_results"]["parties"]:
            assert party["party_abbrev"] and party["color"]
            assert all(party[k] is None for k in ("seats", "seats_before", "seat_change", "votes", "pct"))
            assert not party["photo"] or (ROOT / "app" / party["photo"].lstrip("/").split("?")[0]).exists()
        for feature in document["features"]:
            assert feature["properties"]["candidates"] == [] and feature["properties"]["party_list"] == []


def test_shapes_are_valid_and_wound_for_d3():
    for state in STATES:
        for feature in load(f"germany_{state['slug']}_constituencies.geojson")["features"]:
            geometry = shape(feature["geometry"])
            assert geometry.is_valid, (state["slug"], feature["properties"]["name"])
            parts = getattr(geometry, "geoms", [geometry])
            assert all(not part.exterior.is_ccw for part in parts)


def test_each_state_has_a_polling_page_reached_by_its_key_only():
    for event in polling_events():
        assert event["parent"] == "DEU" and event["polls"] and event["worldYear"] == 2027
        assert polling.PAGES[event["key"]]
        data = load(f"leg_{event['key']}_polls.json")
        parties = {p["abbr"] for p in load(f"leg_{event['key']}_parties.json")["parties"]}
        assert data["polls"] and all(set(p["partyPct"]) <= parties for p in data["polls"])
    assert {e["key"] for e in polling_events()} == {key_of(s) for s in STATES}


def test_minister_president_questions_are_not_read_as_party_polls():
    wikitext = "\n".join([
        "== Opinion polls ==", '{| class="wikitable"', "! Polling firm !! Fieldwork date !! Sample size",
        "! [[Social Democratic Party of Germany|SPD]] !! [[Christian Democratic Union of Germany|CDU]]", "|-",
        "| Firm A || 1 Nov 2026 || 1,000 || 33 || 20", "|}", "=== Minister-President polling ===", '{| class="wikitable"',
        "! Polling firm !! Fieldwork date !! Sample size", "! [[Anke Rehlinger|Rehlinger]] !! [[Stephan Toscani|Toscani]]", "|-",
        "| Firm B || 2 Nov 2026 || 1,000 || 60 || 20", "|}",
    ])
    polls = polling.parse_header_driven(wikitext.replace(" !! ", "\n! ").replace(" || ", "\n| "), "germany_saarland")
    assert [p.pollster for p in polls] == ["Firm A"]
