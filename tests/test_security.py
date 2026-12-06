"""The security layer (SECURITY_AUDIT.md): who counts as the owner, what a visitor is refused, the response headers, the limits, and the rule that text
copied from other people's pages never reaches a browser as markup. In process and offline: no test here talks to the network or starts a background job."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.services import security

ROOT = Path(__file__).resolve().parents[1]


def scope(peer="127.0.0.1", host="localhost:8000", server=None, **headers):
    raw = [(b"host", host.encode())] if host is not None else []
    raw += [(name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()]
    if server is None:
        server = (host.rsplit(":", 1)[0].strip("[]") if host else "127.0.0.1", 8000)
    return {"type": "http", "client": (peer, 50000), "server": server, "headers": raw}


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setenv("ELECTION_TERMINAL_PUBLIC", "1")


# ---- text from other people's pages ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Plain name", "Plain name"),
    ("A < B and 3 <5", "A < B and 3 <5"),                       # not markup: left exactly as it is
    ("1 <2> 3", "1 <2> 3"),
    ("Blue and White <i>(withdrawn)</i>", "Blue and White (withdrawn)"),
    ("https://example.org/page<!--", "https://example.org/page"),
    ("a<!-- hidden --> b", "a b"),
    ("<script>alert(1)</script>", "alert(1)"),
    ("<<b>script>alert(1)<</b>/script>", "script>alert(1)/script>"),   # pieces that join into a tag after one pass
    ("<scr<script>ipt>x", "script>x"),
    ("x <img src=x onerror=alert(1) ", "x img src=x onerror=alert(1) "),   # opened, never closed: the page's own next ">" must not close it
    ("Turnout <previous (62%)", "Turnout previous (62%)"),
    ("<svg/onload=alert(1)>", ""),
    ("<?xml version='1.0'?>x", "x"),
    ("<!DOCTYPE html>x", "x"),
])
def test_strip_markup(text, expected):
    cleaned = security.strip_markup(text)
    assert cleaned == expected
    assert not re.search(r"<[A-Za-z/!?]", cleaned)


@pytest.mark.parametrize("text", ['Robert "Bob" Smith', "O'Brien", "Rock 'n' Roll Party", 'He said "yes" and left', 'k="v"', '5" = 12.7 cm',
                                  'https://example.org/a?b=1&c="d"', "Côte d'Ivoire", "x = y", 'a = "b"'])
def test_ordinary_quotes_are_left_alone(text):
    assert security.strip_markup(text) == text


@pytest.mark.parametrize("text", ['x" style="position:fixed;inset:0', "x' onmouseover='alert(1)", 'photo.png" onerror="alert(1)', 'x"\n\tstyle = color:red',
                                  'https://e.example/p.png"srcset="https://evil.example/x.png', "a'STYLE='b"])
def test_text_cannot_close_an_attribute_and_open_its_own(text):
    cleaned = security.strip_markup(text)
    assert not re.search(r"""["'][ \t\r\n\f]*[A-Za-z_:][-A-Za-z0-9_:.]*[ \t\r\n\f]*=""", cleaned)
    assert len(cleaned) == len(text)                              # the quote became its typographic twin: nothing else moved
    # The same answer whichever door the text leaves by: a JSON response body, or a published data file.
    body = json.dumps({"v": text}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert json.loads(security.neutralize_json_bytes(body)) == {"v": cleaned}
    assert json.loads(security.neutralize_json_text(json.dumps({"v": text}))) == {"v": cleaned}
    assert security.neutralize_markup({"v": [text]}) == {"v": [cleaned]}


def test_neutralize_markup_copies_only_what_changed():
    clean = {"a": [1, 2.5, None, True, "ok"], "b": {"n": "fine"}, "c": [[1, 2], [3, 4]]}
    assert security.neutralize_markup(clean) is clean
    dirty = {"a": [1, 2.5, None, True, "ok"], "b": {"n": "<b>X</b>", "k<i>": [["<u>q</u>", 3]]}, "c": "fine"}
    cleaned = security.neutralize_markup(dirty)
    assert cleaned == {"a": [1, 2.5, None, True, "ok"], "b": {"n": "X", "k": [["q", 3]]}, "c": "fine"}
    assert cleaned["a"] is dirty["a"] and dirty["b"]["n"] == "<b>X</b>"          # the input is not modified


def test_neutralize_json_text_and_bytes():
    assert security.neutralize_json_text('{"a": 1}') == '{"a": 1}'
    assert json.loads(security.neutralize_json_text('{"a": "<i>x</i>"}')) == {"a": "x"}
    assert security.neutralize_json_text("not json <b>") == "not json <b>"
    body = b'{"name":"3 < 5","n":1}'
    assert security.neutralize_json_bytes(body) is body
    assert json.loads(security.neutralize_json_bytes(b'{"name":"<img src=x onerror=alert(1)>Jo"}')) == {"name": "Jo"}


@pytest.mark.parametrize("value, expected", [
    ("https://example.org/a?b=1", "https://example.org/a?b=1"), ("HTTP://example.org", "HTTP://example.org"), ("/polls/12", "/polls/12"),
    ("javascript:alert(1)", None), ("data:text/html,<script>", None), ("//evil.example", None), ("https://a.example/\"onmouseover=", None),
    (" jaVascript:alert(1)", None), (None, None), (5, None), ("", None),
])
def test_safe_http_url(value, expected):
    assert security.safe_http_url(value) == expected


def test_published_data_is_written_without_markup(tmp_path):
    from ingestion.atomic_write import atomic_write_json, publish_generation

    served = tmp_path / "app" / "static" / "data"
    atomic_write_json(served / "results.json", {"parties": [{"name": "Achi <i>(withdrawn)</i>", "votes": 5}], "note": "x < y"})
    assert json.loads((served / "results.json").read_text(encoding="utf-8")) == {"parties": [{"name": "Achi (withdrawn)", "votes": 5}], "note": "x < y"}
    atomic_write_json(served / "nested" / "places.geojson", {"features": [{"properties": {"name": "<b>Town</b>"}}]})
    assert json.loads((served / "nested" / "places.geojson").read_text(encoding="utf-8"))["features"][0]["properties"]["name"] == "Town"
    # A working file that no browser is given keeps exactly what the builder wrote.
    atomic_write_json(tmp_path / "cache" / "raw.json", {"html": "<td>kept</td>"})
    assert json.loads((tmp_path / "cache" / "raw.json").read_text(encoding="utf-8")) == {"html": "<td>kept</td>"}

    publish_generation(served, "demo", {"a.json": {"n": "<script>x</script>"}, "b.json": '{"n": "<i>y</i>"}', "c.json": b'{"n": "<u>z</u>"}', "LICENSE.txt": "<MIT>"})
    from app.services.data_generations import GenerationStore

    snapshot = GenerationStore(served).snapshot("demo")
    assert [snapshot.read_json(name)["n"] for name in ("a.json", "b.json", "c.json")] == ["x", "y", "z"]
    assert snapshot.read_bytes("LICENSE.txt") == b"<MIT>"                       # not JSON: untouched
    assert json.loads((served / "a.json").read_text(encoding="utf-8")) == {"n": "x"}


def test_a_data_file_written_without_the_shared_publisher_is_served_cleaned(real_app, tmp_path, monkeypatch):
    """Some older builders write their file directly. Whatever is in a served data file, the browser never receives a tag from it."""
    from app import main

    served = tmp_path / "static" / "data"
    served.mkdir(parents=True)
    (served / "direct_writer_results.json").write_text(json.dumps({"parties": [{"name": "Jo <img src=x onerror=alert(1)>Smith", "photo": 'p.png" style="x'}]}), encoding="utf-8")
    (served / "direct_writer_places.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [{"properties": {"name": "<b>Town</b>"}}]}), encoding="utf-8")
    monkeypatch.setattr(main, "BASE_DIR", tmp_path)
    client = _visitor(real_app, "127.0.0.1", "localhost:8000")
    response = client.get("/static/data/direct_writer_results.json")
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/json")
    assert response.json() == {"parties": [{"name": "Jo Smith", "photo": 'p.png” style="x'}]}      # the tag is gone; the quote can no longer close an attribute
    response = client.get("/static/data/direct_writer_places.geojson")
    assert response.headers["content-type"].startswith("application/geo+json")
    assert response.json()["features"][0]["properties"]["name"] == "Town"
    # A clean file is left to the ordinary file server (one scan per version of the file, then remembered).
    clean = served / "clean.json"
    clean.write_text('{"name": "Robert \\"Bob\\" Smith", "note": "3 < 5"}', encoding="utf-8")
    assert security.cleaned_data_file(clean) is None and security.cleaned_data_file(tmp_path / "missing.json") is None


def test_published_data_holds_no_markup_today():
    """Every data file the site serves, as it is on disk now. A failure names the file: its builder is writing a scraped tag (or one was copied in by hand)."""
    pattern = re.compile(rb"<!--|<[A-Za-z/!?][^<>]{0,60}")
    found = {}
    for path in (ROOT / "app" / "static" / "data").rglob("*"):
        if path.suffix in (".json", ".geojson") and path.is_file() and ".generations" not in path.parts and not path.name.startswith("."):
            data = path.read_bytes()
            if b"<" in data:
                match = pattern.search(data)
                if match:
                    found[path.name] = match.group(0)[:60]
    assert not found


# ---- who is asking --------------------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("host, private", [
    ("localhost:8000", True), ("127.0.0.1:8000", True), ("[::1]:8000", True), ("192.168.1.10:8000", True), ("10.0.0.5", True), ("100.64.0.5:8000", True),
    ("michael-pc:8000", True), ("michael-pc.local", True), ("testserver", True), ("printer.lan:80", True),
    ("example.com", False), ("abc123.ngrok-free.app", False), ("evil.example.com:8000", False), ("machine.tailnet-name.ts.net", False),
    ("8.8.8.8:8000", False), ("203.0.113.9", False), ("[2001:db8::1]:8000", False), ("", False), (None, False), ("local host", False), ("a..b", False),
])
def test_host_is_private(host, private):
    assert security.host_is_private(host) is private


