"""Dark mode (Settings > Appearance): the dark stylesheet is derived from the light ones, so a box added later is dark without a second rule.

Every colour declaration of every rule is restated, in the same order, under ``:where(html[data-theme="dark"])`` -- which adds no specificity, so the dark
sheet cascades exactly as the light ones do. Neutral colours (page, cards, text, borders) are turned over; pale tints become deep ones; party, candidate and
status colours are left as they are, because the colour is the information. Colours scripts set are data and are not touched either, except the few
"nothing to show" greys listed in NEUTRAL_FILLS.
"""
from __future__ import annotations

import colorsys
import re
from functools import lru_cache
from pathlib import Path

CSS_DIR = Path(__file__).resolve().parent.parent / "static" / "css"
# The order the pages link them in (base.html, then map.html's own).
SOURCES = ("style.css", "metternich.css", "swing_maps.css", "local_results_card.css", "result_presentation.css")
SCOPE = ':where(html[data-theme="dark"])'

# Page-wide colours the light sheets leave to the browser's white default.
BASE = """html[data-theme="dark"] { color-scheme: dark; }
html[data-theme="dark"], html[data-theme="dark"] body { background: #14161f; color: #e3e5ee; }
"""
# Greys that scripts paint on map areas and their keys to say there is nothing to show (not data): light (hex, rgb) -> dark.
NEUTRAL_FILLS = (("#d9d9d9", "217, 217, 217", "#3b3f4c"),    # no results
                 ("#f2f2f2", "242, 242, 242", "#282c38"),    # no figures for this area at all
                 ("#ececec", "236, 236, 236", "#2e323e"),    # a legislative seat not up this cycle
                 ("#cfd8e3", "207, 216, 227", "#343d4f"))    # a legislative seat where that is not known


JS_DIR = CSS_DIR.parent / "js"
_HANDLED = {"#1a1a2e"}        # the navy of the city dot and dashed boxes: has its own rule in _overrides
_HEX_LITERAL = re.compile(r"[\"'`(:\s]#([0-9a-fA-F]{6})\b")


