"""The New South Wales state election of 2027 on the Australia map."""
import json
import re
from pathlib import Path

from shapely.geometry import shape

from app.services import legislature_polling_client as polling
from app.services.nsw_state_election import DATE, KEY, SEATS, polling_events

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")


def load(name: str) -> dict:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def test_the_map_script_has_the_same_date():
    assert re.search(r'const AUSTRALIA_STATE_ELECTION_DATES_2027 = \{\s*NSW: "([\d-]+)",?\s*\}', JS).group(1) == DATE


def test_every_district_is_drawn_validly_and_wound_for_d3():
    features = load("australia_nsw_districts.geojson")["features"]
    assert len(features) == SEATS == len({f["id"] for f in features})
    for feature in features:
        geometry = shape(feature["geometry"])
        assert geometry.is_valid, feature["id"]
        assert all(not part.exterior.is_ccw for part in getattr(geometry, "geoms", [geometry])), feature["id"]


def test_nothing_is_counted_and_nothing_from_the_last_election_is_held():
    results = load("australia_nsw_election_results.json")
    assert len(results["districtList"]) == SEATS
    assert results["districts"] == {} and results["firstPrefs"] == []


def test_the_polling_page_is_reached_by_its_key_only():
    [event] = polling_events()
    assert event["parent"] == "AUS" and event["worldYear"] == 2027 and event["polls"]
    assert polling.PAGES[KEY]
    polls = load(f"leg_{KEY}_polls.json")["polls"]
    parties = {p["abbr"] for p in load(f"leg_{KEY}_parties.json")["parties"]} | {"IND"}      # pollsters also give independents one figure
    assert polls and all(set(p["partyPct"]) <= parties for p in polls)


def test_two_party_preferred_columns_are_not_read_as_party_shares():
    wikitext = "\n".join([
        "== Voting intention ==", '{| class="wikitable"', "! Polling firm", "! Date", "! Sample size",
        "! [[Australian Labor Party (New South Wales Branch)|ALP]]", "! [[Australian Greens|GRN]]",
        "! [[Australian Labor Party (New South Wales Branch)|ALP]] 2PP", "|-",
        "| Firm A", "| 1 Nov 2026", "| 1,000", "| 33", "| 12", "| 52", "|}",
    ])
    [poll] = polling.parse_header_driven(wikitext, KEY)
    assert sorted(poll.party_pct.values()) == [12.0, 33.0]
