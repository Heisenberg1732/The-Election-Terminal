"""The dashed time-zone lines belong to the map they were drawn for: leaving that map -- slowly or in the middle of the lines still loading -- must never leave them on screen."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")

LEFT_BEHIND = "document.querySelectorAll('.timezone-boundary-layer path.timezone-boundary-line').length"
LAYER_VISIBLE = "getComputedStyle(document.querySelector('.timezone-boundary-layer')).display !== 'none'"


def _open(p, server):
    browser = p.chromium.launch(executable_path=CHROME)
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.goto(server + "/")
    page.wait_for_function("typeof enterRussiaFromWorld === 'function' && showingWorld === true", timeout=90000)
    return browser, page


@pytest.mark.parametrize("enter,country", [("enterRussiaFromWorld", "russia"), ("enterBrazilFromWorld", "brazil")])
def test_lines_are_gone_after_leaving_the_country(server, enter, country):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, server)
        page.evaluate(f"{enter}()")
        page.wait_for_function(f"{LEFT_BEHIND} > 0", timeout=30000)
        page.evaluate("backToWorldMap()")
        page.wait_for_timeout(800)
        assert page.evaluate(LEFT_BEHIND) == 0 and not page.evaluate(LAYER_VISIBLE)
        browser.close()


def test_leaving_before_the_lines_finish_loading_leaves_nothing_behind(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, server)
        page.evaluate("enterRussiaFromWorld(); backToWorldMap();")        # the lines' fetch resolves after the view is already gone
        page.wait_for_timeout(3000)
        assert page.evaluate(LEFT_BEHIND) == 0 and not page.evaluate(LAYER_VISIBLE)
        assert page.evaluate("showingWorld === true")
        browser.close()


def test_a_late_world_render_does_not_paint_over_a_country(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser, page = _open(p, server)
        page.evaluate("enterRussiaFromWorld()")
        page.wait_for_timeout(1500)
        page.evaluate("worldMapData().then(([g, l]) => renderWorld(g, l))")     # what the bootstrap / resize fetches do whenever they resolve
        page.wait_for_timeout(500)
        assert page.evaluate("getComputedStyle(document.querySelector('.world-layer')).display") == "none"
        browser.close()
