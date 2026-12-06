"""Security rules for running The Election Terminal where strangers can reach it (SECURITY_AUDIT.md).

The program began as a desktop tool: one owner, one computer, a tablet on the same network. A public website has different needs, and this module holds the
rules that differ between the two, in one place:

  * `public_mode()` -- the deployment is a public website. On automatically on Fly.io (FLY_APP_NAME is set there); anywhere else set ELECTION_TERMINAL_PUBLIC=1
    (and =0 forces it off). In public mode the owner-only tools are closed or restricted, requests are rate limited per visitor, and HSTS is sent.
  * `is_owner_local(scope)` / `is_trusted_network(scope)` -- who a single request comes from. Always nobody in public mode. In a desktop launch a request
    counts as the owner's own only when it comes from a loopback / home-network / Tailscale address, carries no forwarding header (so it was not relayed by
    a proxy or tunnel) AND asks for a private name (localhost, a private address, a bare machine name). The last test is what stops a tunnel that adds no
    headers, and a hostile web page that points its own domain at this computer (DNS rebinding), from being taken for the owner.
  * `client_ip(scope)` -- the visitor's address for rate limits. A header is believed only where it cannot be forged: Fly's proxy overwrites Fly-Client-IP,
    a header the owner names in CLIENT_IP_HEADER, and X-Forwarded-For when the connection itself comes from this machine or its private network (a reverse
    proxy or tunnel agent, the only things that can connect from there).
  * `RateLimiter`, `ConnectionGate`, `TtlCache` -- bounded, in-process, no dependency.
  * `SecurityMiddleware` -- response headers (Content-Security-Policy with a per-request nonce, nosniff, frame, referrer and permissions policies, HSTS),
    an optional Host allow-list, a request-body size cap, and per-visitor rate limits and WebSocket connection caps for everyone who is not the owner.

Nothing here stores anything about a visitor beyond an address and a token count held in memory for a few minutes.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from typing import Callable

logger = logging.getLogger(__name__)

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

# Headers a reverse proxy, CDN or tunnel adds. A request carrying one did not come straight from the owner's own device.
FORWARDING_HEADERS = (b"x-forwarded-for", b"forwarded", b"x-real-ip", b"cf-connecting-ip", b"fly-client-ip", b"true-client-ip", b"x-forwarded-host", b"x-forwarded-proto")
# Address ranges, named explicitly. Python's own `is_private` also covers documentation, benchmarking and transition ranges (2001::/23 holds Teredo
# addresses of real internet hosts), which is wider than "the owner's own computer or network".
_LOOPBACK_NETS = tuple(ipaddress.ip_network(n) for n in ("127.0.0.0/8", "::1/128"))
_LAN_NETS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10"))
_CGNAT_NETS = (ipaddress.ip_network("100.64.0.0/10"),)    # carrier-grade NAT range: Tailscale addresses live here, and so do some providers' customers
_TAILSCALE_V6_NETS = (ipaddress.ip_network("fd7a:115c:a1e0::/48"),)   # Tailscale's own IPv6 range (inside the unique-local block)


def env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name, "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    return default


def env_number(name: str, default: float, *, minimum: float = 0.0) -> float:
    try:
        return max(minimum, float(os.environ.get(name, "")))
    except ValueError:
        return default


def public_mode() -> bool:
    """True when this server is a public website (see the module docstring)."""
    explicit = os.environ.get("ELECTION_TERMINAL_PUBLIC", "").strip().lower()
    if explicit in _TRUE:
        return True
    if explicit in _FALSE:
        return False
    return bool(os.environ.get("FLY_APP_NAME"))


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# Who is asking
# ---------------------------------------------------------------------------------------------------------------------------------------------------------

def _header(scope, name: bytes) -> str | None:
    for key, value in scope.get("headers") or ():
        if key == name:
            try:
                return value.decode("latin-1")
            except Exception:
                return None
    return None


def _parse_ip(value: str | None):
    if not value:
        return None
    text = value.strip()
    if text.startswith("[") and "]" in text:
        text = text[1:text.index("]")]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    return mapped or address


def peer_ip(scope) -> str | None:
    """The address of the machine that opened the connection (a proxy's address when there is one)."""
    client = scope.get("client")
    return client[0] if client else None


def came_through_proxy(scope) -> bool:
    return any(key in FORWARDING_HEADERS for key, _ in scope.get("headers") or ())


def server_ip(scope) -> str | None:
    """The address of THIS machine the connection arrived on (which network interface). Set by the web server from the socket; a visitor cannot choose it."""
    server = scope.get("server")
    return server[0] if server else None


def _within(value: str | None, networks) -> bool:
    address = _parse_ip(value)
    return address is not None and any(address.version == network.version and address in network for network in networks)


def _is_loopback(value: str | None) -> bool:
    return _within(value, _LOOPBACK_NETS)


def _is_private(value: str | None) -> bool:
    """A loopback, home/office network or Tailscale-range address."""
    return _within(value, _LOOPBACK_NETS + _LAN_NETS + _CGNAT_NETS)


def _peer_is_private(scope) -> bool:
    """The connecting machine is this computer or on its own network."""
    peer = peer_ip(scope)
    if _within(peer, _LOOPBACK_NETS + _TAILSCALE_V6_NETS):
        return True
    if _within(peer, _CGNAT_NETS):
        # Tailscale shares this range with internet providers that put their customers behind carrier-grade NAT, where a neighbour's address looks the
        # same. A peer in it is one of the owner's devices only when the connection arrived on this machine's own Tailscale address; a neighbour coming
        # in through a forwarded router port arrives on the home-network address instead. (A test client names its server; real servers give an address.)
        return _within(server_ip(scope), _CGNAT_NETS)
    # The home or office network. On Wi-Fi the owner does not control (a campus, a cafe, a hotel) everyone else on it is in these ranges too:
    # TRUST_LOCAL_NETWORK=0 then leaves only this computer and the owner's Tailscale devices trusted.
    return env_flag("TRUST_LOCAL_NETWORK", True) and _within(peer, _LAN_NETS)


_PRIVATE_NAME_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localhost", ".localdomain")   # none of these exists on the public internet
_MACHINE_NAME_RE = re.compile(r"^[a-z0-9_-]{1,63}$")


def _extra_trusted_hosts() -> set[str]:
    """TRUSTED_HOSTS: further names the owner uses for this computer on their own network (comma separated), e.g. a home DNS name."""
    return {name.strip().lower().rstrip(".") for name in os.environ.get("TRUSTED_HOSTS", "").split(",") if name.strip()}


def host_is_private(host: str | None) -> bool:
    """True when the Host header names this computer or its network rather than a public site: localhost, a loopback / private / Tailscale address, a bare
    machine name ("michael-pc"), or a home-network name ("michael-pc.local"). A tunnel's public name, a real domain, and the domain of a web page that has
    pointed itself at this computer are none of these."""
    if not host:
        return False
    name = host.strip().lower()
    if name.startswith("["):                                   # [IPv6]:port
        name = name[1:name.index("]")] if "]" in name else name
    elif name.count(":") == 1:                                 # name:port
        name = name.rsplit(":", 1)[0]
    name = name.rstrip(".")
    if _parse_ip(name) is not None:
        return _is_private(name)
    if name == "localhost" or name in _extra_trusted_hosts() or name.endswith(_PRIVATE_NAME_SUFFIXES):
        return True
    return bool(_MACHINE_NAME_RE.match(name))                  # one label, no dot: a machine name on the local network, never a public site


def _tailnet_name(host: str | None, scope) -> bool:
    """A Tailscale name (machine.tailnet-name.ts.net) used by a device on the owner's own tailnet. Counted only when the connection itself came from a
    Tailscale address and arrived on this machine's Tailscale address: the same name reached from the public internet (Tailscale Funnel) arrives from
    this machine's own address instead, and no outside web page can point a .ts.net name at an address of its choosing."""
    if not host or host.count(":") > 1:
        return False
    name = host.strip().lower().rsplit(":", 1)[0].rstrip(".")
    tailscale = _CGNAT_NETS + _TAILSCALE_V6_NETS
    return name.endswith(".ts.net") and _within(peer_ip(scope), tailscale) and _within(server_ip(scope), tailscale)


def _direct_and_private(scope) -> bool:
    if came_through_proxy(scope):
        return False
    host = _header(scope, b"host")
    return host_is_private(host) or _tailnet_name(host, scope)


def is_owner_local(scope) -> bool:
    """A request made on the owner's own computer, directly, in a desktop launch. Always False in public mode: there the server's own address is where a
    reverse proxy on the same machine connects from, so it proves nothing (the owner reaches the health endpoints with OPS_TOKEN instead)."""
    if public_mode():
        return False
    return _is_loopback(peer_ip(scope)) and _direct_and_private(scope)


def is_trusted_network(scope) -> bool:
    """A request from the owner's own computer or network in a desktop launch: loopback, home/office LAN or the Tailscale range, asked for by a private
    name and not relayed by a proxy or tunnel. Always False in public mode."""
    if public_mode():
        return False
    return _peer_is_private(scope) and _direct_and_private(scope)


def relay_parent(scope) -> bool:
    """In the broadcast relay process only: a request from the main server itself, proved by the random token the main server handed the relay when it
    started it. The main server asks on a visitor's behalf after applying the visitor rules itself, so the relay does not apply them a second time (to
    the relay every such request would otherwise look like one busy visitor at the server's own address)."""
    if os.environ.get("REMOTE_RELAY_CHILD") != "1":
        return False
    token = os.environ.get("REMOTE_RELAY_TOKEN", "")
    supplied = _header(scope, b"x-relay-token") or ""
    # Compared as bytes: comparing text raises on a non-ASCII value, which a stranger could send to make the relay answer with an error.
    return bool(token) and _is_loopback(peer_ip(scope)) and hmac.compare_digest(supplied.encode("utf-8", "ignore"), token.encode("utf-8"))


def is_trusted(scope) -> bool:
    """The owner's own computer or network (see the functions above). Everyone else is a visitor: limited, and kept out of the owner-only tools."""
    return is_trusted_network(scope)                           # loopback is private too, so this covers is_owner_local


def client_ip(scope) -> str:
    """The visitor's address, for rate limiting. Falls back to the connecting peer, which behind an unnamed proxy is the proxy itself."""
    names = []
    if os.environ.get("FLY_APP_NAME"):
        names.append(b"fly-client-ip")                   # set (and overwritten) by Fly's edge proxy
    configured = os.environ.get("CLIENT_IP_HEADER", "").strip().lower()
    if configured:
        names.append(configured.encode("latin-1", "ignore"))
    peer = peer_ip(scope)
    if _is_private(peer):
        # The connection comes from this machine or its private network, where only a reverse proxy or tunnel agent connects from when a forwarding
        # header is present: the address it appended is the visitor's. A visitor connecting straight from the internet cannot use this to pose as another.
        names.append(b"x-forwarded-for")
    for name in names:
        value = _header(scope, name)
        if value:
            address = _parse_ip(value.split(",")[-1])    # the last hop is the one the trusted proxy appended
            if address is not None:
                return _visitor_key(address)
    address = _parse_ip(peer)
    return _visitor_key(address) if address is not None else (peer or "unknown")


def _visitor_key(address) -> str:
    """One allowance per IPv4 address, and per /64 for IPv6: a single IPv6 customer is given a whole /64 (2^64 addresses) and could otherwise present
    a new address, and so a fresh allowance, on every request."""
    if address.version == 6:
        return str(ipaddress.IPv6Network((int(address) >> 64 << 64, 64)))
    return str(address)


def ops_token_valid(supplied: str | None) -> bool:
    expected = os.environ.get("OPS_TOKEN", "")
    return bool(expected) and bool(supplied) and hmac.compare_digest(supplied.encode("utf-8", "ignore"), expected.encode("utf-8"))


def ops_access_allowed(scope) -> bool:
    """Health/diagnostic endpoints (/api/ops/*): the owner's own machine or network, or anyone presenting OPS_TOKEN in an X-Ops-Token header."""
    return is_owner_local(scope) or is_trusted_network(scope) or ops_token_valid(_header(scope, b"x-ops-token"))


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# Bounded in-process limiters
# ---------------------------------------------------------------------------------------------------------------------------------------------------------

class RateLimiter:
    """Token buckets keyed by visitor: `rate` requests a second sustained, bursts up to `burst`. At most `max_keys` visitors are remembered (least recent dropped)."""

    def __init__(self, rate: float, burst: float, *, max_keys: int = 20_000, now: Callable[[], float] = time.monotonic):
        self.rate, self.burst, self.max_keys, self._now = float(rate), float(burst), max_keys, now
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, key: str, cost: float = 1.0) -> bool:
        with self._lock:
            now = self._now()
            tokens, updated = self._buckets.pop(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - updated) * self.rate)
            allowed = tokens >= cost
            if allowed:
                tokens -= cost
            self._buckets[key] = (tokens, now)
            while len(self._buckets) > self.max_keys:
                self._buckets.popitem(last=False)
            return allowed

    def retry_after(self, key: str, cost: float = 1.0) -> int:
        with self._lock:
            tokens, _ = self._buckets.get(key, (self.burst, 0.0))
        if self.rate <= 0:
            return 60
        return max(1, int((cost - tokens) / self.rate) + 1)


