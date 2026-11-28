"""Client for real, sourced pre-election polling for the upcoming national legislative elections that have an English Wikipedia polling page
(Finland, Mexico). Reuses the wikitable grid and table helpers of the Italian client / france_polling_client.

Real sources (confirmed live on 2026-10-20): "Opinion polling for the 2027 Finnish parliamentary election" ("National opinion polls", the "==== 2026 ===="
vote-share table) and "Opinion polling for the 2027 Mexican legislative election" ("Voting intention", "=== 2026 ==="). In both, a party column's header is
`[[Article|Abbrev]]`; Others / None / Undecided / Lead and the government/opposition blocks carry a rowspan or no link and are not parties. A poll row is the
fieldwork date (a `data-sort-value="YYYY-MM-DD"` cell in Finland's table, an `{{Opdrts|d1|d2|Mon|Year}}` template in Mexico's), the pollster, the sample
size, then one cell per party; a blank or dash cell is "not polled", never zero. Undecided answers are as the pollsters report them, not redistributed.
Vote intention only: nothing here is a seat projection.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.services.estonia_polling_client import header_parties, parse_field_end
from app.services.france_polling_client import _firm, _sample, parse_grid
from app.services.italy_polling_client import _num, _tables
from ingestion.load_wikipedia_polls import fetch_wikitext

PAGES = {
    "finland": "Opinion polling for the 2027 Finnish parliamentary election",
    "mexico": "Opinion polling for the 2027 Mexican legislative election",
}
SECTION_YEARS = (2026, 2027)


@dataclass(frozen=True)
class LegislaturePoll:
    pollster: str
    field_date: date | None       # last day of fieldwork
    sample_size: int | None
    party_pct: dict[str, float]   # the party's Wikipedia article title as the column header links it -> 0-100
    source_url: str | None


def parse_date(cell: str) -> date | None:
    m = re.search(r'data-sort-value="(\d{4})-(\d{2})-(\d{2})', cell)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    plain = re.sub(r"<[^>]*>|\{\{[^}]*\}\}", " ", cell)
    m = re.search(r"(\d{1,2})\s*([A-Za-z]{3,})\.?\s*(\d{4})\s*$", plain.strip())      # "7 Sep–5 Oct 2026": the last day
    if m:
        months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
        try:
            return date(int(m.group(3)), months.index(m.group(2)[:3].lower()) + 1, int(m.group(1)))
        except ValueError:
            return None
    return parse_field_end(cell)


def _sections(wikitext: str) -> str:
    """The text of the year sections (2026, 2027) that hold the polling tables."""
    out = []
    for year in SECTION_YEARS:
        m = re.search(rf"^={{3,4}}\s*{year}[^=\n]*={{3,4}}\s*$", wikitext, re.M)
        if not m:
            continue
        nxt = re.search(r"^={2,4}[^=\n]+={2,4}\s*$", wikitext[m.end():], re.M)
        out.append(wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():])
    return "\n".join(out)


def parse_polls(wikitext: str) -> list[LegislaturePoll]:
    out: list[LegislaturePoll] = []
    for table in _tables(_sections(wikitext)):
        parties = header_parties(table)
        n = len(parties)
        if not n:
            continue
        for is_header, cells in parse_grid(table):
            if is_header or len(cells) < 3 + n:
                continue
            when = parse_date(cells[0])
            if when is None:
                continue
            pct = {title: v for (title, _abbr), c in zip(parties, cells[3:3 + n]) if (v := _num(c)) is not None}
            if not pct:
                continue
            firm, url = _firm(cells[1])
            out.append(LegislaturePoll(firm, when, _sample(cells[2]), pct, url))
    return out


def party_targets(wikitext: str) -> dict[str, str]:
    """{article title: header abbreviation} over the year sections' tables."""
    found: dict[str, str] = {}
    for table in _tables(_sections(wikitext)):
        for title, abbr in header_parties(table):
            found.setdefault(title, abbr)
    return found


def fetch_and_parse(key: str) -> list[LegislaturePoll]:
    text = fetch_wikitext(PAGES[key])
    return parse_polls(text) if text else []