def test_trusted_hosts_can_be_extended(monkeypatch):
    assert not security.host_is_private("map.myhome.example:8000")
    monkeypatch.setenv("TRUSTED_HOSTS", "Map.MyHome.Example , other.example")
    assert security.host_is_private("map.myhome.example:8000")


@pytest.mark.parametrize("label, request_scope, owner, network", [
    ("this computer", scope(), True, True),
    ("this computer by address", scope("127.0.0.1", "127.0.0.1:8000"), True, True),
    ("IPv6 loopback", scope("::1", "[::1]:8000"), True, True),
    ("IPv4-mapped loopback", scope("::ffff:127.0.0.1", "localhost:8000"), True, True),
    ("tablet on the home network", scope("192.168.1.23", "192.168.1.10:8000"), False, True),
    ("tablet by machine name", scope("192.168.1.23", "michael-pc:8000"), False, True),
    ("phone on Tailscale", scope("100.101.102.103", "100.64.0.5:8000"), False, True),
    ("provider neighbour through a forwarded port", scope("100.70.1.2", "100.64.0.5:8000", server=("192.168.1.10", 8000)), False, False),
    ("forwarded router port", scope("8.8.8.8", "198.51.100.20:8000", server=("192.168.1.10", 8000)), False, False),
    ("documentation range is not a home network", scope("203.0.113.9", "192.168.1.10:8000"), False, False),
    ("Teredo address is not a home network", scope("2001:0:4136:e378:8000:63bf:3fff:fdd2", "localhost:8000"), False, False),
    ("tunnel with a forwarding header", scope("127.0.0.1", "abc.ngrok-free.app", x_forwarded_for="198.51.100.7"), False, False),
    ("proxy on this machine", scope("127.0.0.1", "localhost:8000", x_forwarded_for="198.51.100.7"), False, False),
    ("Cloudflare tunnel", scope("127.0.0.1", "localhost:8000", cf_connecting_ip="198.51.100.7"), False, False),
    ("tunnel without any header", scope("127.0.0.1", "my-map.example.com"), False, False),
    ("page that pointed its own domain here", scope("127.0.0.1", "evil.example.com:8000"), False, False),
    ("no Host header", scope("127.0.0.1", None), False, False),
    ("no peer address", {"type": "http", "client": None, "headers": [(b"host", b"localhost")]}, False, False),
])
def test_who_counts_as_the_owner(label, request_scope, owner, network):
    assert security.is_owner_local(request_scope) is owner, label
    assert security.is_trusted_network(request_scope) is network, label
    assert security.is_trusted(request_scope) is network, label