class ConnectionGate:
    """Counts open WebSockets, in total and per visitor, so one address cannot hold them all."""

    def __init__(self, per_key: int, total: int):
        self.per_key, self.total = per_key, total
        self._counts: dict[str, int] = {}
        self._open = 0
        self._lock = threading.Lock()

    def enter(self, key: str) -> bool:
        with self._lock:
            if self._open >= self.total or self._counts.get(key, 0) >= self.per_key:
                return False
            self._counts[key] = self._counts.get(key, 0) + 1
            self._open += 1
            return True

    def leave(self, key: str) -> None:
        with self._lock:
            count = self._counts.get(key, 0)
            if count <= 1:
                self._counts.pop(key, None)
            else:
                self._counts[key] = count - 1
            self._open = max(0, self._open - 1)

    def snapshot(self) -> dict:
        with self._lock:
            return {"open": self._open, "visitors": len(self._counts)}


class TtlCache:
    """A small answer cache for endpoints that call someone else's API: one outside request per key per `ttl` seconds however many visitors ask, and a
    second visitor asking while the first request is still out waits for that answer instead of sending another (single flight). Failures are not kept."""

    def __init__(self, ttl, *, max_keys: int = 2_000, now: Callable[[], float] = time.monotonic):
        self._ttl, self.max_keys, self._now = ttl, max_keys, now               # ttl: seconds, or a function returning them (read on every lookup)
        self._values: OrderedDict[object, tuple[float, object]] = OrderedDict()
        self._locks: dict[object, threading.Lock] = {}
        self._guard = threading.Lock()

    def get(self, key, produce: Callable[[], object], *, keep: Callable[[object], bool] = lambda value: value is not None):
        ttl = self._ttl() if callable(self._ttl) else self._ttl
        if ttl <= 0:
            return produce()
        with self._guard:
            hit = self._values.get(key)
            if hit and self._now() - hit[0] < ttl:
                return hit[1]
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            with self._guard:
                hit = self._values.get(key)
                if hit and self._now() - hit[0] < ttl:
                    return hit[1]
            try:
                value = produce()
            finally:
                with self._guard:
                    self._locks.pop(key, None)
            if keep(value):
                with self._guard:
                    self._values[key] = (self._now(), value)
                    self._values.move_to_end(key)
                    while len(self._values) > self.max_keys:
                        self._values.popitem(last=False)
            return value

    def clear(self) -> None:
        with self._guard:
            self._values.clear()


