"""Stage 3 of CODEBASE_AUDIT.md (A01, A26): the broadcast relay must not let an unrelated origin, a malformed message, a flood or an unsafe navigation reach a display.
Server rules are tested through the real WebSocket route; the display-side HTML sanitizer is tested in a real browser when one is available."""
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app
from app.api import routes_remote

ROOT = Path(__file__).resolve().parents[1]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"


@pytest.fixture(autouse=True)
def clean_rooms(monkeypatch):
    routes_remote.manager.rooms.clear()
    @asynccontextmanager
    async def readonly_lifespan(app):
        yield
    # One portal/event loop owns both sockets, just as the real server does.
    # Separate implicit TestClient portals can strand an AnyIO receive waiter
    # when a relay writes to another portal's in-memory stream.
    monkeypatch.setattr(app.router, 'lifespan_context', readonly_lifespan)
    with TestClient(app, base_url='http://testserver') as client:
        monkeypatch.setattr(sys.modules[__name__], '_client', lambda: client)
        yield
    routes_remote.manager.rooms.clear()


def _client():
    return TestClient(app, base_url="http://testserver")


def _pair(client, room="room1", **headers):
    display = client.websocket_connect(f"/ws/remote/{room}/display", headers=headers)
    control = client.websocket_connect(f"/ws/remote/{room}/control", headers=headers)
    return display, control


def _receives(ws, timeout_messages=1):
    """The next relayed message, or None when nothing was relayed (a ping is answered by the server itself and flushes the queue)."""
    ws.send_text(json.dumps({"type": "ping"}))
    msg = json.loads(ws.receive_text())
    return None if msg == {"type": "pong"} else msg


# ---- Origin -------------------------------------------------------------------------------------------------------------------
def test_a01_foreign_origin_cannot_join_a_room():
    client = _client()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/remote/room1/control", headers={"Origin": "https://untrusted.invalid"}) as ws:
            ws.send_text(json.dumps({"type": "ping"}))
            ws.receive_text()
    assert routes_remote.manager.rooms == {}


def test_a01_same_origin_still_joins_and_relays_navigation():
    client = _client()
    same = {"Origin": "http://testserver"}
    with client.websocket_connect("/ws/remote/room1/display", headers=same) as display, client.websocket_connect("/ws/remote/room1/control", headers=same) as control:
        control.send_text(json.dumps({"type": "navigate", "path": "/state/24"}))
        assert json.loads(display.receive_text()) == {"type": "navigate", "path": "/state/24"}


def test_a01_clients_without_an_origin_header_are_still_allowed():
    """Non-browser clients (and this suite) send no Origin; the browser-borne cross-site case is what the Origin rule closes."""
    client = _client()
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        control.send_text(json.dumps({"type": "navigate", "path": "/"}))
        assert json.loads(display.receive_text())["path"] == "/"


# ---- room codes, quotas ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("code", ["a b", "x" * 80, "<script>", "a/b", "%00"])
def test_a01_room_codes_are_validated(code):
    client = _client()
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws/remote/{code}/display") as ws:
            ws.send_text(json.dumps({"type": "ping"}))
            ws.receive_text()
    assert routes_remote.manager.rooms == {}


def test_a01_room_membership_is_capped():
    client = _client()
    sockets = []
    try:
        for _ in range(routes_remote.MAX_MEMBERS_PER_ROOM):
            cm = client.websocket_connect("/ws/remote/crowded/display")
            sockets.append(cm)
            cm.__enter__()
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws/remote/crowded/display") as extra:
                extra.send_text(json.dumps({"type": "ping"}))
                extra.receive_text()
    finally:
        for cm in sockets:
            cm.__exit__(None, None, None)


# ---- message validation -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["javascript:alert(1)", "//evil.invalid/x", "https://evil.invalid/", "/\\evil.invalid", "state/24", "/a\nb", "/" + "a" * 3000, ""])
def test_a01_unsafe_navigation_targets_are_not_relayed(path):
    client = _client()
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        control.send_text(json.dumps({"type": "navigate", "path": path}))
        assert _receives(display) is None


