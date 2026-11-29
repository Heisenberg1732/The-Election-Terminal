"""Phones and tablets (static/css/mobile.css, static/js/mobile.js): the program is usable held either way, the page is never wider than the screen, the
map is drawn for the box it is in, and a desktop window is untouched."""
from pathlib import Path

import pytest

from tests.browser.conftest import CHROME

pytestmark = pytest.mark.skipif(not Path(CHROME).exists(), reason="Chrome not installed")

SHAPE = """() => {
  const box = (s) => { const r = document.querySelector(s).getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; };
  const svg = document.querySelector('#map svg.app-svg').getAttribute('viewBox').split(' ').map(Number);
  return {screen: [innerWidth, innerHeight], page: document.documentElement.scrollWidth, topbar: box('#topbar'), ticker: box('#ticker-bar'), map: box('#map'),
          left: box('#race-selector'), right: box('#county-panel'), drawn: [svg[2], svg[3]]};
}"""
STATE_READY = "mode === 'state' && document.querySelectorAll('#map svg.app-svg path.county-path').length > 100"


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        instance = p.chromium.launch(executable_path=CHROME)
        yield instance
        instance.close()


def texas(browser, server, width, height, touch=True):
    context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=touch, has_touch=touch, bypass_csp=True)
    page = context.new_page()
    page.goto(server + "/?year=2026&office=SENATE", wait_until="domcontentloaded")
    page.wait_for_function("document.querySelectorAll('#map svg.app-svg path.state-path').length > 40", timeout=90000)
    page.wait_for_timeout(1500)
    page.evaluate("enterStateView('48', 'Texas', 'SENATE')")
    page.wait_for_function(STATE_READY, timeout=60000)
    page.wait_for_timeout(2500)
    return context, page.evaluate(SHAPE)


@pytest.mark.parametrize("width, height", [(360, 740), (390, 844), (820, 1180)])
def test_upright_the_map_is_full_width_with_the_sidebars_below(browser, server, width, height):
    context, shape = texas(browser, server, width, height)
    context.close()
    assert shape["page"] <= width and shape["screen"][0] == width, "the page is wider than the screen"
    assert shape["topbar"]["h"] <= shape["ticker"]["y"] + 1, "the top bar covers the ticker"
    assert shape["map"]["w"] == width and shape["map"]["h"] >= 300
    assert shape["left"]["y"] >= shape["map"]["y"] + shape["map"]["h"] - 1 and shape["right"]["w"] > 200
    assert abs(shape["drawn"][0] - shape["map"]["w"]) <= 2 and abs(shape["drawn"][1] - shape["map"]["h"]) <= 2, "the map was drawn for another size"


@pytest.mark.parametrize("width, height", [(844, 390), (1180, 820)])
def test_sideways_the_map_keeps_most_of_the_screen_between_the_sidebars(browser, server, width, height):
    context, shape = texas(browser, server, width, height)
    context.close()
    assert shape["page"] <= width and shape["map"]["w"] >= width * 0.5
    assert shape["left"]["x"] == 0 and shape["right"]["x"] >= shape["map"]["x"] + shape["map"]["w"] - 1


def test_a_desktop_window_keeps_its_own_layout(browser, server):
    context, shape = texas(browser, server, 1440, 900, touch=False)
    context.close()
    assert shape["left"]["w"] == 264 and shape["right"]["w"] == 300 and shape["map"]["w"] == 1440 - 564
