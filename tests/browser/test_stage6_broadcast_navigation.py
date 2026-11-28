"""Stage 6 of CODEBASE_AUDIT.md (A08/A15): a broadcast display must keep fullscreen while the controller navigates the map, and a paused display must have
working local controls. Real two-browser-context tests (display = desktop pointer, controller = touch pointer) against a live server."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")


@pytest.fixture()
def pair(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        display_ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        control_ctx = browser.new_context(viewport={"width": 1024, "height": 768}, has_touch=True, is_mobile=True)
        display, control = display_ctx.new_page(), control_ctx.new_page()
        display.errors, control.errors = [], []
        display.on("pageerror", lambda e: display.errors.append(str(e)))
        control.on("pageerror", lambda e: control.errors.append(str(e)))
        for pg in (display, control):
            pg.goto(server + "/")
            pg.wait_for_function("typeof enterUnitedStatesFromWorld === 'function' && showingWorld === true", timeout=60000)
            pg.wait_for_timeout(3000)
        display.click("#settings-btn")                                   # Broadcasting lives in the settings menu
        display.click("#remote-toggle-btn")
        display.wait_for_function("!!sessionStorage.getItem('electionTerminalRemoteDisplayRoom')", timeout=15000)
        code = display.evaluate("sessionStorage.getItem('electionTerminalRemoteDisplayRoom')")
        control.goto(server + "/?remote=" + code)                        # a second device joins by the pairing link (the QR code), not by the toggle
        control.wait_for_function("typeof enterUnitedStatesFromWorld === 'function' && showingWorld === true", timeout=60000)
        control.wait_for_function("sessionStorage.getItem('electionTerminalRemoteControlRoom') !== null", timeout=30000)
        control.wait_for_timeout(2500)
        assert display.evaluate("sessionStorage.getItem('electionTerminalRemoteDisplayRoom')") == control.evaluate("sessionStorage.getItem('electionTerminalRemoteControlRoom')")
        yield display, control
        browser.close()


def toggle_broadcasting(page):
    """The Broadcasting control lives in the settings menu: open it, then press the control."""
    page.click("#settings-btn")
    page.click("#remote-toggle-btn")


def open_state(control, abbr="MI"):
    """The controller enters the U.S. map and clicks a state, as a person would."""
    control.evaluate("enterUnitedStatesFromWorld()")
    control.wait_for_function("document.querySelectorAll('path.state-path').length > 40", timeout=30000)
    control.wait_for_timeout(1500)
    control.evaluate(f"""() => {{ const p = [...document.querySelectorAll('path.state-path')].find(x => x.__data__.properties.abbr === '{abbr}');
        p.dispatchEvent(new MouseEvent('click', {{bubbles: true}})); }}""")
    control.wait_for_function("currentStateFips !== null && mode === 'state'", timeout=30000)
    control.wait_for_timeout(2500)


# A08 -- the display used to reload on every controller navigation, which leaves fullscreen.
def test_a08_display_keeps_fullscreen_while_the_controller_navigates(pair):
    display, control = pair
    display.click("#fullscreen-btn")                                   # a real user gesture
    display.wait_for_function("!!document.fullscreenElement", timeout=10000)
    display.evaluate("window.__sameDocument = 12345")                  # survives only if the page is never reloaded
    open_state(control)
    display.wait_for_timeout(4000)
    assert display.evaluate("window.__sameDocument") == 12345, "the display reloaded its page"
    assert display.evaluate("!!document.fullscreenElement"), "fullscreen was lost"
    assert display.evaluate("window.location.pathname").startswith("/state/26")
    assert "state-mode" in display.evaluate("document.getElementById('app-layout').className")      # the mirrored view is the state map
    assert display.errors == [] and control.errors == []


def test_a08_explicit_fullscreen_off_stays_off_and_navigation_still_works(pair):
    display, control = pair
    display.click("#fullscreen-btn")
    display.wait_for_function("!!document.fullscreenElement", timeout=10000)
    display.click("#fullscreen-btn")                                   # the user turns it off again
    display.wait_for_function("!document.fullscreenElement", timeout=10000)
    open_state(control)
    display.wait_for_timeout(3000)
    assert display.evaluate("!document.fullscreenElement")
    assert display.evaluate("window.location.pathname").startswith("/state/26")


# A15 -- after pausing, the mirrored controls were inert copies.
def test_a15_paused_display_has_working_local_controls(pair):
    display, control = pair
    open_state(control)
    display.wait_for_timeout(3000)
    toggle_broadcasting(display)                                # pause the display
    display.wait_for_timeout(4000)
    assert display.evaluate("sessionStorage.getItem('electionTerminalRemoteDisplayRoom')")        # still its room: paused, not stopped
    display.click("#back-button")                                      # a visible local control
    display.wait_for_timeout(3000)
    assert display.evaluate("mode") == "national"
    assert display.errors == []


def test_a15_resuming_a_paused_display_follows_the_controller_again(pair):
    display, control = pair
    open_state(control)
    display.wait_for_timeout(2500)
    toggle_broadcasting(display)                                # pause
    display.wait_for_timeout(3500)
    toggle_broadcasting(display)                                # resume
    display.wait_for_timeout(3000)
    control.evaluate("backToWorldMap()")
    control.wait_for_timeout(1500)
    control.evaluate("enterUnitedStatesFromWorld()")
    control.wait_for_timeout(3500)
    assert display.evaluate("window.location.pathname + window.location.search") == "/?office=SENATE"      # following the controller again
    assert display.errors == []


# A15 (the audited case) -- a COUNTRY view has no URL, so the paused display used to keep a mirrored Back button with nothing behind it.
def test_a15_paused_display_on_a_country_view_has_working_local_controls(pair):
    display, control = pair
    control.evaluate("enterNepalFromWorld()")
    control.wait_for_timeout(5000)
    display.wait_for_timeout(2500)
    assert "nepal-mode" in display.evaluate("document.getElementById('app-layout').className")        # mirrored
    display.evaluate("window.__sameDocument = 777")
    toggle_broadcasting(display)                                # pause
    display.wait_for_timeout(5000)
    assert display.evaluate("window.__sameDocument") == 777, "pausing reloaded the display"          # rebuilt in the same document
    assert display.evaluate("[mode, activeCountryMap, showingWorld]") == ["country", "nepal", False]
    display.click("#back-button")                                      # was inert: nothing in the page's own state matched what was shown
    display.wait_for_timeout(3000)
    assert display.evaluate("showingWorld") is True
    assert display.errors == []
