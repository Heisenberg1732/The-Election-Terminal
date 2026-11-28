"""Bulgaria: presidential candidate / poll parsers, CIK section parsing, and the invariants of the built data files."""
import json
from pathlib import Path

from shapely.geometry import shape

from app.services import bulgaria_client as client
from tests.fixtures.bulgaria_presidential import WIKITEXT

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
RESULTS = json.loads((DATA / "bulgaria_results.json").read_text(encoding="utf-8"))
UNITS = json.loads((DATA / "bulgaria_units.geojson").read_text(encoding="utf-8"))
MMCS = json.loads((DATA / "bulgaria_mmcs.geojson").read_text(encoding="utf-8"))


def test_candidates_parse_27_pairs_with_running_mates():
    cands = {c.number: c for c in client.parse_candidates(WIKITEXT)}
    assert len(cands) == 27
    assert cands[25].name == "Iliana Iotova" and cands[25].running_mate == "Kiril Valchev" and cands[25].title == "Iliana Iotova"
    assert cands[4].name == "Andrey Gyurov" and cands[4].running_mate == "Georgi Kandev"
    assert cands[9].name == "Ivaylo Simeonov" and cands[9].title is None            # no article: no photo


def test_polls_parse_head_to_head_rows_only():
    polls = client.parse_polls(WIKITEXT)
    assert len(polls) == 6 and all(p.field_end and p.source_url for p in polls)
    gallup = next(p for p in polls if p.pollster == "Gallup")
    assert gallup.field_end == "2026-10-06" and gallup.pct["Iliana Iotova"] == 47.8 and gallup.pct["Andrey Gyurov"] == 26.4
    assert not any("Generic" in p.pollster for p in polls)                           # generic-candidate survey and past results skipped


def test_field_end_dates():
    assert client.parse_field_end("26 Sept – 6 Oct 2026") == "2026-10-06"
    assert client.parse_field_end("26 – 29 Sept 2026") == "2026-09-29"


def test_section_and_vote_parsing():
    secs = client.parse_sections([["234602001", "23", "23. СОФИЯ 23 МИР", "68134", "гр.София", "x", "23.3", "42.69", "0", "0", "1"],
                                  ["010100001", "1", "01. БЛАГОЕВГРАД", "02676", "гр.Банско", "x", "23.4", "41.8", "0", "0", "1"]])
    assert secs[0].unit == "234602" and secs[1].unit == "0101"                       # Sofia is split by district, elsewhere by municipality
    votes = client.parse_votes([["26", "010100001", "1", "1", "2", "0", "2", "2", "2", "1", "1"]])
    assert votes["010100001"] == {1: 2, 2: 2}


def test_results_add_up():
    parties = RESULTS["parties"]
    assert sum(p["seats"] for p in parties) == 240 and len(RESULTS["constituencies"]) == 31
    assert sum(c["seats"] for c in RESULTS["constituencies"].values()) == 240
    assert parties[0]["abbr"] == "PB" and parties[0]["leader"] == "Rumen Radev" and parties[0]["seats"] == 131
    for p in parties:
        in_mmc = sum(q["votes"] for c in RESULTS["constituencies"].values() for q in c["parties"] if q["number"] == p["number"])
        abroad = next(q["votes"] for q in RESULTS["abroad"]["parties"] if q["number"] == p["number"])
        assert in_mmc + abroad == p["votes"]
    for mmc, c in RESULTS["constituencies"].items():
        units = [u for k, u in RESULTS["units"].items() if k[:2] == mmc]
        assert sum(u["valid"] for u in units) == c["valid"]


def test_every_unit_has_results_and_shape_in_its_constituency():
    shapes = {f["id"]: f["properties"] for f in UNITS["features"]}
    assert set(shapes) == set(RESULTS["units"]) and len(shapes) == 288
    assert all(shapes[k]["mmc"] == k[:2] for k in shapes)
    assert {f["id"] for f in MMCS["features"]} == set(RESULTS["constituencies"])


def test_geometry_valid_and_clockwise_for_d3():
    for collection in (UNITS, MMCS):
        for f in collection["features"]:
            geom = shape(f["geometry"])
            assert geom.is_valid and not geom.is_empty
            assert all(poly.exterior.is_ccw is False for poly in geom.geoms), f["id"]
    assert 11.5 < sum(shape(f["geometry"]).area for f in MMCS["features"]) < 13.0     # ~111,000 km2 = ~12.2 sq. degrees at 43N


def test_presidential_data_and_wiring():
    cands = json.loads((DATA / "bulgaria_candidates.json").read_text(encoding="utf-8"))
    assert len(cands["candidates"]) == 27 and cands["election"]["date"] == "2026-10-25"
    polls = json.loads((DATA / "bulgaria_polls.json").read_text(encoding="utf-8"))["president"]
    assert polls["averaged"][0]["party"] == "Iliana Iotova" and polls["polls"]
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert "BGR: enterBulgariaFromWorld" in js and 'd.id === "BGR") enterBulgariaFromWorld()' in js
    for f in ("bulgaria_mmcs.geojson", "bulgaria_units.geojson", "bulgaria_country.geojson", "bulgaria_results.json",
              "bulgaria_candidates.json", "bulgaria_polls.json"):
        assert f'"{f}": "{{{{ static_version(\'data/{f}\') }}}}"' in html, f
