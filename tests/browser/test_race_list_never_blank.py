# ruff: noqa: F811
"""The sidebar never sits blank under its General / Primary buttons: leaving the State Legislature view by any route, and switching office before the race
list has arrived, both end with the list drawn."""
from tests.browser.test_map_control_transitions import browser_page, readonly_server  # noqa: F401


def test_a_state_view_reached_from_the_state_legislature_view_draws_its_races(browser_page, readonly_server):
    page = browser_page
    page.goto(readonly_server + '/?office=STATE_LEGISLATIVE', wait_until='domcontentloaded')
    page.wait_for_function('typeof enterStateLegislative==="function" && typeof nationalGeojson!=="undefined" && nationalGeojson')
    page.evaluate("enterStateLegislative('26','Michigan',{})")
    page.wait_for_function('sleg.active')
    page.evaluate("enterStateView('48','Texas','SENATE')")
    page.wait_for_function('!sleg.active && document.querySelector("#race-list li[data-race-id]")')
    page.evaluate("enterStateLegislative('26','Michigan',{})")
    page.evaluate("currentNationalOfficeType='HOUSE'; enterHouseView('48','Texas')")
    page.wait_for_function('!sleg.active && document.querySelectorAll("#district-list li").length>30')
    assert not page.errors


def test_switching_office_before_the_list_arrives_still_draws_it(browser_page, readonly_server):
    page = browser_page
    page.goto(readonly_server + '/?office=SENATE', wait_until='domcontentloaded')
    page.wait_for_function('typeof enterStateView==="function" && nationalLayer.selectAll("path").size()>40')
    page.evaluate('''() => {
      const original = window.fetch;
      window.fetch = (...args) => String(args[0]).endsWith('/api/state/26/races')
        ? new Promise(resolve => { window.releaseList = () => resolve(original(...args)); }) : original(...args);
      enterStateView('26', 'Michigan', 'SENATE');
      switchStateOfficeType('GOVERNOR');
    }''')
    assert page.evaluate('raceListEl.textContent.includes("Loading elections")')
    page.evaluate('releaseList()')
    page.wait_for_function('currentOfficeType==="GOVERNOR" && document.querySelector("#race-list li[data-race-id]")')
    assert not page.errors
