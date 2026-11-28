"""2027 national map shells (Canada, United States, UK, Germany, Australia): geography only, reachable from the world map and the Year menu."""
from pathlib import Path



ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
WORLD_YEAR = (ROOT / "app" / "static" / "js" / "world_year.js").read_text(encoding="utf-8")


def shell_block() -> str:
    return JS[JS.index("const NATIONAL_SHELL_YEAR"): JS.index("// Switzerland -- the federal election")]


def test_five_countries_register_for_2027_as_shells_that_keep_their_2026_home():
    seg = shell_block()
    for iso in ("CAN", "GBR", "DEU", "AUS"):
        assert f"{iso}: {{ key:" in seg
    assert "registerWorldYearCountry(NATIONAL_SHELL_YEAR, iso3" in seg and "shell: true" in seg
    assert "!WORLD_YEAR_COUNTRIES[y][iso3].shell" in WORLD_YEAR             # a shell is never the country's only home year


def test_shell_calls_no_election_function_and_asks_for_no_election_data():
    seg = shell_block()
    for forbidden in ("fetchNationalGeojson", "/api/states.geojson", "fetchCanadaElection", "fetchBc", "fetchQuebec", "fetchAustraliaElection"):
        assert forbidden not in seg.split("const NATIONAL_2026_ENTRY")[0], forbidden        # the 2027 side (enter/render) never touches them
    assert "no election data added yet" in seg


def test_year_menu_is_offered_on_national_overviews_only():
    seg = shell_block()
    body = seg[seg.index("function nationalYearView()"): seg.index("const NATIONAL_2026_ENTRY")]
    assert 'canadaView === "provinces"' in body and 'germanyView === "states"' in body and 'australiaView === "states"' in body
    assert "!currentStateFips" in body and "uk-byelection-selected" in body
    assert "nationalYearView" in WORLD_YEAR and "switchNationalYear" in WORLD_YEAR


def test_async_geometry_is_guarded_by_a_generation():
    seg = shell_block()
    assert "nationalShellGeneration += 1" in seg and "generation !== nationalShellGeneration" in seg


def test_shells_have_no_sidebars_and_use_the_floating_back_button():
    css = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")
    assert ".app-layout.country-mode.national-shell-mode:not(.national-shell-sidebars) { grid-template-columns: 1fr; }" in css
    assert "national-shell-mode:not(.national-shell-sidebars) .race-selector" in css and "nationalshell-detail" not in css
    assert "nationalshell-detail" not in shell_block() and "!!nationalShellActive()" in JS


def test_leaving_a_shell_for_2026_clears_country_mode():
    seg = shell_block()
    exit_fn = seg[seg.index("function exitNationalShell()"): seg.index("function enterNationalShell")]
    assert 'classList.remove("country-mode")' in exit_fn     # else the 2026 US map and the world map after it grow sidebars


def test_titles_are_the_country_name_without_a_year_and_late_world_render_is_dropped():
    seg = shell_block()
    assert "text.textContent = shell.name;" in seg and "document.title = shell.name;" in seg
    assert "— ${NATIONAL_SHELL_YEAR}" not in seg
    assert "syncUsNationalTopbarLabel" in JS and 'textContent = "United States"' in seg
    assert "if (showingWorld) renderWorld(geojson, lakes)" in JS      # a world render landing after a switch into a shell overlapped it


def test_shell_paths_reuse_each_countrys_2026_classes_and_framing():
    seg = shell_block()
    for cls in ("canada-province-path", "germany-state-path", "australia-state-path", "uk-country-silhouette"):
        assert f'pathClass: "{cls}"' in seg
    assert '.attr("class", shell.pathClass)' in seg
