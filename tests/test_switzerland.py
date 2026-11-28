"""Switzerland's 2027 federal election: the 26 cantons with their official seat counts, party metadata, and the app wiring."""
import json
from pathlib import Path

from shapely.geometry import shape

from ingestion.build_switzerland_cantons import norm
from ingestion.build_switzerland_parties import infobox_leaders, parse_parties

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
CANTONS = json.loads((DATA / "switzerland_cantons.geojson").read_text(encoding="utf-8"))
PARTIES = json.loads((DATA / "switzerland_parties.json").read_text(encoding="utf-8"))

TABLE = """==Contesting parties==
{| class="wikitable"
! rowspan="2" colspan="3"| Name
! rowspan="2"| Group
! rowspan="2"| Ideology
! rowspan="2"| Leader(s)
! colspan="3"| 2019 result
|-
! Votes (%)
! NC
! CoS
|-
| style="background:red;"|
| style="text-align:center;"| '''SVP / UDC'''
| [[Swiss People's Party]]
| group
| ideology
| [[Marco Chiesa]]
| style="text-align:center;"| 25.6%
| bar
| bar
|-
| style="background:grey;"|
| style="text-align:center;"| '''PdA / PST'''
| [[Swiss Party of Labour]]
| group
| ideology
| Gavriel Pinson
| style="text-align:center;"| 1,0%
| bar
| bar
|}
== Candidates ==
"""


def test_party_table_keeps_parties_over_the_vote_threshold():
    rows = parse_parties(TABLE)
    assert [(r["title"], r["abbr"], r["pct2019"]) for r in rows] == [("Swiss People's Party", "SVP", 25.6)]   # 1.0% PdA is dropped


def test_leaders_are_the_current_ones_with_continuation_lines():
    infobox = "| president        = [[Susanne Vincenz-Stauffacher]] co-president,\n[[Benjamin Mühlemann]] co-president\n| foundation = 2009\n"
    assert infobox_leaders(infobox) == [("Susanne Vincenz-Stauffacher", "Susanne Vincenz-Stauffacher"), ("Benjamin Mühlemann", "Benjamin Mühlemann")]
    assert infobox_leaders("| leader1_title = President\n| leader1_name = [[Marcel Dettling]]\n| leader2_name = [[Albert Rösti]]") == [("Marcel Dettling", "Marcel Dettling")]


def test_26_cantons_with_the_official_seat_allocation():
    feats = {f["id"]: f["properties"] for f in CANTONS["features"]}
    assert len(feats) == 26 and sum(p["seats"] for p in feats.values()) == 200 and sum(p["councilOfStates"] for p in feats.values()) == 46
    assert (feats["CH-ZH"]["seats"], feats["CH-BE"]["seats"], feats["CH-LU"]["seats"], feats["CH-FR"]["seats"], feats["CH-GR"]["seats"]) == (36, 23, 10, 8, 4)
    assert feats["CH-UR"]["councilOfStates"] == 2 and feats["CH-BS"]["councilOfStates"] == 1       # a full canton and a half-canton
    assert norm("St. Gallen") == norm("St.Gallen")
    for f in CANTONS["features"]:
        geom = shape(f["geometry"])
        assert geom.is_valid and all(p.exterior.is_ccw is False for p in geom.geoms), f["id"]        # clockwise for d3
    assert 4.0 < sum(shape(f["geometry"]).area for f in CANTONS["features"]) < 6.0                  # ~41,300 km2 = ~5 sq. degrees at 46.8N


def test_parties_have_current_leaders_and_co_leader_portraits():
    by_abbr = {p["abbr"]: p for p in PARTIES["parties"]}
    assert by_abbr["SVP"]["leader"] == "Marcel Dettling" and "Centre" in by_abbr and "Greens" in by_abbr
    assert all(p["leader"] for p in PARTIES["parties"])
    assert len(by_abbr["SP"]["coLeaders"]) == 2                                                     # two co-presidents, each with a portrait slot


def test_switzerland_is_wired_into_the_app():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "CHE"' in js and "CHE: enterSwitzerlandFromWorld" in js
    for f in ("switzerland_cantons.geojson", "switzerland_parties.json"):
        assert f'"{f}": "{{{{ static_version(\'data/{f}\') }}}}"' in html, f
    assert (ROOT / "app" / "static" / "images" / "flags" / "switzerland.svg").exists()


def test_every_canton_has_municipalities_that_cover_it():
    muni_dir = DATA / "switzerland_municipalities"
    total = 0
    for f in CANTONS["features"]:
        shard = json.loads((muni_dir / f"{f['id']}.geojson").read_text(encoding="utf-8"))
        assert shard["features"] and all(m["properties"]["canton"] == f["id"] for m in shard["features"]), f["id"]
        canton = shape(f["geometry"])
        covered = sum(shape(m["geometry"]).intersection(canton).area for m in shard["features"]) / canton.area
        assert covered > 0.80, (f["id"], covered)                       # lakes are the only part a canton shape has and its municipalities lack
        total += len(shard["features"])
    assert 1900 < total < 2400                                             # Switzerland has about 2,100 municipalities
