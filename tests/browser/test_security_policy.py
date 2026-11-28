"""The Content-Security-Policy, ENFORCED, in a real browser (SECURITY_AUDIT.md): the pages load without a single violation, the controls that used
to be inline onclick="" attributes still work, and markup injected into a live page does not run.

Every other browser test ignores the policy (see conftest.py: Playwright's string predicates need eval), so this module is the one that notices a new
inline handler, an eval, or a script, frame or request to another site. It therefore never uses page.wait_for_function with a string."""
import time
from pathlib import Path

import pytest

from tests.browser.conftest import CHROME

pytestmark = pytest.mark.skipif(not Path(CHROME).exists(), reason="Chrome not installed")

LISTENER = """
window.__csp = [];
document.addEventListener('securitypolicyviolation', (e) => window.__csp.push({directive: e.violatedDirective, blocked: e.blockedURI, source: e.sourceFile, line: e.lineNumber}));
"""


@pytest.fixture(scope="module")
def page(server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        context = browser.new_context(viewport={"width": 1440, "height": 850}, bypass_csp=False)        # the policy stays ON in this module
        context.add_init_script(LISTENER)
        yield context.new_page()
        browser.close()


def wait_until(page, expression: str, timeout_ms: int = 30000) -> bool:
    """Polls from outside the page (page.evaluate is allowed by the policy; an in-page string predicate is not)."""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if page.evaluate(expression):
            return True
        page.wait_for_timeout(200)
    return False


def violations(page) -> list:
    return page.evaluate("window.__csp")


def open_map(page, server):
    page.goto(server + "/", wait_until="domcontentloaded")
    assert wait_until(page, "document.querySelectorAll('svg path').length > 100"), "the map did not draw: the page's own scripts are not running"


@pytest.mark.parametrize("path, ready", [
    ("/", "document.querySelectorAll('svg path').length > 100"),
    ("/state/24?year=2026", "document.querySelectorAll('svg path').length > 20"),
    ("/polls/generic-ballot", "document.querySelectorAll('.race-polling-table tbody tr').length > 3"),
    ("/polls/grading", "document.readyState === 'complete'"),
    ("/faq", "document.readyState === 'complete'"),
])
def test_pages_load_under_the_policy_without_a_violation(page, server, path, ready):
    response = page.goto(server + path, wait_until="domcontentloaded")
    assert response.status == 200
    policy = response.headers["content-security-policy"]
    assert "script-src 'self' 'nonce-" in policy and "'unsafe-eval'" not in policy and "script-src 'self' 'unsafe-inline'" not in policy
    assert wait_until(page, ready), f"{path} did not finish drawing under the policy"
    page.wait_for_timeout(2500)                                  # late requests (live socket, ticker, photos)
    assert violations(page) == []


def test_the_controls_work_without_inline_handlers(page, server):
    open_map(page, server)
    page.click("#settings-btn")
    page.click("#remote-toggle-btn")                             # wired in remote_sync.js: the template has no onclick=""
    assert wait_until(page, "!!document.getElementById('remote-qr-modal')", 15000), "the Broadcasting button did nothing"
    page.evaluate("(() => { const all = document.querySelectorAll('#remote-qr-modal .remote-qr-close'); all[all.length - 1].click(); })()")
    assert wait_until(page, "!document.getElementById('remote-qr-modal')", 5000)
    page.evaluate("document.getElementById('remote-toggle-btn').click()")       # broadcasting off again
    page.wait_for_timeout(500)
    page.click("#fullscreen-btn")
    assert wait_until(page, "!!document.fullscreenElement", 5000), "the Fullscreen button did nothing"
    page.evaluate("document.exitFullscreen()")
    page.click("#metternich-btn")
    assert wait_until(page, "getComputedStyle(document.getElementById('metternich-panel')).display !== 'none'", 5000)
    assert violations(page) == []


def test_markup_injected_into_a_live_page_does_not_run(page, server):
    open_map(page, server)
    page.evaluate("""() => {
        window.__x = {};
        document.body.insertAdjacentHTML('beforeend', '<img src="/static/does-not-exist.png" onerror="window.__x.handler = 1">');
        const inline = document.createElement('script'); inline.textContent = 'window.__x.inline = 1'; document.body.appendChild(inline);
        const outside = document.createElement('script'); outside.src = 'https://example.com/x.js'; document.body.appendChild(outside);
        const link = document.createElement('a'); link.href = 'javascript:window.__x.link = 1'; document.body.appendChild(link); link.click();
        const frame = document.createElement('iframe'); frame.src = 'https://example.com/'; document.body.appendChild(frame);
        fetch('https://example.com/collect').then(() => { window.__x.fetch = 1; }).catch(() => { window.__x.fetchRefused = 1; });
        // From a timer, so the calls are the page's own (code evaluated through the debugging connection itself is exempt from the policy).
        setTimeout(() => {
            try { eval('window.__x.eval = 1'); } catch (error) { window.__x.evalRefused = 1; }
            try { new Function('window.__x.fn = 1')(); } catch (error) { window.__x.fnRefused = 1; }
        }, 50);
    }""")
    assert wait_until(page, "window.__x.fetchRefused === 1 && window.__x.evalRefused === 1", 10000)
    ran = page.evaluate("window.__x")
    assert ran == {"fetchRefused": 1, "evalRefused": 1, "fnRefused": 1}, ran       # nothing injected ran; each attempt was refused
    reported = {v["directive"] for v in violations(page)}
    assert {"script-src-attr", "script-src-elem", "connect-src", "frame-src"} <= reported, reported