@pytest.mark.parametrize("message", [
    {"type": "run", "code": "alert(1)"},
    {"type": "dom-sync", "regions": {"not-a-region": "<b>x</b>"}},
    {"type": "dom-sync", "regions": {"map": 5}},
    {"type": "dom-sync", "regions": ["map"]},
    {"type": "dom-sync", "regions": {"map": "x"}, "appLayoutClass": 12},
    {"type": "pen-sync", "strokes": "nope"},
    {"type": "pen-sync", "strokes": [{"points": [["a", 1]], "color": "#000"}]},
    {"type": "pen-sync", "strokes": [{"points": [[0, 0]] * 300000, "color": "#000"}]},
])
def test_a01_malformed_or_unknown_messages_are_not_relayed(message):
    client = _client()
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        control.send_text(json.dumps(message))
        assert _receives(display) is None


def test_a01_legitimate_messages_are_relayed_unchanged():
    client = _client()
    dom = {"type": "dom-sync", "regions": {"topbar": "<span>x</span>", "map": "<svg></svg>"}, "appLayoutClass": "app-layout country-mode japan-mode"}
    pen = {"type": "pen-sync", "strokes": [{"points": [[0.1, 0.2], [0.3, 0.4]], "color": "#ff0000"}]}
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        for message in (dom, pen, {"type": "navigate", "path": "/?country=JPN&year=2026"}):
            control.send_text(json.dumps(message))
            assert json.loads(display.receive_text()) == message


def test_a01_a_display_still_cannot_steer_the_room():
    client = _client()
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        display.send_text(json.dumps({"type": "navigate", "path": "/x"}))
        assert _receives(control) is None


def test_a01_oversized_frames_are_refused():
    client = _client()
    big = json.dumps({"type": "dom-sync", "regions": {"map": "x" * (routes_remote.MAX_MESSAGE_BYTES + 10)}})
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        try:
            control.send_text(big)
        except Exception:
            pass
        assert _receives(display) is None


def test_a01_a_flood_is_limited_without_dropping_the_normal_rate():
    from app.services.remote_guard import TokenBucket

    clock = [0.0]
    bucket = TokenBucket(rate=100, burst=200, now=lambda: clock[0])
    assert sum(bucket.allow() for _ in range(1000)) == 200                      # an instant burst is capped at the burst size
    clock[0] += 1.0
    assert sum(bucket.allow() for _ in range(1000)) == 100                      # then refills at the sustained rate
    clock[0] += 10.0
    bucket2 = TokenBucket(rate=100, burst=200, now=lambda: clock[0])
    for step in range(600):                                                      # 60 messages/s (fast pen drawing) is never limited
        clock[0] += 1 / 60
        assert bucket2.allow()


# ---- A26: secret backups are ignored -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", [".env", ".env.neon.bak", ".env.production", ".env.local.bak"])
def test_a26_env_files_and_their_backups_are_gitignored(name):
    out = subprocess.run(["git", "check-ignore", "-q", name], cwd=ROOT)
    assert out.returncode == 0, name


def test_a26_the_value_free_example_stays_trackable():
    assert subprocess.run(["git", "check-ignore", "-q", ".env.example"], cwd=ROOT).returncode == 1


# ---- display-side sanitizer (real browser) ------------------------------------------------------------------------------------------
@pytest.mark.skipif(not Path(CHROME).exists(), reason="Chrome not installed")
def test_a01_display_sanitizer_neutralises_scripts_and_handlers():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)
        page = browser.new_page()
        page.set_content("<html><body></body></html>")
        page.add_script_tag(path=str(ROOT / "app" / "static" / "js" / "remote_sanitize.js"))
        page.evaluate("window.__pwned = 0")
        hostile = ('<g id="ok" class="p"><path d="M0 0"/></g><img src=x onerror="window.__pwned=1"><script>window.__pwned=2</script>'
                   '<a href="javascript:window.__pwned=3">x</a><svg onload="window.__pwned=4"><circle r="1"/></svg><iframe src="//evil.invalid"></iframe>'
                   '<button onclick="window.__pwned=5">b</button><button onclick="toggleRemoteBroadcast()">keep</button><div style="color:red" data-x="1">t</div>')
        clean = page.evaluate("(h) => window.RemoteSanitize.sanitizeMirroredHtml(h)", hostile)
        page.evaluate("(h) => { document.body.innerHTML = h; }", clean)
        page.wait_for_timeout(300)
        assert page.evaluate("window.__pwned") == 0
        lowered = clean.lower()
        for bad in ("<script", "<iframe", "onerror", "onload", "javascript:", "window.__pwned"):
            assert bad not in lowered, bad
        assert "onclick" not in lowered and "toggleRemoteBroadcast()" not in clean   # no inline handler survives, the app's own included: its two controls are wired in script (remote_sync.js)
        assert '<path d="M0 0">' in clean or "<path d=\"M0 0\"" in clean            # ordinary map markup is preserved
        assert 'style="color:red"' in clean and 'data-x="1"' in clean
        assert 'src="data:image/svg+xml' in page.evaluate("(h) => window.RemoteSanitize.sanitizeMirroredHtml(h)", '<img src="data:image/svg+xml,%3Csvg%2F%3E">')   # placeholder avatars survive
        assert "data:text/html" not in page.evaluate("(h) => window.RemoteSanitize.sanitizeMirroredHtml(h)", '<a href="data:text/html,<b>x</b>">x</a>')
        assert "java" not in page.evaluate("(h) => window.RemoteSanitize.sanitizeMirroredHtml(h)", '<a href="java&#10;script:alert(1)">x</a>')
        assert page.evaluate("window.RemoteSanitize.isSafeNavigationPath('/state/24?x=1')") is True
        for bad_path in ("javascript:alert(1)", "//evil.invalid", "https://evil.invalid/", "/\\evil", "state/1", ""):
            assert page.evaluate("(p) => window.RemoteSanitize.isSafeNavigationPath(p)", bad_path) is False, bad_path
        browser.close()


