"""Bulgaria: parsers for the Central Electoral Commission's (CIK) official results of the 19 April 2026 National Assembly election.

Source: results.cik.bg/pe202604 -- the open-data export (ingestion/fetch_bulgaria_cik.py downloads it into data/bg_cik/) holds the
votes of every one of the ~12,700 polling sections, so results exist at every level of the map: the 31 multi-member constituencies
(MMCs), the 265 municipalities and, inside the capital, its 24 districts (Sofia's three MMCs are made of whole districts). The 32nd
"constituency" is voters abroad: they belong to no MMC and are reported separately.

Section code (9 digits) = MMC (2) + municipality (2) + district within the municipality (2, only Sofia uses it) + section (3).
Seats per party per MMC are not in the export; they are on each MMC's result page (data/bg_cik/mmc_NN.txt).

Parties and leaders come from Wikipedia (see ingestion/build_bulgaria_parties.py); the presidential candidates and polling from
Wikipedia's 2026 presidential election article (parse_candidates / parse_polls below).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "bg_cik"
CSV = CACHE / "csv"
SOURCE_URL = "https://results.cik.bg/pe202604/rezultati/index.html"
ELECTION_DATE = "2026-04-19"
SOFIA_MMCS = ("23", "24", "25")
ABROAD_MMC = "32"
ELECTION_PARTY_PAGE = "2026 Bulgarian parliamentary election"
PRESIDENTIAL_PAGE = "2026 Bulgarian presidential election"


def _rows(name: str) -> list[list[str]]:
    path = next(CSV.glob(f"{name}_*.txt"), None)
    if path is None:
        raise FileNotFoundError(f"{name} not in {CSV}; run python -m ingestion.fetch_bulgaria_cik")
    return [line.rstrip("\n").split(";") for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@dataclass(frozen=True)
class Section:
    code: str
    mmc: str          # "01".."31", "32" abroad
    unit: str         # municipality "0101" -- or, for Sofia's MMCs, the district "230201"
    lon: float | None
    lat: float | None
    settlement: str
    abroad: bool


def parse_sections(rows: list[list[str]]) -> list[Section]:
    out = []
    for r in rows:
        code = r[0]
        mmc = code[:2]
        abroad = mmc == ABROAD_MMC
        unit = code[:6] if mmc in SOFIA_MMCS else code[:4]
        try:
            lon, lat = float(r[6]), float(r[7])
        except (ValueError, IndexError):
            lon = lat = None
        out.append(Section(code, mmc, unit, lon, lat, r[4], abroad))
    return out


def sections() -> list[Section]:
    return parse_sections(_rows("sections"))


def party_names() -> dict[int, str]:
    """{ballot number: name as the CIK prints it (Bulgarian)}; the independent candidate is number 25."""
    names = {int(r[0]): r[1] for r in _rows("cik_parties")}
    names.setdefault(25, "Независими кандидати")
    return names


def parse_votes(rows: list[list[str]]) -> dict[str, dict[int, int]]:
    """{section code: {party number: votes}}. A row is form, section, constituency, then (party, total, paper, machine) quadruples."""
    out: dict[str, dict[int, int]] = {}
    for r in rows:
        toks = r[3:]
        out[r[1]] = {int(toks[i]): int(toks[i + 1]) for i in range(0, len(toks) - 3, 4)}
    return out


def votes() -> dict[str, dict[int, int]]:
    return parse_votes(_rows("votes"))


@dataclass(frozen=True)
class Turnout:
    registered: int   # electors on the list handed to the section commission
    voted: int        # voters by signature
    valid: int        # valid votes for lists (paper + machine); "none of the above" ballots are counted separately
    nota: int         # "I don't support anyone" ballots (paper + machine)


def parse_protocols(rows: list[list[str]]) -> dict[str, Turnout]:
    """{section code: Turnout}. Protocol points (0-based index): 7 electors on the list, 9 voters by signature, 14 paper "none" ballots,
    15 valid paper votes; the machine forms (26 and 30) append 17 machine "none" ballots and 18 valid machine votes."""
    out = {}
    for r in rows:
        try:
            machine = r[0] in ("26", "30")
            out[r[1]] = Turnout(int(r[7]), int(r[9]), int(r[15]) + (int(r[18]) if machine else 0),
                                int(r[14]) + (int(r[17]) if machine else 0))
        except (ValueError, IndexError):
            continue
    return out


def protocols() -> dict[str, Turnout]:
    return parse_protocols(_rows("protocols"))


def parse_mmc_seats(page_text: str) -> dict[int, int]:
    """{party number: seats won in this constituency} from a constituency result page's text."""
    seats: dict[int, int] = {}
    for m in re.finditer(r"^(\d+)\t[^\n]*\n[^\n]*\t[\d\s\xa0]+\t[\d.]+%\t(\d+)", page_text, re.M):
        seats[int(m.group(1))] = int(m.group(2))
    return seats


