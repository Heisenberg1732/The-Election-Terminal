"""Cities that stand on the U.S. map like a state (those that voted in 2026 and those that vote in 2027 or 2028): the built figures, and the places that must treat a city differently from a state."""
import json
import re
from pathlib import Path

from app.services.local_places import LOCAL_PLACE_FIPS, MAYOR_FIPS, PLACE_CODE
from ingestion.load_local_election import with_confirmed_parties

ROOT = Path(__file__).resolve().parent.parent
# A city that voted in 2026 and votes again in 2028 has a file for each.
ALL = [with_confirmed_parties(json.loads(p.read_text(encoding="utf-8"))) for p in sorted((ROOT / "ingestion" / "local_elections").glob("*.json"))]
MAP_APP = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
HELD = {data["fips"]: data for data in ALL if not data.get("upcoming")}          # elections with results
UPCOMING = {data["fips"]: data for data in ALL if data.get("upcoming")}


def test_every_city_the_map_holds_has_its_file():
    assert {data["fips"] for data in ALL} == set(LOCAL_PLACE_FIPS)


def test_areas_add_up_to_the_city_totals():
    for data in ALL:
        fips = data["fips"]
        assert len(data["abbr"]) == 2                           # certification keys read the two letters by position
        areas = [d["fips"] for d in data["districts"]]
        assert len(set(areas)) == len(areas) and all(a.startswith(fips) and len(a) == 5 for a in areas)
        for race in [r for r in data["races"] if not r.get("upcoming")]:
            assert set(race["districts"]) == set(areas)
            unplaced = race.get("unplaced") or {}             # counted for the city but in no area (figures a county hides for privacy): a handful at most
            assert sum(unplaced.values()) <= 0.005 * sum(race["totals"].values()), data["name"]
            for name, votes in race["totals"].items():
                assert sum(d.get(name, 0) for d in race["districts"].values()) + unplaced.get(name, 0) == votes, (data["name"], race["type"], name)


def test_the_general_election_totals():
    totals = {data["name"]: next(r["totals"] for r in data["races"] if r["type"] == "GENERAL") for fips, data in HELD.items() if fips in ("91", "92", "93")}
    assert totals == {"Los Angeles": {"Nithya Raman": 617168, "Karen Bass": 506099}, "St. Petersburg": {"Charlie Crist": 64908, "Kenneth T. Welch": 39801},
                      "Oklahoma City": {"David Holt": 33625, "Matthew Pallares": 5253}}


def test_a_city_still_to_vote_says_how_it_votes():
    for data in UPCOMING.values():
        info = data["upcoming"]
        assert info["rule"] in ("majority", "forty_five", "top_two", "plurality", "ranked", "districts"), data["name"]
        assert isinstance(data["timezone"], str) and (data["timezone"].startswith("America/") or data["timezone"] == "Pacific/Honolulu")
        assert all(r["date"] >= "2027" and r["type"] in ("PRIMARY", "GENERAL") and r["upcoming"] for r in data["races"])
        assert info["runoff"] is None or info["runoff"] > data["races"][-1]["date"]
        assert all(d["population"] > 0 for d in data["districts"]), data["name"]


def test_every_area_has_a_height_on_the_3d_map():
    # population_3d.js uses registration only when every area has it, and otherwise the Census residents the file carries ("local_area")
    for data in HELD.values():
        if not all("registered_voters" in d for d in data["districts"]):
            empty = [d["fips"] for d in data["districts"] if not d["population"]]     # a sliver of a precinct with voters but no Census block centred in it: flat
            for race in data["races"]:
                assert sum(sum(race["districts"][f].values()) for f in empty) < 0.001 * sum(race["totals"].values()), data["name"]
    assert '"local_area"' in (ROOT / "app" / "static" / "js" / "population_3d.js").read_text(encoding="utf-8")


