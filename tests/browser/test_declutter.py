"""The gray explanatory text (how an election was run, as-of times, sources, how a map works) is hidden; short state messages stay; ?hints=1 shows everything again."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")

SCRIPT = """() => {
  const all = [...document.querySelectorAll('p.hint, .reporting')];
  const shown = all.filter((e) => getComputedStyle(e).display !== 'none').map((e) => e.textContent.replace(/\s+/g, ' ').trim());
  return { total: all.length, shown };
}"""


def test_explanatory_gray_text_is_hidden_and_hints_param_restores_it(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(server + "/polls/grading")
        page.wait_for_selector("table.poll-grading-table")
        page.wait_for_timeout(500)
        hidden = page.evaluate(SCRIPT)
        assert hidden["total"] > 0 and hidden["shown"] == []                                # the rating-version and scale notes are not shown
        page.goto(server + "/polls/grading?hints=1")
        page.wait_for_selector("table.poll-grading-table")
        page.wait_for_timeout(500)
        assert len(page.evaluate(SCRIPT)["shown"]) == hidden["total"]                       # ?hints=1: all of it is back
        page.goto(server + "/polls/1924")
        page.wait_for_selector("table.race-polling-table tbody tr")
        page.wait_for_timeout(500)
        assert not any("Average of" in t for t in page.evaluate(SCRIPT)["shown"])           # the "Average of N polls -- latest field date" line is gone too
        assert errors == []
        browser.close()


def test_state_messages_are_kept(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(server + "/polls/1924")
        page.wait_for_selector("table.race-polling-table tbody tr")
        page.evaluate("""() => { const p = document.createElement('p'); p.className = 'hint'; p.textContent = 'Could not load polling data.'; document.body.appendChild(p);
            const q = document.createElement('p'); q.className = 'hint'; q.textContent = 'Held October 19, 2026. Official results are due later and non-binding questions are marked.'; document.body.appendChild(q); }""")
        page.wait_for_timeout(500)
        shown = page.evaluate(SCRIPT)["shown"]
        assert "Could not load polling data." in shown and not any(t.startswith("Held October") for t in shown)
        browser.close()
