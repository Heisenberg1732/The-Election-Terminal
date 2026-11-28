"""Browser navigation and microphone lifecycle using a simulated recognizer.

Use ELECTION_TEST_SERVER_URL for an isolated no-lifespan server and DB copy.
The tests never record the user's actual microphone or play real audio.
"""

from urllib.parse import parse_qs, urlsplit

import httpx
from playwright.sync_api import sync_playwright
import pytest

from conftest import CHROME

FAKE_MIC = """
sessionStorage.setItem('metternich:pause-seconds','4');
window.micStarts = 0; window.spokenReplies = 0; window.audioUnlocks = 0;
class FakeRecognition {
  constructor() { window.fakeRecognition = this; this.results=[]; }
  start() { this.results=[]; window.micStarts++; setTimeout(() => this.onstart?.(), 0); }
  abort() { setTimeout(() => this.onend?.(), 0); }
  emit(text, final=true, alternatives=[]) {
    const row = [{transcript:text}, ...alternatives.map(transcript=>({transcript}))]; row.isFinal = final;
    const index=this.results.length && !this.results.at(-1).isFinal ? this.results.length-1:this.results.length;
    this.results[index]=row;this.onresult?.({resultIndex:index,results:this.results});
  }
}
window.SpeechRecognition = FakeRecognition;
window.AudioContext = class {
  constructor() { this.state = 'suspended'; this.destination = {}; }
  resume() { window.audioUnlocks++; this.state = 'running'; return Promise.resolve(); }
  close() { this.state = 'closed'; return Promise.resolve(); }
  decodeAudioData() { return Promise.resolve({}); }
  createBufferSource() { return {
    connect() {}, start() { window.spokenReplies++; this.timer=setTimeout(()=>this.onended?.(),300); },
    stop() { clearTimeout(this.timer); this.onended?.(); }
  }; }
};
window.Audio = class extends EventTarget {
  play() { window.spokenReplies++; setTimeout(() => this.onended?.(), 300); return Promise.resolve(); }
  pause() {}
};
"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(browser, server):
    if httpx.get(server + '/api/metternich/capabilities', timeout=20).status_code == 404:
        pytest.skip('Metternich is disabled; explicitly enable it on the test server to exercise the archived assistant.')
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    context.add_init_script(FAKE_MIC)
    page = context.new_page()
    page.route("**/fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**/fonts.gstatic.com/**", lambda route: route.abort())
    page.route("**/api/metternich/speech", lambda route: route.fulfill(status=200, content_type="audio/wav", body=b"RIFFtest"))
    page.goto(server + "/", wait_until="domcontentloaded")
    page.wait_for_function('window.MetternichNavigation && document.getElementById("metternich-voice-info").textContent.length > 0')
    yield page
    context.close()


def open_panel(page):
    page.locator("#metternich-btn").click()
    page.locator("#metternich-panel").wait_for(state="visible")


def command(page, text):
    page.locator("#metternich-command").fill(text)
    page.locator("#metternich-form button").click()


def test_opt_in_and_exact_example_navigate_in_place(page, server):
    assert page.evaluate("window.micStarts") == 0
    open_panel(page)
    page.locator("#metternich-spoken").uncheck()
    result = httpx.post(server + "/api/metternich/command", json={"text": "show 2026 South Carolina Senate results"}, timeout=20).json()
    rid = int(parse_qs(urlsplit(result["action"]["path"]).query)["race"][0])
    page.evaluate('window.documentMarker = "same-document"')
    command(page, "Metternich, pull up the 2026 U.S. Senate results from South Carolina")
    page.wait_for_function('(id) => currentStateFips === "45" && selectedRaceId === id', arg=rid, timeout=45000)
    assert page.evaluate("window.documentMarker") == "same-document"
    assert page.evaluate("window.micStarts") == 0
    assert "Opening" in page.locator("#metternich-message").inner_text()
    assert page.locator("#metternich-panel").is_visible()


def test_wake_word_required_and_own_speech_ignored(page):
    sent = []
    page.on("request", lambda r: sent.append(r.post_data) if r.url.endswith("/api/metternich/command") else None)
    open_panel(page)
    page.locator("#metternich-listen").click()
    page.wait_for_function("window.micStarts > 0")
    page.evaluate('fakeRecognition.emit("show New Zealand")')
    page.wait_for_timeout(600)
    assert sent == []
    page.evaluate('fakeRecognition.emit("Metternich, show New Zealand")')
    page.wait_for_function('activeCountryMap === "nz" && window.spokenReplies > 0', timeout=45000)
    page.evaluate('fakeRecognition.emit("Metternich, show Texas")')
    assert len(sent) == 1  # suppressed while Metternich's acknowledgement plays
    page.wait_for_timeout(900)
    page.locator("#metternich-listen").click()
    assert page.locator("#metternich-listen").get_attribute("aria-pressed") == "false"
    before = len(sent)
    page.evaluate('fakeRecognition.emit("Metternich show Texas")')
    page.wait_for_timeout(600)
    assert len(sent) == before


def test_calendar_and_existing_map_controls(page):
    open_panel(page)
    page.locator("#metternich-spoken").uncheck()
    command(page, "open the calendar")
    page.locator("#calendar-overlay").wait_for(state="visible")
    page.keyboard.press("Escape")
    # Typing is usable without a speech recognizer or microphone permission.
    assert page.evaluate("window.micStarts") == 0


@pytest.mark.parametrize("wake,final", [("Metternich", True), ("Hey assistant", True), ("Assistant", False), ("Met er nick", True), ("Matternick", True), ("Hey Matter Nick", False)])
def test_wake_acknowledges_then_accepts_request_with_panel_closed(page, wake, final):
    sent = []
    page.on("request", lambda r: sent.append(r.post_data) if r.url.endswith("/api/metternich/command") else None)
    open_panel(page)
    # Wake replies stay audible even if the user previously muted command answers.
    page.locator("#metternich-spoken").uncheck()
    page.locator("#metternich-listen").click()
    page.wait_for_function("window.micStarts > 0")
    page.locator("#metternich-close").click()
    page.evaluate("([wake,final]) => fakeRecognition.emit(wake,final)", [wake, final])
    page.wait_for_function("window.spokenReplies === 1")
    page.wait_for_function('document.getElementById("metternich-status").textContent === "Listening for your request…"')
    assert sent == []  # A wake alone does not reach the command backend.
    assert page.locator("#metternich-panel").is_hidden()
    assert page.locator("#metternich-indicator").is_visible()
    assert page.evaluate("window.audioUnlocks") > 0
    page.evaluate('fakeRecognition.emit("open the calendar")')
    page.locator("#calendar-overlay").wait_for(state="visible")
    assert len(sent) == 1
    assert page.locator("#metternich-panel").is_hidden()
    page.keyboard.press("Escape")
    page.evaluate('fakeRecognition.emit("open the calendar")')
    page.wait_for_timeout(400)
    assert len(sent) == 1  # The next interaction needs a wake phrase again.


def test_interim_command_is_not_executed_and_wake_is_not_repeated(page):
    sent = []
    page.on("request", lambda r: sent.append(r.post_data) if r.url.endswith("/api/metternich/command") else None)
    open_panel(page)
    page.locator("#metternich-listen").click()
    page.wait_for_function("window.micStarts > 0")
    page.locator("#metternich-close").click()
    page.evaluate('fakeRecognition.emit("Hey assistant",false)')
    page.wait_for_timeout(150)
    page.evaluate('fakeRecognition.emit("Hey assistant, open the calendar",false)')
    page.wait_for_timeout(750)
    assert sent == []
    assert page.evaluate("window.spokenReplies") == 0
    page.evaluate('fakeRecognition.emit("Hey assistant, open the calendar")')
    page.locator("#calendar-overlay").wait_for(state="visible")
    page.wait_for_function("window.spokenReplies === 1")
    assert len(sent) == 1
    assert page.locator("#metternich-panel").is_hidden()


def test_only_wake_phrases_activate_and_alternate_name_can_be_recognized(page):
    open_panel(page)
    page.locator("#metternich-listen").click()
    page.wait_for_function("window.micStarts > 0")
    page.locator("#metternich-close").click()
    for text in ("open the calendar", "computer", "my assistant is useful", "assistantship", "we discussed Metternich yesterday"):
        page.evaluate("text => fakeRecognition.emit(text)", text)
    page.wait_for_timeout(400)
    assert page.evaluate("window.spokenReplies") == 0
    page.evaluate('fakeRecognition.emit("Metternit",true,["Metternich"])')
    page.wait_for_function("window.spokenReplies === 1")
    # A final duplicate emitted during the acknowledgement cannot wake twice.
    page.evaluate('fakeRecognition.emit("Metternich")')
    page.wait_for_timeout(600)
    assert page.evaluate("window.spokenReplies") == 1


def test_voice_survives_full_page_navigation_without_reopening_console(page, server):
    open_panel(page)
    page.locator("#metternich-listen").click()
    page.wait_for_function("window.micStarts > 0")
    page.locator("#metternich-close").click()
    for path in ("/faq", "/polls"):
        page.goto(server + path, wait_until="domcontentloaded")
        page.wait_for_function("window.micStarts > 0")
        assert page.locator("#metternich-panel").is_hidden()
        page.evaluate('fakeRecognition.emit("Hey assistant")')
        page.wait_for_function("window.spokenReplies === 1")
        page.wait_for_function('document.getElementById("metternich-status").textContent === "Listening for your request…"')
        page.evaluate('fakeRecognition.emit("open the calendar")')
        page.locator("#calendar-overlay").wait_for(state="visible")
        assert page.locator("#metternich-panel").is_hidden()


def test_failed_local_audio_falls_back_to_browser_and_permission_error_is_visible(page):
    page.route("**/api/metternich/speech", lambda route: route.fulfill(status=503, body="unavailable"))
    page.evaluate("""() => {
      window.SpeechSynthesisUtterance = class { constructor(text) { this.text=text; } };
      Object.defineProperty(window,'speechSynthesis',{configurable:true,value:{
        getVoices:()=>[], cancel:()=>{}, speak:u=>{window.spokenReplies++;setTimeout(()=>u.onend(),300);}
      }});
    }""")
    open_panel(page)
    page.locator("#metternich-listen").click()
    page.wait_for_function("window.micStarts > 0")
    page.locator("#metternich-close").click()
    page.evaluate('fakeRecognition.emit("Assistant")')
    page.wait_for_function("window.spokenReplies === 1")
    page.wait_for_function('document.getElementById("metternich-status").textContent === "Listening for your request…"')
    page.evaluate('fakeRecognition.onerror({error:"not-allowed"})')
    assert page.locator("#metternich-listen").get_attribute("aria-pressed") == "false"
    assert "permission" in page.locator("#metternich-indicator").inner_text()
    assert page.locator("#metternich-panel").is_hidden()


def test_unsupported_browser_has_typed_fallback(browser, server):
    context = browser.new_context()
    context.add_init_script("window.SpeechRecognition = undefined; window.webkitSpeechRecognition = undefined;")
    page = context.new_page()
    page.goto(server + "/faq", wait_until="domcontentloaded")
    open_panel(page)
    page.locator("#metternich-listen").click()
    assert "type commands" in page.locator("#metternich-message").inner_text()
    page.locator("#metternich-spoken").uncheck()
    command(page, "help")
    page.wait_for_function('document.getElementById("metternich-message").textContent.includes("poll grades")')
    context.close()


def test_destinations_override_state_and_year_and_keep_document_fullscreen(page, server):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    open_panel(page)
    page.locator("#metternich-spoken").uncheck()
    page.evaluate('window.assistantNavigationMarker="original-document"')
    page.locator("#fullscreen-btn").click()
    command(page, "show the 2026 South Carolina Senate results")
    page.wait_for_function('currentStateFips === "45" && selectedRaceId === 1931', timeout=45000)
    command(page, "switch to the 2027 Kentucky election")
    page.wait_for_function('worldYear === 2027 && usElectionYear === 2027 && currentStateFips === "21" && currentOfficeType === "GOVERNOR"', timeout=45000)
    races = httpx.get(server + "/api/state/21/races", headers={"X-Election-Year": "2027"}, timeout=30).json()
    primary = next(r for r in races if r["office_type"] == "GOVERNOR" and r["election_type"] == "PRIMARY" and r["party"] == "REP")
    command(page, "show the 2027 Kentucky Republican governor primary results")
    page.wait_for_function('(id) => currentStateFips === "21" && selectedRaceId === id && usElectionYear === 2027', arg=primary["id"], timeout=45000)
    command(page, "switch to the 2027 Canadian election")
    page.wait_for_function('activeCountryMap === "shell2027can" && worldYear === 2027', timeout=45000)
    assert page.evaluate("MetternichNavigation.context().country_iso3") == "CAN"
    command(page, "switch to the French presidential election")
    page.wait_for_function('activeCountryMap === "france" && worldYear === 2027', timeout=45000)
    assert page.evaluate('nationalShellLayer.style("display")') == "none"
    command(page, "show the 2026 South Carolina Senate results")
    page.wait_for_function('currentStateFips === "45" && selectedRaceId === 1931 && usElectionYear === 2026 && worldYear === 2026', timeout=45000)
    assert page.evaluate("window.assistantNavigationMarker") == "original-document"
    assert page.evaluate("!!document.fullscreenElement")
    assert not page.locator("#app-layout").evaluate('(el) => el.classList.contains("france-mode")')
    assert errors == []


def test_requested_year_and_state_survive_navigation_from_nonmap_page(page, server):
    page.goto(server + "/faq", wait_until="domcontentloaded")
    open_panel(page)
    page.locator("#metternich-spoken").uncheck()
    command(page, "show the 2027 Kentucky election")
    page.wait_for_function('window.MetternichNavigation && worldYear === 2027 && usElectionYear === 2027 && currentStateFips === "21" && currentOfficeType === "GOVERNOR"', timeout=45000)
    page.wait_for_url("**/state/21?year=2027")
    assert "year=2027" in page.url
    assert page.evaluate('sessionStorage.getItem("metternich:pending")') is None


def test_laptop_voice_drives_controller_without_losing_display_fullscreen(browser, server):
    display_context = browser.new_context(viewport={"width": 1440, "height": 1000})
    controller_context = browser.new_context(viewport={"width": 1024, "height": 768}, has_touch=True, is_mobile=True)
    for context in (display_context, controller_context):
        context.add_init_script(FAKE_MIC)
    display, controller = display_context.new_page(), controller_context.new_page()
    errors = []
    for page in (display, controller):
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/fonts.googleapis.com/**", lambda route: route.abort())
        page.route("**/fonts.gstatic.com/**", lambda route: route.abort())
        page.goto(server + "/", wait_until="domcontentloaded")
        page.wait_for_function("window.MetternichRunRemoteAction && window.MetternichNavigation && worldGeojson", timeout=60000)
    display.locator("#settings-btn").click()                          # Broadcasting lives in the settings menu
    display.locator("#remote-toggle-btn").click()
    display.wait_for_function('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")')
    # A second device joins by the pairing link (the QR code), not by pressing the toggle.
    controller.goto(server + "/?remote=" + display.evaluate('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")'), wait_until="domcontentloaded")
    controller.wait_for_function("window.MetternichRunRemoteAction && window.MetternichNavigation && worldGeojson", timeout=60000)
    controller.wait_for_function('sessionStorage.getItem("electionTerminalRemoteControlRoom")')
    display.wait_for_function("!document.getElementById('remote-qr-modal')", timeout=15000)       # the pairing dialog closes itself once the controller has joined
    display.locator("#fullscreen-btn").click()
    display.wait_for_function("!!document.fullscreenElement")
    display.evaluate("window.metternichDocumentMarker=123")
    open_panel(display)
    display.locator("#metternich-spoken").uncheck()
    display.locator("#metternich-listen").click()
    display.wait_for_function("window.micStarts>0")
    display.evaluate('fakeRecognition.emit("Metternich, show the 2026 Senate results from South Carolina")')
    controller.wait_for_function('currentStateFips === "45" && selectedRaceId === 1931', timeout=60000)
    display.wait_for_function('location.pathname === "/state/45"', timeout=30000)
    assert display.evaluate("window.metternichDocumentMarker") == 123
    assert display.evaluate("!!document.fullscreenElement")
    assert display.locator("#metternich-listen").get_attribute("aria-pressed") == "true"
    assert controller.evaluate("window.micStarts") == 0
    assert controller.evaluate("window.spokenReplies") == 0
    assert errors == []
    display_context.close()
    controller_context.close()
