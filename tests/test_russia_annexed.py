"""Russia's map: the annexed Ukrainian regions are drawn (disputed, dashed), and Kaliningrad sits in its real place."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "app" / "static" / "data"
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
HTML = (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")


def test_annexed_regions_cover_every_disputed_constituency_region():
    fc = json.loads((DATA / "russia_annexed_regions.geojson").read_text(encoding="utf-8"))
    names = {f["properties"]["name"] for f in fc["features"]}
    assert len(fc["features"]) == 6 and all(f["geometry"]["type"] == "MultiPolygon" for f in fc["features"])
    results = json.loads((DATA / "russia_duma_results.json").read_text(encoding="utf-8"))
    # every region the Duma results list as disputed territory has a shape to draw it on
    assert {c["region"] for c in results["disputedTerritoryConstituencies"]} <= names
    assert {f["properties"]["annexed"] for f in fc["features"]} == {2014, 2022}


def test_annexed_regions_are_drawn_dashed_and_marked_disputed():
    assert "renderRussiaAnnexedRegions" in JS and "not recognised internationally" in JS
    assert "stroke-dasharray" in CSS.split(".russia-annexed-path")[1].split("}")[0]
    assert "russia_annexed_regions.geojson" in HTML


def test_kaliningrad_is_not_an_inset_any_more():
    assert "russia-kaliningrad" not in HTML and "placeRussiaKaliningradInset" not in JS and "russia-kaliningrad" not in CSS
    assert "const mainFeatures = geojson.features;" in JS      # every district, Kaliningrad included, in the one fit
