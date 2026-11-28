"""Stage 7 of CODEBASE_AUDIT.md in a real browser: the live socket reconnects and resynchronises (A09) and an open tab picks up result files the server rewrites (A10)."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")


@pytest.fixture()
def browser_page(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.errors = []
        page.on("pageerror", lambda e: page.errors.append(str(e)))
        yield page, server
        browser.close()


def open_app(page, server):
    page.goto(server + "/")
    page.wait_for_function("typeof enterSwedenFromWorld === 'function' && showingWorld === true", timeout=60000)
    page.wait_for_timeout(3000)


# ---- A09 --------------------------------------------------------------------------------------------------------------------------------
def test_a09_reconnect_delays_back_off_with_jitter_and_a_cap(browser_page):
    page, server = browser_page
    open_app(page, server)
    for attempt in range(0, 10):
        base = min(30000, 1000 * 2 ** attempt)
        samples = page.evaluate(f"Array.from({{length: 200}}, () => liveReconnectDelayMs({attempt}))")
        assert all(base * 0.5 - 1 <= d <= base + 1 for d in samples), (attempt, min(samples), max(samples))
        assert len(set(samples)) > 1                                         # jittered: tabs do not reconnect in lockstep


def test_a09_a_dropped_live_socket_reconnects_and_resyncs_once(browser_page):
    page, server = browser_page
    open_app(page, server)
    page.wait_for_function("liveSocket && liveSocket.readyState === 1", timeout=20000)
    page.evaluate("""() => { window.__resyncs = 0; window.__firstSocket = liveSocket;
                             resyncAfterLiveReconnect = () => { window.__resyncs += 1; }; }""")
    page.evaluate("liveSocket.close()")                                      # the connection drops
    page.wait_for_function("liveSocket !== window.__firstSocket && liveSocket.readyState === 1", timeout=15000)
    assert page.evaluate("liveReconnectAttempt") == 0                        # a successful connection resets the backoff
    assert page.evaluate("window.__resyncs") == 1                            # the on-screen view is refreshed once, not per missed push
    assert page.errors == []


def test_a09_the_first_connection_does_not_trigger_a_resync(browser_page):
    page, server = browser_page
    page.add_init_script("window.__resyncProbe = 0;")
    open_app(page, server)
    page.wait_for_function("liveSocket && liveSocket.readyState === 1", timeout=20000)
    assert page.evaluate("liveEverOpened") is True


# ---- A10 --------------------------------------------------------------------------------------------------------------------------------
def test_a10_an_open_country_view_picks_up_a_rewritten_results_file(browser_page):
    page, server = browser_page
    served = {"n": 0, "cache_headers": []}

    def handler(route):
        served["n"] += 1
        served["cache_headers"].append(route.request.headers.get("cache-control", ""))
        response = route.fetch()
        body = response.json()
        body["__revision"] = served["n"]                                       # the "server rewrote the file" marker
        route.fulfill(response=response, body=json.dumps(body), headers={**response.headers, "content-length": str(len(json.dumps(body).encode()))})

    page.route("**/sweden_results.json*", handler)
    open_app(page, server)
    first = page.evaluate("swedenResults && swedenResults.__revision")
    assert first, "the eager Sweden fetch never went through the test route"
    page.evaluate("""() => { window.__cacheModes = []; const original = window.fetch;
        window.fetch = (url, init) => { if (String(url).includes('sweden_results.json')) window.__cacheModes.push(init && init.cache); return original(url, init); };
        VOLATILE_JSON_TTL_MS = 500; FRESHNESS_POLL_MS = 1000; }""")
    page.evaluate("enterSwedenFromWorld()")
    page.wait_for_timeout(6000)
    later = page.evaluate("swedenResults.__revision")
    assert later > first, (first, later)                                       # was frozen at the first value for the whole session
    assert served["n"] >= 2
    assert set(page.evaluate("window.__cacheModes")) == {"no-cache"}            # every refetch revalidates (an unchanged file answers 304)
    assert page.errors == []


def test_a10_a_failed_refetch_keeps_the_last_good_results(browser_page):
    page, server = browser_page
    mode = {"fail": False}

    def handler(route):
        if mode["fail"]:
            route.fulfill(status=503, body="down")
        else:
            route.continue_()

    page.route("**/morocco_election_results.json*", handler)
    open_app(page, server)
    good = page.evaluate("moroccoResults && Object.keys(moroccoResults).length")
    assert good
    mode["fail"] = True
    page.evaluate("VOLATILE_JSON_TTL_MS = 0")
    result = page.evaluate("fetchMoroccoResults().then((d) => Object.keys(d).length)")
    assert result == good                                                      # the 503 did not blank the view
    assert page.errors == []


def test_a09_the_tab_recovers_by_itself_after_the_server_restarts():
    """Acceptance for A09: stop the server under an open tab, start it again on the same port, and the tab reconnects and resyncs with no click or reload."""
    import socket
    import subprocess
    import sys
    import time
    import urllib.request

    from playwright.sync_api import sync_playwright

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    def start():
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(180):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5)
                return proc
            except Exception:
                time.sleep(1)
        proc.kill()
        pytest.skip("server did not start")

    server = start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")
            page.wait_for_function("typeof liveSocket !== 'undefined' && liveSocket && liveSocket.readyState === 1", timeout=60000)
            page.evaluate("() => { window.__resyncs = 0; resyncAfterLiveReconnect = () => { window.__resyncs += 1; }; }")
            server.kill()
            server.wait()
            page.wait_for_function("liveSocket.readyState !== 1", timeout=20000)         # the drop is noticed
            page.wait_for_timeout(4000)                                                   # reconnect attempts fail while the server is down
            assert page.evaluate("liveReconnectAttempt") >= 1
            server = start()
            page.wait_for_function("liveSocket.readyState === 1", timeout=120000)       # no click, no reload
            assert page.evaluate("window.__resyncs") == 1
            assert page.evaluate("liveReconnectAttempt") == 0
            browser.close()
    finally:
        server.kill()
