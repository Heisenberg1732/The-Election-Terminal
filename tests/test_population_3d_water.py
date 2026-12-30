"""The 3D Population Map raises land only: the lakes the flat map draws are cut out of the areas and lie flat at ground level (owner, 2026-12-23); it opens with a rise and fades a change of colouring."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "app" / "static" / "js" / "population_3d.js").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "static" / "css" / "style.css").read_text(encoding="utf-8")


def test_lakes_are_cut_out_of_the_pillars_and_never_raised():
    assert '.world-lakes-layer path, .state-lakes-layer path' in JS                  # the same layers the flat map draws water in
    assert "view.clip.difference(polygons" in JS and "landOf(whole, lakes)" in JS
    assert "waters.push(corners[n].x, WATER_LEVEL, corners[n].y)" in JS             # one sheet at ground level
    assert "addWater" not in JS and "unit.water" not in JS
    assert "[made.model.top, made.model.side, made.model.line]) mesh.scale.y" in JS
    assert "water: water.map" in JS and "sources.water" in JS and "found.water" in JS      # a broadcast display receives them too


def test_water_the_flat_map_covers_is_not_water_in_3d():
    # The world map's lakes stay in the page, hidden under the counties, after clicking in from it; they once cut lake shapes out of Texas.
    assert "readWater(framed.areas)" in JS and "readWater()" not in JS
    assert "layer.compareDocumentPosition(path) & Node.DOCUMENT_POSITION_FOLLOWING" in JS      # painted above the areas, as on screen
    assert "if (!onTop(path) || !path.checkVisibility()) continue;" in JS


def test_the_clipping_library_is_this_sites_own_copy():
    assert '"/static/vendor/polygon-clipping/polygon-clipping.umd.min.js"' in JS
    folder = ROOT / "app" / "static" / "vendor" / "polygon-clipping"
    assert (folder / "polygon-clipping.umd.min.js").exists() and "MIT" in (folder / "LICENSE.md").read_text(encoding="utf-8")


def test_the_view_opens_with_a_rise_and_fades_new_colours():
    assert "startIntro" in JS and "data-intro" in JS and "startFade" in JS and "colorFrom" in JS
    assert "prefers-reduced-motion" in JS
    assert ".population3d-host.population3d-drawn:not(.population3d-fading)) > svg.app-svg { visibility: hidden; }" in CSS      # no blank frame while the model is built


def test_closing_and_a_change_of_units_are_animated():
    map_js = (ROOT / "app" / "static" / "js" / "map_app.js").read_text(encoding="utf-8")
    assert "startOutro" in JS and "population3d-closing" in JS and "population3d-fading" in JS      # back to the geographic map (owner, 2026-12-24)
    assert "startSink" in JS and "unitSwapped(view.of, description.of)" in JS                       # counties to municipalities in 3D
    assert map_js.count("dissolveSubdivisions(fips, municipal);") == 2 and ".subdivision-ghost" in CSS      # ... and on the flat map, state and district views
    remote = (ROOT / "app" / "static" / "js" / "remote_sync.js").read_text(encoding="utf-8")
    assert "el.classList.contains('subdivision-ghost')) return null" in remote and "holdSubdivisionGhost" in remote      # never sent to a display: it makes its own
    assert "layer.after(ghost);" in map_js             # the fading copy is put on the page
    assert "localHost.style" not in JS                  # an inline style on the 3D element would resend the whole map to a broadcast display
