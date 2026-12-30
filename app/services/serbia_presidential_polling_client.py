"""Published polling for Serbia's presidential election of 27 December 2026.

Two places are read, and nothing else:
  * `ingestion/serbia_presidential_polls.json` -- surveys a pollster has released
    that are not in a table anywhere yet, each with the page that reports it. On
    2026-12-04 that is one: NSPM's, fieldwork ending 30 November, for which only
    Radomir Saičić's figure ("about 65%") was published.
  * The polling table in English Wikipedia's "2026 Serbian presidential election"
    (added about 23 December 2026). It is read only in the plain form it can be
    read safely: pollster, date, sample size, then one column per candidate
    (headed with the candidate's surname) and optionally others / undecided /
    invalid / lead. Nothing is guessed at, so a figure can never land on the wrong
    candidate. A table that cannot be read, or a page that cannot be fetched, is
    an error, not "no polls": the last good file stays and the failure shows in
    the polling status (a table rejected quietly hid Latenta's poll in December).
    When the table's date is the day of publication, the fieldwork dates are taken
    from the row's own "Fieldwork ..." note.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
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

logger = logging.getLogger(__name__)

PAGE_TITLE = "2026 Serbian presidential election"
# A row dated on or after polling day is the result, an exit poll or a projection from the count, never a poll (editors add them to the same table).
ELECTION_DAY = date(2026, 12, 27)
SEED_PATH = Path(__file__).resolve().parents[2] / "ingestion" / "serbia_presidential_polls.json"
_IGNORED_COLUMNS = ("other", "undecided", "lead", "none", "abstain", "don't know", "invalid", "blank", "spoil")
# "Fieldwork conducted 8–16 December" in a row's footnote: the dates themselves and nothing after them.
_FIELDWORK = re.compile(r"[Ff]ieldwork[^0-9{}|]{0,30}((?:\d{1,2}(?:\s+[A-Za-z]{3,9})?\s*(?:–|—|-|to)\s*)?\d{1,2}\s+[A-Za-z]{3,9}(?:\s+\d{4})?)")


@dataclass(frozen=True)
class PresidentialPoll:
    pollster: str
    field_date: date
    field_date_raw: str
    sample_size: int | None
    candidate_pct: dict[str, float]  # candidate's name -> 0-100
    source_url: str | None
    note: str | None = None
    in_average: bool = True  # False: listed, but asked about a different race than the one on the ballot


def seed_polls(path: Path = SEED_PATH) -> list[PresidentialPoll]:
    known = {c["name"] for c in CANDIDATES}
    out = []
    for row in json.loads(path.read_text(encoding="utf-8"))["polls"]:
        unknown = set(row["candidatePct"]) - known
        if unknown:
            raise ValueError(f"a poll names someone who is not a candidate: {sorted(unknown)}")
        out.append(PresidentialPoll(row["pollster"], date.fromisoformat(row["fieldDate"]), row["fieldDateRaw"], row.get("sampleSize"),
                                    dict(row["candidatePct"]), row["sourceUrl"], row.get("note"),
                                    row.get("inAverage", True)))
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


def _polls_section(wikitext: str) -> str:
    """The text under the first heading that mentions polls, up to the next heading of the same or a higher level."""
    heading = re.search(r"^(==+)[^=\n]*[Pp]oll[^=\n]*==+[ \t]*$", wikitext, re.M)
    if not heading:
        return ""
    rest = wikitext[heading.end():]
    following = re.search(r"^={2,%d}[^=\n][^\n]*?={2,%d}[ \t]*$" % (len(heading[1]), len(heading[1])), rest, re.M)
    return rest[:following.start()] if following else rest


def parse_polls(wikitext: str) -> list[PresidentialPoll]:
    """The rows of the article's polling table. [] when there is no table; ValueError when there is one that cannot be read."""
    section = _polls_section(wikitext or "")
    start = section.find("{|")
    if start == -1:
        return []
    end = section.find("\n|}", start)
    if end == -1:
        raise ValueError("the polling table is not closed")
    header, rows = parse_table_rows(section[start:end + 3])
    columns = [_column(cell) for cell in header[3:]]
    if len(header) < 4 or None in columns or not any(columns):
        unknown = [clean_cell(cell) for cell, column in zip(header[3:], columns) if column is None]
        raise ValueError(f"the polling table has columns that cannot be placed: {unknown or header}")
    published = "publi" in clean_cell(header[1]).casefold()
    ref_map = build_ref_map(wikitext)
    polls = []
    for row in rows:
        if len(row) != len(header) or any("colspan" in cell or "rowspan" in cell for cell in row):
            if any(re.search(r"\d\.\d", cell.split("|")[-1]) for cell in row):
                logger.warning("Serbia presidential polls: a row with figures was not read: %s", clean_cell(row[0])[:80])
            continue
        firm, date_raw, sample_raw, *cells = row
        field_date, shown = _end_date(date_raw), clean_cell(date_raw)
        note = _FIELDWORK.search(sample_raw)
        if note and _end_date(note[1]):
            field_date, shown = _end_date(note[1]), note[1] + (f" (published {shown})" if published else "")
        elif published:
            shown = f"published {shown}"
        shares = {name: _percent(cell) for name, cell in zip(columns, cells) if name}
        shares = {name: value for name, value in shares.items() if value is not None}
        if field_date is None or not shares or field_date >= ELECTION_DAY:
            continue
        if any(word in clean_cell(firm).casefold() for word in ("election", "result")):
            continue
        sample, _ = parse_sample(sample_raw)
        polls.append(PresidentialPoll(re.sub(r"\s+", " ", clean_cell(firm)).strip(), field_date, shown, sample, shares,
                                      extract_row_source_url(firm, ref_map)))
    if not polls:
        raise ValueError("the polling table was found but none of its rows could be read")
    return polls


def merge(seed: list[PresidentialPoll], listed: list[PresidentialPoll]) -> list[PresidentialPoll]:
    """The table's rows, plus every hand-recorded survey the table does not hold (same pollster, fieldwork ending within three days).
    A hand-recorded judgement that a survey asked about a different race stays with it when the table takes the row over."""
    def same(a: PresidentialPoll, b: PresidentialPoll) -> bool:
        return a.pollster.split()[0].casefold() in b.pollster.casefold() and abs((b.field_date - a.field_date).days) <= 3

    out, extra = list(listed), []
    for poll in seed:
        matches = [i for i, other in enumerate(out) if same(poll, other)]
        if not matches:
            extra.append(poll)
        elif not poll.in_average:
            for i in matches:
                out[i] = replace(out[i], in_average=False, note=poll.note)
    return sorted([*out, *extra], key=lambda p: p.field_date, reverse=True)


def fetch_and_parse() -> list[PresidentialPoll]:
    wikitext = fetch_wikitext(PAGE_TITLE)
    if not wikitext:
        raise ValueError(f"Wikipedia did not return {PAGE_TITLE!r}")  # never rewrite the file from the hand-recorded rows alone
    return merge(seed_polls(), parse_polls(wikitext))
