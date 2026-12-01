"""Phones and tablets (the viewport script in templates/base.html): used sideways only; sideways they show the computer's own layout, scaled to the screen.
A tablet draws exactly what a computer window of that size draws; a phone, whose window is shorter, keeps the arrangement with narrower sidebars and smaller
boxes so text and buttons stay readable. A computer's window is untouched."""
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
          font: getComputedStyle(document.querySelector('.nav-dropdown-trigger')).fontSize,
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


@pytest.mark.parametrize("width, height", [(390, 844), (820, 1180)])
def test_held_upright_the_program_asks_to_be_turned(browser, server, width, height):
    context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=True, has_touch=True, bypass_csp=True)
    page = context.new_page()
    page.goto(server + "/?year=2026&office=SENATE", wait_until="domcontentloaded")
    overlay = page.locator("#orientation-lock-overlay")
    assert overlay.is_visible()
    assert page.evaluate("innerWidth") == width, "the message is shown at the screen's own size"
    box = overlay.bounding_box()
    assert box["width"] >= width and box["height"] >= height
    page.set_viewport_size({"width": height, "height": width})
    assert not overlay.is_visible()
    page.wait_for_function("innerWidth >= 1040", timeout=15000)
    context.close()


@pytest.mark.parametrize("width, height", [(1024, 768), (1180, 820)])
def test_a_tablet_shows_the_computer_layout_scaled_to_the_screen(browser, server, width, height):
    mobile = shapes(browser, server, width, height)
    laid_out_width, laid_out_height = mobile[0]["screen"]
    assert 1200 <= laid_out_width and width / laid_out_width >= 0.84, "text and buttons are shrunk too far"
    assert abs(laid_out_width / laid_out_height - width / height) < 0.01, "the layout does not have the screen's shape"
    computer = shapes(browser, server, laid_out_width, laid_out_height, touch=False)
    for tablet, desk in zip(mobile, computer):
        assert tablet["rotate"] == "none" and tablet["page"] <= tablet["screen"][0], "the page is wider than the screen"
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
        assert shape["rotate"] == "none" and shape["page"] <= shape["screen"][0], "the page is wider than the screen"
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
