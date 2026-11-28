"""Latvia's 15th Saeima election: the party/leader parser, party matching, elected-candidate selection, and the invariants of the
built data files (results add up, every municipality has a shape, shapes are valid and wound for d3)."""
import json
from pathlib import Path

import pytest
from shapely.geometry import shape

from app.services import latvia_client as client
from tests.fixtures.latvia_overview import LATVIA_OVERVIEW_WIKITEXT

DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data"
RESULTS = json.loads((DATA / "latvia_results.json").read_text(encoding="utf-8"))
MUNIS = json.loads((DATA / "latvia_municipalities.geojson").read_text(encoding="utf-8"))
CONSTITUENCIES = json.loads((DATA / "latvia_constituencies.geojson").read_text(encoding="utf-8"))


def test_overview_parses_every_list_with_abbreviation_and_leader():
    parties = {p.abbr: p for p in client.parse_overview(LATVIA_OVERVIEW_WIKITEXT)}
    assert len(parties) == 14
    assert parties["AS"].name == "United List" and parties["AS"].person == "Andris Kulbergs"       # PM candidate, not co-chair
    assert parties["SC"].person == "Jānis Urbanovičs"                                               # no PM candidate: the leader
    assert parties["SV–AJ"].name == "Sovereign Power–Alliance of Young Latvians"                    # {{ill|...}} title
    assert parties["SV–AJ"].person == "Jūlija Stepaņenko" and parties["SV–AJ"].person_title == "Julija Stepanenko"
    assert parties["ST!"].person == "Svetlana Čulkova" and parties["ST!"].person_title is None       # no article: no photo
    assert parties["JV"].seats_2022 == 26 and parties["ASL"].seats_2022 is None                      # new party: no 2022 seats


def test_match_parties_on_latvian_name_and_rejects_ambiguity():
    wiki = client.parse_overview(LATVIA_OVERVIEW_WIKITEXT)
    cvk = [{"listNumber": 7, "name": "APVIENOTAIS SARAKSTS - Latvijas Zaļā partija, Latvijas Reģionu Apvienība"},
           {"listNumber": 1, "name": "SUVERĒNĀ VARA / APVIENĪBA JAUNLATVIEŠI"},
           {"listNumber": 13, "name": "Politiskā partija \"Stabilitātei!\""}]
    assert {k: v.abbr for k, v in client.match_parties(cvk, wiki).items()} == {7: "AS", 1: "SV–AJ", 13: "ST!"}
    with pytest.raises(ValueError):
        client.match_parties([{"listNumber": 99, "name": "Some Unknown List"}], wiki)


def test_elected_candidates_are_the_top_vote_getters_of_each_winning_list():
    kandidati = {"saraksti": [
        {"listNumber": 8, "kandidati": [{"name": "B", "votes": 20}, {"name": "A", "votes": 30}, {"name": "C", "votes": 10}]},
        {"listNumber": 4, "kandidati": [{"name": "Z", "votes": 99}]},
    ]}
    elected = client.elected_candidates(kandidati, {8: 2, 4: 0})
    assert [c["name"] for c in elected[8]] == ["A", "B"] and 4 not in elected


def test_results_add_up():
    assert sum(p["seats"] for p in RESULTS["parties"]) == 100 and RESULTS["election"]["status"] == "final"
    assert RESULTS["precincts"]["counted"] == RESULTS["precincts"]["total"]
    assert [c["seats"] for c in RESULTS["constituencies"].values()] == [38, 26, 12, 11, 13]
    for p in RESULTS["parties"]:
        assert sum(q["votes"] for c in RESULTS["constituencies"].values() for q in c["parties"] if q["listNumber"] == p["listNumber"]) == p["votes"]
    members = [m for c in RESULTS["constituencies"].values() for q in c["parties"] for m in q["elected"]]
    assert len(members) == 100 and len({m["name"] for m in members}) == 100                          # nobody is elected twice


def test_every_municipality_has_results_and_a_shape_in_its_constituency():
    shapes = {f["id"]: f["properties"] for f in MUNIS["features"]}
    assert set(shapes) == set(RESULTS["municipalities"]) and len(shapes) == 42
    for code, m in RESULTS["municipalities"].items():
        assert shapes[code]["constituency_id"] == m["constituency"] and shapes[code]["name"] == m["name"]
    assert {f["id"] for f in CONSTITUENCIES["features"]} == set(RESULTS["constituencies"])


def test_leaders_are_labelled_with_their_party_abbreviation_source():
    leaders = {p["abbr"]: p["leader"] for p in RESULTS["parties"]}
    assert leaders["AS"] == "Andris Kulbergs" and leaders["LPV"] == "Ainārs Šlesers"
    assert all(p["leader"] for p in RESULTS["parties"])        # every list has a named leader or PM candidate


def test_geometry_is_valid_and_clockwise_for_d3():
    for collection in (MUNIS, CONSTITUENCIES):
        for f in collection["features"]:
            geom = shape(f["geometry"])
            assert geom.is_valid and not geom.is_empty
            for poly in geom.geoms:
                ring = poly.exterior
                assert ring.is_ccw is False, f["id"]       # d3 wants clockwise exterior rings (planar x/y order)
    land = sum(shape(f["geometry"]).area for f in CONSTITUENCIES["features"])
    assert 9.0 < land < 10.0                                 # Latvia is ~64,600 km2, about 9.6 square degrees at 57N


def test_latvia_is_wired_into_the_app():
    """The world map opens it (2026 context), its data files are cache-busted, and it has a ticker clock, topbar label, flag and key."""
    root = Path(__file__).resolve().parents[1]
    js = (root / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    html = (root / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    base = (root / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    assert 'd.id === "LVA") enterLatviaFromWorld()' in js or 'd.id === "LVA") enterLatviaFromWorld();' in js
    assert "LVA: enterLatviaFromWorld" in js                                     # ?country=LVA deep link
    for f in ("latvia_constituencies.geojson", "latvia_municipalities.geojson", "latvia_country.geojson", "latvia_results.json"):
        assert f'"{f}": "{{{{ static_version(\'data/{f}\') }}}}"' in html, f
    assert 'id="latvia-topbar-label"' in base and (root / "app" / "static" / "images" / "flags" / "latvia.svg").exists()
    assert 'latvia: [["Latvia", "Europe/Riga"]]' in (root / "app" / "static" / "js" / "ticker.js").read_text(encoding="utf-8")
    assert "latvia: () =>" in (root / "app" / "static" / "js" / "country_key.js").read_text(encoding="utf-8")
