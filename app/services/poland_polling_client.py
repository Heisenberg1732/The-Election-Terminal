"""Client for real, sourced pre-election polling for Poland's next parliamentary election (Sejm and Senate; due by 11 November 2027,
date not yet set).

Real source: English Wikipedia's "Opinion polling for the next Polish parliamentary election" page ("Poll results", "=== 2026 ===" table),
the national vote-intention polls. Reuses the wikitable grid and table helpers of the Italian client / france_polling_client.

Table structure (confirmed live): a party column's header is `[[Article|Abbrev]]` (PiS, KO, Polska 2050, PSL, Lewica, Razem,
Konfederacja, KKP, R+); Others / Don't know / Lead carry a rowspan and are not parties. A poll row is the pollster (usually `[url Name]`),
the fieldwork date as text without a year ("1–13 Oct", "30 Sep – 2 Oct"; the year is the section's), the sample size, then one cell per
party. A blank cell is "not polled", never zero. Undecided ("Don't know") answers are as the pollsters report them, not redistributed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.services.france_polling_client import _firm, _sample, parse_grid
from app.services.italy_polling_client import _num, _tables, header_parties
from ingestion.load_wikipedia_polls import fetch_wikitext

PAGE_TITLE = "Opinion polling for the next Polish parliamentary election"
SOURCE_URL = "https://en.wikipedia.org/wiki/Opinion_polling_for_the_next_Polish_parliamentary_election"
SECTION_YEAR = 2026
SECTION_RE = re.compile(rf"^===\s*{SECTION_YEAR}\s*===\s*$", re.M)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


@dataclass(frozen=True)
class PolandPoll:
    pollster: str
    field_date: date | None       # last day of fieldwork
    sample_size: int | None
    party_pct: dict[str, float]   # party abbreviation as the page's header gives it -> 0-100
    source_url: str | None


def parse_field_end(text: str, year: int = SECTION_YEAR) -> date | None:
    """Last day of '1–13 Oct', '30 Sep – 2 Oct' or '9 Oct' (the page gives no year; the section's applies)."""
    plain = re.sub(r"<[^>]*>|\{\{[^}]*\}\}", " ", text)
    m = re.search(r"(\d{1,2})\s*([A-Za-z]{3,})\.?\s*$", plain.strip())
    month = _MONTHS.get(m.group(2)[:3].lower()) if m else None
    return date(year, month, int(m.group(1))) if m and month else None


def _section(wikitext: str) -> str:
    m = SECTION_RE.search(wikitext)
    if not m:
        return ""
    nxt = re.search(r"^===\s*20\d\d\s*===\s*$", wikitext[m.end():], re.M)
    return wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():]


def parse_polls(wikitext: str) -> list[PolandPoll]:
    out: list[PolandPoll] = []
    for table in _tables(_section(wikitext)):
        parties = header_parties(table)
        n = len(parties)
        if not n:
            continue
        for is_header, cells in parse_grid(table):
            if is_header or len(cells) < 3 + n:
                continue
            when = parse_field_end(cells[1])
            if when is None:
                continue
            pct = {abbr: v for (_t, abbr), c in zip(parties, cells[3:3 + n]) if (v := _num(c)) is not None}
            if not pct:
                continue
            firm, url = _firm(cells[0])
            out.append(PolandPoll(firm, when, _sample(cells[2]), pct, url))
    return out


def party_targets(wikitext: str) -> dict[str, str]:
    """{abbreviation: article title} over the section's tables."""
    found: dict[str, str] = {}
    for table in _tables(_section(wikitext)):
        for title, abbr in header_parties(table):
            found.setdefault(abbr, title)
    return found


def fetch_and_parse() -> list[PolandPoll]:
    text = fetch_wikitext(PAGE_TITLE)
    return parse_polls(text) if text else []
