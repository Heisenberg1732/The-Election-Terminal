"""Published polling for Serbia's presidential election of 27 December 2026.

Two places are read, and nothing else:
  * `ingestion/serbia_presidential_polls.json` -- surveys a pollster has released
    that are not in a table anywhere yet, each with the page that reports it. On
    2026-12-04 that is one: NSPM's, fieldwork ending 30 November, for which only
    Radomir Saičić's figure ("about 65%") was published.
  * English Wikipedia's "2026 Serbian presidential election", once it carries a
    polling table (it had none on 2026-12-04). The table is read only in the plain
    form it can be read safely: pollster, date, sample size, then one column per
    candidate (headed with the candidate's surname) and optionally others /
    undecided / lead. A table or row in any other shape is skipped, never guessed
    at, so a figure can never land on the wrong candidate.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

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
from ingestion.serbia_presidential_candidates import CANDIDATES

PAGE_TITLE = "2026 Serbian presidential election"
SEED_PATH = Path(__file__).resolve().parents[2] / "ingestion" / "serbia_presidential_polls.json"
_IGNORED_COLUMNS = ("other", "undecided", "lead", "none", "abstain", "don't know")


@dataclass(frozen=True)
class PresidentialPoll:
    pollster: str
    field_date: date
    field_date_raw: str
    sample_size: int | None
    candidate_pct: dict[str, float]  # candidate's name -> 0-100
    source_url: str | None
    note: str | None = None


def seed_polls(path: Path = SEED_PATH) -> list[PresidentialPoll]:
    known = {c["name"] for c in CANDIDATES}
    out = []
    for row in json.loads(path.read_text(encoding="utf-8"))["polls"]:
        unknown = set(row["candidatePct"]) - known
        if unknown:
            raise ValueError(f"a poll names someone who is not a candidate: {sorted(unknown)}")
        out.append(PresidentialPoll(row["pollster"], date.fromisoformat(row["fieldDate"]), row["fieldDateRaw"], row.get("sampleSize"),
                                    dict(row["candidatePct"]), row["sourceUrl"], row.get("note")))
    return out


def _surname(name: str) -> str:
    return name.split()[-1].casefold()


def _column(header: str) -> str | None:
    """A header cell -> the candidate's name, "" for a column that is not a candidate's, None if it cannot be told."""
    text = re.sub(r"\s+", " ", clean_cell(header.split("|")[-1] if "[[" not in header else header)).casefold()
    hits = [c["name"] for c in CANDIDATES if _surname(c["name"]) in text]
    if len(hits) == 1:
        return hits[0]
    return "" if any(word in text for word in _IGNORED_COLUMNS) else None


def _end_date(raw: str) -> date | None:
    text = clean_cell(raw)
    found = re.findall(r"(\d{1,2})\s+([A-Za-z]{3,9})(?:\s+(\d{4}))?", text)
    if not found:
        return None
    day, month_raw, year = found[-1]
    month = next((full for full in MONTHS.split("|") if full.lower().startswith(month_raw[:3].lower())), None)
    if month is None:
        return None
    try:
        return date(int(year or 2026), MONTH_NUM[month], int(day))
    except ValueError:
        return None


def _percent(cell: str) -> float | None:
    found = re.fullmatch(r"\s*'*\s*(\d{1,2}(?:\.\d+)?)\s*%?\s*'*\s*", clean_cell(cell.split("|")[-1]))
    return float(found[1]) if found else None


def parse_polls(wikitext: str) -> list[PresidentialPoll]:
    heading = re.search(r"^==+[^=\n]*[Pp]oll[^=\n]*==+\s*$", wikitext or "", re.M)
    if not heading:
        return []
    start = wikitext.find("{|", heading.end())
    end = wikitext.find("\n|}", start)
    if start == -1 or end == -1:
        return []
    header, rows = parse_table_rows(wikitext[start:end + 3])
    columns = [_column(cell) for cell in header[3:]]
    if len(header) < 4 or None in columns or not any(columns):
        return []  # not the plain one-column-per-candidate table
    ref_map = build_ref_map(wikitext)
    polls = []
    for row in rows:
        if len(row) != len(header) or any("colspan" in cell or "rowspan" in cell for cell in row):
            continue
        firm, date_raw, sample_raw, *cells = row
        field_date = _end_date(date_raw)
        shares = {name: _percent(cell) for name, cell in zip(columns, cells) if name}
        shares = {name: value for name, value in shares.items() if value is not None}
        if field_date is None or not shares:
            continue
        sample, _ = parse_sample(sample_raw)
        polls.append(PresidentialPoll(re.sub(r"\s+", " ", clean_cell(firm)).strip(), field_date, clean_cell(date_raw), sample, shares,
                                      extract_row_source_url(firm, ref_map)))
    return polls


def merge(seed: list[PresidentialPoll], listed: list[PresidentialPoll]) -> list[PresidentialPoll]:
    """The table's rows, plus every hand-recorded survey the table does not hold (same pollster, fieldwork ending within three days)."""
    def held(poll: PresidentialPoll) -> bool:
        first = poll.pollster.split()[0].casefold()
        return any(first in other.pollster.casefold() and abs((other.field_date - poll.field_date).days) <= 3 for other in listed)

    return sorted([*listed, *(p for p in seed if not held(p))], key=lambda p: p.field_date, reverse=True)


def fetch_and_parse() -> list[PresidentialPoll]:
    return merge(seed_polls(), parse_polls(fetch_wikitext(PAGE_TITLE) or ""))