def mmc_name(page_text: str) -> str | None:
    m = re.search(r"^Резултати за (.+)$", page_text, re.M)
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------------------------------------------------------------------
# Wikipedia: the parliamentary election article (party names, abbreviations, seat changes, English constituency names)
# ---------------------------------------------------------------------------------------------------------------------------
def _grid(table: str):
    from app.services.france_polling_client import parse_grid

    return parse_grid(table)


def _table_after(wikitext: str, heading: str, end_heading: str) -> str:
    i = wikitext.find(heading)
    j = wikitext.find(end_heading, i + 1)
    if i < 0 or j < 0:
        return ""
    section = wikitext[i:j]
    return section[section.find("{|"): section.rfind("|}") + 2]


def _link(cell: str) -> tuple[str | None, str]:
    """(article title or None, display name) of the first link in a cell; plain text when there is none."""
    cell = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{efn[^}]*\}\}", "", cell, flags=re.S)
    m = re.search(r"\{\{ill\|([^|}]+)(?:\|[^}]*?lt=([^|}]+))?[^}]*\}\}", cell)
    if m:
        return None, (m.group(2) or m.group(1)).strip()
    m = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", cell)
    if m:
        return m.group(1).strip(), (m.group(2) or re.sub(r"\s*\(.*?\)\s*$", "", m.group(1))).strip()
    return None, re.sub(r"'''|''|\{\{[^}]*\}\}|<[^>]*>", "", cell.split("<br")[0]).strip()


def parse_contesting_parties(wikitext: str) -> dict[int, dict]:
    """{ballot number: {"name", "title"}} from "Contesting parties and coalitions". A coalition row is headed by the coalition's own name
    (bold, linked when it has an article); a single party's row by its own name in the following cell."""
    table = _table_after(wikitext, "=== Contesting parties and coalitions ===", "== Campaign ==")
    out: dict[int, dict] = {}
    for is_header, cells in _grid(table):
        if is_header or len(cells) < 8 or not cells[0].strip().isdigit():
            continue
        number = int(cells[0])
        if number in out:
            continue   # the other members of a coalition
        coalition_title, coalition_name = _link(cells[2])
        is_coalition = bool(cells[2].strip()) and cells[2] != cells[3] and cells[3] != cells[4]
        if is_coalition and coalition_name:
            out[number] = {"name": coalition_name, "title": coalition_title}
        else:
            title, name = _link(cells[5])
            out[number] = {"name": name, "title": title}
    return out


def _signed(text: str) -> int | None:
    t = text.strip().replace("\u2212", "-").replace("\u2013", "-")
    return int(t) if re.fullmatch(r"[+-]?\d+", t) else None


def parse_election_results(wikitext: str) -> list[dict]:
    """Rows of the {{Election results}} template: [{"votes", "seats", "seatChange" (None for a new party), "title", "name"}]."""
    i = wikitext.find("{{Election results")
    block = wikitext[i: wikitext.find("\n}}", i)] if i >= 0 else ""
    rows = []
    for n in range(1, 40):
        votes = re.search(rf"\|votes{n}=(\d+)", block)
        party = re.search(rf"\|party{n}=((?:\[\[.*?\]\]|\{{\{{.*?\}}\}}|[^|\n])+)", block)
        if not votes or not party:
            continue
        seats = re.search(rf"\|seats{n}=(\d*)", block)
        sc = re.search(rf"\|sc{n}=([^\n|]*)", block)
        title, name = _link(party.group(1))
        colour = re.search(rf"\|colou?r{n}=(#[0-9A-Fa-f]{{6}})", block)
        rows.append({"colour": colour.group(1) if colour else None, "votes": int(votes.group(1)), "seats": int(seats.group(1)) if seats and seats.group(1) else 0,
                     "seatChange": _signed(sc.group(1)) if sc else None, "title": title, "name": name})
    return rows


def parse_parliamentary_abbreviations(wikitext: str) -> dict[str, str]:
    """{article title: condensed name} from the "Parliamentary parties" table (GERB–SDS, PP–DB, DPS, ...)."""
    table = _table_after(wikitext, "=== Parliamentary parties ===", "=== Contesting parties")
    out = {}
    for is_header, cells in _grid(table):
        if is_header or len(cells) < 6:
            continue
        abbr = re.sub(r"'''|''", "", cells[1]).strip()
        title, _ = _link(cells[2])
        if abbr and title:
            out[title] = abbr
    return out


def parse_mmc_names(wikitext: str) -> list[str]:
    """The 31 constituencies' English names in CIK order, from the turnout table (one row per constituency)."""
    table = _table_after(wikitext, "=== Turnout ===", "=== Voter demographics ===")
    names = []
    for is_header, cells in _grid(table):
        if is_header or len(cells) < 4 or not re.search(r"\d+\.\d+%", cells[3]):
            continue
        names.append(_link(cells[0])[1])
    return names


