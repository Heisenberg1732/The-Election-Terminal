"""Voting-intention polls for upcoming presidential races whose English Wikipedia article carries a poll table: Argentina, Kenya, Guatemala and Palestine
(confirmed live on 2026-12-07). A candidate is a table column headed by the person's name; the figure is the pollster's own share (undecided answers are not
redistributed). Palestine's table gives all adults and likely voters on two rows: the all-adults row (the first) is used. Polls without a fieldwork day are
not used. These are polls of people named before the ballots are settled, so a name here is not a confirmed candidate.
"""
from __future__ import annotations

import re
from datetime import date

from app.services.france_polling_client import _firm, _sample, parse_grid
from app.services.italy_polling_client import _tables
from app.services.legislature_polling_client import FIRST_DATE, LegislaturePoll, _section_text, _share, last_day
from ingestion.load_wikipedia_polls import clean_cell, fetch_wikitext

# key (the combined-manifest event's) -> the article and the heading that holds the voting-intention table (the first one, newest first).
PAGES = {
    "argentina": ("2027 Argentine general election", r"2026"),
    "kenya": ("2027 Kenyan general election", r"Opinion polls"),
    "guatemala": ("2027 Guatemalan general election", r"Opinion polls before candidate registration"),
    "palestine": ("2027 Palestinian presidential election", r"Opinion polls"),
}
_NOT_A_CANDIDATE = re.compile(r"\b(?:others?|lead|blank|abst|undecided|und|no one|none|ref|source|margin|method|vote|sample|nota|no answer)\b", re.I)


def _name(cell: str) -> str | None:
    """The person a header cell names: the linked article's title, or the cell's own words where there is no article."""
    if "[[File:" in cell:
        return None
    link = re.search(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]", cell)
    if link:
        return re.sub(r"\s*\(.*?\)\s*$", "", link.group(1)).strip()
    text = re.sub(r"<br\s*/?>|\{\{\s*small\s*\|", " ", cell)
    text = clean_cell(re.sub(r"\{\{.*?\}\}|\}\}|''", " ", text))
    text = " ".join(text.strip("* ").split())
    return text if re.fullmatch(r"[^\W\d_][\w'’.\- ]+", text) else None


def columns(grid: list[tuple[bool, list[str]]]) -> dict:
    head = []
    for is_header, cells in grid:
        if not is_header:
            break
        head.append(cells)
    width = max((len(row) for row in head), default=0)
    head = [row + [""] * (width - len(row)) for row in head]
    out: dict = {"date": None, "firm": None, "sample": None, "candidates": {}}
    for col in range(width):
        labels = list(dict.fromkeys(row[col] for row in head))
        labels = [re.sub(r"\{\{\s*efn.*", "", c, flags=re.S) for c in labels]                      # a footnote's words and links are not the header's
        words = " ".join(clean_cell(re.sub(r"<br\s*/?>|<wbr\s*/?>|\n", " ", c)) for c in labels).lower()
        if out["firm"] is None and re.search(r"pollster|polling\s+firm|poll\s+source", words):
            out["firm"] = col
            continue
        if out["date"] is None and re.search(r"\bdates?\b|date\(s\)|fieldwork", words):
            out["date"] = col
            continue
        if out["sample"] is None and "sample" in words:
            out["sample"] = col
            continue
        name = next((found for c in labels if (found := _name(c))), None)
        if name and not _NOT_A_CANDIDATE.search(words) and "†" not in " ".join(labels):          # † marks a person who has since died
            out["candidates"][col] = name
    return out


def colour_row(table: str, names: list[str]) -> dict[str, str]:
    """{name: colour} from the header row of bare colour cells under the names, when it states one cell per candidate."""
    for chunk in table.split("\n|-")[:5]:
        cells = [line for line in chunk.split("\n") if line.startswith("!") and "background" in line and "[[" not in line]
        if len(cells) == len(names):
            hexes = [re.search(r"background(?:-color)?\s*:\s*(#[0-9A-Fa-f]{6})", line) for line in cells]
            return {name: found.group(1) for name, found in zip(names, hexes) if found}
    return {}


def _tables_of(wikitext: str, key: str) -> list[str]:
    return _tables(_section_text(wikitext, PAGES[key][1], deepest=5))


def parse_polls(wikitext: str, key: str, today: date | None = None) -> tuple[list[LegislaturePoll], dict[str, str]]:
    """(polls newest table order, {candidate: colour from the table's colour row, where it states one})."""
    page = "https://en.wikipedia.org/wiki/" + PAGES[key][0].replace(" ", "_")
    today = today or date.today()
    for table in _tables_of(wikitext, key):
        grid = parse_grid(table)
        cols = columns(grid)
        if cols["date"] is None or cols["firm"] is None or len(cols["candidates"]) < 2:
            continue
        polls: list[LegislaturePoll] = []
        seen: set[tuple[str, date]] = set()
        for is_header, cells in grid:
            if is_header or len(cells) <= max(*cols["candidates"], cols["date"], cols["firm"]):
                continue
            raw = cells[cols["firm"]]
            firm, url = _firm(re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>|<wbr\s*/?>|<br\s*/?>", " ", raw, flags=re.S))
            firm = " ".join(firm.split())
            when = last_day(cells[cols["date"]])
            if when is None or not firm or when < FIRST_DATE or when > today or (firm, when) in seen:
                continue
            pct = {name: value for col, name in cols["candidates"].items() if (value := _share(cells[col])) is not None}
            if len(pct) < 2 or sum(pct.values()) > 105:
                continue
            seen.add((firm, when))
            cite = re.search(r"\burl\s*=\s*(https?://[^\s|}<]+)", " ".join(cells[: min(cols["candidates"])]))
            sample = _sample(cells[cols["sample"]]) if cols["sample"] is not None and len(cells) > cols["sample"] else None
            polls.append(LegislaturePoll(firm, when, sample, pct, url or (cite.group(1) if cite else page)))
        if polls:
            return polls, colour_row(table, list(cols["candidates"].values()))
    return [], {}


def fetch_and_parse(key: str) -> tuple[list[LegislaturePoll], dict[str, str]]:
    text = fetch_wikitext(PAGES[key][0])
    return parse_polls(text, key) if text else ([], {})
