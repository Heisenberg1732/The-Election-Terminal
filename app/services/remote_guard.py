"""Validation rules for the broadcast relay (app/api/routes_remote.py): what a room code, an Origin, a navigation path and each relayed message may look like.

The relay used to forward whatever JSON a controller sent. These rules keep the same protocol and the same legitimate payloads (the measured largest real
DOM snapshot is about 2.4 MB) but refuse anything a legitimate remote_sync.js client never sends: unknown message types, regions the page does not mirror,
non-numeric pen points, navigation to another site or a `javascript:` URL, oversized frames and floods. They are a server-side layer; the display also
sanitizes what it receives (app/static/js/remote_sanitize.js) because it must never trust the relay.
"""
from __future__ import annotations

import os
import re
import time
from typing import Callable
from urllib.parse import urlsplit

ROOM_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MAX_NAVIGATION_PATH = 2048
# The regions remote_sync.js mirrors (INNER_HTML_REGION_IDS); anything else is not a legitimate dom-sync target.
ALLOWED_REGION_IDS = frozenset({"topbar", "country-results-panel", "banner", "race-selector", "map", "county-panel"})
MAX_APP_LAYOUT_CLASS = 4000
MAX_STROKES = 10_000
MAX_PEN_POINTS = 200_000
MAX_COLOR_LENGTH = 64
INPUT_MESSAGE_TYPES = frozenset({'hover-sync', 'pointer-sync', 'scroll-sync', 'tool-cursor'})
CONTROL_MESSAGE_TYPES = frozenset({"navigate", "dom-sync", "map-attrs", "pen-sync", "assistant-ack", *INPUT_MESSAGE_TYPES})
MAX_HOVER_HTML = 64 * 1024
# The Hide/Show arrows a display may ask the controller to press (remote_sync.js PANEL_TOGGLES).
PANEL_TOGGLE_IDS = frozenset({"cities-legend-toggle-btn", "margin-legend-toggle-btn", "national-legend-toggle-btn", "country-key-toggle-btn", "map-tools-toggle-btn",
                              *(f"{name}-seats-toggle" for name in ("thailand-partylist", "nepal-partylist", "germany-partylist", "sweden-leveling", "morocco-partylist"))})
# How a display rebuilds a country/election view in its own document: an entry-function name or an election key, never code.
RECIPE_RE = re.compile(r"^$|^(fn:enter[A-Za-z0-9]{1,40}FromWorld|(leg|pres|com):[a-z0-9_]{1,40})$")


def allowed_extra_origins() -> set[str]:
    """Additional full origins (scheme://host[:port]) the owner permits, from REMOTE_ALLOWED_ORIGINS (comma separated)."""
    return {o.strip().rstrip("/").lower() for o in os.environ.get("REMOTE_ALLOWED_ORIGINS", "").split(",") if o.strip()}


def origin_allowed(origin: str | None, host: str | None) -> bool:
    """A browser always sends Origin on a WebSocket handshake. It must be this server itself (the page that opened the socket was served from here) or an
    origin the owner listed; a page from any other site is refused. A client with no Origin (not a browser) is not a cross-site request and is allowed."""
    if not origin:
        return True
    if origin.rstrip("/").lower() in allowed_extra_origins():
        return True
    if os.environ.get('REMOTE_RELAY_CHILD') == '1' and host:
        try:
            page, endpoint = urlsplit(origin), urlsplit('//'+host)
            if (page.scheme in ('http', 'https') and page.hostname == endpoint.hostname
                    and page.port == int(os.environ.get('REMOTE_RELAY_ORIGIN_PORT', '8000'))
                    and endpoint.port == int(os.environ.get('REMOTE_RELAY_PORT', '8001'))):
                return True
        except ValueError:
            return False
    try:
        netloc = urlsplit(origin).netloc.lower()
    except ValueError:
        return False
    return bool(host) and netloc == host.lower()