# ---------------------------------------------------------------------------------------------------------------------------
# Wikipedia: the presidential election article (candidate pairs, polls)
# ---------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Candidate:
    number: int                 # ballot number (drawn)
    name: str
    title: str | None           # Wikipedia article title (None: no article, no photo)
    running_mate: str
    nominated_by: str           # "Independent", a party, or a committee
    experience: str


def _plain(cell: str) -> str:
    cell = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>|\{\{efn[^}]*(?:\{\{[^}]*\}\}[^}]*)*\}\}", "", cell, flags=re.S)
    return re.sub(r"\s+", " ", _link(cell)[1]).strip()


def strip_templates(text: str) -> str:
    """Removes references and templates (innermost first, so footnotes and image crops with nested templates go whole), keeping the
    text of {{ill|English title|...}} interlanguage links."""
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"\{\{ill\|([^|{}]+)[^{}]*\}\}", r"\1", text)
    previous = None
    while previous != text:
        previous = text
        text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    return text


def parse_candidates(wikitext: str) -> list[Candidate]:
    """The 'Registered candidates' table: one registered candidate pair per ballot number."""
    i = wikitext.find("=== Registered candidates ===")
    j = wikitext.find("=== Declined to be candidates ===")
    section = wikitext[i:j] if i >= 0 and j > i else ""
    table = strip_templates(section[section.find("{|"): section.rfind("|}") + 2])
    out = []
    for is_header, cells in _grid(table):
        if is_header or len(cells) < 6 or not cells[0].strip().isdigit():
            continue
        title, name = _link(cells[2])
        out.append(Candidate(int(cells[0]), name, title, _plain(cells[4]), _plain(cells[5]) or "Independent", _plain(cells[3])))
    return out


@dataclass(frozen=True)
class Poll:
    pollster: str
    source_url: str | None
    field_end: str | None           # ISO date the fieldwork ended
    sample: int | None
    pct: dict[str, float]           # candidate (Wikipedia article title) -> % (undecided and non-voters already excluded)


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_field_end(text: str) -> str | None:
    """ISO end date of a fieldwork range such as '26 Sept – 6 Oct 2026', '26 – 29 Sept 2026' or '23 Jun – 11 Jul 2026'."""
    text = re.sub(r"<[^>]*>|\{\{[^}]*\}\}", " ", text).strip()
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3,})\.?\s+(\d{4})\s*$", text)
    if not m:
        return None
    month = _MONTHS.get(m.group(2)[:3].lower())
    return f"{int(m.group(3)):04d}-{month:02d}-{int(m.group(1)):02d}" if month else None


def _number(text: str) -> float | None:
    m = re.match(r"\s*(?:'''|\[\[)?\s*(\d+(?:\.\d+)?)", strip_templates(text))
    return float(m.group(1)) if m else None


def parse_polls(wikitext: str) -> list[Poll]:
    """Polls of the Iotova / Gyurov / Kostadinov / ... pairings in the 'Opinion polls' table. Rows that do not have the full set of
    columns (e.g. the early generic-candidate surveys) are skipped, never guessed at."""
    i = wikitext.find("==Opinion polls==")
    j = wikitext.find("== Notes ==", i)
    section = wikitext[i:j] if i >= 0 and j > i else ""
    grid = _grid(section[section.find("{|"): section.rfind("|}") + 2])
    header = next((cells for is_h, cells in grid if is_h and any("|Iotova]]" in c for c in cells)), None)
    if header is None:
        return []
    start = next(k for k, c in enumerate(header) if "|Iotova]]" in c)
    columns: list[str | None] = []   # candidate article title per column; None for Others / NOTA / Lead
    for c in header[start:]:
        title, display = _link(c)
        columns.append(title if title and display not in ("Others", "NOTA") else None)
    polls = []
    for is_h, cells in grid:
        raw = cells[0] if cells else ""
        # Skip headers, election results quoted in the table, generic-candidate surveys and rows without the full set of columns.
        if is_h or len(cells) != start + len(columns) or raw.strip().startswith("'''") or "Generic" in raw:
            continue
        m = re.match(r"\[(\S+)\s+([^\]]+)\]", raw.strip())
        if not m:
            continue
        pct: dict[str, float] = {}
        for col, cell in zip(columns, cells[start:]):
            value = _number(cell)
            if col is not None and value is not None:
                pct.setdefault(col, value)   # a candidate's colspan'd columns repeat the same cell
        if not pct:
            continue
        sample = re.sub(r"[^\d]", "", strip_templates(cells[2]))
        polls.append(Poll(m.group(2).strip(), m.group(1), parse_field_end(cells[1]), int(sample) if sample else None, pct))
    return polls
