"""Client for real, sourced pre-election polling for Slovakia's next parliamentary election (National Council; due by 28 September 2027,
date not yet set).

Real source: English Wikipedia's "Opinion polling for the next Slovak parliamentary election" page ("Voting intention estimates" table).
Reuses the rowspan/colspan-aware wikitable grid of france_polling_client.

Table structure (confirmed live): the header spans three rows -- party names with a rowspan, an "OĽaNO and Friends" group over three
sub-columns (Slovakia, ZĽ, KÚ) whose own names are on the second header row, and a colour row. Expanding the grid therefore gives, per
column, a group label on the first header row and the sub-party's own name on the second; a column's party is the second row's link when it
differs from the first row's, else the first row's. A poll row is the pollster (usually `[url Name]`), the fieldwork dates with a year
("1–5 Oct 2026"), the sample size, then one cell per party column; Others / Lead have no link and are not parties. A blank cell is "not
polled", never zero. Only the "Voting intention estimates" table is read (the scenario tables below it are hypothetical pairings).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.services.bulgaria_client import parse_field_end
from app.services.france_polling_client import _firm, _sample, parse_grid
from app.services.italy_polling_client import _num, _tables
from ingestion.load_wikipedia_polls import fetch_wikitext

PAGE_TITLE = "Opinion polling for the next Slovak parliamentary election"
SOURCE_URL = "https://en.wikipedia.org/wiki/Opinion_polling_for_the_next_Slovak_parliamentary_election"
SECTION_START = "=== Voting intention estimates ==="
SECTION_END = "==== Scenario Polls ===="


@dataclass(frozen=True)
class SlovakPoll:
    pollster: str
    field_date: date | None       # last day of fieldwork
    sample_size: int | None
    party_pct: dict[str, float]   # party label as the page's header gives it -> 0-100
    source_url: str | None


def _section(wikitext: str) -> str:
    i = wikitext.find(SECTION_START)
    if i < 0:
        return ""
    j = wikitext.find(SECTION_END, i)
    return wikitext[i: j if j > 0 else len(wikitext)]


def _party_of(cell: str) -> tuple[str, str] | None:
    """(article title, label) from a header cell holding `[[Title|Label]]` or `[[Title]]`; None for Others / Lead / colour cells."""
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", cell)
    if not m:
        return None
    label = re.sub(r"<br\s*/?>", " ", m.group(2) or m.group(1))
    return m.group(1).strip(), re.sub(r"\s+", " ", label).strip()


def header_parties(table: str) -> list[tuple[int, str, str]]:
    """[(column index, article title, label)] for the party columns of a table (see the module docstring)."""
    grid = parse_grid(table)
    headers = [cells for is_h, cells in grid if is_h]
    if len(headers) < 2:
        return []
    first, second = headers[0], headers[1]
    out = []
    for idx in range(3, min(len(first), len(second))):
        cell = second[idx] if second[idx] != first[idx] else first[idx]
        party = _party_of(cell)
        if party:
            out.append((idx, party[0], party[1]))
    return out


def parse_polls(wikitext: str) -> list[SlovakPoll]:
    out: list[SlovakPoll] = []
    for table in _tables(_section(wikitext)):
        parties = header_parties(table)
        if not parties:
            continue
        width = max(i for i, _t, _l in parties) + 1
        for is_header, cells in parse_grid(table):
            if is_header or len(cells) < width:
                continue
            when = parse_field_end(cells[1])
            if when is None:
                continue
            pct = {label: v for idx, _t, label in parties if (v := _num(cells[idx])) is not None}
            if not pct:
                continue
            firm, url = _firm(cells[0])
            if url is None:      # the table also quotes the 2023 election result in a row of its own
                continue
            out.append(SlovakPoll(firm, date.fromisoformat(when), _sample(cells[2]), pct, url))
    return out


def party_targets(wikitext: str) -> dict[str, str]:
    """{label: article title} over the table's party columns."""
    found: dict[str, str] = {}
    for table in _tables(_section(wikitext)):
        for _idx, title, label in header_parties(table):
            found.setdefault(label, title)
    return found


def fetch_and_parse() -> list[SlovakPoll]:
    text = fetch_wikitext(PAGE_TITLE)
    return parse_polls(text) if text else []