def valid_room_code(code: str) -> bool:
    return bool(ROOM_CODE_RE.match(code))


def valid_navigation_path(path) -> bool:
    """A same-site path only: starts with a single "/", no scheme, no protocol-relative "//", no backslash or control characters."""
    if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or len(path) > MAX_NAVIGATION_PATH:
        return False
    if "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path):
        return False
    return not urlsplit(path).scheme and not urlsplit(path).netloc


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) < 1e9


def validate_display_message(message: dict) -> bool:
    """A display may request sync, share a cursor, fold a map key or request a bounded assistant action; it cannot supply DOM or steer the view directly."""
    if message.get('type') == 'panel-toggle':
        return set(message) == {'type', 'id'} and isinstance(message.get('id'), str) and message['id'] in PANEL_TOGGLE_IDS
    if message.get('type') == 'tool-cursor':
        return valid_tool_cursor(message)
    if message.get('type') == 'pointer-sync':
        return valid_pointer(message)
    if message.get('type') == 'request-hover':
        return set(message) == {'type'}
    if message.get('type')=='assistant-action':
        return (set(message)=={'type','id','action'} and _assistant_id(message.get('id'))
                and valid_assistant_action(message.get('action')))
    return message.get("type") == "request-sync" and set(message) == {"type"}


def valid_tool_cursor(message):
    if message.get("visible") is False:
        return set(message) == {"type", "visible"}
    return (set(message) == {"type", "visible", "tool", "x", "y", "color"}
            and message.get("visible") is True and message.get("tool") in ("pen", "eraser", "laser")
            and all(_number(message.get(k)) and 0 <= message[k] <= 1 for k in ("x", "y"))
            and isinstance(message.get("color"), str) and bool(re.fullmatch(r"#[0-9a-fA-F]{6}", message["color"])))


def valid_interaction_target(target):
    return (isinstance(target, dict) and set(target) == {'root', 'id', 'path'}
            and target.get('root') in ALLOWED_REGION_IDS | {'page'}
            and isinstance(target.get('id'), str) and bool(re.fullmatch(r'[A-Za-z0-9_:.-]{0,128}', target['id']))
            and isinstance(target.get('path'), list) and len(target['path']) <= 32
            and all(isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= 10000 for i in target['path']))


def valid_pointer(message):
    if message.get('visible') is False:
        return set(message) == {'type', 'visible'}
    return (set(message) == {'type', 'visible', 'page', 'target', 'x', 'y'}
            and message.get('visible') is True and valid_navigation_path(message.get('page'))
            and valid_interaction_target(message.get('target'))
            and all(_number(message.get(k)) and 0 <= message[k] <= 1 for k in ('x', 'y')))


def valid_hover(message):
    if not (isinstance(message.get('source'), str) and valid_room_code(message['source'])
            and isinstance(message.get('seq'), int) and not isinstance(message['seq'], bool)
            and 0 <= message['seq'] <= 2**53-1):
        return False
    if message.get('visible') is False:
        return set(message) == {'type', 'visible', 'source', 'seq'}
    return (set(message) == {'type', 'visible', 'source', 'seq', 'page', 'recipe', 'target', 'x', 'y', 'html'}
            and message.get('visible') is True and valid_navigation_path(message.get('page'))
            and isinstance(message.get('recipe'), str) and bool(RECIPE_RE.fullmatch(message['recipe']))
            and valid_interaction_target(message.get('target'))
            and all(_number(message.get(k)) and 0 <= message[k] <= 1 for k in ('x', 'y'))
            and isinstance(message.get('html'), str) and 0 < len(message['html']) <= MAX_HOVER_HTML)


def valid_scroll(message):
    positions = message.get('positions')
    return (set(message) == {'type', 'page', 'positions'} and valid_navigation_path(message.get('page'))
            and isinstance(positions, list) and 0 < len(positions) <= 32
            and all(isinstance(p, dict) and set(p) == {'target', 'x', 'y'}
                    and valid_interaction_target(p.get('target'))
                    and all(_number(p.get(k)) and 0 <= p[k] <= 1 for k in ('x', 'y')) for p in positions))