def test_unofficial_figures_are_not_called_certified():
    for fips in ("93", "85", "77"):          # Oklahoma City (election night), Laredo (hand-transcribed reports), Chandler (runner-up from a secondary source)
        assert HELD[fips]["reporting_basis"] != "certified"
        assert "unofficial" in HELD[fips]["providers"]["citywide"], HELD[fips]["name"]


def _palette_table(name):
    palette = (ROOT / "app" / "static" / "js" / "party_palette.js").read_text(encoding="utf-8")
    line = re.search(rf"const {name} = (\{{.*\}});", palette).group(1)
    return json.loads(re.sub(r"([{,] )([a-z]+):", r'\1"\2":', line) if name == "CITY_HUES" else line)


def test_every_candidate_on_a_city_ballot_has_a_colour_of_their_own():
    colours, hues = _palette_table("CITY_CANDIDATES"), _palette_table("CITY_HUES")
    assert set(colours) == set(HELD)                # a ballot still to come changes as people declare: the map gives it the city hues in turn
    for fips, chosen in colours.items():
        ballot = {name for race in HELD[fips]["races"] for name in race["totals"]}
        assert set(chosen) == {name for name in ballot if name.lower() != "write-in"}, fips
        assert set(chosen.values()) <= set(hues) | {"DEM", "REP"}, fips
        assert len(set(chosen.values())) == len(chosen), (fips, "two candidates share a colour")
        parties = HELD[fips].get("parties") or {}
        for name, colour in chosen.items():
            if colour in ("DEM", "REP"):
                assert parties.get(name) == colour, (fips, name, "a party colour belongs to that party only")


def test_teal_and_the_democratic_blue_never_share_a_map():
    colours = _palette_table("CITY_CANDIDATES")
    for fips, chosen in colours.items():
        for race in HELD[fips]["races"]:
            areas = (race.get("districts") or race.get("areas") or {}).values()
            leading = {chosen.get(max(area, key=area.get)) for area in areas if area}
            assert not {"teal", "DEM"} <= leading, (fips, race["type"])


# Henderson, North Las Vegas, Port St. Lucie, Fort Worth, Garland, Huntsville: no free flag found; Orlando's, Glendale's and Scottsdale's need a credit the site has no place for
NO_FREE_FLAG = {"82", "94", "96", "B1", "B2", "C7", "F4", "F7", "F9"}


def test_the_map_script_knows_the_same_cities():
    block = re.search(r"const LOCAL_PLACES = \{(.*?)\};", MAP_APP).group(1)
    assert set(re.findall(rf'"({PLACE_CODE})": \{{', block)) == set(LOCAL_PLACE_FIPS)
    for fips, data in UPCOMING.items():                       # a year's Local Elections map shows the cities that vote that year
        year = min(r["date"] for r in data["races"])[:4]
        assert re.search(rf'"{fips}": \{{[^}}]*years: \[[^\]]*{year}', block), data["name"]
    assert LOCAL_PLACE_FIPS < MAYOR_FIPS and "11" in MAYOR_FIPS
    for data in ALL:
        fips = data["fips"]
        assert f'"{fips}": "{data["abbr"].lower()}"' in MAP_APP
        flag = ROOT / "app" / "static" / "images" / "flags" / "states" / f"{data['abbr'].lower()}.svg"
        assert flag.is_file() != (fips in NO_FREE_FLAG), data["name"]


# Where no party is settled for the outgoing mayor (none named, or the references disagree), no hold or flip is claimed.
NO_HOLDER_PARTY = {"76", "77", "81", "84", "96", "E9", "F1", "F3"}       # Cape Coral, Chandler, Frisco, Irving, Port St. Lucie, Stockton, Riverside, Gilbert


def test_every_added_affiliation_says_where_it_comes_from():
    rows = json.loads((ROOT / "ingestion" / "city_candidate_parties.json").read_text(encoding="utf-8"))["cities"]
    assert set(rows) <= set(LOCAL_PLACE_FIPS)
    for city in rows.values():
        for name, row in city.items():
            assert row["party"] in ("DEM", "REP", "IND", "LIB", "GRN") and row["says"] and row["source"].startswith("https://"), name