def upstream_cache(seconds: float) -> TtlCache:
    """The cache an upstream-backed endpoint uses: live only on a public site (a desktop launch keeps asking the source on every refresh, as it always has)."""
    return TtlCache(lambda: seconds if public_mode() else 0.0)


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# Text that came from someone else's page
# ---------------------------------------------------------------------------------------------------------------------------------------------------------

# "<" followed by a letter, "/", "!" or "?" is where an HTML parser starts a tag, a closing tag, a comment or a declaration. Anything else ("< 1%", "a < b")
# is plain text to a browser and is left alone.
_COMPLETE_MARKUP_RE = re.compile(r"<!--.*?-->|<[A-Za-z/!?][^<>]*>", re.S)       # a whole comment or tag: removed, the text around it kept
_OPEN_MARKUP_RE = re.compile(r"<!--|<(?=[A-Za-z/!?])")                          # a comment or tag that is opened and never closed: only its opener is removed


# A quote followed by something shaped like an HTML attribute (`" style=`, `'onclick=`). The pages also write text inside attributes (an image address,
# a link, a tooltip), where such a quote would end the attribute and start one of the text's own. Ordinary quotes -- Robert "Bob" Smith, O'Brien --
# are not followed by `name=` and are never touched.
_ATTRIBUTE_BREAK_RE = re.compile(r"""["'](?=[ \t\r\n\f]*[A-Za-z_:][-A-Za-z0-9_:.]*[ \t\r\n\f]*=)""")
_TYPOGRAPHIC_QUOTE = {'"': "\u201d", "'": "\u2019"}


