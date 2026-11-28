"""Stage 11 of CODEBASE_AUDIT.md: the map must start with every external host unreachable. All requests that do not go to the local test server are aborted
(this is what a CDN outage looks like to the page), and the renderer still has to load and the national map has to draw."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")


def test_map_bootstraps_with_all_external_hosts_blocked(server):
    from playwright.sync_api import sync_playwright

    blocked = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def gate(route):
            if route.request.url.startswith(server) or route.request.url.startswith(("data:", "blob:")):
                route.continue_()
            else:
                blocked.append(route.request.url)
                route.abort()

        page.route("**/*", gate)
        page.goto(server + "/")
        page.wait_for_function("typeof d3 !== 'undefined' && typeof enterUnitedStatesFromWorld === 'function' && showingWorld === true", timeout=60000)
        assert page.evaluate("d3.version") == "7.9.0"
        page.wait_for_timeout(3000)
        assert page.evaluate("document.querySelectorAll('#map svg path').length") > 50          # the world map actually drew
        assert not [e for e in errors if "d3" in e.lower()], errors
        browser.close()
    assert not any("unpkg" in url for url in blocked), blocked                                  # nothing even tried the CDN
