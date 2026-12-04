"""Real database, read-only browser checks for Swing Maps and broadcasting."""

import json
from urllib.parse import urljoin

import pytest

from tests.browser.test_metternich import browser as browser


@pytest.fixture
def page(browser, server):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    tab = context.new_page()
    errors = []
    tab.on("pageerror", lambda error: errors.append(str(error)))
    tab.goto(server + "/?office=SWING_MAP", wait_until="domcontentloaded")
    tab.wait_for_function('window.SwingMaps && nationalLayer.selectAll("path").size() >= 50')
    yield tab
    context.close()
    assert not errors


def texas(page):
    # Dispatch through the state's real bound click handler and zoom handoff.
    page.evaluate('nationalLayer.selectAll("path").filter(d=>d.properties.fips==="48").dispatch("click")')
    page.wait_for_function('document.getElementById("swing-status").textContent.includes("254/254")', timeout=60000)


def test_neutral_national_then_county_arrows_and_hover(page):
    assert page.locator('#nav-dropdown-dataviz a[data-office="SWING_MAP"]').count() == 1
    assert page.locator('#nav-dropdown-election a[data-office="SWING_MAP"]').count() == 0
    assert page.evaluate('new Set(nationalLayer.selectAll("path").nodes().map(p=>p.getAttribute("fill"))).size') == 1
    assert page.locator(".swing-arrow").count() == 0
    texas(page)
    assert page.locator(".swing-shape").count() == 254
    assert page.locator(".swing-arrow").count() > 0
    assert page.locator("#swing-key").is_visible()
    assert not page.locator("#race-selector").is_visible()
    assert not page.locator("#cities-legend").is_visible()
    page.locator(".swing-shape").first.dispatch_event("pointermove", {"pageX": 400, "pageY": 400})
    assert page.locator(".map-tooltip").is_visible()
    assert "2024 President" in page.locator(".map-tooltip").inner_text()
    assert "2026 general trend" in page.locator(".map-tooltip").inner_text()
    assert "not unique voters" in page.locator(".map-tooltip").inner_text()
    assert page.locator("#swing-controls select").count() == 0
    assert "swingRace" not in page.url
    assert "pp toward" in page.locator(".map-tooltip").inner_text()


PILLARS = 'Object.keys(JSON.parse(document.getElementById("population3d")?.getAttribute("data-scene") || "{}").units || {}).length'


def test_general_back_and_history_without_race_selection(page):
    texas(page)
    assert page.locator("#swing-race").count() == 0
    page.locator("#swing-back").click()
    page.wait_for_function('!SwingMaps.active && mode === "national"')
    page.wait_for_function('document.querySelectorAll(".swing-shape").length === 0')
    assert not page.locator("#swing-key").is_visible()
    page.go_back()
    page.wait_for_function('SwingMaps.active && document.getElementById("swing-status").textContent.includes("254/254")')
    assert page.locator("path.swing-shape").count() == 254


def test_swing_map_stands_up_in_3d(page):
    texas(page)
    page.locator('#swing-controls [data-swing-view="POPULATION3D"]').click()
    page.wait_for_function(PILLARS + " === 254", timeout=60000)
    page.locator('#swing-controls [data-swing-view="GEOGRAPHIC"]').click()
    page.wait_for_function('!document.getElementById("population3d")')
    assert page.locator("path.swing-shape").first.is_visible()


def test_bookmark_township_and_alaska_geometry_and_resize(page, server):
    for fips, name, label in [("23", "Maine", "Township"), ("33", "New Hampshire", "Township"), ("02", "Alaska", "State House district")]:
        page.goto(server + f"/state/{fips}?office=SWING_MAP&year=2026", wait_until="domcontentloaded")
        page.wait_for_function('document.querySelector(".swing-shape") && document.getElementById("swing-status").textContent.includes("mapped")', timeout=60000)
        assert name in page.locator("#topbar-state-name").inner_text()
        assert label.lower() in page.locator("#swing-key").inner_text().lower()
        if fips == "02":
            assert page.locator(".swing-shape").count() == 40
        page.set_viewport_size({"width": 1024, "height": 768})
        page.wait_for_timeout(500)
        assert page.locator(".swing-shape").first.bounding_box()
        page.set_viewport_size({"width": 1440, "height": 1000})


def test_exit_to_other_office_releases_swing_state_and_keeps_fullscreen(page):
    texas(page)
    page.locator("#fullscreen-btn").click()
    page.wait_for_function("!!document.fullscreenElement")
    page.locator('#national-office-toggle a[data-office="SENATE"]').dispatch_event("click")
    page.wait_for_function('!SwingMaps.active && currentNationalOfficeType === "SENATE"')
    assert not page.locator("#swing-controls").is_visible()
    page.wait_for_function('document.querySelectorAll(".swing-shape").length === 0')
    assert page.evaluate("!!document.fullscreenElement")
    page.evaluate('MetternichNavigation.navigate("/state/48?office=SWING_MAP&year=2026")')
    page.wait_for_function('SwingMaps.active && document.getElementById("swing-status").textContent.includes("254/254")')
    assert page.evaluate("!!document.fullscreenElement")


