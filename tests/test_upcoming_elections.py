"""The upcoming elections' shared controls (static/js/upcoming_elections.js) are wired to every map that has no votes yet. Static checks only: no browser."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
SCRIPT = (APP / "static/js/upcoming_elections.js").read_text(encoding="utf-8")
MAP_APP = (APP / "static/js/map_app.js").read_text(encoding="utf-8")
TEMPLATE = (APP / "templates/map.html").read_text(encoding="utf-8")
STYLE = (APP / "static/css/style.css").read_text(encoding="utf-8")


def bespoke_maps() -> dict[str, str]:
    """key -> unit path selector, as listed in UPCOMING_BESPOKE."""
    return dict(re.findall(r'^\s{2}([a-z]+): \{ path: "(path\.[a-z-]+)"', SCRIPT, re.M))


def test_every_bespoke_upcoming_map_is_listed_with_a_real_key_and_path_class():
    maps = bespoke_maps()
    assert set(maps) == {"france", "italy", "poland", "estonia", "slovakia", "andorra", "slovenia", "mongolia", "switzerland"}
    for key, selector in maps.items():
        assert f'activeCountryMap = "{key}"' in MAP_APP, key
        assert f'attr("class", "{selector.removeprefix("path.")}")' in MAP_APP, selector
        assert f"{selector.removeprefix('path.')}.selected" in STYLE or f".{selector.removeprefix('path.')}.selected" in STYLE, f"{selector} has no selected outline"


def test_manifest_shells_have_their_selected_outline():
    for cls in ("presidential-unit-path", "combined-unit-path", "legislative-unit-path"):
        assert f"{cls}.selected" in STYLE
        assert f'attr("class", "{cls}")' in MAP_APP


def test_the_shared_multiselect_calls_into_the_module():
    for hook in ("upcomingActive", "upcomingFeatures", "upcomingMultiselectHtml", "upcomingHighlightSelection", "upcomingNoun"):
        assert f"function {hook}(" in SCRIPT, hook
        assert hook in MAP_APP, f"map_app.js never calls {hook}"
    assert "upcoming_elections.js" in TEMPLATE


def test_two_round_presidential_maps_have_round_buttons_that_start_hidden():
    for key in ("france", "slovenia", "mongolia"):
        assert f'id="{key}-round-toggle"' in TEMPLATE
        assert f"#{key}-round-toggle," in STYLE or f"#{key}-round-toggle {{" in STYLE
        assert f'[data-upcoming="{key}"] #{key}-round-toggle' in STYLE


def test_no_upcoming_election_shows_a_runoff_button():
    assert 'upcoming-election-mode button[data-round="RUNOFF"] { display: none !important; }' in STYLE
    assert "RUNOFF" not in SCRIPT


def test_presidential_maps_are_shaded_by_candidate_not_party():
    candidate_maps = re.search(r"const CANDIDATE_ONLY_COUNTRY_MAPS = new Set\(\[([^\]]*)\]", MAP_APP).group(1)
    for key in ("france", "slovenia", "mongolia"):
        assert f'"{key}"' in candidate_maps
    label = MAP_APP[MAP_APP.index("function colorModeStrengthLabel"):MAP_APP.index("function syncColorModeLabels")]
    assert "combinedEventFor" in label and "presidentialEventFor" in label


def test_every_upcoming_election_page_is_named_after_its_own_country():
    demonyms = {"Slovak": "Slovakia", "Polish": "Poland", "Italian": "Italy", "Estonian": "Estonia", "Slovenian": "Slovenia", "Mongolian": "Mongolia", "Andorran": "Andorra",
                "Swiss": "Switzerland", "French": "France", "Salvadoran": "El Salvador"}
    found = re.findall(r'document\.title = "(?:2027 )?([A-Za-z]+)[A-Za-z ]*? — ([A-Za-z ]+)";', MAP_APP)
    assert len(found) >= 9
    for demonym, country in found:
        if demonym in demonyms:
            assert demonyms[demonym] == country, f"{demonym} election titled for {country}"


def test_manifest_geography_names_what_a_unit_is():
    for name in ("presidential", "legislative", "combined"):
        for event in json.loads((APP / f"static/data/{name}_manifest.json").read_text(encoding="utf-8"))["events"]:
            assert event["geography"].get("kind"), event["key"]