def _assistant_id(value):
    return isinstance(value,str) and bool(re.fullmatch(r'[A-Za-z0-9_-]{1,60}',value))


def valid_assistant_action(action):
    """A display can request a narrow UI action; it cannot supply code or DOM."""
    if not isinstance(action,dict):return False
    if action.get('kind')=='navigate':
        path=action.get('path')
        if set(action)!={'kind','path'} or not valid_navigation_path(path):return False
        page=urlsplit(path).path
        return bool(page in ('/','/faq') or re.fullmatch(r'/state/(?:\d{2}|[A-Z]\d)',page)
                    or re.fullmatch(r'/polls(?:/[A-Za-z0-9_-]+){0,3}',page))
    if action.get('kind')!='control' or not set(action)<={'kind','control','value'}:return False
    control,value=action.get('control'),action.get('value')
    if control=='zoom':return value in ('in','out','reset')
    if control=='shade':return value in ('MARGIN','RAW','VOTES_LEFT')
    if control=='map_type':return value in ('POPULATION3D','GEOGRAPHIC')
    if control=='back':return value is None
    return control=='visible_button' and isinstance(value,str) and 0<len(value)<=120


def _valid_pen_delta(message: dict) -> bool:
    ops, seq, count = message.get("ops"), message.get("seq"), message.get("count")
    if not isinstance(ops, list) or len(ops) > MAX_STROKES or not (isinstance(seq, int) and not isinstance(seq, bool)) or not (isinstance(count, int) and not isinstance(count, bool)):
        return False
    if not 0 <= count <= MAX_STROKES:
        return False
    total = 0
    for op in ops:
        if not isinstance(op, dict) or not isinstance(op.get("i"), int) or isinstance(op.get("i"), bool) or not 0 <= op["i"] <= MAX_STROKES:
            return False
        points, color = op.get("add"), op.get("color")
        if not isinstance(points, list) or (color is not None and not (isinstance(color, str) and len(color) <= MAX_COLOR_LENGTH)):
            return False
        total += len(points)
        if total > MAX_PEN_POINTS or not all(isinstance(p, list) and len(p) == 2 and _number(p[0]) and _number(p[1]) for p in points):
            return False
    return True


MAP_REVISION_RE = re.compile(r"^[A-Za-z0-9_-]{1,60}$")
MAP_NUMERIC_ATTRS = frozenset({"opacity", "fill-opacity", "stroke-opacity", "stroke-width", "width", "height"})


def valid_map_attribute(name, value):
    if name not in MAP_NUMERIC_ATTRS | {"transform", "fill", "stroke", "class", "display", "viewBox", "data-camera"}:
        return False
    if value is None:
        return True
    if not isinstance(value, str) or len(value) > 400:
        return False
    if name == 'class':
        return bool(re.fullmatch(r'[A-Za-z0-9_ -]*', value))
    if name == 'display':
        return value in ('none', 'block', 'inline', 'inline-block', 'flex', 'grid')
    if name == 'viewBox':
        return bool(re.fullmatch(r'[-+0-9.eE]+(?:[ ,]+[-+0-9.eE]+){3}', value))
    if name == 'data-camera':                       # the 3D margin map's viewpoint: five numbers
        return bool(re.fullmatch(r'[-+0-9.eE]+(?:,[-+0-9.eE]+){4}', value))
    if name in MAP_NUMERIC_ATTRS:
        return bool(re.fullmatch(r"[-+0-9.eE]+", value))
    if name == "transform":
        return value == "" or bool(re.fullmatch(r"(?:(?:matrix|translate|scale|rotate|skewX|skewY)\([-+0-9., eE]+\)\s*)+", value))
    return bool(re.fullmatch(r"#[0-9a-fA-F]{3,8}|none|transparent|currentColor|(?:rgb|rgba|hsl|hsla)\([-+0-9.,%\s]+\)", value))


