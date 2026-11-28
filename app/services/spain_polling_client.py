"""Client for real, sourced polling for Spain's 29 November 2026 general
election.

Real source: English Wikipedia's "Opinion polling for the 2026 Spanish
general election", its "Voting intention estimates" ===2026=== table. Each
real pollster row carries, per party, the vote share followed by a projected
seat count in the same cell ("32.6<br/>141"); only the vote share is read. A
cell with no vote share ("?" or "–") is skipped, never filled in.

Columns are matched to parties by the Wikipedia article each column header
links to (see ingestion/spain_parties.py). Only full-width rows (a pollster,
fieldwork date, sample size, turnout, all 15 party columns and the lead) are
read: the CIS barometer rows share rowspan-merged cells with neighbouring
rows, and are skipped rather than force-aligned -- same convention as
israel_polling_client.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ingestion.load_wikipedia_polls import (
    MONTH_NUM,
    MONTHS,
    build_ref_map,
    clean_cell,
    extract_row_source_url,
    fetch_wikitext,
    parse_sample,
    parse_table_rows,
)
from ingestion.spain_parties import BY_TARGET

PAGE_TITLE = "Opinion polling for the 2026 Spanish general election"
# Wikipedia splits 2026 into eras around the Broad Front's formation ("2026 (after FA)", "2026 (before FA)"); every
# "2026..." sub-section is read, so a further split or rename of that kind is picked up too.
SECTION_RE = re.compile(r"^=====\s*2026[^=\n]*=====\s*$", re.M)


@dataclass(frozen=True)
class SpainPoll:
    pollster: str
    field_date: date | None
    field_date_raw: str
    sample_size: int | None
    party_pct: dict[str, float]  # display name (see spain_parties) -> 0-100
    source_url: str | None


def _header_targets(table_text: str) -> list[str | None]:
    """The Wikipedia article each party column's header links to, in column
    order (None for a party column this app doesn't track)."""
    end = table_text.find("\n|-", table_text.find("\n|-") + 3)
    block = table_text[:end] if end != -1 else table_text
    targets: list[str | None] = []
    for line in block.splitlines():
        if not line.startswith("!") or "rowspan" in line:
            continue
        m = re.search(r"link=([^|\]]+)", line) or re.search(r"\[\[([^|\]]+)", line)
        targets.append(m.group(1).strip() if m else None)
    return targets


def _parse_end_date(raw: str, year: int = 2026) -> date | None:
    """Fieldwork like "6–9 Oct" or "27 Dec–3 Jan" -> its end date."""
    text = clean_cell(raw)
    found = re.findall(r"(\d{1,2})\s+([A-Za-z]{3,9})", text)
    if not found:
        return None
    day, month_raw = found[-1]
    month = next((full for full in MONTHS.split("|") if full.lower().startswith(month_raw[:3].lower())), None)
    if month is None:
        return None
    try:
        return date(year, MONTH_NUM[month], int(day))
    except ValueError:
        return None


def _parse_pct(cell: str) -> float | None:
    text = re.split(r"<br\s*/?>", cell, maxsplit=1)[0]
    text = re.sub(r"\{\{efn[^}]*\}\}", "", text)
    m = re.search(r"\d+(?:\.\d+)?", clean_cell(text).replace(",", "."))
    return float(m.group(0)) if m else None


def _parse_table(wikitext: str, table_text: str, ref_map: dict) -> list[SpainPoll]:
    targets = _header_targets(table_text)
    _header, rows = parse_table_rows(table_text)
    n = len(targets)
    full_len = 4 + n + 1  # firm, date, sample, turnout, parties, lead
    out: list[SpainPoll] = []
    for row in rows:
        if len(row) != full_len:
            continue
        party_pct: dict[str, float] = {}
        for target, cell in zip(targets, row[4:4 + n]):
            party = BY_TARGET.get(target) if target else None
            pct = _parse_pct(cell) if party else None
            if pct is not None:
                party_pct[party["name"]] = pct
        if not party_pct:
            continue
        sample, _ = parse_sample(row[2])
        out.append(SpainPoll(
            pollster=re.sub(r"\s+", " ", clean_cell(row[0])).strip(),
            field_date=_parse_end_date(row[1]),
            field_date_raw=clean_cell(row[1]),
            sample_size=sample,
            party_pct=party_pct,
            source_url=extract_row_source_url(row[0], ref_map),
        ))
    return out


def parse_2026_polls(wikitext: str) -> list[SpainPoll]:
    """Every 2026 voting-intention table: one per "2026 ..." sub-section (before and after the Broad Front)."""
    ref_map = build_ref_map(wikitext)
    out: list[SpainPoll] = []
    for m in SECTION_RE.finditer(wikitext):
        start = wikitext.find("{|", m.end())
        end = wikitext.find("\n|}", start)
        nxt = SECTION_RE.search(wikitext, m.end())
        if start == -1 or end == -1 or (nxt and start > nxt.start()):
            continue
        out.extend(_parse_table(wikitext, wikitext[start:end + 3], ref_map))
    return out


def fetch_and_parse() -> list[SpainPoll]:
    wikitext = fetch_wikitext(PAGE_TITLE)
    if wikitext is None:
        return []
    return parse_2026_polls(wikitext)
