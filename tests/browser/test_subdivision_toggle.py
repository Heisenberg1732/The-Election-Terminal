"""The "Subdivision by: County | Municipality" control: offered on the municipal-map states only, switches a state map and a House district map to municipalities and back."""
import json
import urllib.request

import pytest
from playwright.sync_api import sync_playwright

from tests.browser.conftest import CHROME

UNITS = "document.querySelectorAll('path.county-path').length"
TOGGLE = "getComputedStyle(document.getElementById('subdivision-toggle')).display"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        yield browser
        browser.close()


def race_id(server, fips, office, district=None):
    body = json.load(urllib.request.urlopen(f"{server}/api/state/{fips}/races", timeout=120))
    races = body if isinstance(body, list) else body.get("races", [])
    return next(r["id"] for r in races if r["office_type"] == office and r["election_type"] == "GENERAL" and (district is None or r.get("district") == district))


def open_page(browser, url, minimum):
    page = browser.new_context(viewport={"width": 1440, "height": 1000}).new_page()
    page.route("**/fonts.googleapis.com/**", lambda route: route.abort())
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url, wait_until="domcontentloaded", timeout=120000)
    page.wait_for_function(f"{UNITS} >= {minimum}", timeout=120000)
    page.wait_for_timeout(1500)
    return page, errors


def test_a_state_map_switches_between_counties_and_municipalities(browser, server):
    page, errors = open_page(browser, f"{server}/state/34?race={race_id(server, '34', 'SENATE')}&year=2026", 10)
    assert page.evaluate(TOGGLE) == "flex" and page.evaluate(UNITS) == 21                       # New Jersey's 21 counties
    page.click('#subdivision-toggle button[data-subdivision="MUNICIPALITY"]')
    page.wait_for_function(f"{UNITS} === 564", timeout=120000)                                  # ... and its 564 municipalities
    assert page.evaluate("document.querySelector('#subdivision-toggle button.active').dataset.subdivision") == "MUNICIPALITY"
    assert page.evaluate("document.getElementById('subdivision-note')") is None                  # no grey explanatory note under the buttons
    page.click('#subdivision-toggle button[data-subdivision="COUNTY"]')
    page.wait_for_function(f"{UNITS} === 21", timeout=120000)
    assert not errors


def test_a_house_district_map_shows_only_the_municipalities_inside_it(browser, server):
    rid = race_id(server, "42", "HOUSE", "01")
    page, errors = open_page(browser, f"{server}/state/42/district/4201?race={rid}&year=2026", 1)
    assert page.evaluate(TOGGLE) == "flex"
    counties = page.evaluate(UNITS)
    page.click('#subdivision-toggle button[data-subdivision="MUNICIPALITY"]')
    page.wait_for_function(f"{UNITS} > {counties} * 5", timeout=120000)
    assert 5 < page.evaluate(UNITS) < 2572                                                     # a district's own municipalities, not the whole state
    assert not errors


def test_other_states_do_not_get_the_control(browser, server):
    page, errors = open_page(browser, f"{server}/state/09?race={race_id(server, '09', 'GOVERNOR')}&year=2026", 8)
    assert page.evaluate(TOGGLE) == "none"
    assert not errors