def test_a_nonpartisan_citys_rounds_have_no_primary_button_and_a_holder():
    block = re.search(r"const LOCAL_PLACES = \{(.*?)\};", MAP_APP).group(1)
    partisan = {fips for fips, data in UPCOMING.items() if data["upcoming"]["partisan"]}        # these hold party primaries and keep the button, as D.C. does
    assert set(re.findall(rf'"({PLACE_CODE})": \{{[^}}]*nonpartisan: false', block)) == partisan
    assert block.count("nonpartisan: true") == len(LOCAL_PLACE_FIPS) - len(partisan)
    for data in ALL:                  # the loader takes the seat's party from the sitting mayor: a hold or a flip is then stated like any U.S. race
        held = data.get("previous_party") or {data["parties"].get(n) for n in data["incumbents"]} - {None}
        assert bool(held) != (data["fips"] in NO_HOLDER_PARTY), data["name"]
        if held and not data.get("upcoming"):                 # a claim needs the winner's party too
            assert data["races"][-1]["winner"] in data["parties"], data["name"]
    reviewed = json.loads((ROOT / "ingestion" / "previous_office_parties_2026.json").read_text(encoding="utf-8"))["offices"]
    assert [r["previous_party"] for r in reviewed if r["state"] == "DC" and r["office_type"] == "GOVERNOR"] == ["DEM"]


def test_the_press_animation_leaves_map_shapes_alone():
    # scaling a pressed SVG group moved a city's pin out from under the pointer, so clicks on it were lost
    assert "instanceof SVGElement" in (ROOT / "app" / "static" / "js" / "ui_motion.js").read_text(encoding="utf-8")


def test_a_citys_mayor_is_listed_as_a_mayor_not_a_governor():
    from app.api.routes_map import _poll_office_group
    from app.models.election import Office, OfficeType

    assert _poll_office_group(Office(type=OfficeType.GOVERNOR, state_fips="91")) == "Mayor"
    assert _poll_office_group(Office(type=OfficeType.GOVERNOR, state_fips="06")) == "Governor"


def test_city_polls_are_read_only_for_cities_the_map_holds():
    from ingestion.load_wikipedia_polls import CITY_ARTICLES

    assert {fips for fips, _ in CITY_ARTICLES} <= LOCAL_PLACE_FIPS


def test_a_citys_captioned_poll_table_and_unquoted_citation_are_read():
    from ingestion.load_wikipedia_polls import build_ref_map, extract_row_source_url, parse_table_rows, tidy_city_wikitext

    table = '{| class="wikitable"\n|+\n!Poll source\n!Date(s) administered\n!Sample size\n|-\n|Pollster<ref name=Jul>{{cite web|url=https://example.org/p.pdf}}</ref>\n|July 1, 2026\n|300 (LV)\n|}'
    tidy = tidy_city_wikitext(table)
    header, rows = parse_table_rows(tidy)
    assert header == ["Poll source", "Date(s) administered", "Sample size"]
    assert extract_row_source_url(rows[0][0], build_ref_map(tidy)) == "https://example.org/p.pdf"


def test_a_city_page_does_not_reload_the_national_places_table():
    # a city has no map-pin places of its own; reloading the whole table for each visit tied up every database connection
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.api import routes_map
    from app.models.election import Base, Place, State

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([State(fips="91", abbr="XL", name="Los Angeles", timezone_ids="America/Los_Angeles"), State(fips="48", abbr="TX", name="Texas", timezone_ids="America/Chicago"),
                    Place(fips="4805000", state_fips="48", name="Austin", lat=30.3, lon=-97.7, population=961855, is_capital=True)])
        db.commit()
        real, calls = routes_map.load_places, []
        routes_map.load_places = lambda _db: calls.append(1)
        try:
            assert routes_map.state_places("91", limit=10, db=db) == []
        finally:
            routes_map.load_places = real
        assert calls == []