def strip_markup(text: str) -> str:
    """`text` with HTML tags and comments removed (the text inside and around them kept). Election data is names, numbers and addresses: none of it is
    markup, and a scraped page must never be able to hand the browser a tag.

    Repeated until nothing changes, so pieces cannot be arranged to join into a tag once the first pass has run ("<<b>script>"). A tag that is opened but
    never closed loses only its "<": a browser would otherwise swallow everything after it, or close it with the page's own next ">". A quote that would
    open an attribute of the text's own becomes its typographic twin, which reads the same and ends nothing."""
    if "<" in text:
        while True:
            cleaned = _OPEN_MARKUP_RE.sub("", _COMPLETE_MARKUP_RE.sub("", text))
            if cleaned == text:
                break
            text = cleaned
    if ('"' in text or "'" in text) and "=" in text:
        text = _ATTRIBUTE_BREAK_RE.sub(lambda match: _TYPOGRAPHIC_QUOTE[match.group(0)], text)
    return text


_PLAIN_TYPES = (int, float, bool, type(None))


def neutralize_markup(value, *, _depth: int = 0):
    """A JSON-shaped value with `strip_markup` applied to every string (keys included). Returns the same object when nothing needed changing, and copies
    only the containers on the way to a changed string (a 40 MB boundary file with no markup costs one pass and no copy)."""
    if isinstance(value, str):
        return strip_markup(value)
    if _depth > 200 or isinstance(value, _PLAIN_TYPES):
        return value
    if isinstance(value, dict):
        out = None
        for key, item in value.items():
            new_key = strip_markup(key) if isinstance(key, str) else key
            new_item = item if isinstance(item, _PLAIN_TYPES) else neutralize_markup(item, _depth=_depth + 1)
            if out is None and (new_key is not key or new_item is not item):
                out = {}
                for earlier_key, earlier_item in value.items():
                    if earlier_key is key:
                        break
                    out[earlier_key] = earlier_item
            if out is not None:
                out[new_key] = new_item
        return value if out is None else out
    if isinstance(value, (list, tuple)):
        out = None
        for index, item in enumerate(value):
            if isinstance(item, _PLAIN_TYPES):
                continue
            new_item = neutralize_markup(item, _depth=_depth + 1)
            if new_item is not item:
                if out is None:
                    out = list(value)
                out[index] = new_item
        return value if out is None else out
    return value