def test_a_tailscale_name_counts_only_inside_the_tailnet():
    name = "desktop.tailnet-name.ts.net:8000"
    # The owner's tablet, over Tailscale, using the machine's Tailscale name: the connection is Tailscale at both ends.
    assert security.is_trusted_network(scope("100.101.102.103", name, server=("100.64.0.5", 8000)))
    assert security.is_trusted_network(scope("fd7a:115c:a1e0::1234", name, server=("fd7a:115c:a1e0::5", 8000)))
    # The same name from the public internet (Tailscale Funnel) arrives from this machine's own address; a home-network device using it is not Tailscale.
    assert not security.is_trusted_network(scope("127.0.0.1", name, server=("127.0.0.1", 8000)))
    assert not security.is_trusted_network(scope("192.168.1.23", name, server=("192.168.1.10", 8000)))
    assert not security.is_trusted_network(scope("100.101.102.103", name, server=("192.168.1.10", 8000)))
    # A forwarding header still marks a relayed request, and other public names stay public even inside the tailnet (a hostile page's own domain).
    assert not security.is_trusted_network(scope("100.101.102.103", name, server=("100.64.0.5", 8000), x_forwarded_for="198.51.100.7"))
    assert not security.is_trusted_network(scope("100.101.102.103", "evil.example.com:8000", server=("100.64.0.5", 8000)))
    assert not security.is_trusted_network(scope("100.101.102.103", "ts.net.evil.example:8000", server=("100.64.0.5", 8000)))


def test_on_wifi_the_owner_does_not_control_only_this_computer_and_tailscale_are_trusted(monkeypatch):
    tablet_on_wifi = scope("192.168.1.23", "192.168.1.10:8000")
    assert security.is_trusted_network(tablet_on_wifi)                              # at home: the default
    monkeypatch.setenv("TRUST_LOCAL_NETWORK", "0")                                  # campus / cafe / hotel Wi-Fi: strangers share these address ranges
    assert not security.is_trusted_network(tablet_on_wifi)
    assert not security.is_trusted_network(scope("10.20.30.40", "10.20.30.1:8000"))
    assert security.is_trusted_network(scope()) and security.is_owner_local(scope())                    # this computer
    assert security.is_trusted_network(scope("100.101.102.103", "100.64.0.5:8000"))                    # the owner's Tailscale devices
    assert security.is_trusted_network(scope("fd7a:115c:a1e0::1234", "[fd7a:115c:a1e0::5]:8000"))


def test_nobody_is_the_owner_on_a_public_site(public):
    for request_scope in (scope(), scope("192.168.1.23", "192.168.1.10:8000"), scope("100.101.102.103", "100.64.0.5:8000")):
        assert not security.is_owner_local(request_scope)
        assert not security.is_trusted_network(request_scope)
        assert not security.ops_access_allowed(request_scope)


def test_public_mode_switch(monkeypatch):
    monkeypatch.delenv("ELECTION_TERMINAL_PUBLIC", raising=False)
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    assert not security.public_mode()
    monkeypatch.setenv("FLY_APP_NAME", "some-app")
    assert security.public_mode()                                # automatic where the app is hosted
    monkeypatch.setenv("ELECTION_TERMINAL_PUBLIC", "0")
    assert not security.public_mode()                            # and the owner can still say otherwise
    monkeypatch.delenv("FLY_APP_NAME")
    monkeypatch.setenv("ELECTION_TERMINAL_PUBLIC", "yes")
    assert security.public_mode()


def test_ops_token(monkeypatch, public):
    stranger = scope("8.8.8.8", "site.example")
    assert not security.ops_access_allowed(stranger)
    assert not security.ops_access_allowed(scope("8.8.8.8", "site.example", x_ops_token=""))       # no token configured: an empty one opens nothing
    monkeypatch.setenv("OPS_TOKEN", "s3cret-value")
    assert security.ops_access_allowed(scope("8.8.8.8", "site.example", x_ops_token="s3cret-value"))
    assert not security.ops_access_allowed(scope("8.8.8.8", "site.example", x_ops_token="s3cret-valuE"))
    assert not security.ops_access_allowed(stranger)


def test_visitor_address(monkeypatch):
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    monkeypatch.delenv("CLIENT_IP_HEADER", raising=False)
    assert security.client_ip(scope("8.8.8.8", "site.example")) == "8.8.8.8"
    # A visitor connecting straight from the internet cannot pose as someone else with a header of their own.
    assert security.client_ip(scope("8.8.8.8", "site.example", x_forwarded_for="1.2.3.4", fly_client_ip="1.2.3.4", cf_connecting_ip="1.2.3.4")) == "8.8.8.8"
    # A reverse proxy or tunnel agent on this machine or its private network appends the visitor's address.
    assert security.client_ip(scope("127.0.0.1", "site.example", x_forwarded_for="9.9.9.9, 198.51.100.7")) == "198.51.100.7"
    assert security.client_ip(scope("10.0.0.2", "site.example", x_forwarded_for="198.51.100.8")) == "198.51.100.8"
    assert security.client_ip(scope("127.0.0.1", "site.example", x_forwarded_for="not an address")) == "127.0.0.1"
    # IPv6: one visitor holds a whole /64, so the allowance is per /64 (changing the last half of the address does not buy a new one).
    first, second = (security.client_ip(scope(peer, "site.example")) for peer in ("2600:1f18:aa:bb:1::1", "2600:1f18:aa:bb:ffff:ffff:ffff:fffe"))
    assert first == second == "2600:1f18:aa:bb::/64"
    assert security.client_ip(scope("2600:1f18:aa:cc::1", "site.example")) != first
    assert security.client_ip({"type": "http", "client": None, "headers": []}) == "unknown"
    monkeypatch.setenv("FLY_APP_NAME", "some-app")
    assert security.client_ip(scope("172.19.0.2", "site.example", fly_client_ip="198.51.100.9", x_forwarded_for="1.1.1.1")) == "198.51.100.9"
    assert security.client_ip(scope("172.19.0.2", "site.example", fly_client_ip="2600:1f18:aa:bb:1::9")) == "2600:1f18:aa:bb::/64"
    monkeypatch.delenv("FLY_APP_NAME")
    monkeypatch.setenv("CLIENT_IP_HEADER", "CF-Connecting-IP")
    assert security.client_ip(scope("8.8.4.4", "site.example", cf_connecting_ip="198.51.100.10")) == "198.51.100.10"


