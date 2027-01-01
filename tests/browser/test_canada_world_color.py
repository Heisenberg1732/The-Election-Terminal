"""Canada's colours: the world map goes by poll closing (every 2026 poll is closed: green); the Canada map keeps British Columbia orange until its count is final."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"
BC_FILE = ROOT / "app" / "static" / "data" / "bc_election_2026.json"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists() or not BC_FILE.exists(), reason="needs Chrome, the local database and the BC results file")


def test_canada_is_green_on_the_2026_world_map_once_its_polls_have_closed(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(server + "/?year=2026")
        page.wait_for_function("typeof worldPollCloses !== 'undefined' && worldPollCloses && showingWorld === true && document.querySelectorAll('path.country-path').length > 100", timeout=90000)
        fills = page.evaluate("() => Object.fromEntries([...document.querySelectorAll('path.country-path')].filter(e => ['CAN', 'SRB'].includes(e.__data__.id)).map(e => [e.__data__.id, e.getAttribute('fill')]))")
        green = page.evaluate("PERU_ACCENT_GREEN")
        assert fills == {"CAN": green, "SRB": green}                       # whatever the counts say
        assert errors == []
        browser.close()


def test_british_columbia_is_orange_on_the_canada_map_until_its_count_is_final(server):
    from playwright.sync_api import sync_playwright

    final = bool(json.loads(BC_FILE.read_text(encoding="utf-8")).get("isFinal"))
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(server + "/")
        page.wait_for_function("typeof enterCanadaFromWorld === 'function' && showingWorld === true", timeout=90000)
        page.evaluate("enterCanadaFromWorld()")
        page.wait_for_function("typeof bcResults !== 'undefined' && bcResults != null", timeout=60000)
        orange = page.evaluate("canadaProvinceColor('british_columbia') === STATUS_COLORS.UPCOMING")
        assert orange is (not final)                          # the app's "not decided yet" orange until final; then the winning party's colour
        browser.close()
