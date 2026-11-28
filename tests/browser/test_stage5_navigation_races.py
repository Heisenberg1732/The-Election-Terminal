"""Stage 5 of CODEBASE_AUDIT.md (A06/A07): delayed or reordered responses must never paint a view the user already left, and an older response for the
same race must never replace a newer one. These are real-browser tests against a live server (started here on a spare port); they are skipped when Chrome or
the project's database is not available. Run: python -m pytest tests/browser -q"""
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")


@pytest.fixture()
def page(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        pg = browser.new_page(viewport={"width": 1440, "height": 900})
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.goto(server + "/")
        pg.wait_for_function("typeof enterMaltaFromWorld === 'function' && showingWorld === true", timeout=60000)
        pg.wait_for_timeout(4000)
        yield pg
        browser.close()


def visible_country_layers(pg):
    return pg.evaluate("""() => [...document.querySelectorAll('svg.app-svg g[class$="-layer"]')]
        .filter(g => !/^(world|national|county|cities|timezone|zoom)/.test(g.getAttribute('class')) && g.style.display !== 'none' && g.childElementCount > 0)
        .map(g => g.getAttribute('class'))""")


# A06 -- Malta's geometry arrives after the user already left for Nepal.
def test_a06_late_malta_geometry_does_not_paint_over_nepal(page):
    held = []
    page.route("**/malta_districts.geojson*", lambda route: held.append(route))        # delay it: nothing is fulfilled until released
    page.evaluate("enterMaltaFromWorld()")
    page.wait_for_timeout(500)
    page.evaluate("document.querySelector('#malta-office-toggle button[data-office=\"HOUSE\"]').click()")
    page.wait_for_timeout(800)
    page.evaluate("backToWorldMap()")
    page.wait_for_timeout(500)
    page.evaluate("enterNepalFromWorld()")
    page.wait_for_timeout(4000)
    assert held, "the delayed Malta request was never made"
    for route in held:
        route.continue_()
    page.wait_for_timeout(2500)
    assert page.evaluate("activeCountryMap") == "nepal"
    assert not [c for c in visible_country_layers(page) if not c.startswith("nepal")], visible_country_layers(page)
    assert page.errors == []


# A06 -- the same stale paint after going back to the world map instead of on to another country.
def test_a06_late_country_geometry_does_not_paint_over_the_world_map(page):
    held = []
    page.route("**/malta_districts.geojson*", lambda route: held.append(route))
    page.evaluate("enterMaltaFromWorld()")
    page.wait_for_timeout(500)
    page.evaluate("document.querySelector('#malta-office-toggle button[data-office=\"HOUSE\"]').click()")
    page.wait_for_timeout(800)
    page.evaluate("backToWorldMap()")
    page.wait_for_timeout(1500)
    for route in held:
        route.continue_()
    page.wait_for_timeout(2500)
    assert visible_country_layers(page) == []
    assert page.evaluate("showingWorld") is True


# A07 -- two responses for the same race arrive in the wrong order.
def test_a07_older_race_response_does_not_replace_a_newer_one(page):
    page.evaluate("""() => {
        window.__resolvers = [];
        window.__fetch = window.fetch;
        window.fetch = (url, init) => String(url).includes('/race/777/results')
            ? new Promise((resolve) => window.__resolvers.push((rev) => resolve(new Response(JSON.stringify({available: true, revision: rev, candidates: []}), {status: 200}))))
            : window.__fetch(url, init);
        window.__rendered = [];
        window.renderRaceSummary = (data) => window.__rendered.push(data.revision);
        currentStateFips = '24'; selectedRaceId = 777;
        fetchRaceResults('24', 777);       // request 1
        fetchRaceResults('24', 777);       // request 2 (the newer one)
    }""")
    page.evaluate("window.__resolvers[1](2)")        # the newer response lands first
    page.evaluate("window.__resolvers[0](1)")        # the older one lands last
    page.wait_for_timeout(300)
    assert page.evaluate("window.__rendered") == [2]                           # was [2, 1]: the old revision was left on screen
    assert page.errors == []


# Acceptance: 100 country/world navigation cycles leave the DOM stable once the caches are warm, with no page errors and the right layer on screen.
def test_100_navigation_cycles_keep_the_dom_stable(page):
    entries = ["enterMaltaFromWorld", "enterNepalFromWorld", "enterDenmarkFromWorld", "enterJapanFromWorld"]
    for fn in entries:                                  # warm each country once (its caches and layers are created on first use)
        page.evaluate(f"{fn}()")
        page.wait_for_timeout(1500)
        page.evaluate("backToWorldMap()")
        page.wait_for_timeout(300)
    def settled_dom_size():
        """Wait until late-arriving content has finished (two equal readings a second apart), so slow machines do not skew the baseline."""
        last = -1
        for _ in range(60):
            now = page.evaluate("document.getElementsByTagName('*').length")
            if now == last:
                return now
            last = now
            page.wait_for_timeout(1000)
        return last

    before = settled_dom_size()
    started = time.time()
    for i in range(100):
        fn = entries[i % len(entries)]
        page.evaluate(f"{fn}()")
        page.evaluate("backToWorldMap()")
    after = settled_dom_size()
    assert page.errors == []
    assert visible_country_layers(page) == [] and page.evaluate("showingWorld") is True
    assert after - before <= 50, (before, after)         # measured growth is reported by the assertion message if it ever regresses
    print(f"\n100 cycles in {time.time() - started:.1f}s; DOM elements {before} -> {after}")
