"""Client for real, sourced pre-election polling for France's 2027 presidential election (first round
11 April 2027, second round 25 April 2027; only first-round polling is collected).

Real source: English Wikipedia's "Opinion polling for the 2027 French presidential election" page, which
lists individual polls (Ifop, Elabe, OpinionWay, Harris Interactive/Toluna, YouGov, ...) with their own
fieldwork dates and sample sizes. Reuses this app's shared Wikipedia primitives (clean_cell,
fetch_wikitext, parse_sample) from ingestion/load_wikipedia_polls.py, never its US race-matching half.

Table structure handled here (confirmed live, not assumed):
  - First round: one wikitable per month. The header's candidate names are `{{vert header|...|[[Name]]}}`
    cells; each pollster's poll is a rowspan group whose firm/date/sample cells are shared by several
    SCENARIO rows (the same poll tested with different candidate fields). Cells for a candidate who is not
    in a scenario read "?" -> not tested, never zero. A real rowspan-aware grid is built, so every scenario
    row is complete.
  - Second round: the page's head-to-head runoff tables are hypothetical matchups, so they are not parsed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ingestion.load_wikipedia_polls import MONTH_NUM as _FULL_MONTHS, clean_cell, fetch_wikitext

# "Oct" and "October" both occur in the Opdrts template's month slot
MONTH_NUM = {name[:3].lower(): n for name, n in _FULL_MONTHS.items()}

PAGE_TITLE = "Opinion polling for the 2027 French presidential election"
SOURCE_URL = "https://en.wikipedia.org/wiki/Opinion_polling_for_the_2027_French_presidential_election"
ELECTION_DATES = {"round1": "2027-04-11", "round2": "2027-04-25"}


@dataclass
class FrancePoll:
    pollster: str
    field_date: date | None
    sample_size: int | None
    candidate_pct: dict[str, float]   # full candidate name -> percent (0-100); untested candidates absent
    scenario: int = 1                 # which scenario row of the same poll this is (1-based)
    scenarios: int = 1                # how many scenario rows the poll has
    source_url: str | None = None


# ----------------------------------------------------------------------------- wikitable grid

def _split_top(text: str, sep: str) -> list[str]:
    """Split on `sep` outside [[ ]] and {{ }}."""
    out, depth_sq, depth_br, cur, i = [], 0, 0, [], 0
    while i < len(text):
        two = text[i:i + 2]
        if two == "[[":
            depth_sq += 1; cur.append(two); i += 2; continue
        if two == "]]":
            depth_sq -= 1; cur.append(two); i += 2; continue
        if two == "{{":
            depth_br += 1; cur.append(two); i += 2; continue
        if two == "}}":
            depth_br -= 1; cur.append(two); i += 2; continue
        if text.startswith(sep, i) and depth_sq == 0 and depth_br == 0:
            out.append("".join(cur)); cur = []; i += len(sep); continue
        cur.append(text[i]); i += 1
    out.append("".join(cur))
    return out


def _cell(raw: str) -> tuple[int, int, str]:
    """(rowspan, colspan, content) from a cell's text after its leading ! or |."""
    parts = _split_top(raw, "|")
    attrs, content = ("", raw) if len(parts) == 1 or "=" not in parts[0] else (parts[0], "|".join(parts[1:]))
    if not attrs:
        # a template-expanded cell ("| rowspan=\"6\" {{Opdrts|..}}") carries its span attributes inline, before the content
        lead = re.match(r'\s*((?:(?:rowspan|colspan)\s*=\s*"?\d+"?\s*)+)', content)
        if lead:
            attrs, content = lead.group(1), content[lead.end():]
    rs = re.search(r'rowspan\s*=\s*"?(\d+)', attrs)
    cs = re.search(r'colspan\s*=\s*"?(\d+)', attrs)
    return (int(rs.group(1)) if rs else 1, int(cs.group(1)) if cs else 1, content.strip())


def parse_grid(table: str) -> list[tuple[bool, list[str]]]:
    """Rows of a wikitable with rowspan/colspan expanded: [(is_header_row, [cell content, ...]), ...]."""
    rows: list[list[tuple[bool, str, int, int]]] = []
    cur: list[tuple[bool, str, int, int]] | None = None
    for line in table.split("\n"):
        s = line.strip()
        if s.startswith("{|") or s.startswith("|}") or s.startswith("|+"):
            continue
        if s.startswith("|-"):
            if cur:
                rows.append(cur)
            cur = []
            continue
        if not (s.startswith("|") or s.startswith("!")):
            if cur and s and cur:  # continuation of the previous cell's text
                is_h, text, rs, cs = cur[-1]
                cur[-1] = (is_h, text + "\n" + s, rs, cs)
            continue
        if cur is None:
            cur = []
        is_header = s.startswith("!")
        for piece in _split_top(s[1:], "!!" if is_header else "||"):
            rs, cs, content = _cell(piece)
            cur.append((is_header, content, rs, cs))
    if cur:
        rows.append(cur)

    grid: list[tuple[bool, list[str]]] = []
    pending: dict[int, tuple[int, str]] = {}
    for row in rows:
        out: list[str] = []
        col = 0

        def fill_pending():
            nonlocal col
            while col in pending:
                left, text = pending[col]
                out.append(text)
                if left <= 1:
                    del pending[col]
                else:
                    pending[col] = (left - 1, text)
                col += 1

        for is_h, text, rs, cs in row:
            fill_pending()
            for _ in range(cs):
                out.append(text)
                if rs > 1:
                    pending[col] = (rs - 1, text)
                col += 1
        fill_pending()
        grid.append((bool(row) and all(c[0] for c in row), out))
    return grid


