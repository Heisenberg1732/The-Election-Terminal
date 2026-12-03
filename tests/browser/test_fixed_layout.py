"""A country map with inset maps shows the election map itself by default -- same shapes, same position, same insets, shaded neutral and inert -- so
choosing the election moves nothing and only brings in the results (CLAUDE.md, "the default view of a map with insets")."""
from pathlib import Path

import pytest

from tests.browser.conftest import CHROME

pytestmark = pytest.mark.skipif(not Path(CHROME).exists(), reason="Chrome not installed")

COUNTRIES = [  # entry function, layer key, unit path class, office button
    ("enterPeruFromWorld", "peru", "peru-region-path", "PRESIDENT"),
    ("enterColombiaFromWorld", "colombia", "colombia-region-path", "PRESIDENT"),
    ("enterPortugalFromWorld", "portugal", "portugal-region-path", "PRESIDENT"),
    ("enterCostaRicaFromWorld", "costarica", "costarica-region-path", "PRESIDENT"),
    ("enterDenmarkFromWorld", "denmark", "denmark-district-path", "HOUSE"),
    ("enterJapanFromWorld", "japan", "japan-constituency-path", "HOUSE"),
    ("enterAlgeriaFromWorld", "algeria", "algeria-wilaya-path", "ASSEMBLY"),
]
# Where everything sits: the main map's shapes and every inset frame (baked into the map, or an inset map riding on it).
PLACES = """cls => {
  const at = (e) => { const r = e.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; };
  const units = [...document.querySelectorAll('#map svg.app-svg path.' + cls)];
  const insets = [...document.querySelectorAll('#map g.baked-inset rect.baked-inset-frame, #denmark-overseas-insets > div, #japan-okinawa-inset, #algeria-overseas-insets > div')]
    .filter((e) => e.getBoundingClientRect().width > 0).map(at);
  const shown = [...units, ...document.querySelectorAll('#map-widget-layer path, #map path.baked-overseas-path')].filter((p) => p.getBoundingClientRect().width > 0);
  return {shapes: units.map((p) => p.getAttribute('d')), boxes: units.map(at), insets, neutral: shown.every((p) => getComputedStyle(p).fill === 'rgb(217, 217, 217)'),
          inert: units.every((p) => getComputedStyle(p).pointerEvents === 'none')};
}"""


@pytest.fixture(scope="module")
def page(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        view = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
        view.goto(server + "/?year=2026", wait_until="domcontentloaded")
        view.wait_for_function("typeof enterPortugalFromWorld === 'function' && showingWorld === true", timeout=90000)
        yield view
        browser.close()


@pytest.mark.parametrize("enter, key, cls, office", COUNTRIES)
def test_choosing_the_election_moves_nothing(page, enter, key, cls, office):
    page.evaluate("backToWorldMap()")
    page.wait_for_timeout(800)
    page.evaluate(f"{enter}()")
    page.wait_for_function(f"document.querySelectorAll('#map svg.app-svg path.{cls}').length > 3 && !document.querySelector('.map-view-ghost')", timeout=60000)
    page.wait_for_timeout(2500)                                       # insets load a moment after the main map
    default = page.evaluate(PLACES, cls)
    assert default["neutral"] and default["inert"], "the default view shows results or is clickable"
    page.locator(f'#{key}-office-toggle button[data-office="{office}"]').click()
    page.wait_for_timeout(120)
    assert page.locator(".map-view-ghost, .map-navigation-mask").count() == 0, "choosing the election cross-faded or moved the map"
    page.wait_for_timeout(3000)
    chosen = page.evaluate(PLACES, cls)
    assert chosen["shapes"] == default["shapes"] and chosen["boxes"] == default["boxes"], "the map moved"
    assert chosen["insets"] == default["insets"] and (default["insets"] or key == "none"), "an inset map moved or is missing from the default view"
    assert not chosen["inert"], "results remain unselectable after choosing the election"
    # Algeria has seat allocations but no verified local party vote totals:
    # Party Strength must stay neutral instead of fabricating vote margins.
    if key != "algeria":
        assert not chosen["neutral"], "no results after choosing the election"