def neutralize_json_text(text: str) -> str:
    """Already-serialized JSON with the same rule applied. Text with nothing to clean (nearly every file) is returned untouched without being parsed;
    text that is not valid JSON is returned as it came, for the caller's own validation to reject."""
    if "<" not in text and not _JSON_ATTRIBUTE_BREAK_RE.search(text.encode("utf-8", "ignore")):
        return text
    try:
        value = json.loads(text)
    except ValueError:
        return text
    cleaned = neutralize_markup(value)
    return text if cleaned is value else json.dumps(cleaned, ensure_ascii=False)


_TAG_START_BYTES_RE = re.compile(rb"<[A-Za-z/!?]")
# The attribute-opening quote as it looks inside serialized JSON: a double quote is written \" there, and white space may be written \n, \t, \r or \f.
_JSON_ATTRIBUTE_BREAK_RE = re.compile(rb"""(?:\\"|')(?:[ \t\r\n]|\\[nrtf])*[A-Za-z_:][-A-Za-z0-9_:.]*(?:[ \t\r\n]|\\[nrtf])*=""")


def neutralize_json_bytes(body: bytes) -> bytes:
    """A JSON body this server serialized, with the same rule applied. Returns the very same object when nothing needed changing: a body with nothing
    that looks like a tag or an attribute-opening quote (nearly every answer) costs two scans of its bytes and is never parsed."""
    if not ((b"<" in body and _TAG_START_BYTES_RE.search(body)) or (b"=" in body and _JSON_ATTRIBUTE_BREAK_RE.search(body))):
        return body
    try:
        value = json.loads(body)
    except ValueError:
        return body
    cleaned = neutralize_markup(value)
    if cleaned is value:
        return body
    try:
        return json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        return body


@lru_cache(maxsize=4096)
def _cleaned_file(path: str, mtime_ns: int, size: int) -> bytes | None:
    del mtime_ns, size                               # part of the key: a rewritten file is looked at again
    with open(path, "rb") as handle:
        data = handle.read()
    cleaned = neutralize_json_bytes(data)
    if cleaned is data:
        return None
    logger.warning("Published data file %s holds HTML markup; it is being served cleaned. Its builder should publish through ingestion.atomic_write.", path)
    return cleaned


def cleaned_data_file(path) -> bytes | None:
    """For a JSON/GeoJSON file about to be sent to a browser: None when it holds nothing to clean (every file, normally -- one scan per version of the
    file, then remembered), else its bytes with the published-data rule applied. Most builders publish through ingestion/atomic_write.py, which cleans as
    it writes; this is for the ones that write their file directly, and for files copied in by hand. Never raises: on any failure the file is served as it is."""
    try:
        stat = os.stat(path)
        return _cleaned_file(str(path), stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError, MemoryError, RecursionError):
        return None


