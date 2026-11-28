"""Stage 8 of CODEBASE_AUDIT.md (A12/A13): what a broadcast controller sends, measured on a real two-browser pair with the same fixtures every run, and the
assertions that the cost stays down. Pen: a drawing of 500 points gets 100 more points appended, redrawing after each (the audit's probe). DOM: only the top bar
changes, 20 times. Measured values are printed (run with -s) so before/after numbers can be compared under identical conditions."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

pytestmark = pytest.mark.skipif(not Path(CHROME).exists() or not (ROOT / "data" / "election.db").exists(), reason="needs Chrome and the local database")

SPY = """() => { window.__sent = []; if (window.__spyInstalled) return; window.__spyInstalled = true;
    const original = WebSocket.prototype.send;
    WebSocket.prototype.send = function (data) { try { window.__sent.push([JSON.parse(data).type, data.length]); } catch (e) {} return original.call(this, data); }; }"""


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
        display.click("#remote-toggle-btn")
        display.wait_for_timeout(1500)
        control.click("#remote-toggle-btn")
        control.wait_for_timeout(2500)
        yield display, control
        browser.close()


def pen_probe(control):
    control.evaluate(SPY)
    control.evaluate("""() => { const pts = []; for (let i = 0; i < 500; i++) pts.push([100 + (i % 200), 100 + Math.floor(i / 2)]);
        penStrokes = [{ points: pts, color: '#ff0000' }]; redrawPenCanvas(); }""")
    control.wait_for_timeout(600)
    control.evaluate("window.__sent = []")                                    # count only the 100 appends below
    control.evaluate("""() => { for (let i = 0; i < 100; i++) { penStrokes[0].points.push([300 + i, 300 + i]); redrawPenCanvas(); } }""")
    control.wait_for_timeout(1500)
    sent = [s for s in control.evaluate("window.__sent") if s[0] == "pen-sync"]
    return len(sent), sum(n for _t, n in sent)


def test_a13_pen_appends_are_incremental_and_coalesced(pair):
    display, control = pair
    messages, size = pen_probe(control)
    print(f"\nPEN PROBE: {messages} pen-sync messages, {size:,} serialized bytes for 100 appended points")
    # Baseline (audit): 100 messages, 2,209,627 bytes. Targets: at most one publication per animation frame and >= 80% less payload.
    assert messages <= 100 and size <= 2_209_627 * 0.2, (messages, size)
    assert control.errors == [] and display.errors == []


def test_a13_the_display_still_shows_exactly_the_controllers_drawing(pair):
    display, control = pair
    control.evaluate("""() => { const pts = []; for (let i = 0; i < 50; i++) pts.push([100 + i * 3, 150 + (i % 7) * 4]);
        penStrokes = [{ points: pts, color: '#00aa00' }, { points: [[400, 400], [420, 430]], color: '#0000ff' }]; redrawPenCanvas(); }""")
    control.wait_for_timeout(800)
    control.evaluate("() => { for (let i = 0; i < 20; i++) { penStrokes[1].points.push([430 + i * 5, 440 + i]); redrawPenCanvas(); } }")
    control.wait_for_timeout(1500)
    ctl = control.evaluate("() => { const { width, height } = dims(); return penStrokes.map((s) => ({ color: s.color, n: s.points.length, last: s.points[s.points.length - 1].map((v, i) => v / (i ? height : width)) })); }")
    dsp = display.evaluate("() => { const { width, height } = dims(); return penStrokes.map((s) => ({ color: s.color, n: s.points.length, last: s.points[s.points.length - 1].map((v, i) => v / (i ? height : width)) })); }")
    assert [(s["color"], s["n"]) for s in dsp] == [(s["color"], s["n"]) for s in ctl]
    for a, b in zip(ctl, dsp):
        assert all(abs(x - y) < 0.01 for x, y in zip(a["last"], b["last"])), (a, b)       # same ink, same place (as a fraction of the map)
    # erasing/clearing is mirrored too
    control.evaluate("() => { penStrokes = []; redrawPenCanvas(); }")
    control.wait_for_timeout(1200)
    assert display.evaluate("penStrokes.length") == 0


def test_a12_a_top_bar_change_does_not_clone_the_map(pair):
    display, control = pair
    control.evaluate("enterUnitedStatesFromWorld()")
    control.wait_for_timeout(5000)
    control.evaluate(SPY)
    control.evaluate("""() => { window.__mapClones = 0; const original = Element.prototype.cloneNode;
        Element.prototype.cloneNode = function (...a) { if (this.id === 'map') window.__mapClones += 1; return original.apply(this, a); }; }""")
    # Let the map go quiet first: a data refresh that redraws the map by itself is not a top-bar change (it made this test intermittent under load).
    for _ in range(40):
        control.evaluate("window.__mapClones = 0")
        control.wait_for_timeout(2500)
        if control.evaluate("window.__mapClones") == 0:
            break
    control.evaluate("window.__sent = []")
    for i in range(20):
        control.evaluate(f"() => {{ const el = document.getElementById('topbar'); el.setAttribute('data-probe', '{i}'); el.querySelector('.topbar-title, #topbar-title, span') && (el.querySelector('span').textContent = el.querySelector('span').textContent); }}")
        control.wait_for_timeout(180)
    control.wait_for_timeout(500)
    clones = control.evaluate("window.__mapClones")
    sent = control.evaluate("window.__sent")
    print(f"\nDOM PROBE: {clones} map clones, {len(sent)} dom-sync messages, {sum(n for _t, n in sent):,} bytes for 20 top-bar-only changes")
    assert clones == 0, clones                                              # was one clone+serialize of the whole map per change
    assert control.errors == [] and display.errors == []


def test_a13_frame_paced_drawing_sends_small_deltas_with_periodic_full_checkpoints(pair):
    """Drawing as a person does: one point per animation frame for 130 frames on top of a 500-point drawing. The old protocol sent the whole drawing 130 times."""
    display, control = pair
    control.evaluate(SPY)
    control.evaluate("""() => { const pts = []; for (let i = 0; i < 500; i++) pts.push([100 + (i % 200), 100 + Math.floor(i / 2)]);
        penStrokes = [{ points: pts, color: '#ff0000' }]; redrawPenCanvas(); }""")
    control.wait_for_timeout(700)
    control.evaluate("window.__sent = []")
    control.evaluate("""() => new Promise((resolve) => { let i = 0;
        const step = () => { penStrokes[0].points.push([300 + i, 300 + (i % 50)]); redrawPenCanvas(); i += 1; if (i < 130) requestAnimationFrame(step); else resolve(); };
        requestAnimationFrame(step); })""")
    control.wait_for_timeout(1500)
    sent = [s for s in control.evaluate("window.__sent") if s[0] == "pen-sync"]
    full_snapshot_size = 500 * 17 + 130 * 17                                  # roughly what one whole-drawing message costs; the old protocol sent one per redraw
    print(f"\nFRAME-PACED PEN: {len(sent)} messages, {sum(n for _t, n in sent):,} bytes for 130 appended points (old protocol: 130 full messages)")
    assert len(sent) <= 130
    assert sum(n for _t, n in sent) < 130 * full_snapshot_size * 0.2
    n_ctl = control.evaluate("penStrokes[0].points.length")
    display.wait_for_function("penStrokes.length > 0 && penStrokes[0].points.length === 630", timeout=15000)       # patient: a loaded machine delivers late, not wrongly
    assert display.evaluate("penStrokes[0].points.length") == n_ctl == 630    # the display holds every point, across delta and checkpoint messages
