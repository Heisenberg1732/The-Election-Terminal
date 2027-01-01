"""Every election still to come shows the count block at zero; a finished one gets none; the Nigeria hover box lists names without figures (owner, 2026-12-31)."""
from datetime import datetime

import pytest

from conftest import CHROME

sync_api = pytest.importorskip("playwright.sync_api")

OWN = """(id) => { const panel = document.getElementById(id);
  return { blocks: panel.querySelectorAll('.upcoming-count').length, text: panel.querySelector('.upcoming-count')?.innerText.replace(/\\s+/g, ' ').trim() || '',
           rows: panel.querySelectorAll('.candidate-row').length }; }"""


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        chrome = p.chromium.launch(executable_path=CHROME, headless=True)
        yield chrome
        chrome.close()


def _panel(browser, server, path, panel, *, when=None):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        if when:
            page.clock.set_fixed_time(when)
        page.goto(server + path, wait_until="load", timeout=60000)
        page.wait_for_function("(id) => document.getElementById(id)?.querySelector('.candidate-row')", arg=panel, timeout=30000)
        page.wait_for_timeout(1500)
        return page.evaluate(OWN, panel)
    finally:
        page.close()


def test_an_election_to_come_shows_the_count_at_zero(browser, server):
    for path, panel in (("/?country=EST&year=2027", "estonia-candidate-list"), ("/?country=ITA&year=2027", "italy-candidate-list")):      # Italy has no date yet
        seen = _panel(browser, server, path, panel, when=datetime(2026, 12, 31, 12))
        assert seen["blocks"] == 1 and seen["text"] == "0.0% Expected Vote In 0 Votes Left", (path, seen)


def test_two_rounds_are_to_come_until_the_second_and_a_passed_date_adds_nothing(browser, server):
    path, panel = "/?country=FRA&year=2027", "france-candidate-list"
    assert _panel(browser, server, path, panel, when=datetime(2027, 4, 20, 12))["blocks"] == 1      # between the rounds
    assert _panel(browser, server, path, panel, when=datetime(2027, 5, 5, 12))["blocks"] == 0
    assert _panel(browser, server, "/?country=EST&year=2027", "estonia-candidate-list", when=datetime(2027, 3, 9, 12))["blocks"] == 0


def test_a_finished_election_gets_no_block(browser, server):
    seen = _panel(browser, server, "/?country=BRA", "brazil-candidate-list")
    assert seen["rows"] and seen["blocks"] == 0, seen


def test_nigeria_hover_lists_the_candidates_without_any_figure(browser, server):
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        page.clock.set_fixed_time(datetime(2026, 12, 31, 12))
        page.goto(server + "/?country=NGA&year=2027", wait_until="load", timeout=60000)
        page.wait_for_function("document.querySelectorAll('.nigeria-unit-path').length === 37 && document.querySelector('#nigeria-candidate-list .candidate-row')", timeout=30000)
        text = page.evaluate("() => { const d = document.querySelector('.nigeria-unit-path').__data__; return nigeriaStateTooltipHtml(d.id); }")
        assert text.count("tooltip-candidate") == 3 and "registered" not in text and "%" not in text, text
    finally:
        page.close()