# ---- Stage 6 additions: view recipes and the display's request-sync ----------------------------------------------------------------------------
@pytest.mark.parametrize("recipe", ["fn:enterNepalFromWorld", "leg:mexico", "pres:burundi", "com:kenya", ""])
def test_recipes_in_the_expected_form_are_relayed(recipe):
    client = _client()
    message = {"type": "dom-sync", "regions": {"map": "<svg></svg>"}, "recipe": recipe}
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        control.send_text(json.dumps(message))
        assert json.loads(display.receive_text()) == message


@pytest.mark.parametrize("recipe", ["fn:alert(1)", "fn:enterXFromWorld;evil()", "javascript:1", "fn:enter", "leg:../x", 7, ["fn:enterAFromWorld"]])
def test_other_recipes_are_not_relayed(recipe):
    client = _client()
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        control.send_text(json.dumps({"type": "dom-sync", "regions": {"map": "<svg></svg>"}, "recipe": recipe}))
        assert _receives(display) is None


def test_a_display_may_ask_for_a_resend_but_nothing_else():
    client = _client()
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        display.send_text(json.dumps({"type": "request-sync"}))
        assert json.loads(control.receive_text()) == {"type": "request-sync"}
        display.send_text(json.dumps({"type": "request-sync", "extra": "x"}))
        assert _receives(control) is None
        display.send_text(json.dumps({"type": "dom-sync", "regions": {"map": "x"}}))
        assert _receives(control) is None


# ---- Stage 8: pen deltas -----------------------------------------------------------------------------------------------------------------
def test_pen_delta_messages_are_relayed_unchanged():
    client = _client()
    delta = {"type": "pen-sync", "mode": "delta", "seq": 7, "count": 2, "ops": [{"i": 1, "add": [[0.1, 0.2], [0.3, 0.4]], "color": "#00f"}, {"i": 0, "add": [[0.5, 0.5]]}]}
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        control.send_text(json.dumps(delta))
        assert json.loads(display.receive_text()) == delta


@pytest.mark.parametrize("bad", [
    {"type": "pen-sync", "mode": "delta", "seq": "7", "count": 1, "ops": []},
    {"type": "pen-sync", "mode": "delta", "seq": 1, "count": 1, "ops": "x"},
    {"type": "pen-sync", "mode": "delta", "seq": 1, "count": 1, "ops": [{"i": "a", "add": []}]},
    {"type": "pen-sync", "mode": "delta", "seq": 1, "count": 1, "ops": [{"i": 0, "add": [["a", 1]]}]},
    {"type": "pen-sync", "mode": "delta", "seq": 1, "count": 1, "ops": [{"i": 0, "add": [[0, 0]] * 300000}]},
    {"type": "pen-sync", "mode": "delta", "seq": 1, "count": -3, "ops": []},
    {"type": "pen-sync", "mode": "delta", "seq": True, "count": 1, "ops": []},
])
def test_malformed_pen_deltas_are_not_relayed(bad):
    client = _client()
    with client.websocket_connect("/ws/remote/room1/display") as display, client.websocket_connect("/ws/remote/room1/control") as control:
        control.send_text(json.dumps(bad))
        assert _receives(display) is None
