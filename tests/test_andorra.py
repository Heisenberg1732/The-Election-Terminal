"""Andorra's 2027 General Council election: the infobox parser, party metadata, the 7 parishes, and the app wiring."""
import json
from pathlib import Path

from shapely.geometry import shape

from ingestion import portrait_manifest
from ingestion.build_andorra_parties import infobox_params, links

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
PARISHES = json.loads((DATA / "andorra_parishes.geojson").read_text(encoding="utf-8"))
PARTIES = json.loads((DATA / "andorra_parties.json").read_text(encoding="utf-8"))

INFOBOX = ("{{Infobox legislative election|country=Andorra|leader1=[[Xavier Espot Zamora|Xavier Espot]]"
           "|party1=[[Democrats for Andorra|DA]]+[[Committed Citizens|CC]]|leader2=[[Cerni Escalé]]|party2=Concord (political party)"
           "|title={{nowrap|[[Prime Minister of Andorra|Prime Minister]]}}}}\nText")


def test_infobox_parameters_and_links():
    params = infobox_params(INFOBOX)
    assert params["leader1"] == "[[Xavier Espot Zamora|Xavier Espot]]" and params["party2"] == "Concord (political party)"
    assert params["title"].startswith("{{nowrap")                                   # a pipe-free template stays whole
    assert links(params["party1"]) == [("Democrats for Andorra", "DA"), ("Committed Citizens", "CC")]
    assert links(params["leader2"]) == [("Cerni Escalé", "Cerni Escalé")]


def test_seven_parishes_with_two_seats_each():
    feats = PARISHES["features"]
    assert len(feats) == 7 and all(f["properties"]["seats"] == 2 for f in feats)
    assert {f["properties"]["name"] for f in feats} >= {"Canillo", "Sant Julià de Lòria", "Escaldes-Engordany"}
    for f in feats:
        geom = shape(f["geometry"])
        assert geom.is_valid and all(p.exterior.is_ccw is False for p in geom.geoms), f["id"]   # clockwise for d3
    assert 0.03 < sum(shape(f["geometry"]).area for f in feats) < 0.07                 # ~468 km2 = ~0.05 sq. degrees at 42.5N


def test_parties_have_leaders_and_condensed_names():
    by_abbr = {p["abbr"]: p for p in PARTIES["parties"]}
    assert by_abbr["DA+CC"]["leader"] == "Xavier Espot" and "Concord" in by_abbr                # no "(political party)" tail
    assert all(p["leader"] for p in PARTIES["parties"])


def test_a_refresh_never_downloads_over_a_photo_with_an_approved_cutout(tmp_path):
    photos = tmp_path / "images" / "andorra_candidates"
    photos.mkdir(parents=True)
    (photos / "jane_roe.jpg").write_bytes(b"reviewed source")
    prefix = "/static/images/andorra_candidates"
    manifest = {"assets": {f"{prefix}/jane_roe_cut.png": {"status": "approved"}}, "upgrades": {f"{prefix}/jane_roe.jpg": f"{prefix}/jane_roe_cut.png"}}
    assert portrait_manifest.approved_for(photos, "jane_roe", prefix, manifest, tmp_path) == f"{prefix}/jane_roe_cut.png"
    manifest["assets"][f"{prefix}/jane_roe_cut.png"]["status"] = "rolled_back"
    assert portrait_manifest.approved_for(photos, "jane_roe", prefix, manifest, tmp_path) is None


def test_andorra_is_wired_into_the_app():
    js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
    assert 'registerWorldYearCountry(2027, "AND"' in js and "AND: enterAndorraFromWorld" in js
    for f in ("andorra_parishes.geojson", "andorra_parties.json"):
        assert f'"{f}": "{{{{ static_version(\'data/{f}\') }}}}"' in html, f
    assert (ROOT / "app" / "static" / "images" / "flags" / "andorra.svg").exists()