def valid_map_attributes(message):
    if set(message) != {"type", "revision", "updates"} or not isinstance(message.get("revision"), str) or not MAP_REVISION_RE.fullmatch(message["revision"]):
        return False
    updates = message.get("updates")
    if not isinstance(updates, list) or not 0 < len(updates) <= 5000:
        return False
    for update in updates:
        if not isinstance(update, dict) or set(update) != {"node", "attrs"}:
            return False
        node, attrs = update["node"], update["attrs"]
        if isinstance(node, bool) or not isinstance(node, int) or not 0 <= node <= 50000:
            return False
        if not isinstance(attrs, dict) or not 0 < len(attrs) <= 7 or not all(valid_map_attribute(k, v) for k, v in attrs.items()):
            return False
    return True


def validate_control_message(message: dict) -> bool:
    """True when a message from a controller is one the protocol defines, with the shape the display expects."""
    kind = message.get("type")
    if kind not in CONTROL_MESSAGE_TYPES:
        return False
    if kind == "tool-cursor":
        return valid_tool_cursor(message)
    if kind == 'pointer-sync':
        return valid_pointer(message)
    if kind == 'scroll-sync':
        return valid_scroll(message)
    if kind == 'hover-sync':
        return valid_hover(message)
    if kind == "map-attrs":
        return valid_map_attributes(message)
    if kind=='assistant-ack':
        return (set(message)<={'type','id','ok','message'} and _assistant_id(message.get('id'))
                and isinstance(message.get('ok'),bool) and isinstance(message.get('message',''),str)
                and len(message.get('message',''))<=200)
    if kind == "navigate":
        return valid_navigation_path(message.get("path"))
    if kind == "dom-sync":
        revision = message.get("mapRevision")
        if revision is not None and (not isinstance(revision, str) or not MAP_REVISION_RE.fullmatch(revision)):
            return False
        regions = message.get("regions", {})
        if not isinstance(regions, dict) or not set(regions) <= ALLOWED_REGION_IDS or not all(isinstance(v, str) for v in regions.values()):
            return False
        layout = message.get("appLayoutClass")
        if layout is not None and not (isinstance(layout, str) and len(layout) <= MAX_APP_LAYOUT_CLASS):
            return False
        recipe = message.get("recipe")
        return recipe is None or (isinstance(recipe, str) and bool(RECIPE_RE.match(recipe)))
    if message.get("mode") == "delta":                     # pen-sync increment: points appended to existing strokes / new strokes
        return _valid_pen_delta(message)
    strokes = message.get("strokes")                       # pen-sync, full snapshot
    if not isinstance(strokes, list) or len(strokes) > MAX_STROKES:
        return False
    total = 0
    for stroke in strokes:
        if not isinstance(stroke, dict):
            return False
        points = stroke.get("points", [])
        color = stroke.get("color")
        if not isinstance(points, list) or (color is not None and not (isinstance(color, str) and len(color) <= MAX_COLOR_LENGTH)):
            return False
        total += len(points)
        if total > MAX_PEN_POINTS:
            return False
        if not all(isinstance(p, list) and len(p) == 2 and _number(p[0]) and _number(p[1]) for p in points):
            return False
    return True


class TokenBucket:
    """Sustained `rate` messages/second with bursts up to `burst`; `allow()` spends one token."""

    def __init__(self, rate: float, burst: float, now: Callable[[], float] = time.monotonic):
        self.rate, self.burst, self._now = rate, burst, now
        self.tokens = float(burst)
        self.updated = now()

    def allow(self) -> bool:
        t = self._now()
        self.tokens = min(self.burst, self.tokens + (t - self.updated) * self.rate)
        self.updated = t
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False
