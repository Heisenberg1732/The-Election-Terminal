"""Client for real, sourced pre-election polling for El Salvador's 28 February 2027 presidential and legislative
elections.

Real source: English Wikipedia's "Opinion polling for the 2027 Salvadoran elections" page. Reuses the rowspan/
colspan-aware wikitable grid helpers from france_polling_client and the table-header party reader from
italy_polling_client.

Table structure handled (confirmed live, not assumed):
  * Presidential: "=== Pre-primary political party preference ===" (which party the respondent would vote for for
    president). The "Candidate preference" table holds no polls yet (its only row is "To be determined"), so it
    yields nothing. Head-to-head candidate polls will need a new section handler when the page gets them.
  * Legislative: "=== Nationwide polling ===" -- party vote intention, with projected seats under the percentage
    (`55.0<br />{{font|...|seats}}`); only the percentage (the text before the line break) is read. A row that
    carries seat projections only (no percentages) yields no poll.
  * Percentages are as the pollster reports them: "None" and "Unsure" are separate columns and are NOT
    redistributed, so party shares can sum well below 100. A "–" cell is "not polled", never zero.
  * Fieldwork dates are plain text: "8–12 Jul 2026", "29 Dec 2025 – 2 Jan 2026", "Jun 2026" (month only: the date
    is taken as the month's last day, since the real fieldwork day is unknown and the field is an upper bound).
  * The page lists the 2024 election result as the bottom row of each table; it is not a poll and is skipped.
  * Seat allocation per department is read from the department tables' own titles ("X legislative election polls
    (N seats)").
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date

from app.services.france_polling_client import _firm, _sample, parse_grid
from app.services.italy_polling_client import _tables, header_parties
from ingestion.load_wikipedia_polls import fetch_wikitext

PAGE_TITLE = "Opinion polling for the 2027 Salvadoran elections"
SOURCE_URL = "https://en.wikipedia.org/wiki/Opinion_polling_for_the_2027_Salvadoran_elections"

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
MONTHS.update({"sept": 9})
SECTIONS = {
    "PRESIDENT": r"^===\s*Pre-primary political party preference\s*===\s*$",
    "LEGISLATIVE": r"^===\s*Nationwide polling\s*===\s*$",
}


@dataclass(frozen=True)
class SalvadoranPoll:
    pollster: str
    field_date: date | None
    sample_size: int | None
    party_pct: dict[str, float]  # party abbreviation as the page's header gives it -> 0-100
    source_url: str | None


def _month(name: str) -> int | None:
    return MONTHS.get(name.lower().rstrip("."))


def parse_field_date(raw: str) -> date | None:
    """The END of the fieldwork period (see the module docstring for month-only dates)."""
    text = re.sub(r"<[^>]*>|\{\{[^{}]*\}\}|\[\[|\]\]", "", raw).replace("–", "-").replace("—", "-").strip()
    text = re.sub(r"\s*-\s*", "-", text)
    m = re.search(r"(?:(\d{1,2}) )?([A-Za-z]+) (\d{4})$", text)
    if not m:
        return None
    month = _month(m.group(2))
    if not month:
        return None
    year = int(m.group(3))
    day = int(m.group(1)) if m.group(1) else calendar.monthrange(year, month)[1]
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _strip_templates(cell: str) -> str:
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", cell, flags=re.S)
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    return text


def _num(cell: str) -> float | None:
    """The percentage: the number before any line break (what follows is a projected seat count)."""
    text = _strip_templates(cell).split("<br")[0]
    text = re.sub(r"<[^>]*>|'''|\|", "", text).strip()
    return float(text.replace(",", ".")) if re.fullmatch(r"\d+(?:[.,]\d+)?", text) else None


def _section(wikitext: str, heading_re: str) -> str:
    m = re.search(heading_re, wikitext, re.M)
    if not m:
        return ""
    nxt = re.search(r"^==", wikitext[m.end():], re.M)
    return wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():]


def parse_polls(wikitext: str, office: str) -> list[SalvadoranPoll]:
    out: list[SalvadoranPoll] = []
    for table in _tables(_section(wikitext, SECTIONS[office])):
        parties = header_parties(table)
        n = len(parties)
        if not n:
            continue
        for is_header, cells in parse_grid(table):
            if is_header or len(cells) < 3 + n:
                continue
            if len(set(cells[3:3 + n])) == 1 and n > 1:   # a note row stretched across the table
                continue
            when = parse_field_date(cells[1])
            if when is None or cells[2].strip().upper().startswith("N/A"):   # the previous election's own result row
                continue
            pct = {abbr: v for (_t, abbr), c in zip(parties, cells[3:3 + n]) if (v := _num(c)) is not None}
            if not pct:
                continue
            firm, url = _firm(cells[0])
            out.append(SalvadoranPoll(firm, when, _sample(cells[2]), pct, url))
    return out


def party_targets(wikitext: str) -> dict[str, str]:
    """{abbreviation: article title} over both polling tables."""
    found: dict[str, str] = {}
    for key in SECTIONS:
        for table in _tables(_section(wikitext, SECTIONS[key])):
            for title, abbr in header_parties(table):
                found.setdefault(abbr, title)
    return found


def department_seats(wikitext: str) -> dict[str, int]:
    """{department name: seats} from the department tables' titles; 'Exterior vote' is the overseas constituency."""
    return {m.group(1).strip(): int(m.group(2))
            for m in re.finditer(r"^!\s*colspan=\"\d+\"\s*\|\s*([^\n|]+?) legislative election polls \((\d+) seats\)", wikitext, re.M)
            if m.group(1).strip() != "Nationwide"}


def fetch_text() -> str | None:
    return fetch_wikitext(PAGE_TITLE)


def fetch_and_parse() -> dict[str, list[SalvadoranPoll]]:
    text = fetch_text()
    return {k: parse_polls(text, k) for k in SECTIONS} if text else {k: [] for k in SECTIONS}