# ---- limiters -------------------------------------------------------------------------------------------------------------------------------------------

def test_rate_limiter_refills_and_forgets_old_visitors():
    clock = [0.0]
    limiter = security.RateLimiter(rate=2.0, burst=3.0, max_keys=2, now=lambda: clock[0])
    assert [limiter.allow("a") for _ in range(4)] == [True, True, True, False]
    assert limiter.retry_after("a") >= 1
    assert limiter.allow("b")                                    # another visitor has their own allowance
    clock[0] += 1.0
    assert [limiter.allow("a") for _ in range(3)] == [True, True, False]
    limiter.allow("c")
    limiter.allow("d")
    assert len(limiter._buckets) == 2                            # memory stays bounded


def test_connection_gate():
    gate = security.ConnectionGate(per_key=2, total=3)
    assert gate.enter("a") and gate.enter("a") and not gate.enter("a")
    assert gate.enter("b") and not gate.enter("c")               # the total is reached
    gate.leave("a")
    assert gate.enter("c")
    assert gate.snapshot() == {"open": 3, "visitors": 3}
    for key in ("a", "b", "c", "c", "zzz"):
        gate.leave(key)
    assert gate.snapshot() == {"open": 0, "visitors": 0}


def test_ttl_cache_asks_the_source_once(public):
    clock = [0.0]
    cache = security.TtlCache(10.0, now=lambda: clock[0])
    calls = []

    def produce():
        calls.append(1)
        return {"n": len(calls)}

    assert cache.get("k", produce) == {"n": 1} and cache.get("k", produce) == {"n": 1}
    clock[0] += 11
    assert cache.get("k", produce) == {"n": 2}
    assert cache.get("none", lambda: None) is None and cache.get("none", lambda: "now") == "now"     # a failure is not kept
    with pytest.raises(RuntimeError):
        cache.get("boom", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert cache.get("boom", lambda: "recovered") == "recovered"

    started, release, results = threading.Event(), threading.Event(), []

    def slow():
        calls.append("slow")
        started.set()
        release.wait(5)
        return "answer"

    threads = [threading.Thread(target=lambda: results.append(cache.get("slow", slow))) for _ in range(4)]
    for thread in threads:
        thread.start()
    started.wait(5)
    release.set()
    for thread in threads:
        thread.join(5)
    assert results == ["answer"] * 4 and calls.count("slow") == 1                  # visitors who arrive meanwhile wait for the one request


def test_upstream_cache_is_live_only_on_a_public_site(monkeypatch):
    monkeypatch.delenv("ELECTION_TERMINAL_PUBLIC", raising=False)
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    cache = security.upstream_cache(60.0)
    calls = []
    for _ in range(2):
        cache.get("k", lambda: calls.append(1) or "v")
    assert len(calls) == 2                                       # a desktop launch asks the source on every refresh, as before
    monkeypatch.setenv("ELECTION_TERMINAL_PUBLIC", "1")
    for _ in range(3):
        cache.get("k", lambda: calls.append(1) or "v")
    assert len(calls) == 3


# ---- response headers -----------------------------------------------------------------------------------------------------------------------------------

def test_content_security_policy():
    policy = security.content_security_policy("NONCE123", "example.org:8000")
    directives = dict(part.strip().split(" ", 1) for part in policy.split(";"))
    assert directives["script-src"] == "'self' 'nonce-NONCE123'"                 # no 'unsafe-inline', no 'unsafe-eval', no outside host
    assert "'unsafe-eval'" not in policy and "*" not in directives["script-src"]
    assert directives["frame-ancestors"] == "'self'" and directives["base-uri"] == "'self'" and directives["form-action"] == "'self'"
    assert directives["connect-src"] == "'self' ws://example.org:* wss://example.org:*"
    # A Host header is copied into the policy only when it is a plain name: it cannot add a directive of its own.
    assert security.content_security_policy("N", "evil.example; script-src *")  .count("script-src") == 1
    assert "connect-src 'self';" in security.content_security_policy("N", "bad host") + ";"


def test_google_tag_manager_only_on_the_public_site(monkeypatch):
    monkeypatch.delenv("ANALYTICS_CONTAINER_ID", raising=False)
    monkeypatch.setenv("ELECTION_TERMINAL_PUBLIC", "0")
    assert security.analytics_container() is None                                # the owner's computer and the tests load nothing from Google
    monkeypatch.setenv("ELECTION_TERMINAL_PUBLIC", "1")
    assert security.analytics_container() == "GTM-MZR78WDF"
    monkeypatch.setenv("ANALYTICS_CONTAINER_ID", "")
    assert security.analytics_container() is None                                # switched off
    monkeypatch.setenv("ANALYTICS_CONTAINER_ID", 'GTM-AB12"><script>')
    assert security.analytics_container() is None                                # an id is never markup
    plain = security.content_security_policy("N", "example.org")
    assert "googletagmanager" not in plain and "google-analytics" not in plain
    policy = security.content_security_policy("NONCE123", "example.org", analytics=True)
    directives = dict(part.strip().split(" ", 1) for part in policy.split(";"))
    assert directives["script-src"] == "'self' 'nonce-NONCE123' https://www.googletagmanager.com"
    assert "'unsafe-inline'" not in directives["script-src"] and "*" not in directives["script-src"]
    assert "https://www.google-analytics.com" in directives["connect-src"]


def test_host_allow_list():
    assert security.host_allowed("anything.example", [])
    allowed = ["electionterminal.example", "*.electionterminal.example"]
    assert security.host_allowed("electionterminal.example:443", allowed) and security.host_allowed("WWW.electionterminal.example", allowed)
    assert not security.host_allowed("evil.example", allowed) and not security.host_allowed("electionterminal.example.evil.example", allowed)
    assert not security.host_allowed(None, allowed)


# ---- the middleware, on a small app of its own ----------------------------------------------------------------------------------------------------------

def _small_app():
    async def page(request):
        return HTMLResponse(f'<html><script nonce="{security.csp_nonce(request)}">1</script></html>')

    async def data(request):
        return JSONResponse({"name": request.query_params.get("name", "ok")})

    async def text(request):
        return PlainTextResponse("<b>not json</b>")

    async def stream(request):
        async def chunks():
            yield b'{"name":"<b>'
            yield b'x</b>"}'
        return StreamingResponse(chunks(), media_type="application/json")

    async def zipped(request):
        return Response(b'{"name":"<b>x</b>"}', media_type="application/json", headers={"content-encoding": "gzip"})

    async def post(request):
        return JSONResponse({"bytes": len(await request.body())})

    async def socket(websocket):
        await websocket.accept()
        try:
            while True:
                await websocket.send_text(await websocket.receive_text())
        except WebSocketDisconnect:
            pass

    app = Starlette(routes=[Route("/", page), Route("/api/data", data), Route("/api/text", text), Route("/api/stream", stream), Route("/api/zipped", zipped),
                            Route("/api/post", post, methods=["POST"]), Route("/static/file.json", data), Route("/api/metternich/x", data),
                            WebSocketRoute("/ws", socket)])
    app.add_middleware(security.JsonMarkupMiddleware)
    app.add_middleware(security.SecurityMiddleware)
    return app


def _visitor(app, peer="8.8.8.8", host="site.example"):
    return TestClient(app, client=(peer, 50000), base_url=f"http://{host}")


def test_headers_on_every_response_and_a_fresh_nonce_per_page():
    client = _visitor(_small_app(), "127.0.0.1", "localhost:8000")
    first, second = client.get("/"), client.get("/")
    for response in (first, client.get("/api/data"), client.get("/missing")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "SAMEORIGIN"
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert response.headers["cross-origin-resource-policy"] == "same-site"
        assert "camera=()" in response.headers["permissions-policy"]
        # A desktop launch is plain http on the home network: the two HTTPS-only headers are left out (a browser ignores them there and logs an error).
        assert "strict-transport-security" not in response.headers and "cross-origin-opener-policy" not in response.headers
    nonces = [re.search(r"'nonce-([^']+)'", r.headers["content-security-policy"]).group(1) for r in (first, second)]
    assert nonces[0] != nonces[1] and len(nonces[0]) >= 20
    assert f'nonce="{nonces[0]}"' in first.text                                  # the page's own script carries this response's nonce
    assert "content-security-policy" not in client.get("/api/data").headers     # the policy belongs to pages, not to data


def test_csp_mode_report_and_off(monkeypatch):
    client = _visitor(_small_app(), "127.0.0.1", "localhost:8000")
    monkeypatch.setenv("CSP_MODE", "report")
    headers = client.get("/").headers
    assert "content-security-policy-report-only" in headers and "content-security-policy" not in headers
    monkeypatch.setenv("CSP_MODE", "off")
    headers = client.get("/").headers
    assert "content-security-policy-report-only" not in headers and "content-security-policy" not in headers
    monkeypatch.setenv("CSP_MODE", "nonsense")
    assert "content-security-policy" in client.get("/").headers                  # an unknown value never switches the protection off


def test_public_site_sends_hsts_and_limits_each_visitor(public, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_SECOND", "0.1")
    monkeypatch.setenv("RATE_LIMIT_BURST", "5")
    monkeypatch.setenv("RATE_LIMIT_COSTLY_PER_SECOND", "0.1")
    monkeypatch.setenv("RATE_LIMIT_COSTLY_BURST", "2")
    app = _small_app()
    one, two = _visitor(app, "8.8.8.8"), _visitor(app, "8.8.4.4")
    home = one.get("/")
    assert "max-age=" in home.headers["strict-transport-security"] and home.headers["cross-origin-opener-policy"] == "same-origin"
    statuses = [one.get("/api/data").status_code for _ in range(8)]
    assert statuses[:4] == [200] * 4 and statuses[-1] == 429
    refused = one.get("/api/data")
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) >= 1 and refused.headers["x-content-type-options"] == "nosniff"
    assert two.get("/api/data").status_code == 200                               # another visitor is not affected
    assert all(one.get("/static/file.json").status_code == 200 for _ in range(10))   # files are not counted
    costly = [two.get("/api/metternich/x").status_code for _ in range(4)]
    assert costly == [200, 200, 429, 429]                                        # endpoints that cost money or processor time: a much smaller allowance


def test_desktop_launch_limits_strangers_but_never_the_owner(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_SECOND", "0.1")
    monkeypatch.setenv("RATE_LIMIT_BURST", "3")
    app = _small_app()
    owner, tablet = _visitor(app, "127.0.0.1", "localhost:8000"), _visitor(app, "192.168.1.23", "192.168.1.10:8000")
    assert all(owner.get("/api/data").status_code == 200 for _ in range(12))
    assert all(tablet.get("/api/data").status_code == 200 for _ in range(12))
    through_tunnel = _visitor(app, "127.0.0.1", "abc.ngrok-free.app")
    statuses = [through_tunnel.get("/api/data", headers={"x-forwarded-for": "198.51.100.7"}).status_code for _ in range(6)]
    assert statuses == [200, 200, 200, 429, 429, 429]
    assert through_tunnel.get("/api/data", headers={"x-forwarded-for": "198.51.100.8"}).status_code == 200      # each visitor behind the tunnel separately


def test_request_body_cap(public, monkeypatch):
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "2048")
    client = _visitor(_small_app())
    assert client.post("/api/post", content=b"x" * 2000).json() == {"bytes": 2000}
    assert client.post("/api/post", content=b"x" * 5000).status_code == 413

    def pieces():                                                 # no declared length: counted as it arrives
        for _ in range(10):
            yield b"x" * 1000

    assert client.post("/api/post", content=pieces()).status_code == 413


def test_allowed_hosts(monkeypatch, public):
    monkeypatch.setenv("ALLOWED_HOSTS", "site.example,*.site.example")
    app = _small_app()
    assert _visitor(app, host="site.example").get("/api/data").status_code == 200
    assert _visitor(app, host="www.site.example").get("/api/data").status_code == 200
    assert _visitor(app, host="other.example").get("/api/data").status_code == 400


def test_websocket_cap_per_visitor(public, monkeypatch):
    monkeypatch.setenv("MAX_SOCKETS_PER_VISITOR", "2")
    app = _small_app()
    client, other = _visitor(app), _visitor(app, "8.8.4.4")
    with client.websocket_connect("/ws") as first, client.websocket_connect("/ws") as second:
        first.send_text("a")
        assert first.receive_text() == "a"
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws"):
                pass
        with other.websocket_connect("/ws") as theirs:           # another visitor still connects
            theirs.send_text("b")
            assert theirs.receive_text() == "b"
        second.send_text("c")
        assert second.receive_text() == "c"
    with client.websocket_connect("/ws") as again:               # closing one frees its place
        again.send_text("d")
        assert again.receive_text() == "d"


def test_json_answers_leave_without_markup():
    client = _visitor(_small_app(), "127.0.0.1", "localhost:8000")
    response = client.get("/api/data", params={"name": "<img src=x onerror=alert(1)>Jo <b>Smith</b>"})
    assert response.json() == {"name": "Jo Smith"}
    assert int(response.headers["content-length"]) == len(response.content)
    assert client.get("/api/data", params={"name": "3 < 5"}).json() == {"name": "3 < 5"}
    assert client.get("/api/text").text == "<b>not json</b>"                       # only JSON is touched
    assert client.get("/api/stream").content == b'{"name":"<b>x</b>"}'            # a stream passes through as it is
    assert client.get("/static/file.json", params={"name": "<b>x</b>"}).json() == {"name": "<b>x</b>"}   # published files are cleaned when written instead


# ---- the real app (no background jobs: the client is used without its lifespan) -------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real_app():
    from app.main import app

    return app


def test_real_pages_carry_the_nonce_and_no_inline_handlers(real_app):
    client = _visitor(real_app, "127.0.0.1", "localhost:8000")
    for path in ("/", "/faq"):
        response = client.get(path)
        assert response.status_code == 200, path
        nonce = re.search(r"'nonce-([^']+)'", response.headers["content-security-policy"]).group(1)
        inline = re.findall(r"<script(?![^>]*\ssrc=)([^>]*)>", response.text)
        assert inline and all(f'nonce="{nonce}"' in tag for tag in inline), path
        assert not re.search(r"<[^>]*\son[a-z]+\s*=\s*[\"']", response.text), path
        assert not re.search(r"(href|src)\s*=\s*[\"']\s*javascript:", response.text, re.I), path


def test_templates_and_scripts_stay_policy_ready():
    for template in (ROOT / "app" / "templates").glob("*.html"):
        text = template.read_text(encoding="utf-8")
        assert "<script>" not in text, f"{template.name}: an inline <script> needs nonce=\"{{{{ csp_nonce(request) }}}}\""
        assert not re.search(r"<[^>{}]*\son[a-z]+\s*=\s*[\"']", text), f"{template.name}: an inline event handler does not run under the policy"
        assert not re.search(r"\|\s*safe\b", text), f"{template.name}: '| safe' writes text into the page unescaped"
    # The scripts build markup too: none of it may carry an inline handler or a javascript: link, and nothing may evaluate text as code -- under the
    # policy those simply do nothing in a visitor's browser, while the browser tests (which ignore the policy) would keep passing.
    handler = re.compile(r"""[\s"'`<]on(?:click|change|input|load|error|mouse[a-z]+|key[a-z]+|submit|focus|blur|touch[a-z]+|pointer[a-z]+|dblclick|wheel|scroll|toggle|contextmenu)\s*=\s*\\?["'`$]""")
    evaluated = re.compile(r"""\beval\(|new Function\(|set(?:Timeout|Interval)\(\s*["'`]|href\s*=\s*\\?["'`]javascript:|setAttribute\(\s*["'`]on[a-z]+|document\.write\(""")
    for script in sorted((ROOT / "app" / "static" / "js").glob("*.js")):
        for number, line in enumerate(script.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(("//", "*", "/*")):
                continue
            assert not handler.search(line), f"{script.name}:{number}: inline event handler in generated markup (use addEventListener)"
            assert not evaluated.search(line), f"{script.name}:{number}: text evaluated as code, or a javascript: link"
    remote = (ROOT / "app" / "static" / "js" / "remote_sync.js").read_text(encoding="utf-8")
    assert "crypto.getRandomValues" in remote and "REMOTE_STRONG_ROOM_CODES ? 24 : 6" in remote
    polling = (ROOT / "app" / "static" / "js" / "race_polling.js").read_text(encoding="utf-8")
    assert "pollEsc(p.pollster)" in polling and "pollSafeUrl(p.source_url)" in polling and "pollSafeUrl(pm.event_url)" in polling
    assert "${p.pollster}</a>" not in polling and 'href="${p.source_url}"' not in polling


@pytest.mark.parametrize("path", [
    "/static/data/..%5C..%5C..%5Crequirements.txt", "/static/data/.generations/x", "/static/data/%2e%2e/%2e%2e/main.py", "/static/..%2f..%2frequirements.txt",
    "/static/data/x%5C..%5C..%5C..%5C.env", "/static/%2e%2e/%2e%2e/.env", "/static/data/C:%5CWindows%5Cwin.ini", "/static/..%5C..%5C.env",
    "/static/js/..%5C..%5C..%5C.env", "/static/data//etc/passwd",
])
def test_no_path_leaves_the_static_folder(real_app, path):
    response = _visitor(real_app, "127.0.0.1", "localhost:8000").get(path)
    assert response.status_code in (400, 404)
    assert "FEC_API_KEY" not in response.text and "fastapi" not in response.text.lower()


def test_district_parameter_never_names_a_file(real_app):
    from app.services import municipal_service

    client = _visitor(real_app, "127.0.0.1", "localhost:8000")
    for value in ("x/../../../requirements", "..\\..\\x", "12345", "12a4", "１２３４"):
        assert client.get("/api/state/34/municipalities.geojson", params={"district": value}).status_code in (404, 422), value
        assert client.get("/api/state/34/precincts.geojson", params={"district": value}).status_code in (404, 422), value
        assert municipal_service.geometry("34", value) is None, value


def test_owner_only_tools_follow_the_request(real_app, monkeypatch):
    monkeypatch.setenv("METTERNICH_ENABLED", "1")  # exercise archived assistant permissions explicitly
    from app.services import metternich_chat

    asked = []
    monkeypatch.setattr(metternich_chat, "answer", lambda text, db, **kw: asked.append(text) or {"text": "stub", "kind": "answer", "sources": []})
    question = {"text": "Why do you think the Senate race in Maine is so close this year?"}

    def ask(client, **headers):
        before = len(asked)
        response = client.post("/api/metternich/command", json=question, headers={"origin": str(client.base_url).rstrip("/"), **headers})
        return response, len(asked) > before

    owner = _visitor(real_app, "127.0.0.1", "localhost:8000")
    assert owner.get("/api/ops/jobs").status_code == 200
    assert owner.get("/openapi.json").status_code == 200
    assert "rooms" in owner.get("/api/remote/rooms").json()
    response, called = ask(owner)
    assert response.status_code == 200 and called                # the owner's question reaches the AI account

    strangers = [
        (_visitor(real_app, "8.8.8.8", "198.51.100.20:8000"), {}),
        (_visitor(real_app, "127.0.0.1", "abc123.ngrok-free.app"), {"x-forwarded-for": "198.51.100.7"}),
        (_visitor(real_app, "127.0.0.1", "my-map.example-tunnel.com"), {}),
        (_visitor(real_app, "127.0.0.1", "evil.example.com:8000"), {}),
    ]
    for client, headers in strangers:
        assert client.get("/api/ops/jobs", headers=headers).status_code == 404
        assert client.get("/api/ops/live-status", headers=headers).status_code == 404
        assert client.get("/api/remote/rooms", headers=headers).json() == {"rooms": []}
        response, called = ask(client, **headers)
        assert response.status_code == 200 and not called and "not available on this site" in response.text
        assert client.post("/api/israel/relay", content=b"{}", headers={"origin": "https://votes26.bechirot.gov.il", **headers}).status_code == 403
        assert client.get("/api/metternich/account", headers=headers).json()["can_configure"] is False
        assert client.post("/api/metternich/account", json={"api_key": "x" * 40}, headers={"origin": str(client.base_url).rstrip("/"), **headers}).status_code == 403
        assert client.get("/api/remote/join-info", params={"room": "ABC123"}, headers=headers).status_code == 400    # a short code works on the owner's network only
        assert "REMOTE_STRONG_ROOM_CODES = true" in client.get("/", headers=headers).text

    assert "REMOTE_STRONG_ROOM_CODES = false" in owner.get("/").text


def test_public_site_keeps_the_owner_tools_closed(real_app, public, monkeypatch):
    monkeypatch.setenv("METTERNICH_ENABLED", "1")  # exercise archived assistant permissions explicitly
    from app.services import metternich_chat

    asked = []
    monkeypatch.setattr(metternich_chat, "answer", lambda text, db, **kw: asked.append(text) or {"text": "stub", "kind": "answer", "sources": []})
    visitor = _visitor(real_app, "8.8.8.8", "www.site.example")
    on_the_server = _visitor(real_app, "127.0.0.1", "localhost:8080")
    for client in (visitor, on_the_server):
        assert client.get("/").status_code == 200
        assert client.get("/api/ops/jobs").status_code == 404
        assert client.get("/api/remote/rooms").json() == {"rooms": []}
        assert client.post("/api/israel/relay", content=b"{}", headers={"origin": "https://votes26.bechirot.gov.il"}).status_code == 403
        response = client.post("/api/metternich/command", json={"text": "Why do you think the Senate race in Maine is so close this year?"},
                               headers={"origin": str(client.base_url).rstrip("/")})
        assert response.status_code == 200 and not asked
    monkeypatch.setenv("OPS_TOKEN", "token-for-this-test")
    assert visitor.get("/api/ops/jobs", headers={"X-Ops-Token": "token-for-this-test"}).status_code == 200
    assert visitor.get("/api/ops/jobs", headers={"X-Ops-Token": "wrong"}).status_code == 404
    monkeypatch.setenv("METTERNICH_PUBLIC_CHAT", "1")           # the owner may open questions to visitors; the daily cap still applies
    visitor.post("/api/metternich/command", json={"text": "Why do you think the Senate race in Maine is so close this year?"}, headers={"origin": "http://www.site.example"})
    assert len(asked) == 1


def test_room_codes():
    from app.api import routes_remote

    home = scope("192.168.1.23", "192.168.1.10:8000")
    stranger = scope("8.8.8.8", "site.example")
    assert routes_remote.room_code_allowed("ABC123", home)
    assert not routes_remote.room_code_allowed("ABC123", stranger)
    assert not routes_remote.room_code_allowed("A" * 15, stranger)
    assert routes_remote.room_code_allowed("ABCDEFGHJKLMNPQRSTUVWX23", stranger)


def test_the_relay_process_recognises_the_main_server_by_their_shared_token(monkeypatch):
    with_token = lambda peer, token: scope(peer, "display.example:8000", x_relay_token=token)
    assert not security.relay_parent(with_token("127.0.0.1", "t0ken"))               # not the relay process: the header means nothing
    monkeypatch.setenv("REMOTE_RELAY_CHILD", "1")
    assert not security.relay_parent(with_token("127.0.0.1", ""))                    # no token configured: nothing matches
    monkeypatch.setenv("REMOTE_RELAY_TOKEN", "t0ken")
    assert security.relay_parent(with_token("127.0.0.1", "t0ken"))
    assert not security.relay_parent(with_token("127.0.0.1", "t0keN"))
    assert not security.relay_parent(with_token("127.0.0.1", "tøken"))          # a non-ASCII value is a mismatch, not an error
    assert not security.relay_parent(with_token("8.8.8.8", "t0ken"))                 # the main server only ever connects from this machine
    assert not security.relay_parent(scope("127.0.0.1", "display.example:8000"))


def _relay_app():
    from fastapi import FastAPI

    from app.api import routes_remote

    app = FastAPI()
    app.include_router(routes_remote.router)
    return app, routes_remote


LONG_ROOM = "ABCDEFGHJKLMNPQRSTUVWX23"


def _joined(routes_remote, room: str, members: int = 2):
    """Each test socket is served on its own thread: a connection can be open a moment before the relay has put it in the room, and a message sent in that
    moment has no one to reach (the test would then wait for it forever)."""
    deadline = time.monotonic() + 15
    while len(routes_remote.manager.rooms.get(room, {})) < members:
        assert time.monotonic() < deadline, f"the relay never held {members} members in {room}"
        time.sleep(0.01)


def test_a_visitor_cannot_use_the_relay_to_move_bulk_data(monkeypatch):
    app, routes_remote = _relay_app()
    monkeypatch.setattr(routes_remote, "_public_bytes", security.RateLimiter(rate=1.0, burst=3000.0))
    visitor = _visitor(app, "8.8.8.8", "site.example")
    small = {"type": "navigate", "path": "/state/24"}
    large = {"type": "dom-sync", "regions": {"map": "x" * 5000}}                     # a valid frame, larger than what is left of this visitor's budget
    with visitor.websocket_connect(f"/ws/remote/{LONG_ROOM}/display") as display, visitor.websocket_connect(f"/ws/remote/{LONG_ROOM}/control") as control:
        _joined(routes_remote, LONG_ROOM)
        control.send_text(json.dumps(small))
        assert display.receive_json() == small
        control.send_text(json.dumps(large))                                         # dropped: never relayed
        control.send_text(json.dumps({**small, "path": "/state/36"}))
        assert display.receive_json() == {"type": "navigate", "path": "/state/36"}

    # The owner's own devices have no such budget: the same large frame goes through.
    home = _visitor(app, "192.168.1.23", "192.168.1.10:8000")
    with home.websocket_connect("/ws/remote/HOME01/display") as display, home.websocket_connect("/ws/remote/HOME01/control") as control:
        _joined(routes_remote, "HOME01")
        control.send_text(json.dumps(large))
        assert display.receive_json() == large


def test_broadcasting_can_be_switched_off_for_visitors(monkeypatch, real_app):
    app, routes_remote = _relay_app()
    monkeypatch.setenv("REMOTE_PUBLIC", "0")
    stranger, home = _visitor(app, "8.8.8.8", "site.example"), _visitor(app, "192.168.1.23", "192.168.1.10:8000")
    assert not routes_remote.broadcast_available(scope("8.8.8.8", "site.example")) and routes_remote.broadcast_available(scope("192.168.1.23", "192.168.1.10:8000"))
    with pytest.raises(WebSocketDisconnect):
        with stranger.websocket_connect(f"/ws/remote/{LONG_ROOM}/display"):
            pass
    assert stranger.get("/api/remote/join-info", params={"room": LONG_ROOM}).status_code == 404
    with home.websocket_connect("/ws/remote/HOME02/display"):                        # the owner's own devices keep it
        pass
    assert home.get("/api/remote/join-info", params={"room": "HOME02"}).status_code == 200
    button = re.compile(r'<button type="button" id="remote-toggle-btn" class="settings-menu-item"( hidden)?>')
    assert button.search(_visitor(real_app, "8.8.8.8", "site.example").get("/").text).group(1) == " hidden"
    assert button.search(_visitor(real_app, "127.0.0.1", "localhost:8000").get("/").text).group(1) is None
    monkeypatch.delenv("REMOTE_PUBLIC")
    assert button.search(_visitor(real_app, "8.8.8.8", "site.example").get("/").text).group(1) is None


def test_only_the_servers_own_secrets_are_sent_to_the_host(tmp_path):
    """scripts/push_fly_secrets.py copies secrets from .env to the hosting service. A setting meant for the owner's computer alone must never go with them."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("push_fly_secrets", ROOT / "scripts" / "push_fly_secrets.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = tmp_path / ".env"
    env.write_text("# a comment\nFEC_API_KEY=abc=def\nOPS_TOKEN=tok_123456\nSTATSNZ_API_KEY=\nELECTION_TERMINAL_PUBLIC=0\nTRUST_LOCAL_NETWORK=0\n"
                   "DATABASE_URL=postgresql://user:pw@host/db\nANTHROPIC_API_KEY=sk-test-000000\n\nnot a setting\n", encoding="utf-8")
    values = module.read_env(env)
    assert values["FEC_API_KEY"] == "abc=def"                                         # only the first "=" separates name from value
    assert module.select_secrets(values) == {"FEC_API_KEY": "abc=def", "OPS_TOKEN": "tok_123456"}       # the empty one and every other name stay behind
    assert module.select_secrets(values, with_assistant=True).keys() == {"FEC_API_KEY", "OPS_TOKEN", "ANTHROPIC_API_KEY"}
    assert "ELECTION_TERMINAL_PUBLIC" not in module.SERVER_SECRETS and "DATABASE_URL" not in module.SERVER_SECRETS
    assert module.without_values("set OPS_TOKEN to tok_123456", {"OPS_TOKEN": "tok_123456"}) == "set OPS_TOKEN to [hidden]"
    assert module.app_name(ROOT / "fly.toml")


def test_api_reference_is_not_served_from_a_public_site():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert '{"docs_url": None, "redoc_url": None, "openapi_url": None}' in source and "security.public_mode()" in source


def test_owner_only_background_tools_stay_off_on_a_public_site(public, monkeypatch):
    from app.services import boot_check, broadcast_relay

    monkeypatch.delenv("REMOTE_RELAY_ENABLED", raising=False)
    monkeypatch.delenv("BOOT_CHECK_ENABLED", raising=False)
    assert boot_check.maybe_trigger_boot_check() is False       # never starts an unattended agent with full permissions on a server
    assert broadcast_relay.relay.enabled is False if not callable(broadcast_relay.relay.enabled) else broadcast_relay.relay.enabled() is False
