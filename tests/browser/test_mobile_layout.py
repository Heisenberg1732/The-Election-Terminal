"""Phones and tablets (the viewport script in templates/base.html). Sideways they show the computer's own layout, scaled to the screen: a tablet draws exactly
what a computer window of that size draws; a phone, whose window is shorter, keeps the arrangement with narrower sidebars and smaller boxes so text and buttons
stay readable. Held upright, the map is on top and the sidebars share the space under it. A computer's window is untouched."""
from pathlib import Path

import pytest

from tests.browser.conftest import CHROME

pytestmark = pytest.mark.skipif(not Path(CHROME).exists(), reason="Chrome not installed")

SHAPE = """() => {
  const boxes = {};
  ['#topbar', '#ticker-bar', '#race-selector', '#map', '#county-panel', '.map-tools-panel', '#zoom-control', '#country-key-panel', '.us-chamber-balance-dock',
   '.back-to-world-btn', '.sidebar-toggle-left', '.sidebar-toggle-right'].forEach((selector) => {
    const e = document.querySelector(selector);
    if (!e) return;
    const r = e.getBoundingClientRect();
    if (r.width > 1 && r.height > 1 && getComputedStyle(e).visibility !== 'hidden') boxes[selector] = [r.x, r.y, r.width, r.height];
  });
  return {screen: [innerWidth, innerHeight], page: document.documentElement.scrollWidth, boxes,
          font: getComputedStyle(document.querySelector('.nav-dropdown-trigger')).fontSize};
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
    page.goto(server + "/?year=2026&office=SENATE", wait_until="domcontentloaded", timeout=120000)
    page.wait_for_function(NATIONAL_READY, timeout=90000)
    page.wait_for_timeout(2500)
    national = page.evaluate(SHAPE)
    page.evaluate("enterStateView('48', 'Texas', 'SENATE')")
    page.wait_for_function(STATE_READY, timeout=60000)
    page.wait_for_timeout(2500)
    state = page.evaluate(SHAPE)
    context.close()
    return national, state


@pytest.mark.parametrize("width, height", [(390, 844), (820, 1180)])
def test_held_upright_the_map_is_on_top_and_the_sidebars_are_under_it(browser, server, width, height):
    national, state = shapes(browser, server, width, height)
    laid_out_width, laid_out_height = national["screen"]
    assert width / laid_out_width >= 0.6, "text and buttons are shrunk too far"
    assert abs(laid_out_width / laid_out_height - width / height) < 0.01, "the layout does not have the screen's shape"
    for shape in (national, state):
        assert shape["page"] <= shape["screen"][0], "the page is wider than the screen"
        topbar, ticker, area = (shape["boxes"][name] for name in ("#topbar", "#ticker-bar", "#map"))
        assert area[0] == 0 and area[2] == laid_out_width, "the map is not the width of the screen"
        assert area[1] >= max(topbar[1] + topbar[3], ticker[1] + ticker[3]) - 1, "the top bar covers the map"
        assert area[3] >= laid_out_height * 0.4, "the map lost its share of the screen"
        assert ".map-tools-panel" in shape["boxes"] and ".sidebar-toggle-left" not in shape["boxes"]
    left, area, right = (state["boxes"][name] for name in ("#race-selector", "#map", "#county-panel"))
    for panel in (left, right):
        assert panel[1] >= area[1] + area[3] - 1, "a sidebar is not under the map"
        assert panel[1] + panel[3] <= laid_out_height + 1, "a sidebar runs off the screen"
    assert left[0] == 0 and abs(left[2] - right[2]) <= 2 and abs(left[0] + left[2] - right[0]) <= 2, "the sidebars do not share the width"
    tools, zoom = state["boxes"][".map-tools-panel"], state["boxes"]["#zoom-control"]
    assert tools[1] + tools[3] < zoom[1] or tools[0] + tools[2] < zoom[0], "the tools and zoom buttons collide"


def test_turning_the_screen_changes_the_layout_both_ways(browser, server):
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, bypass_csp=True)
    page = context.new_page()
    page.goto(server + "/?year=2026&office=SENATE", wait_until="domcontentloaded", timeout=120000)
    page.wait_for_function(NATIONAL_READY, timeout=90000)
    page.evaluate("enterStateView('48', 'Texas', 'SENATE')")
    page.wait_for_function(STATE_READY, timeout=60000)
    under = "(document.getElementById('race-selector').getBoundingClientRect().top >= document.getElementById('map').getBoundingClientRect().bottom - 1)"
    # The map is drawn again for the box it now has.
    fits = ("(() => { const m = document.getElementById('map'), v = m.querySelector('svg.app-svg').getAttribute('viewBox').split(/[ ,]+/); "
            "return Math.abs(v[2] - m.clientWidth) <= 2 && Math.abs(v[3] - m.clientHeight) <= 2; })()")
    for width, height, upright in ((390, 844, True), (844, 390, False), (390, 844, True)):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function(f"(innerWidth < innerHeight) === {str(upright).lower()} && {under} === {str(upright).lower()}", timeout=20000)
        page.wait_for_function(fits, timeout=30000)
    context.close()


@pytest.mark.parametrize("width, height", [(1024, 768), (1180, 820)])
def test_a_tablet_shows_the_computer_layout_scaled_to_the_screen(browser, server, width, height):
    mobile = shapes(browser, server, width, height)
    laid_out_width, laid_out_height = mobile[0]["screen"]
    assert 1200 <= laid_out_width and width / laid_out_width >= 0.84, "text and buttons are shrunk too far"
    assert abs(laid_out_width / laid_out_height - width / height) < 0.01, "the layout does not have the screen's shape"
    computer = shapes(browser, server, laid_out_width, laid_out_height, touch=False)
    for tablet, desk in zip(mobile, computer):
        assert tablet["page"] <= tablet["screen"][0], "the page is wider than the screen"
        assert tablet["font"] == desk["font"]
        assert ".map-tools-panel" in tablet["boxes"] and tablet["boxes"].keys() == desk["boxes"].keys()
        for name, box in desk["boxes"].items():
            assert all(abs(a - b) <= 2 for a, b in zip(tablet["boxes"][name], box)), f"{name} differs from the computer's: {tablet['boxes'][name]} / {box}"


@pytest.mark.parametrize("width, height", [(667, 375), (844, 390), (932, 430)])
def test_a_phone_keeps_the_computer_arrangement_at_a_readable_size(browser, server, width, height):
    national, state = shapes(browser, server, width, height)
    laid_out_width, laid_out_height = national["screen"]
    assert width / laid_out_width >= 0.6, "text and buttons are shrunk too far"
    assert abs(laid_out_width / laid_out_height - width / height) < 0.01
    for shape in (national, state):
        assert shape["page"] <= shape["screen"][0], "the page is wider than the screen"
        assert ".map-tools-panel" in shape["boxes"], "the drawing tools are missing"
        assert shape["boxes"]["#topbar"][3] <= 60, "the top bar wrapped onto a second line"
    left, middle, right = (state["boxes"][name] for name in ("#race-selector", "#map", "#county-panel"))
    assert left[2] == 200 and right[2] == 250 and middle[2] / laid_out_width >= 0.55, "the map lost its share of the screen"
    tools, zoom = state["boxes"][".map-tools-panel"], state["boxes"]["#zoom-control"]
    assert tools[1] + tools[3] < zoom[1] or tools[0] + tools[2] < zoom[0], "the tools and zoom buttons collide"


def test_a_desktop_window_keeps_its_own_layout(browser, server):
    national, state = shapes(browser, server, 1440, 900, touch=False)
    assert national["screen"] == [1440, 900] and national["boxes"]["#map"][2] == 1440
    assert state["boxes"]["#race-selector"][2] == 264 and state["boxes"]["#county-panel"][2] == 300 and state["boxes"]["#map"][2] == 1440 - 564
