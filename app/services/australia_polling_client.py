"""Client for real, sourced polling for the Victorian state election of November
28, 2026 (Legislative Assembly).

Source: English Wikipedia's "Opinion polling for the 2026 Victorian state
election", the primary-vote ("Voting intention", Legislative Assembly) tables
under the year headings 2026, 2025 and 2024. Each row is one poll: date,
polling firm, client, sample size, then the primary vote for Labor, the
Liberal/National Coalition, the Greens, One Nation, independents and others,
followed by two-party-preferred columns.

Only the four named parties are kept (Labor, Coalition, Greens, One Nation);
independents and "others" are not a single list on the ballot and are skipped, and
a cell with no figure is skipped, never filled in. The two-party-preferred columns
are not read. A poll the page splits over two rows (the second row carries an
alternative two-party-preferred figure only) is read from its first row. Rows with
no day in the date (e.g. "May – Jun") and the page's event rows (leadership
changes, by-elections) have no usable field date or figures and are skipped.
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
)

PAGE_TITLE = "Opinion polling for the 2026 Victorian state election"
# Each year's table has its own column order after the sample size: only the 2026
# table polls One Nation (its fourth column); in 2025 and 2024 the fourth column is
# independents. The 2023 table splits the Coalition into Liberal and National
# columns and is not read.
LAYOUTS = {2026: ["ALP", "COAL", "GRN", "ONP"], 2025: ["ALP", "COAL", "GRN"], 2024: ["ALP", "COAL", "GRN"]}
YEARS = tuple(LAYOUTS)
PARTIES = ["ALP", "COAL", "GRN", "ONP"]
PARTY_LABELS = {"ALP": "Labor", "COAL": "Coalition", "GRN": "Greens", "ONP": "One Nation"}
_PIPE = ""  # stands in for a "|" that is inside a link or template


@dataclass(frozen=True)
class VictoriaPoll:
    pollster: str
    field_date: date | None
    field_date_raw: str
    sample_size: int | None
    party_pct: dict[str, float]  # PARTIES key -> 0-100
    source_url: str | None


def _end_date(raw: str, year: int) -> date | None:
    found = re.findall(r"(\d{1,2})\s*([A-Za-z]{3,9})", clean_cell(raw))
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


def _value(content: str) -> float | None:
    text = re.sub(r"\{\{[^{}]*\}\}", "", content)
    m = re.search(r"\d+(?:\.\d+)?", clean_cell(text).replace("'''", ""))
    return float(m.group(0)) if m else None


def _mask_pipes(text: str) -> str:
    """Replace the `|` inside [[links]] and {{templates}} so only the table's own
    cell separators remain."""
    out, depth, i = [], 0, 0
    while i < len(text):
        two = text[i:i + 2]
        if two in ("[[", "{{"):
            depth += 1
            out.append(two)
            i += 2
            continue
        if two in ("]]", "}}"):
            depth = max(depth - 1, 0)
            out.append(two)
            i += 2
            continue
        out.append(_PIPE if text[i] == "|" and depth else text[i])
        i += 1
    return "".join(out)


def split_cells(block: str) -> list[str]:
    """The cells of one wikitext table row (a block between `|-` lines). A line
    starting with `|` or `!` opens a cell: `| attrs | content` has attributes before
    the last `|`; a line like `|5%| 5%` (no attributes) holds two cells. A `colspan`
    attribute repeats the cell that many times."""
    cells: list[str] = []
    for line in block.split("\n"):
        line = line.rstrip()
        if not line or line[0] not in "|!":
            if cells and line:
                cells[-1] += " " + line  # a continuation line of the previous cell
            continue
        parts = _mask_pipes(line[1:]).split("|")
        if len(parts) > 1 and "=" in parts[0]:
            m = re.search(r'colspan="?(\d+)', parts[0])
            content = "|".join(parts[1:]).replace(_PIPE, "|").strip()
            cells.extend([content] * (int(m.group(1)) if m else 1))
        else:
            cells.extend(pt.replace(_PIPE, "|").strip() for pt in parts)
    return cells


def parse_year_table(wikitext: str, year: int) -> list[VictoriaPoll]:
    marker = f"===={year}===="
    idx = wikitext.find(marker)
    if idx == -1:
        return []
    start = wikitext.find("{|", idx)
    end = wikitext.find("\n|}", start)
    if start == -1 or end == -1:
        return []
    table = wikitext[start:end + 3]
    ref_map = build_ref_map(wikitext)
    layout = LAYOUTS[year]
    polls: list[VictoriaPoll] = []
    for block in re.split(r"\n\|-[^\n]*\n", table):
        cells = split_cells(block)
        if len(cells) < 4 + len(layout):
            continue  # header rows and the second row of a split poll
        date_cell = re.sub(r"\{\{nowrap\|([^{}]*)\}\}", r"\1", cells[0])
        d = _end_date(date_cell, year)
        if d is None:
            continue
        values = {name: _value(cells[4 + i]) for i, name in enumerate(layout)}
        pct = {k: v for k, v in values.items() if v is not None}
        if not pct:
            continue
        if "election" in clean_cell(cells[1]).lower():
            continue  # the page's row for an actual election result, not a poll
        sample, _ = parse_sample(cells[3])
        polls.append(VictoriaPoll(
            pollster=re.sub(r"\s+", " ", clean_cell(cells[1])).strip(),
            field_date=d,
            field_date_raw=clean_cell(date_cell),
            sample_size=sample,
            party_pct=pct,
            source_url=extract_row_source_url(cells[1], ref_map),
        ))
    return polls


def parse_polls(wikitext: str) -> list[VictoriaPoll]:
    polls: list[VictoriaPoll] = []
    for year in YEARS:
        polls.extend(parse_year_table(wikitext, year))
    return polls


def fetch_and_parse() -> list[VictoriaPoll]:
    wikitext = fetch_wikitext(PAGE_TITLE)
    return parse_polls(wikitext) if wikitext else []
