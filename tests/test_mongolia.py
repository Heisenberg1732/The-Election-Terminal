"""Mongolia's next presidential election: the 22 aimags, the people listed as interested, the top cities, and the app wiring."""
import json
from pathlib import Path

from ingestion.build_mongolia_candidates import parse

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
AIMAGS = json.loads((DATA / "mongolia_aimags.geojson").read_text(encoding="utf-8"))
CANDIDATES = json.loads((DATA / "mongolia_candidates.json").read_text(encoding="utf-8"))
CITIES = json.loads((DATA / "mongolia_cities.json").read_text(encoding="utf-8"))

SAMPLE = """=== Democratic Party ===

==== Declared Candidates ====
{| class="wikitable"
! colspan="2" |''Individuals who have expressed an interest in running for party primary ''
|-
! scope="col" style="width:10em; background:{{party color|Democratic Party (Mongolia)}};"|[[Luvsannyamyn Gantömör|<span style="display:none;">E</span> <span style="color:white;"><small>Luvsannyamyn Gantömör</small></span>]]
|-
|}

==== Speculated by the news media ====
* [[Someone Else]]

=== HUN Party ===
No candidate yet.
"""


def test_parse_keeps_only_listed_candidate_tables():
    assert parse(SAMPLE) == [{"title": "Luvsannyamyn Gantömör", "name": "Luvsannyamyn Gantömör", "party": "Democratic Party", "status": "Declared Candidates"}]


def test_22_aimags_with_unique_iso_ids():
    feats = AIMAGS["features"]
    assert len(feats) == 22 and len({f["id"] for f in feats}) == 22
    assert all(f["id"].startswith("MN-") and f["properties"]["name"] for f in feats)
    assert "Ulaanbaatar" in {f["properties"]["name"] for f in feats}


def test_candidates_and_cities_files():
    assert CANDIDATES["candidates"] and all(c["name"] and c["party"] and c["note"] for c in CANDIDATES["candidates"])
    cities = CITIES["cities"]
    assert len(cities) == 10 and cities[0]["name"] == "Ulaanbaatar" and cities[0]["is_capital"]
    assert [c["population"] for c in cities] == sorted((c["population"] for c in cities), reverse=True)


def test_mongolia_is_wired_into_the_app():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "MNG: enterMongoliaFromWorld" in js and 'registerWorldYearCountry(2027, "MNG"' in js and "mongolia_cities.json" in js
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    for f in ("mongolia_aimags.geojson", "mongolia_candidates.json", "mongolia_cities.json"):
        assert f in html
    assert (ROOT / "app" / "static" / "images" / "flags" / "mongolia.svg").exists()