def test_snapshot_refresh_updates_without_accumulating_and_stops_when_left(page):
    texas(page)
    current = json.loads(page.locator(".swing-shape").first.get_attribute("data-swing-info"))
    url = "/api/swing/48/trend"
    data = page.request.get(urljoin(page.url, url)).json()
    data["version"] = "test-version"
    data["units"][0]["swing_pp"] = 8.0
    page.route("**" + url, lambda route: route.fulfill(json=data))
    page.clock.install()
    page.clock.fast_forward(30001)
    page.wait_for_function('JSON.parse(document.querySelector(".swing-shape").getAttribute("data-swing-info")).swing_pp === 8')
    assert page.locator(".swing-shape").count() == 254
    assert current["swing_pp"] != 8
    page.locator("#swing-back").click()
    page.wait_for_function("!SwingMaps.active")
    requests = []
    page.on("request", lambda request: requests.append(request.url) if "/api/swing/" in request.url else None)
    page.clock.fast_forward(60001)
    assert requests == []


def test_house_only_state_has_one_general_trend_with_labeled_indicators(page, server):
    page.goto(server + "/state/53?office=SWING_MAP&year=2026", wait_until="domcontentloaded")
    page.wait_for_function('document.getElementById("swing-status").textContent.includes("mapped")', timeout=60000)
    assert page.locator("#swing-controls select").count() == 0
    page.wait_for_function(
        'Array.from(document.querySelectorAll(".swing-shape")).some(p=>JSON.parse(p.getAttribute("data-swing-info")).current?.basis !== "local" && JSON.parse(p.getAttribute("data-swing-info")).current)'
    )
    page.evaluate("""()=>{
        const p=Array.from(document.querySelectorAll(".swing-shape")).find(p=>{
          const row=JSON.parse(p.getAttribute("data-swing-info"));return row.current && row.current.basis!=="local";
        });p.dispatchEvent(new PointerEvent("pointermove",{bubbles:true,clientX:400,clientY:400}));
    }""")
    assert "House indicator" in page.locator(".map-tooltip").inner_text()
    assert "not an exact local election result" in page.locator(".map-tooltip").inner_text()
    assert "swingRace" not in page.url


def test_broadcast_mirrors_swing_controls_and_hover_without_leaving_fullscreen(browser, server):
    display_context = browser.new_context(viewport={"width": 1440, "height": 1000})
    controller_context = browser.new_context(viewport={"width": 1024, "height": 768}, has_touch=True, is_mobile=True)
    try:
        display, controller = display_context.new_page(), controller_context.new_page()
        for tab in (display, controller):
            tab.goto(server + "/", wait_until="domcontentloaded")
            tab.wait_for_function("window.MetternichNavigation && worldGeojson", timeout=60000)
        if not display.locator("#remote-toggle-btn").is_visible():
            display.locator("#settings-btn").click()
        display.locator("#remote-toggle-btn").click()
        display.wait_for_function('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")')
        if not controller.locator("#remote-toggle-btn").is_visible():
            controller.locator("#settings-btn").click()
        controller.locator("#remote-toggle-btn").click()
        controller.wait_for_function('sessionStorage.getItem("electionTerminalRemoteControlRoom")')
        display.locator("#fullscreen-btn").click()
        display.wait_for_function("!!document.fullscreenElement")
        controller.evaluate('MetternichNavigation.navigate("/state/48?office=SWING_MAP&year=2026")')
        display.wait_for_function('document.querySelectorAll(".swing-shape").length === 254', timeout=60000)
        controller.wait_for_function('document.querySelectorAll("path.swing-shape").length === 254', timeout=60000)
        controller.evaluate("Population3D.choose(true)")
        display.wait_for_function(PILLARS + " === 254", timeout=60000)
        controller.evaluate("Population3D.choose(false)")
        display.wait_for_function('!document.getElementById("population3d")', timeout=30000)
        assert display.locator("#swing-controls select").count() == 0
        display.locator(".swing-shape").first.dispatch_event("pointermove", {"pageX": 200, "pageY": 300})
        assert "2024 President" in display.locator(".map-tooltip").inner_text()
        assert "2026 general trend" in display.locator(".map-tooltip").inner_text()
        assert display.evaluate("!!document.fullscreenElement")
    finally:
        display_context.close()
        controller_context.close()