def safe_http_url(value) -> str | None:
    """`value` when it is an http(s) address (or a same-site path), else None. A `javascript:` or `data:` address from a scraped page is never passed on as a link."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.startswith("/") and not text.startswith("//"):
        return text
    if re.match(r"^https?://[^\s<>\"'`]+$", text, re.I):
        return text
    return None


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# Response headers
# ---------------------------------------------------------------------------------------------------------------------------------------------------------

_HOST_RE = re.compile(r"^([A-Za-z0-9.-]{1,253})(?::(\d{1,5}))?$")
PERMISSIONS_POLICY = ("accelerometer=(), ambient-light-sensor=(), autoplay=(self), bluetooth=(), camera=(), display-capture=(), geolocation=(), gyroscope=(), "
                      "hid=(), magnetometer=(), microphone=(self), midi=(), payment=(), serial=(), usb=(), xr-spatial-tracking=(), fullscreen=(self)")


def csp_mode() -> str:
    """'enforce' (default), 'report' (Content-Security-Policy-Report-Only: violations are logged by the browser, nothing is blocked) or 'off'."""
    mode = os.environ.get("CSP_MODE", "enforce").strip().lower()
    return mode if mode in ("enforce", "report", "off") else "enforce"


GTM_CONTAINER_ID = "GTM-MZR78WDF"                       # the owner's Google Tag Manager container (2026-12-06)
_GTM_ID_RE = re.compile(r"^GTM-[A-Z0-9]{4,12}$")
GTM_SCRIPT_HOST = "https://www.googletagmanager.com"
GTM_CONNECT_HOSTS = ("https://www.googletagmanager.com", "https://www.google-analytics.com", "https://*.google-analytics.com",
                     "https://*.analytics.google.com", "https://*.googletagmanager.com", "https://stats.g.doubleclick.net")


def analytics_container() -> str | None:
    """The Google Tag Manager container to load, or None. Only the public website measures visitors: the owner's own computer, a local copy and the tests
    load nothing from Google. `ANALYTICS_CONTAINER_ID` replaces the id (empty turns it off)."""
    if not public_mode():
        return None
    value = os.environ.get("ANALYTICS_CONTAINER_ID", GTM_CONTAINER_ID).strip().upper()
    return value if _GTM_ID_RE.match(value) else None


def content_security_policy(nonce: str, host: str | None, analytics: bool = False) -> str:
    """The policy for one HTML response. Scripts run only from this site or with this response's nonce, so markup injected into the page (a scraped name,
    a mirrored broadcast frame) cannot run code; inline event handlers and `javascript:` links do not run at all. `analytics` (public site only) also lets
    the page load Google Tag Manager's own script and send its measurements to Google."""
    connect = ["'self'"]
    match = _HOST_RE.match(host or "")
    if match:
        # The page's own WebSockets (and the broadcast relay, same host on another port).
        connect += [f"ws://{match.group(1)}:*", f"wss://{match.group(1)}:*"]
    if analytics:
        connect += GTM_CONNECT_HOSTS
    directives = [
        "default-src 'self'",
        f"script-src 'self' 'nonce-{nonce}'" + (f" {GTM_SCRIPT_HOST}" if analytics else ""),
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        "img-src 'self' data: blob: https:",
        "media-src 'self' blob: data:",
        "connect-src " + " ".join(connect),
        "object-src 'self'",
        "frame-src 'self'",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'self'",
    ]
    return "; ".join(directives)


def register_static_types() -> None:
    """Fixed media types for the files this app serves. Windows takes them from the registry, where ".js" is sometimes "text/plain": with
    `X-Content-Type-Options: nosniff` a browser would then refuse to run the page's own scripts."""
    for extension, media_type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"), (".json", "application/json"),
                                  (".geojson", "application/geo+json"), (".svg", "image/svg+xml"), (".webmanifest", "application/manifest+json"),
                                  (".png", "image/png"), (".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".webp", "image/webp"), (".ico", "image/x-icon"),
                                  (".woff", "font/woff"), (".woff2", "font/woff2"), (".ttf", "font/ttf"), (".pdf", "application/pdf"), (".txt", "text/plain"),
                                  (".md", "text/plain")):
        mimetypes.add_type(media_type, extension)


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# The middleware
# ---------------------------------------------------------------------------------------------------------------------------------------------------------

