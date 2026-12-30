"""Client for real, sourced polling for Serbia's October 25, 2026 parliamentary
election.

Source: English Wikipedia's "Opinion polling for the 2026 Serbian parliamentary
election", its "2026" table. Columns are the lists and parties pollsters ask
about: the SNS-led coalition, SPS-JS, the Student List, the Party of Freedom and
Justice (SSP) with Serbia Centre (SRCE) as one "PES" column (European Serbia),
NPS, the Green-Left Front, the Democratic Party, NADA (NDSS and the
Monarchists), We - Power of the People, Kreni-Promeni, Others and the lead. A
cell can span two columns (PES, NADA) when the pollster gave one figure for the
pair, or be two cells when it gave both; both are handled and the two cells
are summed.

Only the five columns that match a list on the ballot are kept: SNS (list 1),
SPS (2), Student List (3), NADA (8) and PES (9). NPS, ZLF, DS and Kreni-Promeni
are marked on the page as having withdrawn and backed the Student List, and
"We - Power of the People" is not among the 18 declared lists, so they are not
carried as if they were running. A cell with no figure ("-") is skipped, never
filled in.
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

PAGE_TITLE = "Opinion polling for the 2026 Serbian parliamentary election"
SECTION = "=== 2026 ==="

# The value columns are read from the table's own header, never assumed: editors move them (the Student List's went from third to
# near the end, and a fixed order then gave it, and SPS, another alliance's figures). Keys by the article each heading links to.
_HEADINGS = {
    "Serbia Must Not Stop": "SNS",
    "Socialist Party of Serbia": "SPS",
    "Student List": "SL",
    "Party of Freedom and Justice": "SSP",
    "Serbia Centre": "SRCE",
    "New Democratic Party of Serbia": "NDSS",
    "POKS": "MON",
    "Monarchists": "MON",
}
_REQUIRED = {"SNS", "SPS", "SL", "SSP", "SRCE", "NDSS", "MON"}
# ballot list number for each kept party; PES = SSP + SRCE, NADA = NDSS + MON
LIST_NUMBER = {"SNS": 1, "SPS": 2, "SL": 3, "NADA": 8, "PES": 9}


@dataclass(frozen=True)
class SerbiaPoll:
    pollster: str
    field_date: date | None
    field_date_raw: str
    sample_size: int | None
    list_pct: dict[int, float]  # ballot list number -> 0-100
    source_url: str | None


def _value(cell: str) -> float | None:
    text = re.sub(r"\{\{efn[^}]*(?:\}\}[^{}]*)*?\}\}", "", cell)
    text = text.split("|")[-1]
    text = re.sub(r"\{\{.*?\}\}", "", text)
    m = re.search(r"\d+(?:\.\d+)?", clean_cell(text))
    return float(m.group(0)) if m else None


def _end_date(raw: str, year: int = 2026) -> date | None:
    found = re.findall(r"(\d{1,2})\s+([A-Za-z]{3,9})", clean_cell(raw))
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


def _heading(cell: str) -> str:
    link = re.search(r"\[\[([^\]|#]+)", cell)
    name = link.group(1) if link else cell.split("|")[-1]
    return _HEADINGS.get(name.strip(), name.strip())


def header_columns(table: str) -> list[str] | None:
    """The table's value columns, left to right, as its header names them (a two-column heading takes its two names from the row of
    names below). None when a column this parser needs is missing or a pair is no longer side by side."""
    rows: list[list[str]] = [[]]
    for line in table.split("\n")[1:]:
        line = line.strip()
        if line.startswith("|-"):
            rows.append([])
        elif line.startswith("!"):
            rows[-1].append(line[1:])
        elif line.startswith("|"):
            break  # the first data row
    rows = [r for r in rows if r]
    if not rows:
        return None
    sub = next((r for r in rows[1:] if any("[[" in c for c in r)), [])
    names = [_heading(c) for c in sub]
    columns: list[str] = []
    for cell in rows[0]:
        if any(meta in cell for meta in ("Polling firm", "Date of", "Sample")):
            continue
        span = re.search(r'colspan="(\d+)"', cell)
        width = int(span.group(1)) if span else 1
        if width == 1:
            columns.append(_heading(cell))
        else:
            columns.extend(names[:width])
            del names[:width]
    pairs = (("SSP", "SRCE"), ("NDSS", "MON"))
    if not _REQUIRED <= set(columns) or any(columns.index(b) != columns.index(a) + 1 for a, b in pairs):
        return None
    return columns


def expand_row(cells: list[str], columns: list[str]) -> dict | None:
    """Map a data row's value cells onto the header's columns, spreading a
    colspan cell over the columns it covers. Returns None for a row that does
    not have the expected shape. "_PES_PAIR" / "_NADA_PAIR" are set only when
    one cell covers exactly that party's two columns -- a wider span (a figure
    for PES together with other parties) cannot be attributed to the list."""
    values: list[float | None] = []
    spans: list[tuple[int, int]] = []  # (first column, width) of the cell each column came from
    for cell in cells:
        m = re.search(r'colspan="(\d+)"', cell.split("|")[0])
        width = int(m.group(1)) if m else 1
        value = _value(cell)
        first = len(values)
        values.extend([value] * width)
        spans.extend([(first, width)] * width)
    if len(values) != len(columns):
        return None
    row = {name: values[i] for i, name in enumerate(columns)}
    for key, first, second in (("_PES", "SSP", "SRCE"), ("_NADA", "NDSS", "MON")):
        a, b = columns.index(first), columns.index(second)
        row[key] = "PAIR" if spans[a] == (a, 2) else "SPLIT" if spans[a][1] == 1 and spans[b][1] == 1 else "NONE"
    return row


def _combine(row: dict, a: str, b: str, kind_key: str) -> float | None:
    kind = row[kind_key]
    if kind == "PAIR":
        return row[a]  # one figure for the pair
    if kind == "SPLIT":
        values = [v for v in (row[a], row[b]) if v is not None]
        return sum(values) if values else None
    return None


def parse_2026_polls(wikitext: str) -> list[SerbiaPoll]:
    idx = wikitext.find(SECTION)
    if idx == -1:
        return []
    start = wikitext.find("{|", idx)
    end = wikitext.find("\n|}", start)
    if start == -1 or end == -1:
        return []
    columns = header_columns(wikitext[start:end])
    if columns is None:
        return []
    ref_map = build_ref_map(wikitext)
    _header, rows = parse_table_rows(wikitext[start:end + 3])
    polls: list[SerbiaPoll] = []
    for row in rows:
        if len(row) < 8:
            continue  # header material
        firm, date_raw, sample_raw, *cells = row
        if "election" in clean_cell(firm).lower():
            continue  # the result itself, which the table lists on top: not a poll
        values = expand_row(cells, columns)
        if values is None:
            continue
        d = _end_date(date_raw)
        if d is None:
            continue
        list_pct = {
            LIST_NUMBER["SNS"]: values["SNS"],
            LIST_NUMBER["SPS"]: values["SPS"],
            LIST_NUMBER["SL"]: values["SL"],
            LIST_NUMBER["PES"]: _combine(values, "SSP", "SRCE", "_PES"),
            LIST_NUMBER["NADA"]: _combine(values, "NDSS", "MON", "_NADA"),
        }
        list_pct = {n: v for n, v in list_pct.items() if v is not None}
        if not list_pct:
            continue
        sample, _ = parse_sample(sample_raw)
        polls.append(SerbiaPoll(
            pollster=re.sub(r"\s+", " ", clean_cell(firm)).strip(),
            field_date=d,
            field_date_raw=clean_cell(date_raw),
            sample_size=sample,
            list_pct=list_pct,
            source_url=extract_row_source_url(firm, ref_map),
        ))
    return polls


def fetch_and_parse() -> list[SerbiaPoll]:
    wikitext = fetch_wikitext(PAGE_TITLE)
    return parse_2026_polls(wikitext) if wikitext else []