def _luminance(r: float, g: float, b: float) -> float:
    def channel(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def lifted(hex_color: str, floor: float = 0.12) -> str | None:
    """A deep, saturated colour (a navy, a maroon) raised in lightness, hue and saturation kept, until it reads on the dark page; None when it already does or is not a colour (a grey)."""
    red, green, blue = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    hue, light, sat = colorsys.rgb_to_hls(red, green, blue)
    if sat < 0.25 or _luminance(red, green, blue) >= floor * 0.6:
        return None
    sat = min(sat, 0.85)                                  # a fully saturated deep blue lifts to a vivid violet; a little less saturation keeps it blue
    while light < 0.95 and _luminance(*colorsys.hls_to_rgb(hue, light, sat)) < floor:
        light += 0.01
    return _write(*colorsys.hls_to_rgb(hue, light, sat), 1.0)


@lru_cache(maxsize=1)
def _deep_script_colours(stamp: str) -> tuple[str, ...]:
    """Every very dark, saturated colour the scripts write out (party palettes of other countries, a flip shade): scripts set them as data, so they are lifted here, by exact value."""
    found = set()
    for path in sorted(JS_DIR.glob("*.js")):
        try:
            found.update("#" + m.lower() for m in _HEX_LITERAL.findall(path.read_text(encoding="utf-8")))
        except OSError:
            continue
    return tuple(sorted(h for h in found if h not in PARTY_DARK and h not in _HANDLED and lifted(h)))


def _script_colour_rules() -> str:
    stamp = str(max((p.stat().st_mtime for p in JS_DIR.glob("*.js")), default=0))
    rules = []
    for light in _deep_script_colours(stamp):
        dark = lifted(light)
        red, green, blue = (int(light[i:i + 2], 16) for i in (1, 3, 5))
        rgb = f"rgb({red}, {green}, {blue})"
        shapes = [f'{SCOPE} {tag}[fill="{value}" i]' for tag in ("path", "rect", "circle", "polygon") for value in (light, rgb)]
        rules.append(f"{', '.join(shapes)} {{ fill: {dark}; }}\n")
        rules.append(f'{SCOPE} [style*="fill: {rgb}"], {SCOPE} [style*="fill:{light}" i], {SCOPE} [style*="fill: {light}" i] {{ fill: {dark} !important; }}\n')
        chips = [f'{SCOPE} [style*="{prop}{gap}{value}" i]' for prop in ("background", "background-color") for gap in (":", ": ") for value in (light, rgb)]
        rules.append(f"{', '.join(chips)} {{ background-color: {dark} !important; }}\n")
    return "".join(rules)


def _overrides() -> str:
    """Rules for colours the derived sheet cannot reach; written after it so they win."""
    rules = []
    for light, rgb, dark in NEUTRAL_FILLS:
        shapes = [f'{SCOPE} {tag}[fill="{value}"]' for tag in ("path", "rect") for value in (light, f"rgb({rgb})")]
        rules.append(f"{', '.join(shapes)} {{ fill: {dark}; }}\n")
        rules.append(f'{SCOPE} [style*="fill: rgb({rgb})"] {{ fill: {dark} !important; }}\n')
        keys = [f'{SCOPE} [style*="{form}"]' for form in (f"background:{light}", f"background: {light}", f"background: rgb({rgb})")]
        rules.append(f"{', '.join(keys)} {{ background-color: {dark} !important; }}\n")
    # The navy of the city dot and dashed key boxes, written inline.
    rules.append(f'{SCOPE} [style*="background:#1a1a2e"] {{ background-color: #d6d8e2 !important; }}\n')
    rules.append(f'{SCOPE} [style*="dashed #1a1a2e"] {{ border-color: #d6d8e2 !important; }}\n')
    # The boxes around the District of Columbia and the territories are a white wash on the light page.
    rules.append(f"{SCOPE} .dc-inset-box, {SCOPE} .territory-inset-box {{ fill: rgba(255, 255, 255, 0.06); }}\n")
    # A border drawn across a pale data tint stays navy, or it disappears into it.
    rules.append(f"{SCOPE} .israel-region-path.israel-disputed {{ stroke: #1a1a2e; }}\n")
    # A lake is the colour of the map's own water: the page background (the derived sheet gives a fill a darker neutral than the background, which showed a lake darker than the sea around it).
    rules.append(f"{SCOPE} .country-path-lake {{ fill: {dark_color('#eef1f5', 'surface')}; }}\n")
    rules.append(f"{SCOPE} {WINNER_ROW}\n")
    rules.append(_script_colour_rules())
    return "".join(rules)


# The party colours the light sheets write out, and what each is in dark mode (the same values as static/js/party_palette.js's DARK set -- tests/test_dark_theme.py keeps the two equal): a blue that reads as
# blue and a red that reads as red on the dark page, a major independent's purple. Used for backgrounds, borders, fills and strokes; coloured text has its own rule (lightened, below).
PARTY_DARK = {"#2166ac": "#5a96ee", "#b2182b": "#e9505c", "#7b3fa0": "#a878dc", "#f0b400": "#f2c230", "#4fae2e": "#62c244"}
# The winner highlight of a result row (--winner-bg is the candidate's colour at 15% alpha, set inline): on the dark card that is a murky tint, so the same colour is laid down four times (~48%).
_WINNER_TINT = "linear-gradient(var(--winner-bg, rgba(6, 214, 160, 0.12)), var(--winner-bg, rgba(6, 214, 160, 0.12)))"
WINNER_ROW = f".candidate-row.winner {{ background-image: {_WINNER_TINT}, {_WINNER_TINT}, {_WINNER_TINT}, {_WINNER_TINT} !important; }}"

# The top bar and ticker are dark already; a QR code must stay dark on white to be read by a camera.
_EXEMPT = re.compile(r"(^|\s)\.(topbar|ticker[\w-]*|brand[\w-]*)(?![\w-])(?!.*menu)|qr", re.I)
_COLOR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\([^()]*\)|(?<![\w-])(?:white|black)(?![\w-])")
_NAVY_HUE = 230 / 360


def _parse(token: str):
    """(r, g, b, alpha) in 0..1, or None for a form left as written."""
    token = token.lower()
    if token in ("white", "black"):
        v = 1.0 if token == "white" else 0.0
        return v, v, v, 1.0
    if token.startswith("#"):
        digits = token[1:]
        if len(digits) in (3, 4):
            digits = "".join(c * 2 for c in digits)
        if len(digits) not in (6, 8):
            return None
        values = [int(digits[i:i + 2], 16) / 255 for i in range(0, len(digits), 2)]
        return (*values[:3], values[3] if len(values) == 4 else 1.0)
    parts = [p for p in re.split(r"[\s,/]+", token[token.index("(") + 1:-1].strip()) if p]
    try:
        rgb = [float(p[:-1]) / 100 if p.endswith("%") else float(p) / 255 for p in parts[:3]]
        alpha = 1.0 if len(parts) < 4 else (float(parts[3][:-1]) / 100 if parts[3].endswith("%") else float(parts[3]))
    except ValueError:
        return None
    return (*rgb, alpha) if len(rgb) == 3 else None


def _write(r: float, g: float, b: float, alpha: float) -> str:
    red, green, blue = (round(max(0.0, min(1.0, v)) * 255) for v in (r, g, b))
    return f"#{red:02x}{green:02x}{blue:02x}" if alpha >= 1 else f"rgba({red}, {green}, {blue}, {alpha:g})"


def _grey(lightness: float, alpha: float) -> str:
    return _write(*colorsys.hls_to_rgb(_NAVY_HUE, lightness, 0.16), alpha)


def dark_color(token: str, role: str) -> str:
    """The colour's dark-mode form for its job: "surface", "text", "line", "fill" (SVG shapes and map labels) or "stroke"."""
    parsed = _parse(token)
    if parsed is None:
        return token
    r, g, b, alpha = parsed
    if role != "text" and token.lower() in PARTY_DARK and alpha >= 1:
        return PARTY_DARK[token.lower()]
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    chroma = max(r, g, b) - min(r, g, b)
    neutral = chroma < 0.12
    if chroma < 0.05 and light > 0.9 and alpha < 0.6 and role != "surface":
        return token                                    # a faint white line or wash drawn for a dark surface already
    if role == "surface":
        if neutral:
            if light >= 0.5:
                return _grey(0.13 + (1 - light) * 0.42, alpha)       # a card or menu stands just off the page (#14161f)
            return _grey(0.34, alpha) if light < 0.27 and alpha >= 0.6 else token      # a navy "selected" chip must still stand off the page
        if light > 0.78:
            return _write(*colorsys.hls_to_rgb(hue, 0.19, min(sat, 0.5)), alpha)       # a pale tint becomes a deep one
        return token
    if role == "text":
        if chroma < 0.25 and light < 0.6:
            return _grey(0.91 - light * 0.42, alpha)
        if not neutral and light < 0.55:
            return _write(*colorsys.hls_to_rgb(hue, 0.7, min(sat, 0.8)), alpha)        # links and coloured headings
        return token
    if role == "line":
        if neutral and light > 0.6:
            return _grey(0.22 + (1 - light) * 0.3, alpha)
        return _grey(0.66, alpha) if neutral and light < 0.35 else token
    if role == "fill":
        if neutral and light > 0.9:
            return _grey(0.11, alpha)
        if neutral and light > 0.6:
            return _grey(0.2 + (0.9 - light) * 0.4, alpha)
        return _grey(0.86, alpha) if chroma < 0.25 and light < 0.35 else token
    if role == "stroke":
        if neutral and light > 0.85:
            return _grey(0.1, alpha)
        if neutral and light > 0.6:
            return _grey(0.3, alpha)
        return _grey(0.75, alpha) if chroma < 0.25 and light < 0.35 else token
    return token


def _role(name: str) -> str | None:
    if name in ("color", "caret-color", "-webkit-text-fill-color"):
        return "text"
    if name.startswith("background"):
        return "surface"
    if name.startswith(("border", "outline", "column-rule")):
        return "line"
    if name in ("fill", "stop-color"):
        return "fill"
    if name in ("stroke", "text-shadow"):
        return "stroke"
    if name.startswith("--"):
        return "line" if "border" in name else "surface" if "bg" in name or "background" in name else "text" if "color" in name or "text" in name else None
    return None


def _split(text: str, separator: str) -> list[str]:
    """Split outside brackets and quotes."""
    parts, depth, quote, start = [], 0, "", 0
    for i, ch in enumerate(text):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == separator and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def _declaration(name: str, value: str) -> str | None:
    """The dark restatement of one declaration, or None when it carries no colour."""
    role = _role(name)
    if role is None:
        return None
    important = " !important" if "!important" in value else ""
    value = value.replace("!important", "").strip()
    if name == "background" and "gradient(" not in value:
        # Only the colour of the shorthand is restated; images, positions and sizes stay as the light sheet set them.
        found = _COLOR.search(re.sub(r"url\([^)]*\)", "", value))
        if found:
            return f"background-color: {dark_color(found.group(0), role)}{important}"
        if value in ("none", "transparent", "inherit") or value.startswith("var("):
            return f"background-color: {'transparent' if value == 'none' else value}{important}"
        return None
    if name in ("border", "outline") or re.fullmatch(r"border-(top|right|bottom|left)", name):
        found = _COLOR.search(value)
        return f"{name}-color: {dark_color(found.group(0), role)}{important}" if found else None
    if _COLOR.search(value):
        return f"{name}: {_COLOR.sub(lambda m: dark_color(m.group(0), role), value)}{important}"
    if value in ("transparent", "inherit", "currentColor", "currentcolor", "unset") or value.startswith("var("):
        return f"{name}: {value}{important}"            # restated so a later "back to nothing" rule still wins in the dark sheet
    return None


def _keeps_light_fill(declarations: list[tuple[str, str]]) -> bool:
    """A rule that paints its own light colour which stays in dark mode (a yellow badge): its dark text must stay dark on it."""
    for name, value in declarations:
        if name in ("background", "background-color"):
            found = _COLOR.search(value)
            parsed = _parse(found.group(0)) if found else None
            if parsed and parsed[3] >= 0.6 and max(parsed[:3]) - min(parsed[:3]) >= 0.12 and colorsys.rgb_to_hls(*parsed[:3])[1] > 0.45:
                return dark_color(found.group(0), "surface") == found.group(0)
    return False


def _scoped(selector: str) -> str:
    selector = selector.strip()
    root = re.match(r"(html|:root)(?![\w-])", selector)
    if root:
        return f'{root.group(1)}:where([data-theme="dark"]){selector[root.end():]}'
    return f"{SCOPE} {selector}"


def _blocks(css: str):
    """(prelude, body) of each top-level block; statements without a block are passed over."""
    i, start, depth, quote, prelude = 0, 0, 0, "", ""
    for i, ch in enumerate(css):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == "{":
            if depth == 0:
                prelude, start = css[start:i].strip(), i + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                yield prelude, css[start:i]
                start = i + 1
        elif ch == ";" and depth == 0:
            start = i + 1


def darken(css: str) -> str:
    """The dark rules for one light stylesheet."""
    out = []
    for prelude, body in _blocks(re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        if prelude.startswith(("@media", "@supports")):
            inner = darken(body)
            if inner:
                out.append(f"{prelude} {{\n{inner}}}\n")
            continue
        if prelude.startswith("@"):
            continue
        selectors = [s for s in _split(prelude, ",") if s.strip() and not _EXEMPT.search(s.strip())]
        written = [(name.strip().lower(), value.strip()) for name, colon, value in (part.partition(":") for part in _split(body, ";")) if colon]
        keep_text = _keeps_light_fill(written)
        declarations = []
        for name, value in written:
            found = f"{name}: {value}" if keep_text and _role(name) == "text" else _declaration(name, value)
            if found:
                declarations.append(found)
        if selectors and declarations:
            out.append(f"{', '.join(map(_scoped, selectors))} {{ {'; '.join(declarations)}; }}\n")
    return "".join(out)


def version() -> str:
    """Changes whenever a light sheet or this file does: the cache-busting value in the page's link."""
    stamps = [path.stat().st_mtime for path in (Path(__file__), *(CSS_DIR / name for name in SOURCES)) if path.exists()]
    return str(int(max(stamps)))


@lru_cache(maxsize=2)
def stylesheet(stamp: str) -> str:
    derived = "".join(darken((CSS_DIR / name).read_text(encoding="utf-8")) for name in SOURCES if (CSS_DIR / name).exists())
    return BASE + derived + _overrides()
