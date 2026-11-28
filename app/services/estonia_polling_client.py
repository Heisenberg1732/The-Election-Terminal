"""Client for real, sourced pre-election polling for Estonia's next parliamentary election (Riigikogu, 101 seats; due by 7 March 2027).

Real source: English Wikipedia's "Opinion polling for the next Estonian parliamentary election" page ("Polling results", "===2026===" table),
the national vote-intention polls. Reuses the wikitable grid and table helpers of the Italian client / france_polling_client.

Table structure (confirmed live): a party column's header is `[[Article|Abbrev]]` (Ref, EKRE, Kesk, E200, SDE, Isamaa, VL, Koos, Parem, EER,
ERK); Others / Lead / Gov. / Opp. carry a rowspan or no link and are not parties. A poll row is the fieldwork date as an `{{opdrts|d1|d2|Month|Year}}`
template (also `{{opdrts|d|Month|Year}}` and `{{opdrts|d1|Month1|d2|Month2|Year}}`), the pollster (usually `[url Name]`), the sample size, then one
cell per party. A blank cell is "not polled", never zero. Undecided answers are as the pollsters report them, not redistributed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.services.france_polling_client import _firm, _sample, parse_grid
from app.services.italy_polling_client import _num, _tables
from ingestion.load_wikipedia_polls import fetch_wikitext

PAGE_TITLE = "Opinion polling for the next Estonian parliamentary election"
SOURCE_URL = "https://en.wikipedia.org/wiki/Opinion_polling_for_the_next_Estonian_parliamentary_election"
SECTION_YEAR = 2026
SECTION_RE = re.compile(rf"^===\s*{SECTION_YEAR}[^=\n]*===\s*$", re.M)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def header_parties(table: str) -> list[tuple[str, str]]:
    """[(article title, abbreviation)] of the table's party columns, in column order. As the Italian helper, but a header may also link
    its article without a label (`[[Isamaa]]`), in which case the title is the abbreviation."""
    parties: list[tuple[str, str]] = []
    for chunk in table.split("\n|-")[:4]:
        for line in chunk.split("\n"):
            if not line.startswith("!") or "rowspan" in line or "colspan" in line:
                continue
            m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", line)
            if m:
                parties.append((m.group(1).strip(), re.sub(r"\{\{.*", "", m.group(2) or m.group(1)).strip()))
        if parties:
            break
    return parties


@dataclass(frozen=True)
class EstoniaPoll:
    pollster: str
    field_date: date | None       # last day of fieldwork
    sample_size: int | None
    party_pct: dict[str, float]   # party abbreviation as the page's header gives it -> 0-100
    source_url: str | None


def parse_field_end(text: str) -> date | None:
    """Last day of `{{opdrts|22|27|September|2026}}`, `{{opdrts|9|September|2026}}` or `{{opdrts|29|August|2|September|2026}}`."""
    m = re.search(r"\{\{\s*opdrts\s*\|([^{}]*)\}\}", text, re.I)
    if not m:
        return None
    args = [a.strip() for a in m.group(1).split("|") if a.strip() and "=" not in a]
    try:
        year = int(args[-1])
        month = _MONTHS[args[-2][:3].lower()]
        day = int(args[-3])
    except (ValueError, KeyError, IndexError):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _section(wikitext: str) -> str:
    m = SECTION_RE.search(wikitext)
    if not m:
        return ""
    nxt = re.search(r"^===\s*20\d\d[^=\n]*===\s*$", wikitext[m.end():], re.M)
    return wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():]


def parse_polls(wikitext: str) -> list[EstoniaPoll]:
    out: list[EstoniaPoll] = []
    for table in _tables(_section(wikitext)):
        parties = header_parties(table)
        n = len(parties)
        if not n:
            continue
        for is_header, cells in parse_grid(table):
            if is_header or len(cells) < 3 + n:
                continue
            when = parse_field_end(cells[0])
            if when is None:
                continue
            pct = {abbr: v for (_t, abbr), c in zip(parties, cells[3:3 + n]) if (v := _num(c)) is not None}
            if not pct:
                continue
            firm, url = _firm(cells[1])
            out.append(EstoniaPoll(firm, when, _sample(cells[2]), pct, url))
    return out


def party_targets(wikitext: str) -> dict[str, str]:
    """{abbreviation: article title} over the section's tables."""
    found: dict[str, str] = {}
    for table in _tables(_section(wikitext)):
        for title, abbr in header_parties(table):
            found.setdefault(abbr, title)
    return found


def fetch_and_parse() -> list[EstoniaPoll]:
    text = fetch_wikitext(PAGE_TITLE)
    return parse_polls(text) if text else []
