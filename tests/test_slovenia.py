import json
from pathlib import Path

from ingestion.build_slovenia_candidates import parse_declared

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"
MUNICIPALITIES = json.loads((DATA / "slovenia_municipalities.geojson").read_text(encoding="utf-8"))
CANDIDATES = json.loads((DATA / "slovenia_candidates.json").read_text(encoding="utf-8"))
CITIES = json.loads((DATA / "elsalvador_cities.json").read_text(encoding="utf-8"))


def test_slovenia_has_212_unique_municipalities():
    feats = MUNICIPALITIES["features"]
    assert len(feats) == 212
    assert len({f["id"] for f in feats}) == 212
    assert all(f["id"].startswith("SI-") and f["properties"]["name"] for f in feats)


def test_parse_declared_reads_the_candidates_table():
    wikitext = """=== Declared ===
{| class="wikitable"
! Candidate !! Photo !! Experience !! Announced
|-
| [[Alen Koman]] || || Catholic commentator || June 25, 2026
|}
====Other===="""
    rows = parse_declared(wikitext)
    assert rows == [{"name": "Alen Koman", "title": "Alen Koman", "experience": "Catholic commentator", "announced": "June 25, 2026"}]


def test_slovenia_candidates_file_has_named_candidates():
    assert CANDIDATES["candidates"] and all(c["name"] for c in CANDIDATES["candidates"])


def test_elsalvador_top_cities_are_ten_and_presidential_only():
    cities = CITIES["cities"]
    assert len(cities) == 10
    assert sum(c["is_capital"] for c in cities) == 1
    assert all(c["lat"] and c["lon"] and c["population"] for c in cities)
    assert [c["population"] for c in cities] == sorted((c["population"] for c in cities), reverse=True)
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert 'elsalvadorOffice === "PRESIDENT"' in js and "elsalvador_cities.json" in js


def test_slovenia_is_wired_into_the_app():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "SVN: enterSloveniaFromWorld" in js and 'registerWorldYearCountry(2027, "SVN"' in js
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    for f in ("slovenia_municipalities.geojson", "slovenia_candidates.json"):
        assert f in html
    assert (ROOT / "app" / "static" / "images" / "flags" / "slovenia.svg").exists()


def test_slovenia_top_cities_pinned_like_france():
    cities = json.loads((DATA / "slovenia_cities.json").read_text(encoding="utf-8"))["cities"]
    assert len(cities) == 10 and cities[0]["name"] == "Ljubljana" and cities[0]["is_capital"]
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "slovenia_cities.json" in js
