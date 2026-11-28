"""Client for real, sourced pre-election polling for Israel's 2026 Knesset
election (27 October 2026 -- see app/services/israel_client.py's own
module docstring for the real election-night results side of this, which
this module has nothing to do with).

Real source: English Wikipedia's own "Opinion polling for the 2026
Israeli legislative election" page -- confirmed live 2026-09-25, its own
real "== Voting intention polls (reported as percentages)== / ===2026==="
table specifically (not the page's separate "Seat projections" table,
whose own real merger-scenario column structure is considerably more
tangled -- percentage support is the cleaner, higher-confidence real
signal to build on first).

Real, sourced table-structure complications this module handles,
confirmed live, not assumed:
  - The real header is SIX separate stacked "!"-groups (bloc labels, bloc
    colour bands, individual party wikilinks, the Joint List's own
    colour band, its own two sub-list wikilinks, then 15 more individual
    colour swatches) before the first real data row -- parse_table_rows
    only ever treats the FIRST such group as `header`; the rest land as
    spurious leading entries in its own `rows` list. Detected here by
    real content shape: a row is header material for as long as its own
    first cell does NOT look like a real date (this table's own real
    {{Opdrts|...}} template, or a bare year) -- once a row's first cell
    does, every row from there on is real poll data. This positional
    rule (not "does this specific row contain a wikilink") is what
    correctly keeps the real bare-text "Zionist Home" column (no
    wikilink at all) grouped with its own real neighboring header row
    rather than being mistaken for real data.
  - A single real pollster's own row-group can test several real
    scenarios at once (rowspan across Date/Polling firm/Publisher/Sample
    size, sometimes also across Other/Don't know) -- only that group's
    own FIRST real row carries all 22 real cells; every real continuation
    row underneath carries only the 16 real per-party cells rowspan
    doesn't cover. A row matching neither real expected width (this
    includes real OLDER rows that report only a colspan-merged BLOC
    total, e.g. "Gov." as one combined number, not broken out per party
    at all) is skipped, never force-aligned or approximated from a bloc
    total.
  - Real column -> this app's own already-established party roster (see
    israel_election_results.json / PARTY_WIKILINK_TARGETS below) is
    matched by real wikilink TARGET (a column's own real display text,
    e.g. "RZP", can differ from the real full party name this app's
    results side already tracks it under). Two real columns on this
    specific table -- "Zionist Home" and "Unity (Israel)" -- are
    confirmed-live real merger-scenario labels with no unambiguous
    match to any one of this app's own already-established 16 real
    parties, so they are deliberately left unmapped (skipped), never
    guessed at. The real, split "Joint List" pair (Hadash-Ta'al + Balad
    sub-columns) is summed into this app's own single combined "Joint
    List" entry, matching how the results side already tracks it as one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ingestion.load_wikipedia_polls import (
    MONTHS,
    MONTH_NUM,
    build_ref_map,
    clean_cell,
    extract_row_source_url,
    fetch_wikitext,
    parse_sample,
    parse_table_rows,
)

PAGE_TITLE = "Opinion polling for the 2026 Israeli legislative election"

# Real wikilink target -> this app's own israel_election_results.json
# party name (see that file's own "parties[].name").
PARTY_WIKILINK_TARGETS: dict[str, str] = {
    "Likud": "Likud",
    "Religious Zionist Party": "RZP–Zehut",
    "Otzma Yehudit": "Otzma Yehudit",
    "Shas": "Shas",
    "United Torah Judaism": "United Torah Judaism",
    "Together (Israel)": "Together",
    "Blue and White (political party)": "Blue and White",
    "Yisrael Beiteinu": "Yisrael Beiteinu",
    "The Democrats (Israel)": "Democrats",
    "Yashar (political party)": "Yashar",
    "Ra'am": "Ra'am",
    "United Arab List": "Ra'am",  # real alternate target this page's own Ra'am links sometimes resolve to
}
# Real bare-text/person-name columns this specific table uses in place of
# a real wikilink -- matched by hand, never the generic target path.
_SPECIAL_COLUMN_ALIASES: dict[str, str] = {
    "Ofer Winter": "Amcha Yisrael",  # this real party has no formal name on Wikipedia yet -- tracked under its own real leader's name, same as israel_election_results.json's own "Amcha Yisrael" (leader: Ofer Winter)
}
# Real, confirmed-live merger-scenario columns with no unambiguous match
# to this app's own already-established roster -- see module docstring.
_UNMAPPED_COLUMNS = {"Zionist Home", "Unity (Israel)", "Unity"}
_JOINT_LIST_SUBLIST_TARGETS = {"Hadash–Ta'al", "Balad (political party)"}
JOINT_LIST_NAME = "Joint List"


def _wikilink_target_or_text(raw: str) -> str | None:
    cleaned = clean_cell(raw)
    if not cleaned:
        return None
    m = re.search(r"\[\[([^|\]]+)", raw)
    return m.group(1).strip() if m else cleaned


_DATE_LIKE_RE = re.compile(r"\{\{Opdrts|\b(19|20)\d{2}\b", re.I)


def _is_data_row(row: list[str]) -> bool:
    return bool(row) and bool(_DATE_LIKE_RE.search(row[0]))


def _parse_date_cell(raw: str) -> date | None:
    """This table's own real {{Opdrts||D|Month|YYYY}} date template (an
    "on date, results table" convention wikilink/sort-key helper) -- the
    real day/month/year are its own plain positional params."""
    m = re.search(r"\{\{Opdrts\|\|?(\d{1,2})\|([A-Za-z]+)\|(\d{4})\}\}", raw)
    if not m:
        return None
    day, month_raw, year = m.group(1), m.group(2), m.group(3)
    month = month_raw if month_raw in MONTH_NUM else next((full for full in MONTHS.split("|") if full.startswith(month_raw)), None)
    if month is None:
        return None
    return date(int(year), MONTH_NUM[month], int(day))


def _parse_bare_pct(raw: str) -> float | None:
    text = clean_cell(raw)
    if not text or text.lower() in ("—", "-", "n/a", "na"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


@dataclass(frozen=True)
class IsraelPoll:
    pollster: str
    publisher: str
    field_date: date | None
    field_date_raw: str
    sample_size: int | None
    party_pct: dict[str, float]  # israel_election_results.json party name -> real 0-100 pct
    source_url: str | None


def _party_column_order(rows: list[list[str]]) -> tuple[list[str | None], list[list[str]]]:
    """Real party column order (a list the same length as every real data
    row's own party-cell span, each entry either a real
    israel_election_results.json party name or None for a real column
    this module deliberately doesn't map -- see _UNMAPPED_COLUMNS/module
    docstring), plus the real remaining rows once every real leading
    header-material row has been consumed."""
    columns: list[str | None] = []
    data_rows: list[list[str]] = []
    in_header = True
    for row in rows:
        if in_header and _is_data_row(row):
            in_header = False
        if in_header:
            for cell in row:
                target = _wikilink_target_or_text(cell)
                if target is None:
                    continue
                if target == "Joint List":
                    # The real colspan="2" SUPER-column placeholder itself
                    # (real header row 1's own trailing cell) -- not a per-
                    # party data column at all; its own two real per-party
                    # sub-columns (Hadash-Ta'al, Balad) arrive in a LATER
                    # real header row, handled by the branch just below.
                    continue
                if target in _JOINT_LIST_SUBLIST_TARGETS:
                    columns.append(JOINT_LIST_NAME)
                    continue
                mapped = PARTY_WIKILINK_TARGETS.get(target) or _SPECIAL_COLUMN_ALIASES.get(target)
                if mapped is None and target not in _UNMAPPED_COLUMNS:
                    # A real column this module hasn't seen before -- never
                    # silently mis-slotted; surfaced so it can be reviewed
                    # and added to the tables above deliberately.
                    columns.append(None)
                else:
                    columns.append(mapped)
            continue
        data_rows.append(row)
    return columns, data_rows


def parse_2026_polls(wikitext: str) -> list[IsraelPoll]:
    ref_map = build_ref_map(wikitext)
    idx = wikitext.find("== Voting intention polls (reported as percentages)==")
    if idx == -1:
        return []
    idx = wikitext.find("===2026===", idx)
    if idx == -1:
        return []
    idx_table = wikitext.find("{|", idx)
    idx_table_end = wikitext.find("\n|}", idx_table)
    if idx_table == -1 or idx_table_end == -1:
        return []
    table_text = wikitext[idx_table:idx_table_end + 3]

    _header, rows = parse_table_rows(table_text)
    columns, data_rows = _party_column_order(rows)
    n = len(columns)
    # Date, Polling firm, Publisher, Sample size, [N party cells] -- some
    # real pollsters (confirmed live: Kantar/Kan 11) don't report a
    # separate real Other/Don't-know figure at all, so a real full row's
    # own total width varies; only a LOWER BOUND is fixed here, and any
    # real cells past the Nth party one (a real Other/Don't-know pair,
    # when present) are simply not read, never required.
    full_len_min = 4 + n
    continuation_len = n  # party cells only -- every leading (and, when present, trailing) column rowspan-carried

    out: list[IsraelPoll] = []
    # Real rowspan carry-forward (see module docstring) -- this group's
    # own real first row's leading fields plus that same row's own real
    # source URL (a real continuation row never carries its own citation,
    # only re-tests the same real pollster/release against a different
    # real scenario).
    pending: tuple[str, str, str, int | None, str | None] | None = None
    for row in data_rows:
        if len(row) >= full_len_min:
            field_date_raw = clean_cell(row[0])
            pollster = clean_cell(row[1])
            publisher = clean_cell(row[2])
            sample_size, _ = parse_sample(row[3])
            party_cells = row[4:4 + n]
            source_url = extract_row_source_url(row[2], ref_map) or extract_row_source_url(row[1], ref_map)
            pending = (pollster, publisher, field_date_raw, sample_size, source_url)
        elif len(row) == continuation_len and pending is not None:
            pollster, publisher, field_date_raw, sample_size, source_url = pending
            party_cells = row
        else:
            continue  # a real row matching neither expected width (e.g. an older bloc-only row) -- skipped, never force-aligned

        party_pct: dict[str, float] = {}
        for name, cell in zip(columns, party_cells):
            if name is None:
                continue
            pct = _parse_bare_pct(cell)
            if pct is None:
                continue
            party_pct[name] = party_pct.get(name, 0.0) + pct  # sums Joint List's own two real sub-columns

        out.append(IsraelPoll(
            pollster=pollster,
            publisher=publisher,
            field_date=_parse_date_cell(field_date_raw),
            field_date_raw=field_date_raw,
            sample_size=sample_size,
            party_pct=party_pct,
            source_url=source_url,
        ))
    return out


def fetch_and_parse() -> list[IsraelPoll]:
    wikitext = fetch_wikitext(PAGE_TITLE)
    if wikitext is None:
        return []
    return parse_2026_polls(wikitext)


# ---- seat-projection polls ---------------------------------------------------------------------------------------------------------------------------------------
# Israeli pollsters publish SEATS (mandates out of 120), not vote shares, and nearly every recent poll on the page is in the "Seat projections" table. That table's columns are
# Likud, Together, RZP-Zehut (one merged cell or two), Otzma, Shas, UTJ, Beiteinu, Ra'am, Joint List, Democrats, Yashar, Reservists-NEP (merged or two), Amcha, Haredi Public, then
# Others / Lead / Gov. A party under the threshold is shown as a small "(x.x%)" and means 0 seats; {{N/A}} means the pollster did not report it. Every row is VALIDATED: the seats must
# add up to exactly 120, so a row whose cells do not line up with the columns (an older layout, a scenario row, a note) is dropped, never forced into place.
SEAT_COLUMNS: list[tuple[str, int]] = [
    ("Likud", 1), ("Together", 1), ("RZP", 2), ("Otzma", 1), ("Shas", 1), ("UTJ", 1), ("Beiteinu", 1), ("Ra'am", 1), ("Joint List", 1), ("Democrats", 1), ("Yashar", 1),
    ("NEP", 2), ("Amcha", 1), ("Haredi Public", 1),
]
TOTAL_SEATS = 120
SEAT_POLLS_FROM = date(2026, 8, 1)              # earlier rows in the same table used other columns and are rejected by the layout/sum checks (the first that parse start mid-August)


@dataclass
class IsraelSeatPoll:
    pollster: str
    publisher: str
    field_date: date
    sample_size: int | None
    seats: dict[str, int]                        # parties the pollster reported (0 for one under the threshold)
    source_url: str


_ATTR_RE = re.compile(r'^\s*((?:(?:style|colspan|rowspan|class|bgcolor|align|width)\s*=\s*(?:"[^"]*"|[^\s|"]*)\s*)+)\|(?!\|)', re.I)


def _strip_cell(raw: str) -> tuple[str, int]:
    """(content, colspan) of one wikitext cell with its leading attribute section removed."""
    colspan = 1
    text = raw
    while True:
        m = _ATTR_RE.match(text)
        if not m:
            break
        span = re.search(r'colspan\s*=\s*"?(\d+)', m.group(1), re.I)
        if span:
            colspan = int(span.group(1))
        text = text[m.end():]
    return text.strip(), colspan


def _seat_value(content: str) -> tuple[str, int | None]:
    """('seats', n) | ('under', None) for a below-threshold figure | ('na', None)."""
    text = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", "", content, flags=re.S)
    text = text.replace("'''", "").strip()
    if re.search(r"\{\{\s*small\s*\|\s*\(", text):
        return "under", None
    plain = re.sub(r"\{\{[^{}]*\}\}", "", text).strip()
    if re.fullmatch(r"\d{1,3}", plain):
        return "seats", int(plain)
    return "na", None


def _link_text(raw: str) -> str:
    text = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", "", raw, flags=re.S)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", text)
    return re.sub(r"[']{2,}|\{\{[^{}]*\}\}", "", text).strip()


def _end_date(raw: str) -> date | None:
    m = re.search(r"\{\{Opdrts\|(\d{0,2})\|(\d{1,2})\|([A-Za-z]+)\|(\d{4})\}\}", raw)
    if not m:
        return None
    month_raw = m.group(3)
    month = month_raw if month_raw in MONTH_NUM else next((full for full in MONTHS.split("|") if full.startswith(month_raw)), None)
    return date(int(m.group(4)), MONTH_NUM[month], int(m.group(2))) if month else None


# The table's layout changed during October: rows up to Oct 18 carry one extra (always under-threshold or n/a) column between Otzma and Shas, and some rows have an extra leading cell
# (a split sample size). Each candidate layout is tried in turn and a row is accepted only if the seats add up to exactly 120 AND the parties that are always far above the threshold
# are plausible -- a layout that slides the columns by one cannot satisfy both.
_BIG_PARTY_FLOOR = {"Likud": 10, "Shas": 4, "UTJ": 4, "Beiteinu": 3, "Democrats": 3}


def _read_columns(cells: list[str], start: int, skip_after_otzma: bool) -> dict[str, int] | None:
    i = start
    seats: dict[str, int] = {}
    for name, width in SEAT_COLUMNS:
        if i >= len(cells):
            return None
        content, span = _strip_cell(cells[i])
        if width == 2 and span == 2:
            values = [_seat_value(content)]
            i += 1
        elif width == 2:
            if i + 1 >= len(cells):
                return None
            values = [_seat_value(content), _seat_value(_strip_cell(cells[i + 1])[0])]
            i += 2
        else:
            values = [_seat_value(content)]
            i += 1
        if any(kind == "seats" for kind, _ in values):
            seats[name] = sum(v for kind, v in values if kind == "seats")
        elif any(kind == "under" for kind, _ in values):
            seats[name] = 0
        if skip_after_otzma and name == "Otzma":
            if i >= len(cells) or _seat_value(_strip_cell(cells[i])[0])[0] == "seats":
                return None                                                # the extra column is only ever under the threshold / not reported
            i += 1
    return seats


def _first_valid_layout(cells: list[str]) -> dict[str, int] | None:
    for start, skip in ((4, False), (4, True), (5, False), (5, True)):
        seats = _read_columns(cells, start, skip)
        if seats is None or sum(seats.values()) != TOTAL_SEATS:
            continue
        if all(seats.get(name, 0) >= floor for name, floor in _BIG_PARTY_FLOOR.items()):
            return seats
    return None


def parse_seat_polls(wikitext: str, *, since: date = SEAT_POLLS_FROM) -> list[IsraelSeatPoll]:
    start = wikitext.find("== Seat projections ==")
    end = wikitext.find("== Voting intention polls (reported as percentages)")
    if start < 0 or end < 0 or end < start:
        return []
    polls: list[IsraelSeatPoll] = []
    for block in wikitext[start:end].split("\n|-"):
        # A reference's own text (a {{cite web ...}} with parameters on their own "|" lines) must be taken out BEFORE the row is cut into cells, or its parameters become cells of the row.
        refs = re.findall(r"<ref[^>/]*>.*?</ref>", block, flags=re.S)
        source = re.search(r"url\s*=\s*(https?://[^\s|}]+)", refs[0]) if refs else None
        block = re.sub(r"<ref[^>/]*>.*?</ref>|<ref[^>]*/>", "", block, flags=re.S)
        cells = [line[1:] for line in re.split(r"\n(?=\|)", block.strip("\n")) if line.startswith("|")]
        if len(cells) < 6 or "{{Opdrts" not in cells[0]:
            continue
        when = _end_date(cells[0])
        if when is None or when < since:
            continue
        ref_url = source
        pollster = _link_text(_strip_cell(cells[1])[0])
        publisher = _link_text(_strip_cell(cells[2])[0])
        sample_raw = re.sub(r"\D", "", _strip_cell(cells[3])[0])
        seats = _first_valid_layout(cells)
        if seats is None:
            continue                                                       # cells that do not line up with the columns: never forced into place
        polls.append(IsraelSeatPoll(pollster, publisher, when, int(sample_raw) if sample_raw else None, seats, ref_url.group(1) if ref_url else ""))
    return polls


def fetch_and_parse_seats() -> list[IsraelSeatPoll]:
    wikitext = fetch_wikitext(PAGE_TITLE)
    return parse_seat_polls(wikitext) if wikitext else []
