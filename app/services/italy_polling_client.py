"""Client for real, sourced pre-election polling for Italy's next general election (Chamber of Deputies and
Senate; no later than 22 December 2027, date not yet set).

Real source: English Wikipedia's "Opinion polling for the next Italian general election" page ("Party vote"
section, "=== 2026 ===" tables), which lists each pollster's national vote-intention poll. Reuses the rowspan/
colspan-aware wikitable grid and cell helpers from france_polling_client.

Table structure handled (confirmed live, not assumed): the 2026 section holds SEVERAL tables whose party columns
differ (parties join and leave the polled list), so every table's own header is read: a party column's header
is `[[Article|Abbrev]]`, followed by Others / Lead / coalition columns that are not parties. A row is a poll
when its first cell is a fieldwork date; a note row ("X joins the coalition") is one cell stretched across the
table and is skipped. A blank cell is "not polled", never zero.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.services.france_polling_client import _firm, _sample, parse_grid, parse_opdrts_date
from ingestion.load_wikipedia_polls import fetch_wikitext

PAGE_TITLE = "Opinion polling for the next Italian general election"
SOURCE_URL = "https://en.wikipedia.org/wiki/Opinion_polling_for_the_next_Italian_general_election"
SECTION_RE = re.compile(r"^===\s*(2026)\s*===\s*$", re.M)


@dataclass(frozen=True)
class ItalyPoll:
    pollster: str
    field_date: date | None
    sample_size: int | None
    party_pct: dict[str, float]  # party abbreviation as the page's header gives it -> 0-100
    source_url: str | None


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


def header_parties(table: str) -> list[tuple[str, str]]:
    """[(article title, abbreviation)] of the table's party columns, in column order."""
    head = table.split("\n|-")  # chunks: the group row, the label row(s), the colour row, then data
    parties: list[tuple[str, str]] = []
    for chunk in head[:4]:
        for line in chunk.split("\n"):
            if not line.startswith("!") or "rowspan" in line or "colspan" in line:
                continue
            m = re.search(r"\[\[([^\]|]+)\|([^\]]+)\]\]", line)
            if m:
                parties.append((m.group(1).strip(), re.sub(r"\{\{.*", "", m.group(2)).strip()))
        if parties:
            break
    return parties


def _num(cell: str) -> float | None:
    text = re.sub(r"\{\{[^{}]*\}\}", "", cell)          # {{Party shading/..}} and similar
    text = re.sub(r"<[^>]*>|'''|\|", "", text).strip()
    return float(text.replace(",", ".")) if re.fullmatch(r"\d+(?:[.,]\d+)?", text) else None


def parse_polls(wikitext: str) -> list[ItalyPoll]:
    m = SECTION_RE.search(wikitext)
    if not m:
        return []
    nxt = re.search(r"^===\s*20\d\d\s*===\s*$", wikitext[m.end():], re.M)
    section = wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():]
    out: list[ItalyPoll] = []
    for table in _tables(section):
        parties = header_parties(table)
        n = len(parties)
        if not n:
            continue
        for is_header, cells in parse_grid(table):
            if is_header or len(cells) < 3 + n or "Opdrts" not in cells[0]:
                continue
            if len(set(cells[3:3 + n])) == 1 and n > 1:   # a note row stretched across the table
                continue
            pct = {abbr: v for (_t, abbr), c in zip(parties, cells[3:3 + n]) if (v := _num(c)) is not None}
            if not pct:
                continue
            firm, url = _firm(cells[1])
            out.append(ItalyPoll(firm, parse_opdrts_date(cells[0]), _sample(cells[2]), pct, url))
    return out


def party_targets(wikitext: str) -> dict[str, str]:
    """{abbreviation: article title} over every 2026 table (a party keeps one article across tables)."""
    m = SECTION_RE.search(wikitext)
    if not m:
        return {}
    nxt = re.search(r"^===\s*20\d\d\s*===\s*$", wikitext[m.end():], re.M)
    section = wikitext[m.end(): m.end() + nxt.start()] if nxt else wikitext[m.end():]
    found: dict[str, str] = {}
    for table in _tables(section):
        for title, abbr in header_parties(table):
            found.setdefault(abbr, title)
    return found


def fetch_and_parse() -> list[ItalyPoll]:
    text = fetch_wikitext(PAGE_TITLE)
    return parse_polls(text) if text else []
