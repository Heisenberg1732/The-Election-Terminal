"""State maps draw the big lakes the county boundaries run across (Lake Pontchartrain on Louisiana's maps, Lake Okeechobee on Florida's), and a state's hover box says "Results: ... / Click for more"."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "app" / "static" / "js"


def lakes():
    data = json.loads((ROOT / "app" / "static" / "data" / "state_lakes.geojson").read_text(encoding="utf-8"))
    return {f["properties"]["name"]: f for f in data["features"]}


def box(feature):
    points = []

    def walk(value):
        if isinstance(value[0], (int, float)):
            points.append(value)
        else:
            for item in value:
                walk(item)

    walk(feature["geometry"]["coordinates"])
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def test_the_lakes_are_where_they_really_are_and_the_right_size():
    found = lakes()
    pontchartrain, okeechobee = found["Lake Pontchartrain"], found["Lake Okeechobee"]
    assert pontchartrain["properties"]["state_fips"] == "22" and okeechobee["properties"]["state_fips"] == "12"
    west, south, east, north = box(pontchartrain)
    assert -90.5 < west < -90.3 and -89.9 < east < -89.7 and 30.0 < south < 30.1 and 30.3 < north < 30.45
    west, south, east, north = box(okeechobee)
    assert -81.2 < west < -81.0 and -80.7 < east < -80.5 and 26.6 < south < 26.8 and 27.1 < north < 27.3
    assert 1500 < pontchartrain["properties"]["area_km2"] < 1800          # the lake is about 1,630 square kilometres
    assert 1400 < okeechobee["properties"]["area_km2"] < 1900
    salt = found["Great Salt Lake"]
    west, south, east, north = box(salt)
    assert salt["properties"]["state_fips"] == "49" and -113.2 < west < -112.8 and 41.5 < north < 41.8 and 2500 < salt["properties"]["area_km2"] < 4500


def test_the_lake_file_is_small_enough_to_load_with_the_map():
    assert (ROOT / "app" / "static" / "data" / "state_lakes.geojson").stat().st_size < 120_000


def test_every_state_level_renderer_draws_the_lakes_and_the_page_loads_the_script():
    source = (JS / "map_app.js").read_text(encoding="utf-8")
    for renderer in ("renderCounties", "renderDistricts", "renderDistrictCounties", "renderStateHouseDistricts", "renderEarlyVoteCounties", "renderVoterRegistrationCounties", "renderDemographicCounties"):
        body = source.split(f"function {renderer}(", 1)[1].split("\nfunction ", 1)[0]
        assert "drawStateLakes(projection" in body, renderer
    assert "drawStateLakes(projection" in (JS / "state_legislative.js").read_text(encoding="utf-8")
    assert '"state-lakes-layer"' in source.split("COUNTRY_LAYER_EXEMPT = new Set(", 1)[1].split(")", 1)[0]       # or the country-layer guard would hide it
    assert "state_lakes.js" in (ROOT / "app" / "templates" / "map.html").read_text(encoding="utf-8")


def test_lake_paths_carry_no_geometry_so_the_3d_map_does_not_raise_them():
    script = (JS / "state_lakes.js").read_text(encoding="utf-8")
    assert "shape: path(feature) }" in script
    assert "pointer-events" in (JS / "map_app.js").read_text(encoding="utf-8").split('"state-lakes-layer"', 1)[1][:200]


def test_a_lake_is_the_colour_of_the_dark_maps_own_water():
    from app.services import dark_theme
    css = dark_theme.stylesheet(dark_theme.version())
    water = re.search(r"\.map \{ background-color: (#[0-9a-f]{6})", css).group(1)
    assert re.findall(r"\.country-path-lake \{ fill: (#[0-9a-f]{6})", css)[-1] == water


def test_state_hover_box_says_results_then_click_for_more():
    source = (JS / "map_app.js").read_text(encoding="utf-8")
    national = source.split("function nationalTooltipHtml(", 1)[1].split("\n}\n", 1)[0]
    assert "race — results available" not in national and 'class="tooltip-more">Click for more' in national
    district = source.split("function districtTooltipHtml(", 1)[1].split("\n}\n", 1)[0]
    assert "Click to see counties" not in district and 'class="tooltip-more">Click for more' in district