# Endpoints that call an outside service, start heavy work or send a very large file: a much smaller allowance per visitor.
COSTLY_PATH_RE = re.compile(r"^/api/state/[^/]+/race/\d+/(?:fundraising|polymarket-odds|polymarket-odds-history)$"
                            r"|^/api/(?:france|brazil|gambia)/polymarket-odds(?:-history)?$"
                            r"|^/api/metternich/|^/api/remote/join-info$|^/datasheet\.pdf$|^/api/nz/electorate/")
BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# Paths with their own, larger, validated body limit.
OWN_BODY_LIMIT_PATHS = {"/api/israel/relay"}


def _allowed_hosts() -> list[str]:
    return [h.strip().lower() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()]


def host_allowed(host: str | None, allowed: list[str]) -> bool:
    if not allowed:
        return True
    name = (host or "").lower()
    if name.startswith("["):
        name = name[: name.find("]") + 1]
    else:
        name = name.split(":")[0]
    for pattern in allowed:
        if pattern == "*" or name == pattern or (pattern.startswith("*.") and name.endswith(pattern[1:])):
            return True
    return False


class SecurityMiddleware:
    """Pure ASGI (it must see WebSockets and must not buffer file responses). Added last in app/main.py, so it wraps every other layer."""

    def __init__(self, app):
        self.app = app
        # Per visitor ADDRESS, and an office, a campus or a phone network puts many real visitors behind one address: the general allowance is sized
        # for that (a page view is about ten counted requests; files under /static/ are not counted), and still stops one source from hammering the API.
        self.general = RateLimiter(env_number("RATE_LIMIT_PER_SECOND", 40.0, minimum=0.1), env_number("RATE_LIMIT_BURST", 1200.0, minimum=1.0))
        self.costly = RateLimiter(env_number("RATE_LIMIT_COSTLY_PER_SECOND", 1.0, minimum=0.01), env_number("RATE_LIMIT_COSTLY_BURST", 30.0, minimum=1.0))
        self.sockets = ConnectionGate(int(env_number("MAX_SOCKETS_PER_VISITOR", 24, minimum=1)), int(env_number("MAX_SOCKETS", 4000, minimum=1)))
        self.max_body = int(env_number("MAX_REQUEST_BODY_BYTES", 262_144, minimum=1024))
        self._refused, self._refused_from, self._refused_reported = 0, set(), time.monotonic()

    def _note_refusal(self, key: str) -> None:
        """Counts what the limits turn away and says so in the log at most once a minute -- a number of requests and of addresses, never the addresses
        themselves -- so the owner can tell an attack (or limits set too tight for a real audience) from a quiet day."""
        self._refused += 1
        if len(self._refused_from) < 10_000:
            self._refused_from.add(key)
        now = time.monotonic()
        if now - self._refused_reported >= 60:
            logger.warning("Visitor limits refused %d request(s) or connection(s) from %d address(es) since the last report", self._refused, len(self._refused_from))
            self._refused, self._refused_from, self._refused_reported = 0, set(), now

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            await self._websocket(scope, receive, send)
        elif scope["type"] == "http":
            await self._http(scope, receive, send)
        else:
            await self.app(scope, receive, send)

    # -- WebSockets ---------------------------------------------------------------------------------------------------------------------------------------
    async def _websocket(self, scope, receive, send):
        if is_trusted(scope) or relay_parent(scope):
            await self.app(scope, receive, send)
            return
        key = client_ip(scope)
        if not self.sockets.enter(key):
            self._note_refusal(key)
            # Refuse during the handshake: the browser sees a failed connection and retries with its usual back-off.
            await receive()
            await send({"type": "websocket.close", "code": 1013})
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.sockets.leave(key)

    # -- HTTP ---------------------------------------------------------------------------------------------------------------------------------------------
    async def _plain(self, send, status: int, detail: str, extra_headers=()):
        body = json.dumps({"detail": detail}).encode("utf-8")
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store"),
                   (b"x-content-type-options", b"nosniff"), *extra_headers]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def _http(self, scope, receive, send):
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        host = _header(scope, b"host")
        public = public_mode()
        # The owner's own computer or network in a desktop launch (nobody on a public site), or the main server talking to its own relay process.
        trusted = is_trusted(scope) or relay_parent(scope)

        allowed = _allowed_hosts()
        if allowed and not trusted and not host_allowed(host, allowed):
            await self._plain(send, 400, "Invalid host header")
            return

        if not trusted and not path.startswith("/static/"):
            key = client_ip(scope)
            limiter = self.costly if COSTLY_PATH_RE.match(path) else self.general
            if not limiter.allow(key):
                self._note_refusal(key)
                await self._plain(send, 429, "Too many requests. Please slow down and try again shortly.",
                                  [(b"retry-after", str(limiter.retry_after(key)).encode())])
                return

        nonce = secrets.token_urlsafe(18)
        scope.setdefault("state", {})["csp_nonce"] = nonce
        mode = csp_mode()
        state = {"started": False, "overflow": False}

        if method in BODY_METHODS and path not in OWN_BODY_LIMIT_PATHS:
            declared = _header(scope, b"content-length")
            if declared and declared.isdigit() and int(declared) > self.max_body:
                await self._plain(send, 413, "Request body too large")
                return
            received = 0
            inner_receive = receive

            async def receive():                     # noqa: F811 -- deliberately replaces the argument for the wrapped app
                nonlocal received
                message = await inner_receive()
                if message["type"] == "http.request":
                    received += len(message.get("body") or b"")
                    if received > self.max_body:
                        if not state["started"] and not state["overflow"]:
                            state["overflow"] = True
                            await self._plain(send, 413, "Request body too large")
                        state["overflow"] = True
                        return {"type": "http.disconnect"}
                return message

        async def send_with_headers(message):
            if state["overflow"]:
                return                               # the 413 above is the response; whatever the handler does next is dropped
            if message["type"] == "http.response.start":
                state["started"] = True
                headers = list(message.get("headers") or [])
                present = {key.lower() for key, _ in headers}
                content_type = next((value for key, value in headers if key.lower() == b"content-type"), b"").lower()

                def add(name: bytes, value: str):
                    if name not in present:
                        headers.append((name, value.encode("latin-1")))

                add(b"x-content-type-options", "nosniff")
                add(b"referrer-policy", "strict-origin-when-cross-origin")
                add(b"x-frame-options", "SAMEORIGIN")
                add(b"permissions-policy", PERMISSIONS_POLICY)
                add(b"cross-origin-resource-policy", "same-site")
                if public:
                    # Both are for the HTTPS site only. Over plain http on a home-network address a browser ignores the opener policy and logs an
                    # error for it on every page, and HSTS means nothing without HTTPS.
                    add(b"cross-origin-opener-policy", "same-origin")
                    add(b"strict-transport-security", "max-age=31536000")
                if mode != "off" and (content_type.startswith(b"text/html") or content_type.startswith(b"image/svg+xml")):
                    name = b"content-security-policy" if mode == "enforce" else b"content-security-policy-report-only"
                    add(name, content_security_policy(nonce, host, analytics=analytics_container() is not None))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            if not state["overflow"]:                # a handler interrupted by the size cap has already been answered with 413
                raise


