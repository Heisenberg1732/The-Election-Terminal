"""Parser for English Wikipedia's per-chamber 2026 state legislative election articles.

Each article ("2026 Maryland Senate election", ...) has one section per district holding MediaWiki
"Election box" templates -- candidates with party, votes and percentage, for each party's primary and
the general election. This turns that wikitext into plain contests; ingestion/load_state_legislative_
races.py maps them onto the Census district ids and writes the database rows.

Only what the page actually states is returned: a candidate listed without votes has votes=None (an
upcoming contest, or a result the page hasn't filled in), never 0. Special elections are skipped (they
are a different contest from the regular one). Districts whose section heading does not carry a
district number the parser can map (named districts, e.g. New Hampshire's county-based ones) are
returned under their own heading text and reported as unmapped by the loader.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_HEADING_RE = re.compile(r"^(={2,6})\s*(.*?)\s*\1\s*$")
_DISTRICT_RES = (
    re.compile(r"\bdistrict\s+(\d+[A-Za-z]?)\b", re.I),
    re.compile(r"^(\d+)(?:st|nd|rd|th)\s+(?:\w+\s+)?district\b", re.I),
)
_PARTY_WORDS = (
    ("democrat", "DEM"), ("republican", "REP"), ("libertarian", "LIB"), ("green", "GRN"),
    ("independent", "IND"), ("working families", "WFP"), ("constitution", "CON"), ("conservative", "CON"),
    ("no party", "NPP"), ("nonpartisan", "NP"), ("unaffiliated", "IND"),
)


@dataclass
class Candidate:
    name: str
    party: str | None
    votes: int | None = None
    pct: float | None = None  # 0..1
    incumbent: bool = False
    winner: bool = False


@dataclass
class Contest:
    district: str
    kind: str  # PRIMARY | GENERAL | RUNOFF
    party: str | None  # a party primary's party; None for general/top-two/nonpartisan
    title: str
    candidates: list[Candidate] = field(default_factory=list)
    seats: int | None = None
    open_primary: bool = False  # a top-two / nonpartisan / jungle primary (the advancers are the general-election field)


def _strip_markup(text: str) -> str:
    text = re.sub(r"<ref[^>/]*/>", "", text)
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    text = text.replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", text).strip()


def _party_code(raw: str | None) -> str | None:
    if not raw:
        return None
    low = _strip_markup(raw).lower()
    for word, code in _PARTY_WORDS:
        if word in low:
            return code
    return "OTHER" if low else None


def _number(raw: str | None) -> int | None:
    if raw is None:
        return None
    m = re.fullmatch(r"\s*([\d,]+)\s*", _strip_markup(raw))
    return int(m.group(1).replace(",", "")) if m else None


def _percent(raw: str | None) -> float | None:
    if raw is None:
        return None
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*%?\s*", _strip_markup(raw))
    return float(m.group(1)) / 100 if m else None


def _split_params(body: str) -> dict[str, str]:
    """Top-level 'name = value' pairs of a template body (pipes inside [[ ]] / {{ }} don't split)."""
    parts, depth_sq, depth_br, cur = [], 0, 0, []
    i = 0
    while i < len(body):
        two = body[i:i + 2]
        if two == "[[":
            depth_sq += 1; cur.append(two); i += 2; continue
        if two == "]]":
            depth_sq -= 1; cur.append(two); i += 2; continue
        if two == "{{":
            depth_br += 1; cur.append(two); i += 2; continue
        if two == "}}":
            depth_br -= 1; cur.append(two); i += 2; continue
        if body[i] == "|" and depth_sq == 0 and depth_br == 0:
            parts.append("".join(cur)); cur = []
        else:
            cur.append(body[i])
        i += 1
    parts.append("".join(cur))
    out: dict[str, str] = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _templates(block: str):
    """Yield (template name lowercase, params, raw) for each top-level {{...}} in a block."""
    i = 0
    while True:
        start = block.find("{{", i)
        if start == -1:
            return
        depth, j = 0, start
        while j < len(block):
            if block.startswith("{{", j):
                depth += 1; j += 2
            elif block.startswith("}}", j):
                depth -= 1; j += 2
                if depth == 0:
                    break
            else:
                j += 1
        raw = block[start:j]
        name = raw[2:].split("|", 1)[0].split("\n", 1)[0].strip().lower()
        yield name, _split_params(raw[2:-2]) if "|" in raw else {}, raw
        i = j


def norm_district_id(code: str) -> str:
    """Join key between a Wikipedia/Census district code: numeric prefix by value, suffix upper-cased
    ('001' == '1', '03a' == '3A', 'ADD' stays 'ADD')."""
    m = re.fullmatch(r"0*(\d+)(.*)", str(code).strip())
    return f"{int(m.group(1))}{m.group(2).upper()}" if m else str(code).strip().upper()


def district_from_heading(text: str) -> str | None:
    clean = _strip_markup(text)
    if len(clean) > 45 or re.search(r"special|position|summary|result|predict|competitive|incumbent", clean, re.I):
        return None
    for rx in _DISTRICT_RES:
        m = rx.search(clean)
        if m:
            return m.group(1).upper()
    return None


def _classify(context: str) -> tuple[str | None, str | None]:
    """(kind, party) from the box title + enclosing headings; kind None means skip (special etc.)."""
    low = context.lower()
    if "special" in low:
        return None, None
    if "runoff" in low or "run-off" in low:
        kind = "RUNOFF"
    elif "primary" in low:
        kind = "PRIMARY"
    else:
        kind = "GENERAL"
    party = None
    if kind in ("PRIMARY", "RUNOFF"):
        for word, code in _PARTY_WORDS:
            if word in low and code in ("DEM", "REP", "LIB", "GRN", "IND", "CON"):
                party = code
                break
    return kind, party


def parse_chamber(wikitext: str) -> list[Contest]:
    """All regular-election contests with a district heading, in page order."""
    contests: list[Contest] = []
    stack: dict[int, str] = {}
    lines = wikitext.split("\n")
    # Walk headings and election boxes in document order.
    pos = 0
    offsets = []
    for ln in lines:
        offsets.append(pos)
        pos += len(ln) + 1
    box_re = re.compile(r"\{\{\s*Election box[\w\s-]*?begin", re.I)
    boxes = [(m.start(), m) for m in box_re.finditer(wikitext)]
    bi = 0
    for idx, ln in enumerate(lines):
        h = _HEADING_RE.match(ln)
        if h:
            level = len(h.group(1))
            stack[level] = h.group(2)
            for deeper in [k for k in stack if k > level]:
                del stack[deeper]
            continue
        while bi < len(boxes) and boxes[bi][0] < offsets[idx] + len(ln) + 1 and boxes[bi][0] >= offsets[idx]:
            start = boxes[bi][0]
            bi += 1
            end = re.search(r"\{\{\s*Election box end\s*\}\}", wikitext[start:], re.I)
            stop = start + end.end() if end else start + 6000
            if bi < len(boxes):  # a box left unclosed ends where the next one begins
                stop = min(stop, boxes[bi][0])
            block = wikitext[start:stop]
            # Numbered-position / seat sub-sections (Washington's "Position 1/2", ...) are separate contests
            # on one shared district: not modeled yet, so skipped rather than merged into one.
            if any(re.search(r"\b(position|seat)\b", _strip_markup(t), re.I) for t in stack.values()):
                continue
            district = None
            for level in sorted(stack, reverse=True):
                district = district_from_heading(stack[level])
                if district:
                    break
            if district is None:
                continue
            begin_name, begin_params = next(((n, p) for n, p, _ in _templates(block) if re.match(r"election box[\w\s-]*?begin", n)), ("", {}))
            title = _strip_markup(begin_params.get("title", ""))
            context = " ".join([title, begin_name] + [_strip_markup(stack[k]) for k in sorted(stack) if k >= 3])
            kind, party = _classify(context)
            if kind is None:
                continue
            contest = Contest(district=district, kind=kind, party=party, title=title,
                              open_primary=bool(re.search(r"open primary|top[- ]two|nonpartisan|jungle|blanket", context, re.I)))
            for name, params, raw in _templates(block):
                # Combined top-two boxes switch from the primary to the general-election field in place.
                if re.search(r"general election", name) and "candidate" not in name and "begin" not in name:
                    if contest.candidates:
                        contests.append(contest)
                    contest = Contest(district=district, kind="GENERAL", party=None, title=title)
                    continue
                if "candidate" not in name or "begin" in name:
                    continue
                cand_raw = params.get("candidate") or ""
                if "write-in" in name or "write in" in cand_raw.lower():
                    continue
                incumbent = "incumbent" in cand_raw.lower()
                cname = re.sub(r"\(\s*incumbent\s*\)", "", _strip_markup(cand_raw), flags=re.I).strip(" ,")
                if not cname or any(x.name == cname for x in contest.candidates):
                    continue
                contest.candidates.append(Candidate(
                    name=cname, party=_party_code(params.get("party")), votes=_number(params.get("votes")),
                    pct=_percent(params.get("percentage")), incumbent=incumbent, winner="winning" in name,
                ))
            if contest.candidates:
                contests.append(contest)
    return contests