# ----------------------------------------------------------------------------- cells

def _link_name(text: str) -> str | None:
    """A person's name from `[[Target|Display]]` / `[[Name]]`, accent-preserving, or None."""
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]", text)
    if not m:
        return None
    target, display = m.group(1), m.group(2)
    name = re.sub(r"\s*\(.*?\)\s*$", "", target).strip()
    # a display like "Le Pen" is a surname only: prefer the page title as the full name
    return name if name else (display or None)


def _pct(raw: str) -> float | None:
    t = clean_cell(raw).replace("%", "").replace(",", ".").strip()
    return float(t) if re.fullmatch(r"\d+(?:\.\d+)?", t) else None


def parse_opdrts_date(raw: str) -> date | None:
    """End date of fieldwork from `{{Opdrts|14|16|Oct|2026|year}}` (also: single day, month-spanning)."""
    m = re.search(r"\{\{\s*Opdrts\s*\|([^}]*)\}\}", raw, re.I)
    if not m:
        return None
    parts = [p.strip() for p in m.group(1).split("|") if p.strip() and p.strip().lower() != "year"]
    months = [p for p in parts if p[:3].lower() in MONTH_NUM and not p.isdigit()]
    years = [p for p in parts if re.fullmatch(r"20\d\d", p)]
    days = [int(p) for p in parts if re.fullmatch(r"\d{1,2}", p)]
    if not months or not years or not days:
        return None
    try:
        return date(int(years[-1]), MONTH_NUM[months[-1][:3].lower()], days[-1] if len(days) < 3 else days[1])
    except (ValueError, KeyError):
        return None


def _sample(raw: str) -> int | None:
    """Sample size from cells like "1,701" or "1 094"; None when the cell has no number."""
    digits = re.sub(r"[^\d]", "", clean_cell(raw).split("(")[0])
    return int(digits) if digits else None


def _firm(raw: str) -> tuple[str, str | None]:
    m = re.search(r"\[(https?://\S+)\s+([^\]]+)\]", raw)
    if m:
        return clean_cell(m.group(2)), m.group(1)
    return clean_cell(raw), None


# ----------------------------------------------------------------------------- sections

def _section(wikitext: str, heading_re: str, level: int = 2) -> str:
    """Text of a section (until the next heading of the same or higher level)."""
    m = re.search(rf"^={{{level}}}\s*(?:{heading_re})\s*={{{level}}}\s*$", wikitext, re.M | re.I)
    if not m:
        return ""
    nxt = re.search(rf"^={{2,{level}}}[^=].*$", wikitext[m.end():], re.M)
    return wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():]


def _tables(text: str) -> list[str]:
    out, depth, start = [], 0, None
    for m in re.finditer(r"^\{\||^\|\}", text, re.M):
        if m.group().startswith("{|"):
            if depth == 0:
                start = m.start()
            depth += 1
        else:
            depth -= 1
            if depth == 0 and start is not None:
                out.append(text[start:m.end()])
    return out


def parse_first_round(wikitext: str) -> list[FrancePoll]:
    polls: list[FrancePoll] = []
    for table in _tables(_section(wikitext, "First round")):
        grid = parse_grid(table)
        names: list[str] = []
        for is_h, cells in grid:
            if is_h and any("vert header" in c for c in cells):
                names = [_link_name(c) or "" for c in cells[3:]]
                break
        if not names:
            continue
        data = [cells for is_h, cells in grid if not is_h and len(cells) >= 3 + len(names)]
        # group scenario rows by their shared (firm, date) cells
        groups: dict[tuple, list[list[str]]] = {}
        for cells in data:
            groups.setdefault((cells[0], cells[1]), []).append(cells)
        for (firm_raw, date_raw), rows in groups.items():
            firm, url = _firm(firm_raw)
            when = parse_opdrts_date(date_raw)
            sample = _sample(rows[0][2])
            for i, cells in enumerate(rows, 1):
                pct = {n: v for n, c in zip(names, cells[3:3 + len(names)]) if n and (v := _pct(c)) is not None}
                if pct:
                    polls.append(FrancePoll(firm, when, sample, pct, i, len(rows), url))
    return polls


def fetch_and_parse() -> list[FrancePoll]:
    text = fetch_wikitext(PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the French polling page")
    return parse_first_round(text)
