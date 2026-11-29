"""Phones and tablets (static/css/mobile.css, static/js/mobile.js): used sideways only; the page is never wider than the screen, nothing floats over the
map (keys and controls sit in strips beside and above it), the seat-balance bar is small, and a desktop window is untouched."""
from pathlib import Path

import pytest

from tests.browser.conftest import CHROME

pytestmark = pytest.mark.skipif(not Path(CHROME).exists(), reason="Chrome not installed")

SHAPE = """() => {
  const box = (e) => { const r = e.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; };
  const q = (s) => box(document.querySelector(s));
  const map = document.getElementById('map');
  const svg = map.querySelector('svg.app-svg').getAttribute('viewBox').split(' ').map(Number);
  const shown = (e) => { const s = getComputedStyle(e), r = e.getBoundingClientRect(); return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 2 && r.height > 2; };
  const floating = [...map.children].filter((e) => !e.matches('svg, canvas, .map-widget-layer, .banner') && shown(e))
    .map((e) => Object.assign(box(e), {name: e.id || e.className, cut: e.scrollWidth > e.clientWidth + 2}));
  return {screen: [innerWidth, innerHeight], page: document.documentElement.scrollWidth, topbar: q('#topbar'), ticker: q('#ticker-bar'), map: box(map), floating,
          left: q('#race-selector'), right: q('#county-panel'), drawn: [svg[2], svg[3]],
          rotate: getComputedStyle(document.getElementById('orientation-lock-overlay')).display};
}"""
NATIONAL_READY = "document.querySelectorAll('#map svg.app-svg path.state-path').length > 40"
STATE_READY = "mode === 'state' && document.querySelectorAll('#map svg.app-svg path.county-path').length > 100"


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        instance = p.chromium.launch(executable_path=CHROME)
        yield instance
        instance.close()


def shapes(browser, server, width, height, touch=True):
    """The U.S. Senate map, then Texas, as a screen of this size shows them."""
    context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=touch, has_touch=touch, bypass_csp=True)
    page = context.new_page()
    page.goto(server + "/?year=2026&office=SENATE", wait_until="domcontentloaded")
    page.wait_for_function(NATIONAL_READY, timeout=90000)
    page.wait_for_timeout(2500)
    national = page.evaluate(SHAPE)
    page.evaluate("enterStateView('48', 'Texas', 'SENATE')")
    page.wait_for_function(STATE_READY, timeout=60000)
    page.wait_for_timeout(2500)
    state = page.evaluate(SHAPE)
    context.close()
    return national, state


def overlap(a, b):
    return min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"]) > 1 and min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"]) > 1


@pytest.mark.parametrize("width, height", [(390, 844), (820, 1180)])
def test_held_upright_the_program_asks_to_be_turned(browser, server, width, height):
    context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=True, has_touch=True, bypass_csp=True)
    page = context.new_page()
    page.goto(server + "/?year=2026&office=SENATE", wait_until="domcontentloaded")
    overlay = page.locator("#orientation-lock-overlay")
    assert overlay.is_visible()
    box = overlay.bounding_box()
    assert box["width"] >= width and box["height"] >= height
    page.set_viewport_size({"width": height, "height": width})
    assert not overlay.is_visible()
    context.close()


@pytest.mark.parametrize("width, height", [(667, 375), (844, 390), (1180, 820)])
def test_sideways_nothing_floats_over_the_map(browser, server, width, height):
    for shape in shapes(browser, server, width, height):
        assert shape["rotate"] == "none" and shape["page"] <= width and shape["screen"][0] == width, "the page is wider than the screen"
        assert shape["topbar"]["h"] <= shape["ticker"]["y"] + 1, "the top bar covers the ticker"
        assert shape["map"]["w"] >= width * 0.3 and shape["map"]["h"] >= height * 0.6
        assert abs(shape["drawn"][0] - shape["map"]["w"]) <= 2 and abs(shape["drawn"][1] - shape["map"]["h"]) <= 2, "the map was drawn for another size"
        assert shape["floating"], "no key or control found"
        for item in shape["floating"]:
            assert not overlap(item, shape["map"]), f"{item['name']} floats over the map"
            assert item["x"] >= 0 and item["x"] + item["w"] <= width + 1 and item["y"] + item["h"] <= height + 1 and not item["cut"], f"{item['name']} does not fit"
        for i, a in enumerate(shape["floating"]):
            for b in shape["floating"][i + 1:]:
                assert not overlap(a, b), f"{a['name']} covers {b['name']}"


@pytest.mark.parametrize("width, height", [(667, 375), (1180, 820)])
def test_the_seat_balance_bar_is_small(browser, server, width, height):
    national, _ = shapes(browser, server, width, height)
    bar = next(item for item in national["floating"] if item["name"] == "us-chamber-balance-dock")
    assert bar["h"] <= 42 and bar["w"] <= 390
    assert bar["y"] + bar["h"] <= national["map"]["y"] + 1


def test_a_desktop_window_keeps_its_own_layout(browser, server):
    national, state = shapes(browser, server, 1440, 900, touch=False)
    assert national["map"]["w"] == 1440
    assert state["left"]["w"] == 264 and state["right"]["w"] == 300 and state["map"]["w"] == 1440 - 564