_JSON_TYPES = (b"application/json", b"application/geo+json")


class JsonMarkupMiddleware:
    """The innermost layer (inside compression, so it sees plain bytes): a JSON answer built by this server leaves without an HTML tag in any string.

    Names, notes and links reach the API from the database, which is filled from other people's pages and feeds (results feeds, pollster tables, a
    prediction market, news headlines). The pages write that text into their markup, so this is the last door before the browser; the published data files
    have the same rule at their own door (ingestion/atomic_write.py). Only an answer sent in one piece is looked at: files and streams pass through as they
    are, and so does anything under /static/."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").startswith("/static/"):
            await self.app(scope, receive, send)
            return
        held = None                                  # the start of a JSON answer, kept until its body is seen

        async def send_clean(message):
            nonlocal held
            kind = message["type"]
            if kind == "http.response.start":
                headers = message.get("headers") or ()
                content_type = next((value for key, value in headers if key.lower() == b"content-type"), b"").lower()
                encoded = any(key.lower() == b"content-encoding" for key, _ in headers)
                if content_type.startswith(_JSON_TYPES) and not encoded:
                    held = message
                    return
                await send(message)
                return
            if held is not None:
                start, held = held, None
                if kind == "http.response.body" and not message.get("more_body"):
                    body = message.get("body") or b""
                    cleaned = neutralize_json_bytes(body)
                    if cleaned is not body:
                        headers = [(key, value) for key, value in start.get("headers") or () if key.lower() != b"content-length"]
                        headers.append((b"content-length", str(len(cleaned)).encode("ascii")))
                        start = {**start, "headers": headers}
                        message = {**message, "body": cleaned}
                await send(start)
            await send(message)

        await self.app(scope, receive, send_clean)


def csp_nonce(request) -> str:
    """The nonce of this response's Content-Security-Policy, for the page's own inline <script> blocks (a Jinja global: {{ csp_nonce(request) }})."""
    try:
        return request.scope.get("state", {}).get("csp_nonce", "")
    except AttributeError:
        return ""
